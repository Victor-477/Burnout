#!/usr/bin/env python3
# ============================================================
#  Pyro — single-entry CLI for the Cryo/Pyro toolchain (Phase 9.6)
#
#  Ties the whole pipeline together behind one command:
#      .cryo  --(front-end)-->  .pyro  --(AOT)-->  C  --(cc)-->  native exe
#
#  Subcommands:
#    pyro build <in> [-o out]     compile to a native binary (zero-dependency:
#                                 no VM, no .pyro, no Python/Go at runtime)
#    pyro run   <in> [--vm]       compile and run (native if a C toolchain is
#                                 present; otherwise falls back to the Pyro VM)
#    pyro vm    <in>              run on the Pyro VM (bytecode interpreter)
#    pyro c     <in> [-o out.c]   emit the AOT C source only
#
#  <in> may be a `.cryo` source or an already-compiled `.pyro`.
#  The produced native binary needs nothing at runtime — the goal of Phase 9.
# ============================================================
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.dirname(_here)
for _p in (_here, os.path.join(_root, "Cryo")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import compiler          # front-end (.cryo -> .pyro)
import aot_pyro          # AOT (.pyro -> C)

try:
    from disasm_pyro import disassemble, disassemble_file
except Exception:
    pass

VMDIR = os.path.join(_root, "Pyro", "vm")
RUNTIME = os.path.join(VMDIR, "pyro_runtime.c")
EXE = ".exe" if sys.platform == "win32" else ""
# pyro_runtime.c uses sockets for http_serve(), so Windows links winsock too.
SYSLIBS = ["-lm"] + (["-lws2_32"] if sys.platform == "win32" else [])
MSVCLIBS = ["ws2_32.lib"] if sys.platform == "win32" else []


def _err(msg):
    print(f"[pyro] {msg}", file=sys.stderr)
    sys.exit(1)


def find_cc():
    """(name, build(cfile, exe)->returncode) for a usable C compiler, or (None, None)."""
    def runner(argv):
        r = subprocess.run(argv, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:       # cl reports on stdout, the others on stderr
            sys.stderr.write((r.stdout or "") + (r.stderr or ""))
        return r.returncode
    for cc in ("gcc", "clang", "cc"):
        if shutil.which(cc):
            return cc, (lambda c, e, _cc=cc: runner([_cc, "-O2", "-o", e, c, RUNTIME,
                                                     "-I", VMDIR] + SYSLIBS))
    if shutil.which("zig"):
        return "zig cc", (lambda c, e: runner(["zig", "cc", "-O2", "-o", e, c, RUNTIME,
                                               "-I", VMDIR] + SYSLIBS))
    if shutil.which("cl"):
        return "cl", (lambda c, e: runner(["cl", "/O2", "/utf-8", "/I", VMDIR, "/Fe:" + e,
                                           c, RUNTIME] + MSVCLIBS))
    return None, None


def find_vm():
    for c in (os.path.join(_root, "build", "pyrovm" + EXE),
              os.path.join(VMDIR, "pyrovm" + EXE)):
        if os.path.isfile(c):
            return c
    return None


def to_pyro(inp, safe=True, sandbox=False, assets=None):
    """Return a path to a .pyro for `inp` (front-end compiles .cryo; passes .pyro through)."""
    if inp.endswith(".pyro"):
        return inp, None
    with open(inp, encoding="utf-8") as f:
        src = f.read()
    data = compiler.compile_source(src, "pyro", safe=safe,
                                   base_dir=os.path.dirname(os.path.abspath(inp)),
                                   sandbox=sandbox,
                                   assets=compiler.collect_assets(assets) if assets else None)
    if not isinstance(data, (bytes, bytearray)):
        _err("front-end did not produce bytecode")
    tmp = tempfile.NamedTemporaryFile(suffix=".pyro", delete=False)
    tmp.write(data); tmp.close()
    return tmp.name, tmp.name          # (path, temp-to-clean)


def emit_c(pyro_path):
    with open(pyro_path, "rb") as f:
        return aot_pyro.compile_to_c(f.read())


def build_native(inp, out, safe=True, sandbox=False, verbose=False, assets=None):
    cc_name, build = find_cc()
    if build is None:
        # The Go toolchain reaches the same destination — a self-contained
        # native binary — and is worth naming here, because "install a C
        # compiler" is the wrong advice for someone who already has Go.
        alt = ("\n        `pyro build --target host` reaches the same thing "
               "through Go, which you have" if shutil.which("go") else "")
        _err("no C toolchain found (need gcc/clang/cc/zig/cl) — "
             f"use `pyro vm` or `pyro c` instead{alt}")
    pyro_path, tmp = to_pyro(inp, safe, sandbox, assets)
    try:
        c_src = emit_c(pyro_path)
    finally:
        if tmp and tmp != inp:
            try: os.remove(tmp)
            except OSError: pass
    with tempfile.NamedTemporaryFile(suffix=".c", delete=False, mode="w", encoding="utf-8") as cf:
        cf.write(c_src); cfile = cf.name
    try:
        if verbose:
            print(f"[pyro] {cc_name}: building {out}")
        rc = build(cfile, out)
    finally:
        try: os.remove(cfile)
        except OSError: pass
    if rc != 0 or not os.path.exists(out):
        _err(f"C toolchain ({cc_name}) failed to build {out}")
    return out


def cmd_build(a):
    base = os.path.splitext(os.path.basename(a.input))[0]
    # 14.6 — `--target` means another operating system, which the AOT C route
    # below cannot reach: it calls the local cc, and a C cross build needs the
    # target's libc and headers. Hand those over to crossbuild, which goes
    # through Go. Without a --target this stays exactly as it was.
    if getattr(a, 'target', None):
        import crossbuild
        argv = [a.input, '-o', a.output or 'dist']
        for t in a.target:
            argv += ['--target', t]
        if a.unsafe:
            argv.append('--unsafe')
        if a.sandbox:
            argv.append('--sandbox')
        if getattr(a, 'assets', None):
            argv += ['--assets', a.assets]
        sys.exit(crossbuild.main(argv))
    out = a.output or (base + EXE)
    if EXE and not out.lower().endswith(EXE):
        out += EXE          # gcc appends it anyway, and Windows runs no other name
    build_native(a.input, os.path.abspath(out), safe=not a.unsafe,
                 sandbox=a.sandbox, verbose=True, assets=getattr(a, 'assets', None))
    print(f"[pyro] built {out}")


def cmd_c(a):
    pyro_path, tmp = to_pyro(a.input, safe=not a.unsafe, sandbox=a.sandbox)
    try:
        c_src = emit_c(pyro_path)
    finally:
        if tmp and tmp != a.input:
            try: os.remove(tmp)
            except OSError: pass
    if a.output:
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(c_src)
        print(f"[pyro] wrote {a.output}")
    else:
        sys.stdout.write(c_src)


def cmd_vm(a):
    vm = find_vm()
    if vm is None:
        _err("no Pyro VM binary found (build pyro/vm) — try `pyro build`")
    pyro_path, tmp = to_pyro(a.input, safe=not a.unsafe, sandbox=a.sandbox)
    try:
        sys.exit(subprocess.run([vm, pyro_path] + a.args).returncode)
    finally:
        if tmp and tmp != a.input:
            try: os.remove(tmp)
            except OSError: pass


def _vm_with(a, flags, want_source=False):
    """Run the VM with extra flags before the program (11.25).

    The VM takes its own options ahead of the .pyro and hands everything after
    it to the program, so a script's own --debug is never intercepted.
    """
    vm = find_vm()
    if vm is None:
        _err("no Pyro VM binary found (build pyro/vm) — try `pyro build`")
    pyro_path, tmp = to_pyro(a.input, safe=not a.unsafe, sandbox=a.sandbox)
    try:
        opts = list(flags)
        # The debugger shows source lines, and only the .cryo has them — the
        # .pyro records line NUMBERS, not the text.
        if want_source and a.input.endswith('.cryo'):
            opts.append('--source=' + a.input)
        sys.exit(subprocess.run([vm] + opts + [pyro_path] + a.args).returncode)
    finally:
        if tmp and tmp != a.input:
            try: os.remove(tmp)
            except OSError: pass


def cmd_debug(a):
    _vm_with(a, ['--debug'], want_source=True)


def cmd_profile(a):
    flags = ['--profile', '--profile-hz=%d' % a.hz]
    if a.output:
        flags.append('--profile-out=' + a.output)
    _vm_with(a, flags)


def cmd_run(a):
    cc_name, _ = find_cc()
    if a.vm or cc_name is None:
        if not a.vm:
            print("[pyro] no C toolchain — running on the Pyro VM", file=sys.stderr)
        return cmd_vm(a)
    # A directory of its own. The name used to be the program's, straight in the
    # temp directory: two `main.cryo` running at once shared one executable, and
    # one of them ran the other's program or found nothing there.
    work = tempfile.mkdtemp(prefix="pyro_run_")
    exe = os.path.join(work, os.path.splitext(os.path.basename(a.input))[0] + EXE)
    try:
        build_native(a.input, exe, safe=not a.unsafe, sandbox=a.sandbox)
        sys.exit(subprocess.run([exe] + a.args).returncode)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_test(a):
    import testrunner
    argv = list(a.input)
    if getattr(a, "backend", None):
        argv.extend(["--backend", a.backend])
    if getattr(a, "unsafe", False):
        argv.append("--unsafe")
    if getattr(a, "list", False):
        argv.append("--list")
    sys.exit(testrunner.main(argv))


def cmd_repl(a):
    import repl
    argv = []
    if getattr(a, "backend", None):
        argv.extend(["--backend", a.backend])
    if getattr(a, "unsafe", False):
        argv.append("--unsafe")
    sys.exit(repl.main(argv))


def main():
    ap = argparse.ArgumentParser(prog="pyro", description="Cryo/Pyro toolchain — one command")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, with_args=False):
        p.add_argument("input", help="input .cryo or .pyro")
        p.add_argument("--unsafe", action="store_true", help="turn off safety instrumentation")
        p.add_argument("--sandbox", action="store_true", help="refuse network/machine natives")
        if with_args:
            p.add_argument("args", nargs="*", help="arguments passed to the program")

    pb = sub.add_parser("build", help="compile to a native binary")
    common(pb); pb.add_argument("-o", "--output",
                                help="output binary path (with --target: the "
                                     "directory the binaries go in)")
    # 14.6 — cross-compile. Same spellings as `cryoc build --target`.
    pb.add_argument("--target", "-t", action="append", metavar="T", default=[],
                    help="build for another system: windows | linux | macos | "
                         "all | linux-arm64 ... (repeatable). Needs Go here, "
                         "nothing on the target machine")
    # 11.9 — one executable with its assets inside it
    pb.add_argument("--assets", metavar="DIR",
                    help="embed every file under DIR into the binary; read them "
                         "at runtime with asset(\"name\")")
    pb.set_defaults(fn=cmd_build)

    pr = sub.add_parser("run", help="compile and run (native, else VM)")
    common(pr, with_args=True); pr.add_argument("--vm", action="store_true", help="force VM execution")
    pr.set_defaults(fn=cmd_run)

    pv = sub.add_parser("vm", help="run on the Pyro VM")
    common(pv, with_args=True); pv.set_defaults(fn=cmd_vm)

    # 11.25 — debugging and profiling, both on the Pyro VM
    pd = sub.add_parser("debug", help="run under the VM debugger "
                                      "(breakpoints, single-step)")
    common(pd, with_args=True); pd.set_defaults(fn=cmd_debug)

    pp = sub.add_parser("profile", help="run and report time per Cryo function")
    common(pp, with_args=True)
    pp.add_argument("--hz", type=int, default=1000,
                    help="sampling rate (default 1000); raise it for programs "
                         "that finish in a few milliseconds")
    pp.add_argument("-o", "--output", help="write the profile here (default stderr)")
    pp.set_defaults(fn=cmd_profile)

    pc = sub.add_parser("c", help="emit AOT C source")
    common(pc); pc.add_argument("-o", "--output", help="output .c path")
    pc.set_defaults(fn=cmd_c)

    pt = sub.add_parser("test", help="run test fn declarations in Cryo file(s)")
    pt.add_argument("input", nargs="+", help="the .cryo file(s) or directory to test")
    pt.add_argument("--backend", default="pyro", choices=["pyro", "go", "node", "c"],
                    help="backend to run the suite on (default: pyro)")
    pt.add_argument("--unsafe", action="store_true", help="turn off safety instrumentation")
    pt.add_argument("--list", action="store_true", help="list tests without running them")
    pt.set_defaults(fn=cmd_test)

    prep = sub.add_parser("repl", help="interactive Cryo REPL session")
    prep.add_argument("--backend", default="pyro", choices=["pyro", "go", "node", "c"],
                      help="backend to run the REPL on (default: pyro)")
    prep.add_argument("--unsafe", action="store_true", help="turn off safety instrumentation")
    prep.set_defaults(fn=cmd_repl)

    a = ap.parse_args()
    if not hasattr(a, "args"):
        a.args = []
    a.fn(a)

cli_main = main

if __name__ == "__main__":
    main()
