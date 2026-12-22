#!/usr/bin/env python3
"""A7 — IEC 61131-3 ST (CODESYS) & TIA Portal SCL backend tests.

Note: Shape and refusal verification only — no physical PLC compiler
(TIA Portal / CODESYS) is installed on this host.
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


def emit(path, backend, out):
    return subprocess.run(
        [sys.executable, CRYOC, path, '--backend', backend, '-o', out,
         '--no-banner', '--no-cache'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60,
    )


print("[A7] IEC 61131-3 ST (CODESYS) & TIA Portal SCL backend (shape + refusal tests; NOT compiled on a PLC)")

with tempfile.TemporaryDirectory() as tmp:
    # 1. Three PLC examples compile deterministically in BOTH CODESYS ST and TIA Portal SCL
    plc_dir = os.path.join(ROOT, 'Cryo', 'examples', 'plc')
    for name, expected_st, expected_scl in [
        ('conveyor',
         ['TYPE ConveyorIO :', 'STRUCT', 'END_STRUCT;', 'FUNCTION eval_conveyor : BOOL',
          'FUNCTION target_speed_hz : LREAL', 'LIMIT(MN := 10.0'],
         ['TYPE "ConveyorIO"', '{ S7_Optimized_Access := \'TRUE\' }',
          'FUNCTION "eval_conveyor" : BOOL', 'BEGIN', 'END_FUNCTION']),
        ('part_counter',
         ['TYPE BatchStatus :', 'FUNCTION step_counter : BOOL', 'FUNCTION sum_shift_bins : DINT',
          'FOR i := 0 TO (bins) - 1 BY 1 DO', 'END_FOR;', 'FUNCTION_BLOCK FB_CryoMain'],
         ['FUNCTION "step_counter" : BOOL', 'FUNCTION_BLOCK "FB_CryoMain"', 'VAR_TEMP', '#total_parts']),
        ('state_machine',
         ['TYPE MachineState :', 'MachineState_Idle := 0', 'CASE cur OF', 'END_CASE;', 'END_FUNCTION'],
         ['FUNCTION "next_state" : DINT', 'CASE #cur OF', 'END_CASE;', 'END_FUNCTION']),
    ]:
        src_path = os.path.join(plc_dir, f'{name}.cryo')
        out_st1 = os.path.join(tmp, f'{name}_1.st')
        out_st2 = os.path.join(tmp, f'{name}_2.st')
        out_scl = os.path.join(tmp, f'{name}.scl')

        r1 = emit(src_path, 'st', out_st1)
        r2 = emit(src_path, 'st', out_st2)
        rscl = emit(src_path, 'scl', out_scl)

        check(f"[{name}] emits CODESYS .st cleanly", r1.returncode == 0 and os.path.isfile(out_st1), r1.stderr)
        check(f"[{name}] emits TIA Portal .scl cleanly", rscl.returncode == 0 and os.path.isfile(out_scl), rscl.stderr)
        if r1.returncode == 0 and r2.returncode == 0:
            t1 = open(out_st1, encoding='utf-8').read()
            t2 = open(out_st2, encoding='utf-8').read()
            check(f"[{name}] .st output is deterministic (byte-identical)", t1 == t2)
            for tok in expected_st:
                check(f"[{name}.st] contains `{tok}`", tok in t1, t1[:300])
        if rscl.returncode == 0:
            tscl = open(out_scl, encoding='utf-8').read()
            for tok in expected_scl:
                check(f"[{name}.scl] contains `{tok}`", tok in tscl, tscl[:300])

    # 2. Class-level refusals (all 7 required classes)
    refusal_cases = [
        ("dynamic strings", 'fn greet(string s) -> string ={ return s; }\n', 'dynamic strings'),
        ("maps", 'map<int, int> m = {1: 2};\n', 'maps'),
        ("closures / lambdas", 'fn(int)->int f = (int x) => x + 1;\n', 'closures'),
        ("HTTP", 'fn f() -> int ={ string r = http_get("http://x"); return 0; }\n', 'dynamic strings'),
        ("HTTP call direct", 'fn f() ={ http_get("http://x"); }\n', 'HTTP'),
        ("files", 'fn f() ={ write_file("a.txt", "b"); }\n', 'file I/O'),
        ("concurrency (spawn/await)", 'fn w() -> int ={ return 1; }\nfn f() -> int ={ future<int> h = spawn w(); return await h; }\n', 'concurrency'),
        ("LLM / agent", 'fn f() ={ llm("gpt-4o-mini", "hi"); }\n', 'LLM/agent'),
    ]
    for label, src, needle in refusal_cases:
        p = os.path.join(tmp, f'ref_{label.replace(" ", "_").replace("/", "_")}.cryo')
        with open(p, 'w', encoding='utf-8') as f:
            f.write(src)
        r = emit(p, 'st', os.path.join(tmp, 'bad.st'))
        msg = (r.stdout + r.stderr).lower()
        check(f"refuses by class: {label}",
              r.returncode != 0 and needle.lower() in msg and 'use --backend' in msg,
              msg[:240])

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
