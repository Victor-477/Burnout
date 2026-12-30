#!/usr/bin/env python3
# ============================================================
#  Phase 17 — 100% Native Standalone Cryo Toolchain Tests
#
#  Proves that `build/cryoc_native.exe` runs, compiles, resolves
#  imports, checks, tests, disassembles, bundles standalone
#  native executables, AND self-compiles + self-bundles Stage-2
#  in a sanitized environment with PATH stripped of Python, Go,
#  Node.js, and C toolchains.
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

sys.path.insert(0, os.path.join(ROOT, 'Cryo'))
sys.path.insert(0, os.path.join(ROOT, 'Burnout'))

import build_native_cli as _builder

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


def no_toolchain_env():
    """Minimal OS environment with PATH empty — no Python, Go, Node, or C."""
    env = {'PATH': ''}
    for k in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'HOME'):
        if k in os.environ:
            env[k] = os.environ[k]
    return env


def run_native(exe, argv, cwd=None, timeout=120):
    r = subprocess.run(
        [exe] + list(argv),
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        env=no_toolchain_env(),
        cwd=cwd or ROOT,
        timeout=timeout,
    )
    return r.returncode, (r.stdout or '').replace('\r\n', '\n'), (r.stderr or '').replace('\r\n', '\n')


# ── 1. Bootstrap build/cryoc_native.exe ──────────────────────
print("[native-cli] bootstrapping build/cryoc_native.exe")
native_exe = _builder.build_native_cli()
check("cryoc_native executable built", os.path.isfile(native_exe), native_exe)

tmp = tempfile.mkdtemp(prefix='cryo_native_test_')
try:
    # ── 2. version & help with empty PATH ────────────────────
    print("[native-cli] version & help (PATH='')")
    rc, out, err = run_native(native_exe, ['version'])
    check("version succeeds with PATH=''", rc == 0 and 'cryoc_native' in out, f"rc={rc} out={out!r} err={err!r}")
    rc, out, err = run_native(native_exe, ['help'])
    check("help succeeds with PATH=''", rc == 0 and 'bundle' in out and 'run' in out, f"rc={rc} out={out!r}")

    # ── 3. Multi-file import + run + args passing ────────────
    print("[native-cli] run with import & CLI args (PATH='')")
    helper_cryo = os.path.join(tmp, 'helper.cryo')
    app_cryo = os.path.join(tmp, 'app.cryo')
    with open(helper_cryo, 'w', encoding='utf-8') as f:
        f.write(
            'fn fact(int n) -> int ={\n'
            '    if (n <= 1) { return 1; }\n'
            '    return n * fact(n - 1);\n'
            '}\n'
        )
    with open(app_cryo, 'w', encoding='utf-8') as f:
        f.write(
            'import "helper.cryo"\n'
            'string[] a = args();\n'
            'print("fact6=" + to_string(fact(6)));\n'
            'print("argc=" + to_string(len(a)));\n'
            'if (len(a) > 0) { print("arg0=" + a[0]); }\n'
        )

    rc, out, err = run_native(native_exe, ['run', app_cryo, 'hello-native'])
    check(
        "native run resolves import & forwards args()",
        rc == 0 and out == "fact6=720\nargc=1\narg0=hello-native\n",
        f"rc={rc} out={out!r} err={err!r}",
    )

    # ── 4. build -> .pyro & run .pyro ────────────────────────
    print("[native-cli] build -> .pyro & run .pyro (PATH='')")
    app_pyro = os.path.join(tmp, 'app.pyro')
    rc, out, err = run_native(native_exe, ['build', app_cryo, '-o', app_pyro])
    check("native build produces .pyro", rc == 0 and os.path.isfile(app_pyro), f"rc={rc} out={out!r} err={err!r}")
    rc, out, err = run_native(native_exe, ['run', app_pyro, 'from-pyro'])
    check(
        "native run executes compiled .pyro",
        rc == 0 and out == "fact6=720\nargc=1\narg0=from-pyro\n",
        f"rc={rc} out={out!r} err={err!r}",
    )

    # ── 5. Native standalone executable bundler (ZERO Python!) ──
    print("[native-cli] native bundle -> standalone exe (PATH='')")
    ext = '.exe' if os.name == 'nt' else ''
    app_exe = os.path.join(tmp, 'app_standalone' + ext)
    rc, out, err = run_native(native_exe, ['bundle', app_cryo, '-o', app_exe])
    check("native bundle creates standalone exe", rc == 0 and os.path.isfile(app_exe), f"rc={rc} out={out!r} err={err!r}")
    if os.path.isfile(app_exe):
        # Verify base VM trailer was stripped (bundled app shouldn't be much larger than cryoc_native)
        sz_cli = os.path.getsize(native_exe)
        sz_app = os.path.getsize(app_exe)
        check(
            "bundle stripped compiler payload (no double-embedding)",
            sz_app <= sz_cli,
            f"app={sz_app} cli={sz_cli}",
        )
        rc, out, err = run_native(app_exe, ['standalone-ok'])
        check(
            "bundled standalone exe runs with PATH=''",
            rc == 0 and out == "fact6=720\nargc=1\narg0=standalone-ok\n",
            f"rc={rc} out={out!r} err={err!r}",
        )

    # ── 6. check (valid & invalid) ───────────────────────────
    print("[native-cli] check valid & invalid programs (PATH='')")
    rc, out, err = run_native(native_exe, ['check', app_cryo])
    check("native check accepts valid program", rc == 0 and 'check OK' in out, f"rc={rc} out={out!r} err={err!r}")

    bad_cryo = os.path.join(tmp, 'bad.cryo')
    with open(bad_cryo, 'w', encoding='utf-8') as f:
        f.write('print(undeclared_xyz);\n')
    rc, out, err = run_native(native_exe, ['check', bad_cryo])
    check(
        "native check rejects undeclared variable",
        rc != 0 and 'undeclared variable' in (out + err),
        f"rc={rc} out={out!r} err={err!r}",
    )

    # ── 7. dis & tokens ──────────────────────────────────────
    print("[native-cli] dis & tokens (PATH='')")
    rc, out, err = run_native(native_exe, ['dis', app_pyro])
    check(
        "native dis prints constants, functions and opcodes",
        rc == 0 and 'PYRO DISASSEMBLY' in out and '[functions:' in out and 'PRINT' in out,
        f"rc={rc} out={out[:300]!r} err={err!r}",
    )
    rc, out, err = run_native(native_exe, ['tokens', helper_cryo])
    check(
        "native tokens dumps lexer stream",
        rc == 0 and 'FN fn' in out and 'IDENT fact' in out,
        f"rc={rc} out={out[:200]!r} err={err!r}",
    )

    # ── 8. native test runner (`test fn`) ────────────────────
    print("[native-cli] native test runner (PATH='')")
    tests_ok = os.path.join(tmp, 'suite_ok.cryo')
    with open(tests_ok, 'w', encoding='utf-8') as f:
        f.write(
            'test fn add_works() ={\n'
            '    assert(2 + 2 == 4, "math");\n'
            '}\n'
            'test fn str_works() ={\n'
            '    assert(len("Ação") == 4, "utf8");\n'
            '}\n'
        )
    rc, out, err = run_native(native_exe, ['test', tests_ok])
    check(
        "native test passes green test fn suite",
        rc == 0 and '2 passed, 0 failed' in out,
        f"rc={rc} out={out!r} err={err!r}",
    )

    tests_fail = os.path.join(tmp, 'suite_fail.cryo')
    with open(tests_fail, 'w', encoding='utf-8') as f:
        f.write(
            'test fn ok_one() ={ assert(true, "ok"); }\n'
            'test fn bad_one() ={ throw("boom"); }\n'
        )
    rc, out, err = run_native(native_exe, ['test', tests_fail])
    check(
        "native test reports failing test fn and exits non-zero",
        rc != 0 and '1 passed, 1 failed' in out,
        f"rc={rc} out={out!r} err={err!r}",
    )

    # ── 9. Stage-2 self-compilation & self-bundling (ZERO Python!) ──
    print("[native-cli] Stage-2 self-bundle of pyroc.cryo (PATH='')")
    pyroc_src = os.path.join(ROOT, 'Cryo', 'selfhost', 'pyroc.cryo')
    stage2_exe = os.path.join(tmp, 'cryoc_stage2' + ext)
    rc, out, err = run_native(native_exe, ['bundle', pyroc_src, '-o', stage2_exe], timeout=180)
    check(
        "cryoc_native self-compiles & self-bundles into stage-2 exe (PATH='')",
        rc == 0 and os.path.isfile(stage2_exe),
        f"rc={rc} out={out!r} err={err!r}",
    )
    if os.path.isfile(stage2_exe):
        rc, out, err = run_native(stage2_exe, ['run', app_cryo, 'stage2-rocks'])
        check(
            "stage-2 native compiler executes Cryo app with PATH=''",
            rc == 0 and out == "fact6=720\nargc=1\narg0=stage2-rocks\n",
            f"rc={rc} out={out!r} err={err!r}",
        )

    # ── 10. Compiled backends: read_bytes + self_exe + run_pyro refusal ──
    print("[natives 75-77] compiled backend support & explicit run_pyro refusal")
    probe_bin = os.path.join(tmp, 'probe.bin')
    with open(probe_bin, 'wb') as f:
        f.write(bytes([0, 65, 255, 42]))
    probe_path_lit = probe_bin.replace('\\', '/')
    src_rb = (
        f'int[] b = read_bytes("{probe_path_lit}");\n'
        'print(len(b));\n'
        'print(b[0]);\n'
        'print(b[1]);\n'
        'print(b[2]);\n'
        'print(b[3]);\n'
        'print(len(self_exe()) > 0);\n'
    )
    rb_file = os.path.join(tmp, 'rb.cryo')
    with open(rb_file, 'w', encoding='utf-8') as f:
        f.write(src_rb)
    for be in ('pyro', 'go', 'node', 'python'):
        r = subprocess.run(
            [sys.executable, CRYOC, rb_file, '--backend', be, '--run'],
            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=60,
        )
        raw = (r.stdout or '').replace('\r\n', '\n')
        marker = '── Running'
        prog_out = raw[raw.find('\n', raw.find(marker)) + 1:] if marker in raw else raw
        check(
            f"read_bytes + self_exe [{be}]",
            r.returncode == 0 and prog_out == "4\n0\n65\n255\n42\ntrue\n",
            f"rc={r.returncode} out={prog_out!r} err={r.stderr!r}",
        )

    refuse_file = os.path.join(tmp, 'refuse_rp.cryo')
    with open(refuse_file, 'w', encoding='utf-8') as f:
        f.write('string[] a = []; print(run_pyro("x.pyro", a));\n')
    for be in ('go', 'node', 'python'):
        r = subprocess.run(
            [sys.executable, CRYOC, refuse_file, '--backend', be],
            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30,
        )
        combined = (r.stdout or '') + (r.stderr or '')
        check(
            f"run_pyro explicitly refused on [{be}]",
            r.returncode != 0 and 'use --backend pyro' in combined,
            f"rc={r.returncode} msg={combined[:200]!r}",
        )

    # ── 11. C# VM parity for natives 75-77 ───────────────────
    cs_dll = os.path.join(ROOT, 'build', 'pyrovm_cs.dll')
    if os.path.isfile(cs_dll) and shutil.which('dotnet'):
        print("[natives 75-77] C# VM parity check")
        cs_prog = os.path.join(tmp, 'cs_test.cryo')
        cs_pyro = os.path.join(tmp, 'cs_test.pyro')
        app_pyro_lit = app_pyro.replace('\\', '/')
        with open(cs_prog, 'w', encoding='utf-8') as f:
            f.write(
                f'int[] b = read_bytes("{probe_path_lit}");\n'
                'print(len(b));\n'
                'print(len(self_exe()) > 0);\n'
                'string[] ca = ["cs-child"];\n'
                f'int rc = run_pyro("{app_pyro_lit}", ca);\n'
                'print("rc=" + to_string(rc));\n'
            )
        r_comp = subprocess.run(
            [sys.executable, CRYOC, cs_prog, '--backend', 'pyro', '-o', cs_pyro],
            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30,
        )
        r_cs = subprocess.run(
            ['dotnet', cs_dll, cs_pyro],
            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30,
        )
        cs_out = (r_cs.stdout or '').replace('\r\n', '\n')
        check(
            "C# VM executes read_bytes + self_exe + run_pyro",
            r_comp.returncode == 0 and r_cs.returncode == 0 and cs_out == "4\ntrue\nfact6=720\nargc=1\narg0=cs-child\nrc=0\n",
            f"rc={r_cs.returncode} out={cs_out!r} err={r_cs.stderr!r}",
        )
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(0 if _failed == 0 else 1)
