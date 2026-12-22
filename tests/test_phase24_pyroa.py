#!/usr/bin/env python3
"""Phase 24 tests — .pyroa AI-Native Compiled Agent Instructions.

Covers:
  1. Route A (.md -> .pyroa) via cryoc.py AND 100% native burnout.exe (PATH="")
  2. Cross-engine byte/UTF-8/SHA-256 interoperability (Python <-> native burnout.exe)
  3. Route B dual output (.cryo -> .pyro + companion .pyroa) via cryoc.py & burnout.exe
  4. Non-AI .cryo stays single-output unless --emit-pyroa is passed
  5. Cryptographic tamper detection (1-byte flip rejected by CLI, native & stdlib)
  6. Runtime stdlib API (Cryo/lib/pyro_ai.cryo: pyroa_verify, pyroa_inspect, pyroa_decode)
"""
import json
import os
import subprocess
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BURNOUT_DIR = os.path.dirname(TESTS_DIR)
ROOT = os.path.dirname(BURNOUT_DIR)
CRYOC = os.path.join(BURNOUT_DIR, 'cryoc.py')
BURNOUT_EXE = os.path.join(ROOT, 'build', 'burnout.exe' if sys.platform == 'win32' else 'burnout')
PLAYBOOK_MD = os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'agent_playbook.md')
AGENT_CRYO = os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'agent_with_pyroa.cryo')

sys.path.insert(0, BURNOUT_DIR)
import pyroa  # noqa: E402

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


def run_cmd(cmd, env=None, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=60)


def isolated_env():
    env = dict(os.environ)
    env['PATH'] = ''
    return env


def main():
    print("=== Phase 24: .pyroa AI-Native Instructions & Dual Output ===")
    check("native burnout.exe exists", os.path.isfile(BURNOUT_EXE), BURNOUT_EXE)
    check("agent_playbook.md exists", os.path.isfile(PLAYBOOK_MD))
    check("agent_with_pyroa.cryo exists", os.path.isfile(AGENT_CRYO))

    with tempfile.TemporaryDirectory(prefix='pyroa_p24_') as tmp:
        # ── 1. Route A: Markdown -> .pyroa via Python cryoc.py ──
        py_md_out = os.path.join(tmp, 'playbook_py.pyroa')
        r = run_cmd([sys.executable, CRYOC, PLAYBOOK_MD, '-o', py_md_out, '--no-banner'])
        check("cryoc .md -> .pyroa exits 0", r.returncode == 0, r.stderr or r.stdout)
        check("cryoc .md -> .pyroa file exists", os.path.isfile(py_md_out))

        with open(py_md_out, 'rb') as f:
            py_md_bytes = f.read()
        info_py = pyroa.decode_pyroa_bytes(py_md_bytes)
        check("PYROA magic & version=1", py_md_bytes[:5] == b'PYROA' and info_py['version'] == 1)
        check("PYROA SHA-256 valid", info_py['sha256_valid'] is True)
        check("PYROA compresses Markdown (>=20% smaller)", info_py['savings_pct'] >= 20,
              f"savings={info_py['savings_pct']}% file={info_py['file_bytes']}B raw={info_py['raw_bytes']}B")
        check("PYROA dictionary interned repeated term", info_py['dict_size'] >= 1,
              f"dict={info_py['dict']}")
        ir_py = info_py['ir_expanded']
        check("PYROA IR has @ROLE, !GOAL, !RULE[P0], !DENY, !FLOW, !TOOL, !SCHEMA",
              all(k in ir_py for k in ('@ROLE:', '!GOAL:', '!RULE[P0]:', '!DENY:', '!FLOW:', '>>>', '!TOOL:', '!SCHEMA:')),
              ir_py[:300])

        r_ver = run_cmd([sys.executable, CRYOC, 'pyroa', 'verify', py_md_out])
        check("cryoc pyroa verify passes", r_ver.returncode == 0 and 'OK valid' in r_ver.stdout, r_ver.stdout + r_ver.stderr)
        r_ins = run_cmd([sys.executable, CRYOC, 'pyroa', 'inspect', py_md_out, '--json'])
        check("cryoc pyroa inspect --json valid", r_ins.returncode == 0 and json.loads(r_ins.stdout)['sha256_valid'] is True)

        # ── 2. Route A: Markdown -> .pyroa via Native burnout.exe (PATH="") ──
        nat_md_out = os.path.join(tmp, 'playbook_native.pyroa')
        r_nat = run_cmd([BURNOUT_EXE, 'build', PLAYBOOK_MD, '-o', nat_md_out], env=isolated_env())
        check("burnout.exe (PATH='') build .md -> .pyroa exits 0", r_nat.returncode == 0, r_nat.stderr or r_nat.stdout)
        check("burnout.exe .pyroa exists", os.path.isfile(nat_md_out))

        # Cross-compatibility: Python decodes native-built .pyroa
        with open(nat_md_out, 'rb') as f:
            info_nat_by_py = pyroa.decode_pyroa_bytes(f.read())
        check("Python decodes & verifies native-built .pyroa (SHA-256 identical)",
              info_nat_by_py['sha256_valid'] is True and info_nat_by_py['savings_pct'] >= 15,
              f"sha_ok={info_nat_by_py['sha256_valid']} sav={info_nat_by_py['savings_pct']}%")

        # Cross-compatibility: Native burnout.exe verifies & decodes Python-built .pyroa
        r_xver = run_cmd([BURNOUT_EXE, 'pyroa', 'verify', py_md_out], env=isolated_env())
        check("native burnout.exe verifies Python-built .pyroa",
              r_xver.returncode == 0 and 'OK valid' in r_xver.stdout, r_xver.stdout + r_xver.stderr)
        r_xdec = run_cmd([BURNOUT_EXE, 'pyroa', 'decode', py_md_out], env=isolated_env())
        check("native burnout.exe decodes Python-built .pyroa ($N expanded)",
              r_xdec.returncode == 0 and 'burnout_release_pipeline' in r_xdec.stdout and '@ROLE:' in r_xdec.stdout,
              r_xdec.stdout[:200] + r_xdec.stderr)

        # ── 3. UTF-8 / Portuguese lossless round-trip ──
        pt_md = os.path.join(tmp, 'agente_pt.md')
        with open(pt_md, 'w', encoding='utf-8') as f:
            f.write("# Agente de Revisão Técnica\n\n"
                    "## Regras Obrigatórias\n"
                    "- Por favor garanta que toda compilação produza saída determinística em produção.\n"
                    "- Nunca modifique a branch main sem aprovação explícita.\n")
        pt_nat = os.path.join(tmp, 'agente_pt_nat.pyroa')
        r_pt = run_cmd([BURNOUT_EXE, 'pyroa', 'build', pt_md, '-o', pt_nat], env=isolated_env())
        check("native burnout.exe compiles Portuguese UTF-8 Markdown", r_pt.returncode == 0, r_pt.stderr or r_pt.stdout)
        with open(pt_nat, 'rb') as f:
            pt_info = pyroa.decode_pyroa_bytes(f.read())
        check("Portuguese UTF-8 round-trips byte-exact with valid SHA-256",
              pt_info['sha256_valid'] and 'Revisão Técnica' in pt_info['ir_expanded'] and 'produção' in pt_info['ir_expanded'],
              pt_info['ir_expanded'])

        # ── 4. Route B: Dual output (.cryo -> .pyro + .pyroa) via cryoc.py ──
        py_dual_pyro = os.path.join(tmp, 'agent_py.pyro')
        py_dual_pyroa = os.path.join(tmp, 'agent_py.pyroa')
        r_d1 = run_cmd([sys.executable, CRYOC, AGENT_CRYO, '--backend', 'pyro', '-o', py_dual_pyro, '--emit-only', '--no-banner'])
        check("cryoc --backend pyro on AI .cryo exits 0", r_d1.returncode == 0, r_d1.stderr or r_d1.stdout)
        check("cryoc dual output emits BOTH .pyro AND .pyroa",
              os.path.isfile(py_dual_pyro) and os.path.isfile(py_dual_pyroa))

        with open(py_dual_pyroa, 'rb') as f:
            d1_info = pyroa.decode_pyroa_bytes(f.read())
        ir_d1 = d1_info['ir_expanded']
        check("dual .pyroa flags (from_cryo, has_tools, has_schemas, sha256_valid)",
              d1_info['from_cryo'] and d1_info['has_tools'] and d1_info['has_schemas'] and d1_info['sha256_valid'])
        check("dual .pyroa links @BIN and @BSHA and captures tools/schemas/directives",
              all(tok in ir_d1 for tok in (
                  '@BIN:agent_py.pyro', '@BSHA:', '@ROLE:', '!GOAL:', '!RULE[P0]:', '!DENY:',
                  '!FLOW:ingest_reading>>>classify_severity>>>emit_structured_verdict',
                  '!TOOL:classify_severity', '!TOOL:requires_shutdown',
                  '!FN:triage_summary', '!SCHEMA:SensorReading', '!SCHEMA:TriageVerdict'
              )),
              ir_d1)

        r_run1 = run_cmd([BURNOUT_EXE, 'run', py_dual_pyro], env=isolated_env())
        expected_out = (
            "sensor=101 severity=OK shutdown=false\n"
            "sensor=202 severity=WARN shutdown=false\n"
            "sensor=303 severity=CRITICAL shutdown=true"
        )
        check("dual .pyro executes cleanly with expected output",
              r_run1.returncode == 0 and expected_out in r_run1.stdout.replace('\r\n', '\n'),
              r_run1.stdout + r_run1.stderr)

        # ── 5. Route B: Dual output via Native burnout.exe (PATH="") ──
        nat_dual_pyro = os.path.join(tmp, 'agent_nat.pyro')
        nat_dual_pyroa = os.path.join(tmp, 'agent_nat.pyroa')
        r_d2 = run_cmd([BURNOUT_EXE, 'build', AGENT_CRYO, '-o', nat_dual_pyro, '--no-cache'], env=isolated_env())
        check("burnout.exe (PATH='') build AI .cryo exits 0", r_d2.returncode == 0, r_d2.stderr or r_d2.stdout)
        check("burnout.exe dual output emits BOTH .pyro AND .pyroa",
              os.path.isfile(nat_dual_pyro) and os.path.isfile(nat_dual_pyroa))

        with open(nat_dual_pyroa, 'rb') as f:
            d2_info = pyroa.decode_pyroa_bytes(f.read())
        check("native dual .pyroa verified by Python with tools+schemas+flow+bin link",
              d2_info['sha256_valid'] and d2_info['from_cryo'] and d2_info['has_tools'] and d2_info['has_schemas']
              and '@BIN:agent_nat.pyro' in d2_info['ir_expanded']
              and '!TOOL:classify_severity' in d2_info['ir_expanded']
              and '!SCHEMA:SensorReading' in d2_info['ir_expanded'],
              d2_info['ir_expanded'])

        r_run2 = run_cmd([BURNOUT_EXE, 'run', nat_dual_pyro], env=isolated_env())
        check("native dual .pyro executes with identical output",
              r_run2.returncode == 0 and expected_out in r_run2.stdout.replace('\r\n', '\n'),
              r_run2.stdout + r_run2.stderr)

        # ── 6. Non-AI .cryo stays single-output unless --emit-pyroa ──
        plain_src = os.path.join(tmp, 'plain.cryo')
        with open(plain_src, 'w', encoding='utf-8') as f:
            f.write('print(42);\n')
        plain_pyro = os.path.join(tmp, 'plain.pyro')
        plain_pyroa = os.path.join(tmp, 'plain.pyroa')
        r_p1 = run_cmd([BURNOUT_EXE, 'build', plain_src, '-o', plain_pyro, '--no-cache'], env=isolated_env())
        check("non-AI .cryo does NOT emit spurious .pyroa",
              r_p1.returncode == 0 and os.path.isfile(plain_pyro) and not os.path.exists(plain_pyroa))
        r_p2 = run_cmd([BURNOUT_EXE, 'build', plain_src, '-o', plain_pyro, '--no-cache', '--emit-pyroa'], env=isolated_env())
        check("non-AI .cryo WITH --emit-pyroa emits valid .pyroa",
              r_p2.returncode == 0 and os.path.isfile(plain_pyroa)
              and pyroa.decode_pyroa_bytes(open(plain_pyroa, 'rb').read())['sha256_valid'])

        # ── 7. Tamper detection (1-byte flip in IR payload) ──
        tampered = os.path.join(tmp, 'tampered.pyroa')
        bad_bytes = bytearray(py_md_bytes)
        bad_bytes[len(bad_bytes) - 70] ^= 0x01  # flip 1 bit inside IR payload
        with open(tampered, 'wb') as f:
            f.write(bad_bytes)
        r_tv1 = run_cmd([sys.executable, CRYOC, 'pyroa', 'verify', tampered])
        check("cryoc pyroa verify rejects 1-bit tampered .pyroa", r_tv1.returncode != 0)
        r_tv2 = run_cmd([BURNOUT_EXE, 'pyroa', 'verify', tampered], env=isolated_env())
        check("burnout.exe pyroa verify rejects 1-bit tampered .pyroa", r_tv2.returncode != 0)
        r_td2 = run_cmd([BURNOUT_EXE, 'pyroa', 'decode', tampered], env=isolated_env())
        check("burnout.exe pyroa decode refuses tampered .pyroa", r_td2.returncode != 0)

        # ── 8. Cryo Stdlib Runtime API (Cryo/lib/pyro_ai.cryo) ──
        reader_cryo = os.path.join(tmp, 'reader.cryo')
        lib_path = os.path.join(ROOT, 'Cryo', 'lib', 'pyro_ai.cryo').replace('\\', '/')
        good_p = nat_dual_pyroa.replace('\\', '/')
        bad_p = tampered.replace('\\', '/')
        with open(reader_cryo, 'w', encoding='utf-8') as f:
            f.write(f'import "{lib_path}"\n'
                    f'bool ok1 = pyroa_verify("{good_p}");\n'
                    f'bool ok2 = pyroa_verify("{bad_p}");\n'
                    f'map<string, any> inf = pyroa_inspect("{good_p}");\n'
                    f'string ir = pyroa_decode("{good_p}");\n'
                    f'print("verify_good=" + to_string(ok1));\n'
                    f'print("verify_bad=" + to_string(ok2));\n'
                    f'print("from_cryo=" + to_string(inf["from_cryo"]));\n'
                    f'print("has_tool=" + to_string(contains(ir, "!TOOL:classify_severity")));\n')
        reader_pyro = os.path.join(tmp, 'reader.pyro')
        r_rc = run_cmd([sys.executable, CRYOC, reader_cryo, '--backend', 'pyro', '-o', reader_pyro, '--emit-only', '--no-banner'])
        check("Cryo program importing pyro_ai.cryo compiles", r_rc.returncode == 0, r_rc.stderr or r_rc.stdout)
        r_rr = run_cmd([BURNOUT_EXE, 'run', reader_pyro], env=isolated_env())
        out_rr = r_rr.stdout.replace('\r\n', '\n')
        check("Cryo runtime pyroa_verify/inspect/decode works end-to-end",
              r_rr.returncode == 0
              and 'verify_good=true' in out_rr
              and 'verify_bad=false' in out_rr
              and 'from_cryo=true' in out_rr
              and 'has_tool=true' in out_rr,
              out_rr + r_rr.stderr)

    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
