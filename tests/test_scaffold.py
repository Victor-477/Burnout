#!/usr/bin/env python3
"""A3 — cryoc new project templates (lib, cli, web, plugin-emp)."""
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


def run_cryoc(args, cwd=None):
    return subprocess.run(
        [sys.executable, CRYOC] + args,
        cwd=cwd or ROOT,
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=180,
    )


print("[A3] cryoc new templates (lib, cli, web, plugin-emp)")

with tempfile.TemporaryDirectory() as tmp:
    specs = [
        ('lib', 'demo_lib', 'src/lib.cryo', 'tests/lib_test.cryo', None),
        ('cli', 'demo_cli', 'src/main.cryo', 'tests/cli_test.cryo', None),
        ('web', 'demo_web', 'src/client.cryo', 'tests/web_test.cryo', 'src/server.cryo'),
        ('plugin-emp', 'demo_emp', 'src/plugin.cryo', 'tests/plugin_test.cryo', None),
    ]
    for tmpl, name, entry, test_rel, extra_pyro in specs:
        r = run_cryoc(['new', name, '--template', tmpl, '--dir', tmp])
        proj = os.path.join(tmp, name)
        check(f"[{tmpl}] cryoc new succeeds", r.returncode == 0, r.stderr)
        check(f"[{tmpl}] creates cryo.toml and README.md",
              os.path.isfile(os.path.join(proj, 'cryo.toml'))
              and os.path.isfile(os.path.join(proj, 'README.md')))

        # Run cryoc test
        test_path = os.path.join(proj, test_rel)
        rt = run_cryoc(['test', test_path, '--backend', 'pyro'])
        check(f"[{tmpl}] cryoc test passes on pyro", rt.returncode == 0,
              (rt.stdout + rt.stderr)[-250:])

        # Compile entry on pyro, go, node
        entry_path = os.path.join(proj, entry)
        for be, ext in (('pyro', '.pyro'), ('go', '.go'), ('node', '.js')):
            out = os.path.join(tmp, f"{name}_{be}{ext}")
            rc = run_cryoc([entry_path, '--backend', be, '-o', out,
                            '--emit-only', '--no-banner', '--no-cache'])
            check(f"[{tmpl}] compiles on {be}", rc.returncode == 0 and os.path.isfile(out),
                  (rc.stdout + rc.stderr)[-250:])

        if tmpl == 'web':
            wasm_out = os.path.join(proj, 'public', 'app.wasm')
            rw = run_cryoc([entry_path, '--backend', 'wasm', '-o', wasm_out,
                            '--emit-only', '--no-banner', '--no-cache'])
            check("[web] client.cryo compiles to wasm",
                  rw.returncode == 0 and os.path.isfile(wasm_out),
                  (rw.stdout + rw.stderr)[-250:])
            srv_out = os.path.join(tmp, 'demo_web_srv.pyro')
            rs = run_cryoc([os.path.join(proj, extra_pyro), '--backend', 'pyro',
                            '-o', srv_out, '--emit-only', '--no-banner', '--no-cache'])
            check("[web] server.cryo (http_serve) compiles on pyro",
                  rs.returncode == 0 and os.path.isfile(srv_out),
                  (rs.stdout + rs.stderr)[-250:])

    # Non-empty directory refusal
    r_dup = run_cryoc(['new', 'demo_cli', '--template', 'cli', '--dir', tmp])
    check("refuses existing non-empty target directory", r_dup.returncode != 0)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
