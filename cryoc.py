#!/usr/bin/env python3
# ============================================================
#  Burnout — engine/CLI of the Cryo system
#
#  Orchestrates the front-end (CRYO) and the backends (PYRO).
#  Usage (from the project root):
#    python burnout/cryoc.py cryo/examples/example_pyro.cryo --run
#    python burnout/cryoc.py cryo/examples/app.cryo --backend c -v
#
#  The default backend is Go. See README.md and pyro/PYRO.md.
# ============================================================
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))   # burnout/
_root = os.path.dirname(_here)                        # project root
# CRYO (front-end) and PYRO (backends) enter the path; imports are flat.
for _p in ('cryo', 'pyro'):
    sys.path.insert(0, os.path.join(_root, _p))
sys.path.insert(0, _here)                             # burnout/ (compiler)

from compiler import main   # noqa: E402

if __name__ == '__main__':
    # subcommands: `--lsp` starts the Language Server; `fmt` formats files;
    # `test` runs the file's `test fn` declarations (12.1);
    # `repl` starts the interactive loop (12.2); `pkg` manages cryo.toml (12.3)
    if len(sys.argv) > 1 and sys.argv[1] == '--lsp':
        import lsp
        lsp.main()
    elif len(sys.argv) > 1 and sys.argv[1] == 'fmt':
        import format as _fmt
        sys.exit(_fmt.main(sys.argv[1:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'repl':
        # 12.2 — an interactive loop over the Pyro VM
        import repl as _repl
        sys.exit(_repl.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'test':
        # 12.1 — `cryoc test file.cryo [--backend …]`. A subcommand rather than
        # a flag, matching `fmt`, because it does something different with the
        # file rather than compiling it differently.
        import testrunner
        sys.exit(testrunner.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'pkg':
        # 12.3 — cryo.toml / cryo.lock. Not a compile at all, so a subcommand.
        import pkg as _pkg
        sys.exit(_pkg.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'build':
        # 14.6 — native executables for Windows, Linux and macOS from ONE
        # machine. A subcommand rather than a flag on the normal compile line:
        # it produces SEVERAL artifacts in a directory, where `cryoc file.cryo`
        # produces one at -o, and bending that contract to fit would make the
        # common single-file case worse.
        import crossbuild
        sys.exit(crossbuild.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'doc':
        # Phase 16 / A5 — generate Markdown and HTML docs for pub items
        import docgen as _docgen
        sys.exit(_docgen.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'new':
        # Phase 16 / A3 — scaffold a new Cryo project (lib, cli, web, plugin-emp)
        import scaffold as _scaffold
        sys.exit(_scaffold.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'inspect':
        # Inspect tokens, AST, Pyro IR/disassembly, generated target code, or multi-backend comparison
        import inspect_cmd as _inspect
        sys.exit(_inspect.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'explain':
        # Phase 16 / A2 — explain a stable diagnostic code (e.g. CRY-E0202)
        import diagnostics as _dx
        rest = sys.argv[2:]
        if not rest or rest[0] in ('-h', '--help'):
            print("Usage: cryoc explain <CRY-E#### | --list>")
            sys.exit(0)
        if rest[0] == '--list':
            print(_dx.list_codes())
            sys.exit(0)
        text = _dx.explain(rest[0])
        if text is None:
            print(f"[Explain Error] unknown diagnostic code '{rest[0]}'. Use `cryoc explain --list`.",
                  file=sys.stderr)
            sys.exit(1)
        print(text)
        sys.exit(0)
    elif len(sys.argv) > 1 and sys.argv[1] == 'bundle':
        # One executable that needs no toolchain: the VM binary with the
        # bytecode appended. A subcommand rather than a flag because it
        # consumes a .pyro and produces an .exe — it does not compile
        # anything.
        import bundle as _bundle
        sys.exit(_bundle.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'build-self':
        # Phase 17 — build the 100% native standalone Cryo CLI (`cryoc_native.exe`)
        # with zero Python/Go/Node runtime dependency on the target machine.
        import build_native_cli as _build_self
        sys.exit(_build_self.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'bindgen':
        # Phase 18 — generate Python/Node/Go/C host bindings for a Cryo/.pyro module
        import bindgen as _bindgen
        sys.exit(_bindgen.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'pyroa':
        # Phase 24 — compile/inspect/decode/verify AI-native .pyroa instruction files
        import pyroa as _pyroa
        sys.exit(_pyroa.main(sys.argv[2:]))
    elif len(sys.argv) > 1 and sys.argv[1] == 'plan':
        # Phase 25 — deterministic compiler decision planner (workload, routing, pass schedule)
        import json as _json
        import planner as _planner
        import compiler as _cc
        rest = sys.argv[2:]
        if not rest or rest[0] in ('-h', '--help'):
            print("Usage: cryoc plan <file.cryo> [--profile balanced|speed|size|portable|strict] [--sandbox] [--emit-only] [--no-opt] [--json]")
            sys.exit(0)
        in_path = rest[0]
        prof = 'balanced'
        sb = False
        eo = False
        opt = True
        as_json = False
        i = 1
        while i < len(rest):
            if rest[i] == '--profile' and i + 1 < len(rest):
                prof = rest[i + 1]; i += 2
            elif rest[i].startswith('--profile='):
                prof = rest[i].split('=', 1)[1]; i += 1
            elif rest[i] == '--sandbox':
                sb = True; i += 1
            elif rest[i] == '--emit-only':
                eo = True; i += 1
            elif rest[i] == '--no-opt':
                opt = False; i += 1
            elif rest[i] == '--json':
                as_json = True; i += 1
            else:
                i += 1
        with open(in_path, 'r', encoding='utf-8') as _f:
            _src = _f.read()
        _ast = _cc.load_ast(_src, os.path.dirname(os.path.abspath(in_path)))
        _plan = _planner.plan_compilation(_ast, source=_src, profile=prof,
                                          sandbox=sb, emit_only=eo, optimize=opt)
        if as_json:
            print(_json.dumps(_plan.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(_planner.format_plan(_plan, in_path))
        sys.exit(0)
    else:
        main()
