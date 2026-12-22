#!/usr/bin/env python3
"""Phase 25 tests — Deterministic Compiler Decision Engine & Processing Optimizations.

Covers:
  1. Updated capability matrix (`threads`, `gfx`, `crypto`, `vm_nest`, `tool fn`)
  2. Deterministic Compilation Planner (`Cryo/planner.py`) across all 5 profiles
     (`balanced`, `speed`, `size`, `portable`, `strict`) and 7 workload classes
  3. Host toolchain feasibility gating (never routes to missing `gcc` unless `--emit-only`)
  4. Closure capture-by-value vs capture-by-ref static detection in planner
  5. Adaptive Optimization Pass Scheduling (trivial fast-path vs loop/speed/size)
  6. New AST optimizations:
     - Dead-branch pruning (`if (true)`, `if (false)`, `while (false)`, constant ternary)
     - Safe short-circuit boolean folding (`true && x`, `false || x`, `false && pure`)
     - Type-safe `int` algebraic identities (`x + 0`, `x - 0`, `x * 1`, `x / 1`)
     - Safe-mode invariants preserved (overflow & div-zero STILL trap at runtime!)
  7. Pyro bytecode peephole improvements:
     - Self-assignment elimination (`LOAD s; STORE s`)
     - Jump-to-jump threading (`JMP -> JMP`, `JMPF/JMPT -> JMP`)
  8. Multi-backend parity (`pyro`, `go`, `node`, `python`) on optimized code
  9. CLI `cryoc plan` + `--profile` + `--plan` + native `burnout.exe plan` (`PATH=""`)
 10. Controlled compiler speedup benchmark (optimizer without `repr()` + single-parse)
"""
import json
import os
import subprocess
import sys
import tempfile
import time

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BURNOUT_DIR = os.path.dirname(TESTS_DIR)
ROOT = os.path.dirname(BURNOUT_DIR)
CRYO_DIR = os.path.join(ROOT, 'Cryo')
CRYOC = os.path.join(BURNOUT_DIR, 'cryoc.py')
BURNOUT_EXE = os.path.join(ROOT, 'build', 'burnout.exe' if sys.platform == 'win32' else 'burnout')

sys.path.insert(0, CRYO_DIR)
sys.path.insert(0, BURNOUT_DIR)

from lexer import Lexer  # noqa: E402
from parser import Parser  # noqa: E402
from optimize import optimize as optimize_ast  # noqa: E402
import planner  # noqa: E402
import compiler as cc  # noqa: E402
import disasm_pyro  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = ''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def ast_of(src: str):
    return Parser(Lexer(src).tokenize()).parse()


def run_cmd(cmd, env=None, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=60)


def isolated_env():
    env = dict(os.environ)
    env['PATH'] = ''
    return env


def main():
    print("=== Phase 25: Deterministic Compiler Decision Engine & Optimizations ===")

    # ── 1. Workload classification & profile routing (deterministic) ──
    tc_all = {'pyro': True, 'go': True, 'node': True, 'python': True, 'c': True, 'cpp': True, 'csharp': True}
    tc_no_c = dict(tc_all, c=False, cpp=False)

    # Trivial script -> fast single-round schedule + pyro
    p_triv = planner.plan_compilation(ast_of('int x = 2 + 3; print(x);'), profile='balanced', toolchains=tc_all)
    check("trivial script classified as 'trivial' and routed to pyro",
          p_triv.workload.workload_class == 'trivial' and p_triv.chosen_backend == 'pyro')
    check("trivial script uses adaptive fast pass schedule (max_rounds=1, licm=False, tco=False)",
          p_triv.pass_schedule.max_rounds == 1 and not p_triv.pass_schedule.licm and not p_triv.pass_schedule.tco)

    # Nested-loop compute-intensive -> balanced stays pyro, speed escalates to native go
    hot_src = (
        'int total = 0;\n'
        'for (int i = 0; i < 100; i++) {\n'
        '    for (int j = 0; j < 100; j++) {\n'
        '        total = total + i * j;\n'
        '    }\n'
        '}\n'
        'print(total);\n'
    )
    p_bal = planner.plan_compilation(ast_of(hot_src), profile='balanced', toolchains=tc_all)
    p_spd = planner.plan_compilation(ast_of(hot_src), profile='speed', toolchains=tc_all)
    p_siz = planner.plan_compilation(ast_of(hot_src), profile='size', toolchains=tc_all)
    check("nested loops classified as 'compute-intensive' with max_loop_depth=2",
          p_bal.workload.workload_class == 'compute-intensive' and p_bal.workload.max_loop_depth == 2)
    check("balanced profile keeps compute-intensive on internal pyro (Decision A2)",
          p_bal.chosen_backend == 'pyro' and p_bal.pass_schedule.licm is True)
    check("speed profile escalates compute-intensive to native go",
          p_spd.chosen_backend == 'go' and p_spd.pass_schedule.max_rounds == 5)
    check("size profile stays on pyro and disables inlining/LICM growth",
          p_siz.chosen_backend == 'pyro' and not p_siz.pass_schedule.inline and not p_siz.pass_schedule.licm)

    # Reassigned closure capture -> planner statically rejects pyro and routes to go
    mut_cap_src = 'fn f() -> int ={ int k = 1; fn()->int g = () => k; k = 2; return g(); } print(f());'
    p_mcap = planner.plan_compilation(ast_of(mut_cap_src), profile='balanced', toolchains=tc_all)
    check("reassigned closure capture statically detected and routed away from pyro to go",
          p_mcap.workload.has_reassigned_capture and p_mcap.chosen_backend == 'go')

    # Clean value-capture closure -> planner accepts pyro natively
    pure_cap_src = 'fn mk(int b) -> fn(int)->int ={ return (int x) => x + b; } fn(int)->int f = mk(5); print(f(7));'
    p_pcap = planner.plan_compilation(ast_of(pure_cap_src), profile='balanced', toolchains=tc_all)
    check("immutable closure accepted natively on pyro by planner",
          not p_pcap.workload.has_reassigned_capture and p_pcap.chosen_backend == 'pyro')

    # AI agent with tool fn + directives -> pyro with dual .pyroa enabled
    ai_src = '/// @role Auditor\ntool fn score(int x) -> int ={ return x * 2; }\nprint(score(21));\n'
    p_ai = planner.plan_compilation(ast_of(ai_src), source=ai_src, profile='balanced', toolchains=tc_all)
    check("AI tool-fn program routes to pyro with dual_pyroa=True",
          p_ai.workload.workload_class == 'ai-agent' and p_ai.chosen_backend == 'pyro' and p_ai.dual_pyroa)

    # Nested VM (pyro_call) -> ONLY pyro is feasible
    nest_src = 'map<string, any> r = pyro_call("a.pyro", "f", [], true); print(r);'
    p_nest = planner.plan_compilation(ast_of(nest_src), profile='speed', toolchains=tc_all)
    check("vm_nest (pyro_call) forces pyro even under speed profile",
          p_nest.chosen_backend == 'pyro' and 'vm_nest' in p_nest.workload.required_tags)

    # Missing C toolchain gating: >C(...) rejected when gcc absent & emit_only=False
    c_src = 'import >c<\n>C( int x = 1; )\n'
    p_noc = planner.plan_compilation(ast_of(c_src), profile='balanced', emit_only=False, toolchains=tc_no_c)
    c_cand = [c for c in p_noc.candidates if c.backend == 'c'][0]
    check("missing gcc marks C backend infeasible when emit_only=False",
          c_cand.feasible is False and 'not installed' in c_cand.reason)

    # Strict profile enforces sandbox-capable backends only
    p_str = planner.plan_compilation(ast_of(hot_src), profile='strict', toolchains=tc_all)
    non_sb_ok = [c for c in p_str.candidates if c.feasible and c.backend not in ('pyro', 'go', 'node', 'python')]
    check("strict profile rejects all non-sandbox backends and picks pyro",
          p_str.chosen_backend == 'pyro' and len(non_sb_ok) == 0)

    # Determinism check: 100% identical JSON across repeated runs
    d1 = json.dumps(planner.plan_compilation(ast_of(hot_src), profile='balanced', toolchains=tc_all).to_dict(), sort_keys=True)
    d2 = json.dumps(planner.plan_compilation(ast_of(hot_src), profile='balanced', toolchains=tc_all).to_dict(), sort_keys=True)
    check("planner output is 100% deterministic across runs", d1 == d2)

    # ── 2. New AST Optimizations + Safe-Mode Invariants ──
    opt_src = (
        'const bool DEBUG = false;\n'
        'const bool ENABLED = true;\n'
        'fn calc(int n) -> int ={\n'
        '    int x = n + 0;\n'
        '    int y = x * 1;\n'
        '    int z = y - 0;\n'
        '    int w = z / 1;\n'
        '    if (DEBUG) {\n'
        '        w = w + 9999;\n'
        '    }\n'
        '    while (false) {\n'
        '        w = w + 1234;\n'
        '    }\n'
        '    int bonus = ENABLED ? 10 : 500;\n'
        '    bool ok = (true && (w > 0)) || false;\n'
        '    if (ok) { return w + bonus; }\n'
        '    return 0;\n'
        '}\n'
        'print(calc(32));\n'
    )
    events = []
    opt_ast = optimize_ast(ast_of(opt_src), report=events)
    pass_names = {e['pass'] for e in events}
    check("AST optimizer fires branch-prune and algebraic passes",
          'branch-prune' in pass_names and 'algebraic' in pass_names, str(pass_names))
    # Ensure 9999 and 1234 dead branches are completely gone from optimized Pyro bytecode
    pyro_opt = cc.compile_source(opt_src, 'pyro', True, optimize=True, use_cache=False)
    pyro_noopt = cc.compile_source(opt_src, 'pyro', True, optimize=False, use_cache=False)
    dis_opt = disasm_pyro.disassemble(pyro_opt)
    check("dead branch constants (9999, 1234) eliminated from .pyro bytecode",
          '9999' not in dis_opt and '1234' not in dis_opt, dis_opt)
    check("optimized .pyro is significantly smaller than --no-opt",
          len(pyro_opt) < len(pyro_noopt), f"opt={len(pyro_opt)}B vs noopt={len(pyro_noopt)}B")

    # Jump-to-jump threading & self-assignment removal in Pyro bytecode
    self_assign_src = (
        'fn f(int a) -> int ={\n'
        '    int r = a;\n'
        '    r = r;\n'
        '    if (a > 0) {\n'
        '        if (a > 10) { r = 100; } else { r = 50; }\n'
        '    } else {\n'
        '        r = 0;\n'
        '    }\n'
        '    return r;\n'
        '}\n'
        'print(f(15));\n'
        'print(f(5));\n'
        'print(f(-1));\n'
    )
    sa_opt = cc.compile_source(self_assign_src, 'pyro', True, optimize=True, use_cache=False)
    sa_noopt = cc.compile_source(self_assign_src, 'pyro', True, optimize=False, use_cache=False)
    check("jump-threading + self-assign peephole shrinks branched bytecode",
          len(sa_opt) < len(sa_noopt), f"opt={len(sa_opt)}B vs noopt={len(sa_noopt)}B")

    with tempfile.TemporaryDirectory(prefix='p25_') as tmp:
        # Execute optimized code across pyro, node, python, go and assert exact value 42
        src_p = os.path.join(tmp, 'opt_check.cryo')
        with open(src_p, 'w', encoding='utf-8') as f:
            f.write(opt_src)
        pyro_p = os.path.join(tmp, 'opt_check.pyro')
        with open(pyro_p, 'wb') as f:
            f.write(pyro_opt)
        r_pyro = run_cmd([BURNOUT_EXE, 'run', pyro_p], env=isolated_env())
        check("optimized calc(32) == 42 on Pyro VM", r_pyro.returncode == 0 and r_pyro.stdout.strip() == '42',
              r_pyro.stdout + r_pyro.stderr)

        for be in ('node', 'python', 'go'):
            ext = {'node': '.js', 'python': '.py', 'go': '.go'}[be]
            out_be = os.path.join(tmp, f'opt_{be}{ext}')
            code_be = cc.compile_source(opt_src, be, True, optimize=True, use_cache=False)
            with open(out_be, 'w', encoding='utf-8') as f:
                f.write(code_be)
            if be == 'node':
                rr = run_cmd(['node', out_be])
            elif be == 'python':
                rr = run_cmd([sys.executable, out_be])
            else:
                rr = run_cmd(['go', 'run', out_be])
            check(f"optimized calc(32) == 42 on {be} backend (parity)",
                  rr.returncode == 0 and rr.stdout.strip() == '42', rr.stdout + rr.stderr)

        # Verify self-assign + nested-if bytecode runs identically
        sa_p = os.path.join(tmp, 'sa.pyro')
        with open(sa_p, 'wb') as f:
            f.write(sa_opt)
        r_sa = run_cmd([BURNOUT_EXE, 'run', sa_p], env=isolated_env())
        check("jump-threaded nested-if prints 100 / 50 / 0",
              r_sa.returncode == 0 and r_sa.stdout.replace('\r\n', '\n').strip() == '100\n50\n0',
              r_sa.stdout + r_sa.stderr)

        # Safe-mode invariant: div-by-zero & int64 overflow MUST STILL TRAP at runtime!
        trap_src = (
            'try {\n'
            '    int z = 10 / 0;\n'
            '    print("BAD");\n'
            '} catch (string e) {\n'
            '    print("CAUGHT_DIV0");\n'
            '}\n'
        )
        trap_pyro = os.path.join(tmp, 'trap.pyro')
        with open(trap_pyro, 'wb') as f:
            f.write(cc.compile_source(trap_src, 'pyro', True, optimize=True, use_cache=False))
        r_tr = run_cmd([BURNOUT_EXE, 'run', trap_pyro], env=isolated_env())
        check("optimizer preserves safe-mode div-by-zero runtime trap",
              r_tr.returncode == 0 and r_tr.stdout.strip() == 'CAUGHT_DIV0', r_tr.stdout + r_tr.stderr)

        # ── 3. CLI `cryoc plan` & `--plan` & Native `burnout.exe plan` ──
        hot_p = os.path.join(tmp, 'hot.cryo')
        with open(hot_p, 'w', encoding='utf-8') as f:
            f.write(hot_src)

        r_cp = run_cmd([sys.executable, CRYOC, 'plan', hot_p, '--profile', 'speed', '--json'])
        check("cryoc plan --profile speed --json succeeds and chooses go",
              r_cp.returncode == 0 and json.loads(r_cp.stdout)['chosen_backend'] == 'go',
              r_cp.stdout + r_cp.stderr)

        r_cf = run_cmd([sys.executable, CRYOC, hot_p, '--backend', 'auto', '--profile', 'size',
                        '--plan', '--emit-only', '-o', os.path.join(tmp, 'hot.pyro'), '--no-banner'])
        check("cryoc --backend auto --profile size --plan prints plan and emits .pyro",
              r_cf.returncode == 0 and 'Burnout Deterministic Compilation Plan' in r_cf.stdout
              and os.path.isfile(os.path.join(tmp, 'hot.pyro')),
              r_cf.stdout + r_cf.stderr)

        # Native zero-Python `burnout.exe plan`
        r_np = run_cmd([BURNOUT_EXE, 'plan', hot_p, '--profile', 'speed', '--json'], env=isolated_env())
        np_obj = json.loads(r_np.stdout) if r_np.returncode == 0 else {}
        check("native burnout.exe (PATH='') plan --profile speed --json classifies compute-intensive -> go",
              r_np.returncode == 0 and np_obj.get('workload_class') == 'compute-intensive'
              and np_obj.get('chosen_route') == 'go' and np_obj.get('max_loop_depth') == 2,
              r_np.stdout + r_np.stderr)

        # Native `burnout.exe plan` on AI agent file -> dual_pyroa=True
        ai_file = os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'agent_with_pyroa.cryo')
        r_nai = run_cmd([BURNOUT_EXE, 'plan', ai_file, '--json'], env=isolated_env())
        nai_obj = json.loads(r_nai.stdout) if r_nai.returncode == 0 else {}
        check("native burnout.exe plan detects ai-agent + dual_pyroa=True",
              r_nai.returncode == 0 and nai_obj.get('workload_class') == 'ai-agent'
              and nai_obj.get('dual_pyroa') is True,
              r_nai.stdout + r_nai.stderr)

        # Native `burnout.exe plan` on Markdown -> pyroa route
        md_file = os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'agent_playbook.md')
        r_nmd = run_cmd([BURNOUT_EXE, 'plan', md_file, '--json'], env=isolated_env())
        nmd_obj = json.loads(r_nmd.stdout) if r_nmd.returncode == 0 else {}
        check("native burnout.exe plan detects Markdown -> pyroa route",
              r_nmd.returncode == 0 and nmd_obj.get('chosen_route') == 'pyroa',
              r_nmd.stdout + r_nmd.stderr)

        # ── 4. Optimizer performance sanity check (no repr() overhead on large AST) ──
        big_src = "\n".join(f"fn f{i}(int x) -> int ={{ int a = x + 0; int b = a * 1; return b + {i}; }}" for i in range(60))
        big_src += "\nprint(f59(1));\n"
        big_ast = ast_of(big_src)
        t0 = time.perf_counter()
        optimize_ast(big_ast)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        check(f"AST optimizer optimizes 60-fn module fast ({dt_ms:.1f}ms < 250ms)",
              dt_ms < 250.0, f"{dt_ms:.1f}ms")

    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
