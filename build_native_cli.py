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
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CRYO_DIR = os.path.join(ROOT, 'Cryo')

for _p in (CRYO_DIR, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bundle as _bundle
import compiler as _compiler
import vmbuild


def _build_stripped_vm(build_dir: str) -> str:
    """Build a lightweight stripped Pyro VM (`-trimpath -ldflags=-s -w`).

    Stripping DWARF and symbol tables cuts the standalone Burnout executable
    size by ~30-35% (~10.4 MB -> ~6.8 MB) with zero runtime overhead.
    """
    ext = '.exe' if os.name == 'nt' else ''
    rel_vm = os.path.join(build_dir, 'pyrovm_release' + ext)
    vm_src_dir = os.path.join(ROOT, 'Pyro', 'vm')
    srcs = sorted(f for f in glob.glob(os.path.join(vm_src_dir, '*.go'))
                  if not f.endswith('_test.go'))
    go_bin = shutil.which('go')
    if go_bin and srcs:
        if (os.path.isfile(rel_vm)
                and os.path.getmtime(rel_vm) >= max(map(os.path.getmtime, srcs))):
            return rel_vm
        r = vmbuild.build(go_bin, srcs, rel_vm, vm_src_dir,
                          extra=('-trimpath', '-ldflags=-s -w'))
        if r.returncode == 0 and os.path.isfile(rel_vm):
            return rel_vm
        print("[build-self] go build of the Pyro VM failed:\n"
              + (r.stderr or '').strip(), file=sys.stderr)
    return ""


def _default_vm(build_dir: str = None) -> str:
    ext = '.exe' if os.name == 'nt' else ''
    if build_dir:
        stripped = _build_stripped_vm(build_dir)
        if stripped:
            return stripped
    candidates = [
        os.path.join(ROOT, 'build', 'pyrovm_release' + ext),
        os.path.join(ROOT, 'build', 'pyrovm' + ext),
        os.path.join(ROOT, 'Pyro', 'vm', 'pyrovm' + ext),
        os.path.join(ROOT, 'Pyro', 'vm', 'pyrovm_go' + ext),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    raise SystemExit(
        "[build-self] Pyro VM binary not found. Build Pyro/vm first "
        "(go build -trimpath -ldflags=\"-s -w\" -o build/pyrovm_release.exe .).")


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
        vm_path = _default_vm(build_dir)

    # Compile pyroc.cryo -> build/pyroc.pyro using Burnout's Pyro backend
    _compiler.compile_file(
        src_path,
        output_path=pyro_out,
        backend='pyro',
        safe=True,
    )
    _bundle.bundle(vm_path, pyro_out, out_exe)
    # Also publish canonical standalone `build/burnout[.exe]` alongside `cryoc_native[.exe]`
    burnout_exe = os.path.join(build_dir, 'burnout' + ext)
    if os.path.abspath(out_exe) != os.path.abspath(burnout_exe):
        shutil.copy2(out_exe, burnout_exe)
    size_kb = os.path.getsize(out_exe) / 1024.0
    print(f"[build-self] native standalone Burnout CLI ready: {out_exe} & {burnout_exe} ({size_kb:.1f} KB)")

    if verify_self_build:
        stage2_pyro = os.path.join(build_dir, 'pyroc_stage2.pyro')
        r = subprocess.run(
            [out_exe, 'build', src_path, '-o', stage2_pyro, '--no-cache'],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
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
