#!/usr/bin/env python3
# ============================================================
#  Phase 23 — Adversarial Exploit Prevention & Security Hardening
#
#  Actively simulates real attack classes against Pyro VM,
#  compiled backends (go/node/python), and native burnout.exe:
#   1. Memory exhaustion / OOM bombs (surf_new, fbuf_new, chan_new, repeat)
#   2. OS thread fork-bomb (>128 concurrent threads)
#   3. Infinite-loop CPU freeze (--max-steps & --timeout-ms watchdog)
#   4. Nested .pyro recursion bomb (maxChildDepth = 8)
#   5. permissions {} net bypass fix & path traversal / NUL byte rejection
#   6. Shell command injection against Burnout universal driver
#   7. Cleartext remote HTTP MITM against Burnout auto-update
#   8. Zero-trust `burnout run --sandbox` on untrusted .cryo & external langs
#   9. Native static security gate `burnout security --strict` (SEC-002..007)
# ============================================================
import os
import shutil
import subprocess
import sys
import tempfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        try:
            _s.reconfigure(encoding='utf-8')
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')

_passed = 0
_failed = 0


def check(desc, cond, detail=""):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {desc}")
    else:
        _failed += 1
        print(f"  FAIL {desc}" + (f" :: {detail}" if detail else ""))


def write_src(d, name, code):
    p = os.path.join(d, name)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(code)
    return p


def run_cryo(src_path, backend='pyro', extra_args=None, timeout=60):
    cmd = [sys.executable, CRYOC, src_path, '--backend', backend, '--run']
    if extra_args:
        cmd.extend(extra_args)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=timeout)
    return r.returncode, (r.stdout or '').replace('\r\n', '\n'), (r.stderr or '').replace('\r\n', '\n')


ext = '.exe' if os.name == 'nt' else ''
pyrovm_exe = os.path.join(ROOT, 'build', 'pyrovm' + ext)
burnout_exe = os.path.join(ROOT, 'build', 'burnout' + ext)

tmp = tempfile.mkdtemp(prefix='cryo_p23_sec_')
try:
    # ── 1. OOM / Memory-Exhaustion Exploit Blocks ────────────
    print("[23.1] OOM / memory-exhaustion limits (surf_new, fbuf_new, chan_new, repeat)")
    p_surf_oom = write_src(tmp, 'surf_oom.cryo', 'int s = surf_new(100000, 100000);\nprint("BREACH");\n')
    p_fbuf_oom = write_src(tmp, 'fbuf_oom.cryo', 'int b = fbuf_new(999999999);\nprint("BREACH");\n')
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_surf_oom, bk)
        comb = out + err
        check(f"surf_new(100000,100000) OOM blocked ({bk})",
              'ResourceLimit' in comb and 'BREACH' not in out, f"rc={rc} comb={comb[-200:]!r}")
        rc, out, err = run_cryo(p_fbuf_oom, bk)
        comb = out + err
        check(f"fbuf_new(999999999) OOM blocked ({bk})",
              'ResourceLimit' in comb and 'BREACH' not in out, f"rc={rc} comb={comb[-200:]!r}")

    p_chan_oom = write_src(tmp, 'chan_oom.cryo', 'int c = chan_new(999999999);\nprint("BREACH");\n')
    rc, out, err = run_cryo(p_chan_oom, 'pyro')
    check("chan_new(999999999) OOM blocked (pyro)", 'ResourceLimit' in (out + err) and 'BREACH' not in out)

    p_rep_oom = write_src(tmp, 'rep_oom.cryo', 'string s = repeat("AAAA", 10000000);\nprint("BREACH");\n')
    rc, out, err = run_cryo(p_rep_oom, 'pyro')
    check("repeat('AAAA', 10M) string bomb blocked (pyro)", 'ResourceLimit' in (out + err) and 'BREACH' not in out)

    # ── 2. Thread Fork-Bomb Protection (max 128 concurrent OS threads) ──
    print("[23.2] OS thread fork-bomb cap (128)")
    p_fork = write_src(tmp, 'fork_bomb.cryo', '''
int ch = chan_new(1);
int i = 0;
while (i < 140) {
    thread_spawn(() => {
        chan_recv(ch);
        return 0;
    });
    i = i + 1;
}
print("BREACH");
''')
    for bk in ('pyro', 'go'):
        rc, out, err = run_cryo(p_fork, bk)
        comb = out + err
        check(f"thread fork-bomb (>128) blocked ({bk})",
              'ResourceLimit' in comb and '128' in comb and 'BREACH' not in out,
              f"rc={rc} comb={comb[-200:]!r}")

    # ── 3. Infinite-Loop CPU-Freeze Watchdog (--max-steps & --timeout-ms) ──
    print("[23.3] Execution watchdog (--max-steps & --timeout-ms)")
    p_inf = write_src(tmp, 'inf_loop.cryo', 'int i = 0;\nwhile (true) { i = i + 1; }\nprint(i);\n')
    inf_pyro = os.path.join(tmp, 'inf_loop.pyro')
    subprocess.run([sys.executable, CRYOC, p_inf, '--backend', 'pyro', '-o', inf_pyro],
                   capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, check=True)
    r_step = subprocess.run([pyrovm_exe, '--max-steps=50000', inf_pyro],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10)
    check("--max-steps=50000 kills infinite loop cleanly",
          r_step.returncode != 0 and 'instruction budget' in (r_step.stdout + r_step.stderr),
          f"rc={r_step.returncode} err={r_step.stderr!r}")

    r_to = subprocess.run([pyrovm_exe, '--timeout-ms=150', inf_pyro],
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10)
    check("--timeout-ms=150 kills infinite loop cleanly",
          r_to.returncode != 0 and 'execution timeout' in (r_to.stdout + r_to.stderr),
          f"rc={r_to.returncode} err={r_to.stderr!r}")

    # ── 4. Recursive Nested `.pyro` Bomb Protection (maxChildDepth = 8) ──
    print("[23.4] Recursive nested .pyro depth limit (8)")
    rec_pyro = os.path.join(tmp, 'self_rec.pyro')
    rec_lit = rec_pyro.replace('\\', '/')
    p_rec = write_src(tmp, 'self_rec.cryo', f'int rc = run_pyro("{rec_lit}", []);\nif (rc != 0) {{ throw("stopped_nested_bomb"); }}\nprint("BREACH");\n')
    subprocess.run([sys.executable, CRYOC, p_rec, '--backend', 'pyro', '-o', rec_pyro],
                   capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, check=True)
    r_rec = subprocess.run([pyrovm_exe, rec_pyro], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15)
    check("recursive run_pyro bomb stopped at depth 8",
          r_rec.returncode != 0 and 'maximum nested .pyro depth (8)' in (r_rec.stdout + r_rec.stderr) and 'BREACH' not in r_rec.stdout,
          f"rc={r_rec.returncode} err={r_rec.stderr[-250:]!r}")

    # ── 5. permissions {} Net Enforcement & Path Traversal Block ──
    print("[23.5] permissions {} net enforcement & path traversal block")
    safe_dir = os.path.join(tmp, 'safe_dir')
    os.makedirs(safe_dir, exist_ok=True)
    safe_lit = safe_dir.replace('\\', '/')
    escape_file = os.path.join(tmp, 'escaped.txt')
    p_trav = write_src(tmp, 'trav.cryo', f'''
permissions {{ write = "{safe_lit}"; }}
write_file("{safe_lit}/../escaped.txt", "pwned");
print("BREACH");
''')
    rc, out, err = run_cryo(p_trav, 'pyro')
    check("path traversal `../escaped.txt` blocked by permissions",
          not os.path.exists(escape_file) and 'Sandbox' in (out + err) and 'BREACH' not in out,
          f"exists={os.path.exists(escape_file)} err={err!r}")

    p_net_perm = write_src(tmp, 'net_perm.cryo', f'''
permissions {{ read = "{safe_lit}"; net = "allowed.invalid"; }}
http_get("http://127.0.0.1:1/secret");
print("BREACH");
''')
    rc, out, err = run_cryo(p_net_perm, 'pyro')
    check("http_get to undeclared host blocked by permissions (even without --sandbox)",
          'Sandbox' in (out + err) and 'BREACH' not in out,
          f"rc={rc} out={out!r} err={err!r}")

    # ── 6. Command Injection & Cleartext Auto-Update Transport Blocks ──
    print("[23.6] Burnout CLI command injection & HTTPS-only update enforcement")
    r_inj1 = subprocess.run([burnout_exe, 'run', 'evil.js; echo PWNED'],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=tmp, timeout=20)
    check("command injection in universal target blocked",
          r_inj1.returncode != 0 and 'CommandInjection' in (r_inj1.stdout + r_inj1.stderr) and 'PWNED' not in r_inj1.stdout,
          f"rc={r_inj1.returncode} err={r_inj1.stderr!r}")

    ok_js = write_src(tmp, 'ok.js', 'console.log("ok");\n')
    r_inj2 = subprocess.run([burnout_exe, 'run', ok_js, '$(whoami)'],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=tmp, timeout=20)
    check("command injection in forwarded argument blocked",
          r_inj2.returncode != 0 and 'CommandInjection' in (r_inj2.stdout + r_inj2.stderr),
          f"rc={r_inj2.returncode} err={r_inj2.stderr!r}")

    bad_upd_env = os.environ.copy()
    bad_upd_env['BURNOUT_UPDATE_URL'] = 'http://attacker.example.com/manifest.json'
    r_http = subprocess.run([burnout_exe, 'update', '--check'],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', env=bad_upd_env, cwd=tmp, timeout=20)
    check("cleartext remote http:// update URL rejected (HTTPS enforced)",
          r_http.returncode != 0 and 'InsecureTransport' in (r_http.stdout + r_http.stderr),
          f"rc={r_http.returncode} err={r_http.stderr!r}")

    # ── 7. Zero-Trust `burnout run --sandbox` ────────────────
    print("[23.7] Zero-trust `burnout run --sandbox`")
    sb_target = os.path.join(tmp, 'should_not_exist.txt').replace('\\', '/')
    p_untrusted = write_src(tmp, 'untrusted.cryo', f'write_file("{sb_target}", "hacked");\nprint("BREACH");\n')
    r_sb = subprocess.run([burnout_exe, 'run', p_untrusted, '--sandbox'],
                          capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=tmp, timeout=30)
    check("burnout run --sandbox blocks unauthorized file write",
          r_sb.returncode != 0 and not os.path.exists(sb_target) and 'Sandbox' in (r_sb.stdout + r_sb.stderr) and 'BREACH' not in r_sb.stdout,
          f"rc={r_sb.returncode} out={r_sb.stdout!r} err={r_sb.stderr!r}")

    r_sb_ext = subprocess.run([burnout_exe, 'run', ok_js, '--sandbox'],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=tmp, timeout=20)
    check("burnout run --sandbox refuses unsandboxed external language",
          r_sb_ext.returncode != 0 and 'refusing unsandboxed external language' in (r_sb_ext.stdout + r_sb_ext.stderr),
          f"rc={r_sb_ext.returncode} err={r_sb_ext.stderr!r}")

    # ── 8. Native Static Security Gate (`burnout security --strict`) ──
    print("[23.8] Native static security scanner `burnout security --strict`")
    p_vulns = write_src(tmp, 'vulns.cryo', '''
fn risky(string user_arg) -> void ={
    string api_key = "sk-live-supersecret999";
    exec("ls " + user_arg);
    write_file("../escape.txt", api_key);
    http_get("http://remote-insecure.example.com/api");
    unsafe { int x = 1; }
    while (true) {
        thread_spawn(() => { return 0; });
        break;
    }
}
''')
    r_sec = subprocess.run([burnout_exe, 'security', p_vulns, '--strict'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=tmp, timeout=20)
    sec_out = r_sec.stdout + r_sec.stderr
    for code in ('SEC-002', 'SEC-003', 'SEC-004', 'SEC-005', 'SEC-006', 'SEC-007'):
        check(f"burnout security detects {code}", code in sec_out, f"missing {code}")
    check("burnout security --strict exits non-zero on findings",
          r_sec.returncode != 0 and 'strict security gate failed' in sec_out, f"rc={r_sec.returncode}")

    p_clean = write_src(tmp, 'clean_safe.cryo', 'fn add(int a, int b) -> int ={ return a + b; }\nprint(add(2, 3));\n')
    r_clean = subprocess.run([burnout_exe, 'security', p_clean, '--strict'],
                             capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=tmp, timeout=20)
    check("clean code passes `burnout security --strict` with exit 0",
          r_clean.returncode == 0 and 'no performance, quality, or security advisories' in r_clean.stdout,
          f"rc={r_clean.returncode} out={r_clean.stdout!r}")

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nPhase 23 summary: {_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
