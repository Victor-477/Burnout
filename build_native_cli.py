#!/usr/bin/env python3
# ============================================================
#  Burnout — Build the 100% Native Standalone Cryo Toolchain
#
#  Bootstraps Cryo/selfhost/pyroc.cryo -> build/pyroc.pyro and
#  bundles it onto the Pyro VM binary into build/cryoc_native.exe
#  (or build/cryoc_native on POSIX).
#
#  Once built, `cryoc_native.exe` has ZERO Python, Go, Node.js,
#  or C compiler dependencies: it compiles, runs, checks, tests,
#  disassembles, and bundles standalone native Cryo executables
#  using ONLY Cryo + the embedded Pyro VM!
# ============================================================
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CRYO_DIR = os.path.join(ROOT, 'Cryo')

for _p in (CRYO_DIR, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bundle as _bundle
import compiler as _compiler


def _default_vm() -> str:
    ext = '.exe' if os.name == 'nt' else ''
    candidates = [
        os.path.join(ROOT, 'build', 'pyrovm' + ext),
        os.path.join(ROOT, 'Pyro', 'vm', 'pyrovm' + ext),
        os.path.join(ROOT, 'Pyro', 'vm', 'pyrovm_go' + ext),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    raise SystemExit(
        "[build-self] Pyro VM binary not found. Build Pyro/vm first "
        "(go build -o Pyro/vm/pyrovm_go.exe .).")


def build_native_cli(out_exe: str = None, vm_path: str = None,
                     verify_self_build: bool = False) -> str:
    ext = '.exe' if os.name == 'nt' else ''
    build_dir = os.path.join(ROOT, 'build')
    os.makedirs(build_dir, exist_ok=True)

    src_path = os.path.join(CRYO_DIR, 'selfhost', 'pyroc.cryo')
    pyro_out = os.path.join(build_dir, 'pyroc.pyro')
    if out_exe is None:
        out_exe = os.path.join(build_dir, 'cryoc_native' + ext)
    if vm_path is None:
        vm_path = _default_vm()

    # Compile pyroc.cryo -> build/pyroc.pyro using Burnout's Pyro backend
    _compiler.compile_file(
        src_path,
        output_path=pyro_out,
        backend='pyro',
        safe=True,
    )
    _bundle.bundle(vm_path, pyro_out, out_exe)
    size_kb = os.path.getsize(out_exe) / 1024.0
    print(f"[build-self] native standalone Cryo CLI ready: {out_exe} ({size_kb:.1f} KB)")

    if verify_self_build:
        import subprocess
        stage2_pyro = os.path.join(build_dir, 'pyroc_stage2.pyro')
        r = subprocess.run(
            [out_exe, 'build', src_path, '-o', stage2_pyro],
            capture_output=True, text=True, errors='replace', timeout=120,
        )
        if r.returncode != 0 or not os.path.isfile(stage2_pyro):
            raise SystemExit(
                f"[build-self] stage-2 self-compilation failed:\n{r.stdout}\n{r.stderr}"
            )
        print(f"[build-self] stage-2 self-compilation verified: {stage2_pyro} "
              f"({os.path.getsize(stage2_pyro)} bytes)")

    return out_exe


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    out_exe = None
    vm_path = None
    verify = False
    i = 0
    while i < len(argv):
        if argv[i] in ('-h', '--help'):
            print("usage: cryoc build-self [-o out.exe] [--vm path] [--verify]")
            return 0
        elif argv[i] == '-o' and i + 1 < len(argv):
            out_exe = argv[i + 1]
            i += 2
        elif argv[i] == '--vm' and i + 1 < len(argv):
            vm_path = argv[i + 1]
            i += 2
        elif argv[i] == '--verify':
            verify = True
            i += 1
        else:
            print(f"[build-self] unknown argument: {argv[i]}", file=sys.stderr)
            return 2
    build_native_cli(out_exe=out_exe, vm_path=vm_path, verify_self_build=verify)
    return 0


if __name__ == '__main__':
    sys.exit(main())
