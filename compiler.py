#!/usr/bin/env python3
# ==========================================================================
# Cryo Compiler — Entry Point / CLI (v1.1.0)
# 
# Usage:
# python compiler.py app.cryo # C backend (default)
# python compiler.py app.cryo --backend asm # native x86-64 backend
# python compiler.py app.cryo --unsafe # turn off instrumentation
# python compiler.py app.cryo --audit # security report
# python compiler.py app.cryo --run -v
# ==========================================================================

import sys
import os
import io
import argparse
import glob
import subprocess

# ── Windows: guarantees UTF-8 output (avoids crash with cp1252) ──
for _stream in ('stdout', 'stderr'):
    _s = getattr(sys, _stream, None)
    if _s is not None and hasattr(_s, 'reconfigure'):
        try:
            _s.reconfigure(encoding='utf-8')
        except Exception:
            pass

# Burnout (compiler) imports the CRYO front-end; the backends (codes)
# live right here (Burnout = the compiler). The Pyro VM is located at pyro/vm.
_here = os.path.dirname(os.path.abspath(__file__))   # burnout/
_root = os.path.dirname(_here)
sys.path.insert(0, os.path.join(_root, 'cryo'))      # front-end (CRYO)
sys.path.insert(0, _here)                            # backends (Burnout)

from lexer       import Lexer,      LexerError        # CRYO
from parser      import Parser,     ParseError        # CRYO
from security    import audit_ast,  format_audit      # CRYO
from foreign     import verify as verify_foreign, ForeignError   # CRYO
from backends     import select_backend, missing_capabilities   # CRYO
from planner      import plan_compilation, format_plan, build_pass_schedule, profile_workload, PROFILES  # CRYO (Phase 25)
from modules      import resolve_modules, ModuleError           # CRYO
import modules                                                  # CRYO (11.23 cache hooks)
from semantic     import check as semantic_check, SemanticError  # CRYO
from typecheck    import unwrap_narrowed                         # CRYO
from generics     import monomorphize                             # CRYO
from traits       import lower_traits                             # CRYO
from optimize     import optimize as optimize_ast              # CRYO (11.21)
from codegen_c    import CodeGenC,    CodeGenError       # C backend
from codegen_go   import CodeGenGo,   CodeGenGoError     # Go backend
from codegen_asm  import CodeGenAsm,  CodeGenAsmError    # x86-64 backend
from codegen_pyro import CodeGenPyro, CodeGenPyroError   # Pyro bytecode backend
from codegen_node import CodeGenNode, CodeGenNodeError   # Node.js/JS backend
from codegen_python import CodeGenPython, CodeGenPythonError  # Python 3 backend (Phase 16 / A6)
from codegen_st import CodeGenST, CodeGenSTError              # IEC 61131-3 ST / TIA SCL backend (Phase 16 / A7)
from codegen_csharp import CodeGenCSharp, CodeGenCSharpError  # C# backend
from codegen_cpp    import CodeGenCpp,    CodeGenCppError      # C++ backend
from codegen_wasm import CodeGenWasm, CodeGenWasmError   # WebAssembly backend
from codegen_llm import CodeGenLLM, CodeGenLLMError     # LLM / AI target backend
import frontend                                          # front-end pages (10.11/10.13)


BANNER = r"""
  ____                    _____                      _ _
 / ___|_ __ _   _  ___   / ____|___ _ __ ___  _ __ (_) | ___ _ __
| |   | '__| | | |/ _ \ | |   / _ \ '_ ` _ \| '_ \| | |/ _ \ '__|
| |___| |  | |_| | (_) || |__|  __/ | | | | | |_) | | |  __/ |
 \____|_|   \__, |\___/  \_____\___|_| |_| |_| .__/|_|_|\___|_|
            |___/                            |_|   v1.1.0
   .cryo  ->  native C  |  x86-64 assembly   (safe mode)
"""


def collect_assets(directory: str) -> dict:
    """Roadmap 11.9 — every file under `directory`, keyed by its path
    RELATIVE to it, with forward slashes.

    Relative and slash-normalised so the same tree embeds identically on
    Windows and POSIX; the container has to be reproducible or the bootstrap
    fixed point stops holding.
    """
    out = {}
    if not directory:
        return out
    if not os.path.isdir(directory):
        raise FileNotFoundError(f"--assets: not a directory: {directory}")
    for root, _dirs, files in os.walk(directory):
        for f in sorted(files):
            full = os.path.join(root, f)
            rel = os.path.relpath(full, directory).replace(os.sep, '/')
            with open(full, 'rb') as fh:
                out[rel] = fh.read()
    return out


def load_sign_key(spec: str) -> bytes:
    """Read the signing key named by --sign.

    `env:NAME` reads it from the environment; anything else is a file path.
    A key cannot be passed literally on the command line ON PURPOSE: argv is
    readable by every process on the machine and lands in shell history, so
    offering `--sign <secret>` would make the convenient way the unsafe one.

    Whitespace is stripped so a key file written by `echo` or an editor that
    adds a trailing newline still produces the same key — otherwise signing and
    verifying with "the same" key silently disagree.
    """
    if spec.startswith('env:'):
        name = spec[4:]
        val = os.environ.get(name)
        if not val:
            raise FileNotFoundError(
                f"--sign env:{name}: the environment variable is not set or is empty")
        key = val.strip().encode('utf-8')
    else:
        if not os.path.isfile(spec):
            raise FileNotFoundError(
                f"--sign: no such key file: {spec} "
                f"(use 'env:NAME' to read the key from the environment)")
        with open(spec, 'rb') as f:
            key = f.read().strip()
    if len(key) < 16:
        # Not a policy about entropy — a guard against the common accident of
        # pointing --sign at the wrong file and signing with three bytes.
        raise ValueError("--sign: the key is shorter than 16 bytes; "
                         "that is almost certainly the wrong file")
    return key


def _dotnet_tfm() -> str:
    """The target framework of the SDK that is installed, e.g. 'net8.0'.

    An SDK cannot target a framework newer than itself, so the fixed `net10.0`
    this used to be refused to build at all under .NET 8 — which is the current
    LTS in most distributions.
    """
    try:
        v = subprocess.run(['dotnet', '--version'], capture_output=True,
                           text=True, encoding='utf-8', errors='replace', timeout=60).stdout.strip()
        return f"net{int(v.split('.')[0])}.0"
    except (OSError, ValueError, subprocess.SubprocessError):
        return 'net10.0'


_CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{tfm}</TargetFramework>
    <Nullable>disable</Nullable>
    <ImplicitUsings>disable</ImplicitUsings>
    <InvariantGlobalization>true</InvariantGlobalization>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <!-- A module variable the program never reads is CS0414 here and
         nothing at all in Cryo. The warning would land on generated
         code the programmer never wrote, mixed into their output. -->
    <NoWarn>CS0414;CS0219;CS0168;CS0162</NoWarn>
  </PropertyGroup>
  <ItemGroup><Compile Include="Program.cs" /></ItemGroup>
</Project>
"""


def _csharp_project(cs_path: str):
    """A one-file .NET project beside `cs_path`, or None without the SDK.

    `dotnet` needs a project rather than a loose file, and a .csproj globs
    **/*.cs — which would sweep in every other generated program sitting in the
    same directory, so the project gets its own subdirectory holding exactly one
    source file. The .cs the caller asked for is still written where they asked.

    Rebuilt from the .cs on every call, so the project cannot go stale against
    the file the programmer is looking at.

    `Nullable` is off because Cryo's optionals are its own and .NET's warnings
    would report on generated code nobody wrote; `InvariantGlobalization` keeps
    the host's locale out of a `number`'s rendering, which is the difference
    between "2.5" and "2,5" in the program's OUTPUT.
    """
    import shutil
    if not shutil.which('dotnet'):
        return None
    base = os.path.splitext(os.path.abspath(cs_path))[0]
    proj = base + '_csproj'
    os.makedirs(proj, exist_ok=True)
    shutil.copyfile(cs_path, os.path.join(proj, 'Program.cs'))
    with open(os.path.join(proj, 'app.csproj'), 'w', encoding='utf-8') as f:
        f.write(_CSPROJ.replace('{tfm}', _dotnet_tfm()))
    return proj


_CXX_DIRS = (
    r'C:\MinGW\bin',
    r'C:\msys64\mingw64\bin',
    r'C:\msys64\ucrt64\bin',
    r'C:\mingw64\bin',
    r'C:\Program Files\LLVM\bin',
)


def find_cxx():
    """(compiler, extra_path_dir) for the C++ backend, or (None, None).

    PATH first. Failing that, the handful of places a Windows C++ toolchain
    actually installs itself — a MinGW that is present but not on PATH is the
    normal state of a Windows box, and refusing to build there sends the user
    off to fix their environment for something this can just find.

    The directory is returned as well as the compiler, because it has to go on
    PATH for the CHILD process: gcc's real front end (cc1plus) lives in
    libexec/ and loads its DLLs from bin/, so without bin/ on PATH it exits 127
    with no diagnostic at all — the failure looks like a broken compiler rather
    than a missing directory, which cost an afternoon to work out once.
    """
    import shutil
    for c in ('g++', 'clang++', 'c++'):
        found = shutil.which(c)
        if found:
            return found, None
    for d in _CXX_DIRS:
        for c in ('g++.exe', 'clang++.exe'):
            p = os.path.join(d, c)
            if os.path.isfile(p):
                return p, d
    return None, None


def default_abi() -> str:
    """Default ABI of the asm backend depending on the platform."""
    return 'win64' if sys.platform == 'win32' else 'sysv'


def compile_source(source: str, backend: str, safe: bool,
                   abi: str = 'sysv', base_dir: str | None = None,
                   optimize: bool = True, sandbox: bool = False,
                   emit: str = 'html', assets: dict | None = None,
                   use_cache: bool = True, path: str | None = None,
                   sign_key: bytes | None = None,
                   opt_report: bool = False,
                   profile: str = 'balanced',
                   pass_schedule=None,
                   preparsed_ast=None,
                   preparsed_sources=None):
    """Returns str (go/c/asm/frontend) or bytes (pyro/wasm = binary)."""
    import cache as _cache
    settings = {'backend': backend, 'safe': safe, 'abi': abi,
                'optimize': optimize, 'sandbox': sandbox, 'emit': emit,
                'profile': profile,
                'assets': sorted(assets) if assets else None,
                'sign': (__import__('hashlib').sha256(sign_key).hexdigest()[:16]
                         if sign_key else None)}
    art = _cache.ArtifactCache(enabled=(use_cache and not opt_report))
    if preparsed_ast is not None and preparsed_sources is not None:
        ast = preparsed_ast
        read = list(preparsed_sources)
    else:
        read: list = []
        if use_cache:
            modules.PARSE_CACHE = _cache.ParseCache(enabled=True)
            modules.READ_SOURCES = read
        else:
            modules.PARSE_CACHE = None
            modules.READ_SOURCES = None
        read.append(('<entry>', source))

        ast = load_ast(source, base_dir)
        modules.PARSE_CACHE = None
        modules.READ_SOURCES = None

    key = art.key(read, settings) if use_cache else None
    if key is not None:
        hit = art.get(key)
        if hit is not None:
            data, warnings = hit
            if warnings:
                sys.stderr.write(warnings)
            return data if backend in ('pyro', 'wasm') else data.decode('utf-8')

    # Capture diagnostics so they can be replayed on a later hit.
    if key is not None:
        buf = io.StringIO()
        real_err = sys.stderr
        sys.stderr = _Tee(real_err, buf)
        try:
            out = _compile_resolved(ast, backend, safe, abi, optimize, sandbox,
                                    emit, assets, source, path or base_dir,
                                    sign_key, opt_report=opt_report,
                                    profile=profile, pass_schedule=pass_schedule)
        finally:
            sys.stderr = real_err
        art.put(key, out if isinstance(out, bytes) else out.encode('utf-8'),
                buf.getvalue())
        return out

    return _compile_resolved(ast, backend, safe, abi, optimize, sandbox,
                             emit, assets, source, path or base_dir, sign_key,
                             opt_report=opt_report, profile=profile,
                             pass_schedule=pass_schedule)


class _Tee:
    """Writes to both streams: the user still sees a warning as it happens,
    and the cache keeps a copy to replay next time."""

    def __init__(self, *streams):
        self._streams = streams

    def write(self, s):
        for st in self._streams:
            st.write(s)
        return len(s)

    def flush(self):
        for st in self._streams:
            try:
                st.flush()
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self._streams[0], name)


def _compile_resolved(ast, backend: str, safe: bool, abi: str,
                      optimize: bool, sandbox: bool, emit: str, assets,
                      source: str = None, path: str = None,
                      sign_key: bytes | None = None,
                      opt_report: bool = False,
                      profile: str = 'balanced',
                      pass_schedule=None):
    """Everything after module resolution. Split out so the artifact cache can
    skip all of it — that is the 72% the profile showed."""
    ast = monomorphize(ast)
    ast = lower_traits(ast)
    semantic_check(ast, source, path)   # variable/function/arity/break —
                          # so an error names what was written
    if backend in ('go', 'c', 'cpp', 'csharp'):
        unwrap_narrowed(ast)    # `if (x != null) { x * 2 }`: an int? is a pointer there
    verify_foreign(ast)   # foreign blocks/libraries require `import >Lang<`
    vm_only = missing_capabilities(ast, backend)[0] & {'db', 'cert'}
    if vm_only and backend not in ('llm', 'prompt', 'frontend'):
        what = ' and '.join(n for t, n in (('db', 'SQLite (db_*)'),
                            ('cert', 'client certificates (pfx_*, digest_b64, http_request, http_start)'))
                            if t in vm_only)
        raise CodeGenError(f"{what} only exist on the Pyro VM: use --backend pyro")
    if optimize:
        # 11.21 / Phase 16 A4 / Phase 25 — adaptive pass scheduling driven by
        # deterministic AST workload analysis and compilation profile.
        sched = pass_schedule
        if sched is None:
            sched = build_pass_schedule(profile_workload(ast, source=source),
                                        profile=profile, optimize=True)
        events = [] if opt_report else None
        ast = optimize_ast(ast, report=events, schedule=sched)
        if opt_report:
            from optimize import format_report as _fmt_opt
            print(_fmt_opt(events))
    if backend == 'frontend':
        # 10.11/10.13 — assembles html/javascript/CSS blocks into a page.
        # Not a code generator: it emits a document, not a program.
        return frontend.render(ast, emit)
    if backend in ('llm', 'prompt'):
        # Generates AI-optimized execution command manifest (.llm)
        return CodeGenLLM(emit_format='json' if emit == 'json' else 'markdown').generate(ast)
    if backend == 'asm':
        return CodeGenAsm(safe=safe, abi=abi).generate(ast)
    if backend == 'go':
        return CodeGenGo(safe=safe, sandbox=sandbox).generate(ast)
    if backend == 'node':
        return CodeGenNode(safe=safe, sandbox=sandbox).generate(ast)
    if backend == 'python':
        return CodeGenPython(safe=safe, sandbox=sandbox).generate(ast)
    if backend in ('st', 'scl'):
        dialect = 'scl' if (backend == 'scl' or emit == 'scl') else 'codesys'
        return CodeGenST(dialect=dialect, safe=safe).generate(ast)
    if backend == 'csharp':
        return CodeGenCSharp(safe=safe).generate(ast)
    if backend == 'cpp':
        return CodeGenCpp(safe=safe).generate(ast)
    if backend == 'wasm':
        return CodeGenWasm(safe=safe).generate(ast)   # bytes (.wasm)
    if backend == 'pyro':
        return CodeGenPyro(safe=safe, optimize=optimize, sandbox=sandbox,
                           assets=assets, sign_key=sign_key).generate(ast)
    return CodeGenC(safe=safe).generate(ast)


def parse_ast(source: str):
    return Parser(Lexer(source).tokenize()).parse()


def load_ast(source: str, base_dir: str | None = None):
    """Parse + module resolution (import \"file.cryo\")."""
    ast = parse_ast(source)
    return resolve_modules(ast, base_dir or os.getcwd())


def _gcc_c_flags(compiler_dir: str, output_path: str, runtime: str,
                 bin_path: str, safe: bool):
    flags = ['gcc', '-O2', '-std=c11', f'-I{compiler_dir}']
    if safe:
        # Hardening of the generated binary
        flags += [
            '-fstack-protector-strong',
            '-D_FORTIFY_SOURCE=2',
            '-Wall', '-Wformat', '-Wformat-security',
        ]
    flags += ['-x', 'c', output_path, runtime, '-lm', '-o', bin_path]
    return flags


def _run_pyro(pyro_path: str, compiler_dir: str, run: bool, verbose: bool):
    """Compiles the Pyro (Go) VM once and runs the .pyro bytecode."""
    root    = os.path.dirname(compiler_dir)                 # project root
    vm_dir  = os.path.join(root, 'pyro', 'vm')
    os.makedirs(os.path.join(root, 'build'), exist_ok=True)
    pyrovm  = os.path.join(root, 'build', 'pyrovm')
    if sys.platform == 'win32':
        pyrovm += '.exe'

    # (re)compiles the VM if it does not yet exist or if any source is newer.
    # Every .go file, not just main.go: 11.25 split the debugger and the
    # profiler into their own files, and a staleness check that watches one
    # file silently keeps running the old VM when the others change.
    srcs = sorted(glob.glob(os.path.join(vm_dir, '*.go')))
    need = not os.path.isfile(pyrovm)
    if not need and srcs:
        need = max(os.path.getmtime(s) for s in srcs) > os.path.getmtime(pyrovm)
    try:
        if need:
            if verbose:
                print(f"→ Compiling Pyro VM: go build -o {pyrovm}  (in {vm_dir})")
            import vmbuild
            r = vmbuild.build('go', srcs, pyrovm, vm_dir)
            if r.returncode != 0:
                print(f"[go] Error compiling Pyro VM:\n{r.stderr}", file=sys.stderr)
                return
        if verbose:
            print(f"✓ Pyro VM: {pyrovm}")
        if run:
            print(f"\n── Running (Pyro VM): {pyro_path} ───────────────────")
            # The child writes to the same stdout but not through this
            # buffer: unflushed, a piped header lands AFTER the program output.
            sys.stdout.flush()
            subprocess.run([pyrovm, pyro_path])
    except FileNotFoundError:
        if verbose:
            print("⚠  go not found — .pyro generated, but VM was not compiled/executed")


def _gcc_asm_flags(output_path: str, runtime: str, bin_path: str, abi: str):
    if abi == 'win64':
        # MinGW: Relocatable PE, libm embedded in libmingwex
        return ['gcc', '-O2', output_path, runtime, '-o', bin_path]
    # System V: -no-pie makes lea rip/absolute labels work
    return ['gcc', '-no-pie', '-O2', output_path, runtime, '-lm', '-o', bin_path]


def compile_file(input_path: str,
                 output_path: str | None = None,
                 backend: str = 'c',
                 safe: bool = True,
                 abi: str | None = None,
                 verbose: bool = False,
                 show_tokens: bool = False,
                 show_ast: bool = False,
                 audit: bool = False,
                 audit_only: bool = False,
                 strict: bool = False,
                 sandbox: bool = False,
                 optimize: bool = True,
                 use_cache: bool = True,
                 emit_only: bool = False,
                 emit: str = 'html',
                 assets: dict | None = None,
                 sign_key: bytes | None = None,
                 dis: bool = False,
                 run: bool = False,
                 opt_report: bool = False,
                 show_code: bool = False,
                 emit_pyroa: bool = False,
                 profile: str = 'balanced',
                 show_plan: bool = False) -> str:

    if abi is None:
        abi = default_abi()

    if not os.path.isfile(input_path):
        print(f"[Error] File not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    with open(input_path, 'r', encoding='utf-8') as f:
        source = f.read()
    base_dir = os.path.dirname(os.path.abspath(input_path))

    # ── Phase 24: Direct Markdown (.md) -> .pyroa or `--backend pyroa` ──
    if input_path.lower().endswith('.md') or backend == 'pyroa':
        import pyroa as _pyroa
        if input_path.lower().endswith('.md'):
            blob = _pyroa.compile_markdown_to_pyroa(source, input_path)
        else:
            ast_obj = load_ast(source, base_dir)
            blob = _pyroa.compile_cryo_to_pyroa(source, input_path, ast=ast_obj)
        if output_path is None:
            os.makedirs('build', exist_ok=True)
            base = os.path.splitext(os.path.basename(input_path))[0]
            output_path = os.path.join('build', base + '.pyroa')
        out_dir = os.path.dirname(output_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(output_path, 'wb') as f:
            f.write(blob)
        if verbose:
            info = _pyroa.decode_pyroa_bytes(blob)
            print(f"✓ [PYROA v1] generated: {input_path} → {output_path}  "
                  f"({info['file_bytes']} bytes, AI-IR {info['ir_bytes']}B vs raw {info['raw_bytes']}B, "
                  f"savings {info['savings_pct']}%)")
        return output_path

    if show_tokens:
        print("\n── Tokens ──────────────────────────────────")
        for t in Lexer(source).tokenize():
            print(f"  {t}")
        print()

    if show_ast:
        import pprint
        print("\n── AST ─────────────────────────────────────")
        pprint.pprint(parse_ast(source), width=80)
        print()

    # Phase 25: single-parse cache per compile_file invocation (eliminates up to 4×
    # redundant lex/parse/module-resolution work across audit, planner, codegen, pyroa).
    _resolved_box = [None, None]  # [ast, read_sources]

    def _get_resolved():
        if _resolved_box[0] is None:
            import cache as _cache
            _rd: list = [('<entry>', source)]
            if use_cache:
                modules.PARSE_CACHE = _cache.ParseCache(enabled=True)
                modules.READ_SOURCES = _rd
            else:
                modules.PARSE_CACHE = None
                modules.READ_SOURCES = None
            try:
                _resolved_box[0] = load_ast(source, base_dir)
            finally:
                modules.PARSE_CACHE = None
                modules.READ_SOURCES = None
            _resolved_box[1] = _rd
        return _resolved_box[0], _resolved_box[1]

    # ── security audit ──
    # --strict implies the audit: passing it alone used to run no audit at
    # all, so the gate silently passed everything.
    if audit or audit_only or strict:
        audit_ast_obj, _ = _get_resolved()
        findings = audit_ast(audit_ast_obj)
        print(format_audit(findings, input_path))
        has_high = any(f.level == 'HIGH' for f in findings)
        if has_high:
            print("[Audit] HIGH level findings found.", file=sys.stderr)
        if backend != 'auto':
            miss_tags, miss_foreign = missing_capabilities(audit_ast_obj, backend)
            if miss_tags or miss_foreign:
                chosen, _motivo = select_backend(audit_ast_obj)
                partes = []
                if miss_tags:
                    partes.append("recursos [" + ", ".join(sorted(miss_tags)) + "]")
                if miss_foreign:
                    partes.append("foreign blocks [" + ", ".join(sorted(miss_foreign)) + "]")
                print(f"\n[Audit] The backend '{backend}' does not cover"
                      f"{' e '.join(partes)}.")
                print(f"            Use --backend auto (escolheria '{chosen}') "
                      f"ou --backend {chosen}.")
        if strict and has_high:
            print("[Audit] --strict: aborting due to HIGH level findings.",
                  file=sys.stderr)
            sys.exit(2)
        if audit_only:
            return output_path

    # ── Phase 25: deterministic compilation planner & routing ──
    auto = (backend == 'auto')
    active_plan = None
    if auto or show_plan or profile != 'balanced':
        plan_ast, _ = _get_resolved()
        active_plan = plan_compilation(
            plan_ast, source=source, profile=profile,
            sandbox=sandbox, emit_only=emit_only, optimize=optimize,
            explicit_backend=None if auto else backend,
        )
        if auto:
            backend = active_plan.chosen_backend
            print(f"→ automatic backend: {backend}  ({active_plan.reason})")
        if show_plan:
            print(format_plan(active_plan, input_path))

    # The sandbox now covers every PRIMARY executable backend — pyro (VM flag),
    # go and node (guards in the generated code). It stays inapplicable to c,
    # asm, wasm and frontend, which is why the warning survives.
    if sandbox and backend not in ('pyro', 'go', 'node', 'python'):
        print(f"⚠ --sandbox applies to the pyro, go, node and python backends; "
              f"ignored for '{backend}'.", file=sys.stderr)

    # ISSUES/29 — `--unsafe` does NOTHING on the pyro backend, and it used to
    # do nothing silently. `codegen_pyro` assigns self.safe once and never
    # reads it, so both modes produce byte-identical bytecode (verified by
    # hash), and both VMs now check `+ - *` overflow unconditionally.
    #
    # Saying so rather than fixing it, because the fix is a FORMAT change: the
    # .pyro flags byte has no safe-mode bit, and adding one that only the Go
    # VM honours would turn a dead flag into a live DIVERGENCE — `--unsafe`
    # skipping checks on one VM and not the other. That must land in both VMs
    # and the self-hosted compiler at once, and the C VM cannot be built on
    # this machine.
    #
    # A flag that quietly means nothing is the complaint; a flag that says it
    # means nothing is merely a limitation.
    if not safe and backend == 'pyro':
        print("⚠ --unsafe has no effect on the pyro backend: the VM checks "
              "integer overflow unconditionally and the bytecode is identical "
              "either way (ISSUES/29). Use --backend go or c for an unchecked "
              "build.", file=sys.stderr)

    # ── code generation ──
    _pre_ast, _pre_src = _get_resolved()
    _sched = active_plan.pass_schedule if active_plan is not None else None
    try:
        code = compile_source(source, backend, safe, abi, base_dir=base_dir,
                              optimize=optimize, sandbox=sandbox, emit=emit,
                              assets=assets, use_cache=use_cache,
                              path=input_path, sign_key=sign_key,
                              opt_report=opt_report, profile=profile,
                              pass_schedule=_sched,
                              preparsed_ast=_pre_ast,
                              preparsed_sources=_pre_src)
    except (CodeGenError, CodeGenGoError, CodeGenAsmError,
            CodeGenPyroError, CodeGenNodeError,
            CodeGenCppError, CodeGenCSharpError, CodeGenPythonError, CodeGenSTError) as e:
        if auto and backend != 'go':
            print(f"⚠ backend {backend} did not support the program ({e});"
                  f"recompiling with go", file=sys.stderr)
            backend = 'go'
            code = compile_source(source, backend, safe, abi, base_dir=base_dir,
                                  optimize=optimize, sandbox=sandbox, emit=emit,
                                  assets=assets, use_cache=use_cache,
                                  path=input_path, sign_key=sign_key,
                                  profile=profile, pass_schedule=_sched,
                                  preparsed_ast=_pre_ast,
                                  preparsed_sources=_pre_src)
        else:
            raise

    ext = {'asm': '.s', 'go': '.go', 'pyro': '.pyro',
           'node': '.js', 'python': '.py', 'st': '.scl' if emit == 'scl' else '.st',
           'scl': '.scl', 'c': '.c', 'wasm': '.wasm', 'csharp': '.cs',
           'cpp': '.cpp',
           'frontend': '.html',
           'llm': '.llm', 'prompt': '.llm'}.get(backend, '.c')
    if output_path is None:
        # separates sources (.cryo) from generated artifacts: output goes to build/
        os.makedirs('build', exist_ok=True)
        base = os.path.splitext(os.path.basename(input_path))[0]
        output_path = os.path.join('build', base + ext)

    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    if isinstance(code, (bytes, bytearray)):        # .pyro = binary bytecode
        with open(output_path, 'wb') as f:
            f.write(code)
    else:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(code)

    if show_code:
        if isinstance(code, (bytes, bytearray)):
            if backend == 'pyro':
                import disasm_pyro as _disasm_pyro
                print(f"\n── Generated Pyro IR ({len(code)} bytes): {output_path} ──")
                print(_disasm_pyro.disassemble(bytes(code)))
            else:
                print(f"\n── Generated binary ({backend}, {len(code)} bytes): {output_path} ──")
        else:
            lines = str(code).splitlines()
            w = max(3, len(str(len(lines))))
            print(f"\n── Generated [{backend} / {'SAFE' if safe else 'UNSAFE'}] ({len(lines)} lines, {len(str(code).encode('utf-8'))} bytes): {output_path} ──")
            for idx, ln in enumerate(lines, 1):
                print(f"{idx:>{w}} | {ln}")

    modo = 'SAFE' if safe else 'UNSAFE'
    if verbose:
        alvo = {'asm': f'x86-64 asm/{abi}', 'go': 'native Go',
                'pyro': 'Pyro bytecode', 'node': 'JavaScript (Node)', 'python': 'Python 3',
                'st': f"IEC 61131-3 {'TIA Portal SCL' if emit == 'scl' else 'CODESYS ST'}",
                'scl': 'IEC 61131-3 TIA Portal SCL',
                'csharp': 'C# (.NET)', 'cpp': 'C++ (C++14)',
                'wasm': 'WebAssembly', 'c': 'native C',
                'frontend': f'front-end page ({emit})',
                'llm': 'LLM Execution Command (.llm)',
                'prompt': 'LLM Execution Command (.llm)'}.get(backend, 'native C')
        tam = f"  ({len(code)} bytes)" if isinstance(code, (bytes, bytearray)) else ""
        print(f"✓ [{alvo} / {modo}] generated: {input_path} → {output_path}{tam}")

    # ── Phase 24: Dual output (.pyro + companion .pyroa) for Cryo AI agent programs ──
    if emit_pyroa or backend == 'pyro':
        import pyroa as _pyroa
        if emit_pyroa or _pyroa.has_cryo_ai_instructions(source, _pre_ast):
            pyroa_path = os.path.splitext(output_path)[0] + '.pyroa'
            pyro_b = bytes(code) if (backend == 'pyro' and isinstance(code, (bytes, bytearray))) else None
            pyroa_blob = _pyroa.compile_cryo_to_pyroa(
                source, input_path, ast=_pre_ast,
                pyro_path=output_path if backend == 'pyro' else None,
                pyro_bytes=pyro_b,
            )
            with open(pyroa_path, 'wb') as _pf:
                _pf.write(pyroa_blob)
            if verbose:
                _pinfo = _pyroa.decode_pyroa_bytes(pyroa_blob)
                print(f"✓ [PYROA v1 companion] generated: {pyroa_path}  "
                      f"({_pinfo['file_bytes']} bytes, sha256={_pinfo['sha256'][:16]}...)")

    # ── 10.13 `--emit pyro`: the .html shell is only half the artifact ──
    # It fetches a binary, so that binary has to exist next to it or the page
    # is dead on arrival. The front-end declarations are stripped first: they
    # describe the document, and handing them to a code generator fails.
    if backend == 'frontend' and emit == 'pyro':
        ast = frontend.strip_frontend(parse_ast(source))
        if not ast.statements:
            raise frontend.FrontendError(
                "--emit pyro compiles this program's Cryo functions to a binary "
                "for the browser, but the file has none — it is only a page. "
                "Use --emit html for a page with no Cryo logic.")
        bin_path = os.path.join(os.path.dirname(output_path) or '.', 'app.wasm')
        try:
            blob = CodeGenWasm(safe=safe).generate(ast)
        except CodeGenWasmError as e:
            raise frontend.FrontendError(
                f"--emit pyro could not compile this program's logic to a "
                f"browser binary: {e}\nThe wasm backend covers the numeric "
                f"subset. Use --emit html and load your own script instead."
            ) from e
        with open(bin_path, 'wb') as f:
            f.write(blob)
        if verbose:
            print(f"✓ [browser binary] generated: {bin_path}  ({len(blob)} bytes)")

    # ── emit-only: generates source and stops (the build script takes care of the toolchain) ──
    if emit_only or backend in ('wasm', 'frontend', 'llm', 'prompt', 'st', 'scl'):   # final artifacts
        if run and backend in ('llm', 'prompt'):
            print("\n── LLM Command & Execution Manifest (.llm) ───────────────────")
            print(code)
        return output_path

    # ── pyro backend: disassembles and/or runs in the Pyro VM ──
    if backend == 'pyro':
        if dis:
            import disasm_pyro
            print("\n── Disassembly (.pyro) ──────────────────────")
            print(disasm_pyro.disassemble(code))
        if run or not dis:
            _run_pyro(output_path,
                      compiler_dir=os.path.dirname(os.path.abspath(__file__)),
                      run=run, verbose=verbose)
        return output_path

    # ── backend node: runs .js with Node.js ──
    if backend == 'node':
        if run:
            try:
                print(f"\n── Running (Node): {output_path} ───────────────────")
                sys.stdout.flush()
                subprocess.run(['node', output_path])
            except FileNotFoundError:
                print("⚠ node not found — .js generated but not executed",
                      file=sys.stderr)
        return output_path

    # ── backend python: runs .py with Python 3 ──
    if backend == 'python':
        if run:
            print(f"\n── Running (Python): {output_path} ───────────────────")
            sys.stdout.flush()
            subprocess.run([sys.executable, output_path])
        return output_path

    # ── csharp backend: builds and runs with the .NET SDK ──
    #
    # `dotnet` needs a project, not a loose file, and a .csproj globs **/*.cs —
    # which would sweep in every other generated program sitting in the same
    # directory. So the project gets its own subdirectory with exactly one
    # source file in it, and the .cs the user asked for is still written where
    # they asked for it.
    if backend == 'csharp':
        if run:
            proj = _csharp_project(output_path)
            if proj is None:
                print("⚠ dotnet not found — .cs generated but not executed",
                      file=sys.stderr)
                return output_path
            print(f"\n── Running (dotnet): {output_path} ───────────────────")
            sys.stdout.flush()
            subprocess.run(['dotnet', 'run', '--project', proj,
                            '-v', 'quiet', '--nologo'])
        return output_path

    # ── assemble/compile binary ──
    build_env = None      # only the cpp branch needs a widened PATH
    bin_path     = os.path.abspath(os.path.splitext(output_path)[0])
    if sys.platform == 'win32':
        bin_path += '.exe'
    compiler_dir = os.path.dirname(os.path.abspath(__file__))   # burnout/
    runtime_dir  = os.path.join(compiler_dir, 'runtime')
    runtime      = os.path.join(runtime_dir, 'cryo_runtime.c')

    if backend == 'asm':
        cmd, tool = _gcc_asm_flags(output_path, runtime, bin_path, abi), 'gcc'
    elif backend == 'go':
        cmd, tool = ['go', 'build', '-o', bin_path, output_path], 'go'
    elif backend == 'cpp':
        # Header-only runtime, so there is nothing to compile alongside — just
        # the include path. C++14 rather than 17: the runtime is written to it
        # deliberately, so an older toolchain still builds what this emits.
        cxx, cxx_dir = find_cxx()
        if cxx is None:
            cxx, cxx_dir = 'g++', None
        # Statically linked, so the produced binary runs on a machine without
        # the compiler's DLLs. A dynamically linked MinGW build silently
        # produces NO OUTPUT when libstdc++-6.dll is not found, which reads as
        # a program that printed nothing rather than one that never started.
        cmd = [cxx, '-std=c++14', '-O2', '-I', runtime_dir,
               output_path, '-o', bin_path]
        if 'clang' not in os.path.basename(cxx).lower():
            cmd += ['-static-libgcc', '-static-libstdc++']
        cmd, tool = cmd, cxx
        if cxx_dir:
            build_env = dict(os.environ)
            build_env['PATH'] = cxx_dir + os.pathsep + build_env.get('PATH', '')
    else:
        cmd, tool = _gcc_c_flags(runtime_dir, output_path, runtime, bin_path, safe), 'gcc'

    if verbose:
        print(f"→ Compiling: {' '.join(cmd)}")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                env=build_env)
        if result.returncode == 0:
            if verbose:
                print(f"✓ Binary: {bin_path}")
                if result.stderr.strip():
                    print(f"[{tool} warnings]\n{result.stderr}", file=sys.stderr)
            if run:
                print(f"\n── Running: {bin_path} ───────────────────")
                sys.stdout.flush()
                subprocess.run([bin_path])
        else:
            print(f"[{tool}] Error:\n{result.stderr}", file=sys.stderr)
    except FileNotFoundError:
        if verbose:
            print(f"⚠ {tool} not found — just {ext} generated (not compiled)")

    return output_path


def _point_at(path, message, prefix):
    """Render a front-end error against its source line (roadmap 11.24).

    Lexer and parser errors carry their position inside the message text — the
    raise sites format "Line N" into it — so the number is recovered here
    rather than threaded through forty call sites. Falls back to the plain
    message when there is no line, or the file cannot be read.
    """
    import re as _re
    import diagnostics as _dx
    msg = str(message).strip()
    # The raise sites already include the tag, and printing it again produced
    # "[Syntax Error] [Syntax Error] Line 2: ...".
    if msg.startswith(prefix):
        msg = msg[len(prefix):].strip()
    m = _re.search(r"Line (\d+)", msg)
    if not m or not path:
        return prefix + " " + msg
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
    except OSError:
        return prefix + " " + msg
    line = int(m.group(1))
    body = msg[m.end():].lstrip(": ").strip() or msg
    # Underline the token when the message names one, e.g. SEMICOLON (';')
    tok = _re.search(r"\((['\"])(.+?)\1\)", body)
    needle = tok.group(2) if tok else None
    return _dx.render(src, line, prefix + " " + body, path, needle)


def main() -> None:
    ap = argparse.ArgumentParser(
        prog='cryo',
        description='Cryo compiler v1.1.0 — .cryo → Go (base), native C, x86-64 asm, Pyro bytecode/native, front-end pages',
    )
    # nargs='?' so `--clear-cache` alone is a valid command line; the
    # requirement is enforced below, where it can say why.
    ap.add_argument('input', nargs='?', help='Input file (.cryo)')
    ap.add_argument('-o', '--output',  help='Output file (.go/.pyro/.s)')
    ap.add_argument('--backend',
                    choices=('auto', 'go', 'c', 'asm', 'pyro', 'pyroa', 'node', 'python', 'st', 'scl',
                             'wasm', 'csharp', 'cpp', 'frontend', 'llm', 'prompt'),
                    default='go',
                    help='Backend: go (default), c, asm, pyro, pyroa (AI-native instruction binary), node, wasm, '
                         'frontend (assemble html/javascript/CSS blocks into a '
                         'page), or auto (choose the best for the program)')
    ap.add_argument('--emit-pyroa', action='store_true',
                    help='Always emit a companion .pyroa AI instruction binary alongside the compiled output')
    ap.add_argument('--profile', choices=PROFILES, default='balanced',
                    help='Deterministic compilation profile: balanced (default), speed, size, portable, strict')
    ap.add_argument('--plan', action='store_true',
                    help='Print the deterministic compilation decision plan (workload, routing, pass schedule)')
    ap.add_argument('--assets', metavar='DIR', default=None,
                    help='embed every file under DIR into the .pyro, readable '
                         'at runtime with asset("name") (roadmap 11.9)')
    ap.add_argument('--emit', choices=('html', 'pyro', 'codesys', 'scl'), default='html',
                    help="frontend backend: 'html' or 'pyro'; st backend: 'codesys' (default) or 'scl' (TIA Portal)")
    ap.add_argument('--abi', choices=('sysv', 'win64'), default=None,
                    help='asm backend ABI (default: win64 on Windows, else sysv)')
    ap.add_argument('--unsafe', action='store_true',
                    help='Turn off safety instrumentation')
    ap.add_argument('--audit', action='store_true',
                    help='Run the static security audit and continue compiling')
    ap.add_argument('--audit-only', action='store_true',
                    help='Runs the audit, prints the report and exits (does not compile)')
    ap.add_argument('--no-cache', action='store_true',
                    help='Do not read or write the incremental cache (11.23)')
    ap.add_argument('--clear-cache', action='store_true',
                    help='Empty .cryocache and exit')
    ap.add_argument('--strict', action='store_true',
                    help='With --audit/--audit-only: exit with code 2 if there are HIGH findings (CI gate)')
    ap.add_argument('--sandbox', action='store_true',
                    help='Pyro/go backends: refuse network/machine natives by policy (VM: flag in .pyro; go: gate in generated code). Runtime: PYRO_SANDBOX=1')
    ap.add_argument('--emit-only', action='store_true',
                    help='It only generates the source (.pyro/.s); does not invoke the toolchain')
    ap.add_argument('--no-opt', action='store_true',
                    help='Turn off AST and bytecode optimizers')
    ap.add_argument('--opt-report', action='store_true',
                    help='Print optimization report (folded, propagated, CSE, LICM, inlined, removed) with line numbers')
    ap.add_argument('--sign', metavar='KEY',
                    help='pyro backend: sign the .pyro so the VM can refuse a '
                         'tampered one. KEY is a path to a key file, or "env:NAME" '
                         'to read it from the environment (preferred: a key on the '
                         'command line is visible to every process on the machine)')
    ap.add_argument('--dis', action='store_true',
                    help='Disassembles the generated Pyro bytecode (pyro backend)')
    ap.add_argument('--show-code', action='store_true',
                    help='Print generated target code (with line numbers) or Pyro IR disassembly after compiling')
    ap.add_argument('--backends', metavar='B1,B2,...',
                    help='Compile the same input to multiple comma-separated backends in one invocation')
    ap.add_argument('--tokens', action='store_true', help='Print tokens')
    ap.add_argument('--ast',    action='store_true', help='Print AST')
    ap.add_argument('-v', '--verbose', action='store_true', help='Verbose output')
    ap.add_argument('--run',    action='store_true', help='Run after compiling')
    ap.add_argument('--diagnostics', choices=('text', 'json'), default='text',
                    help='Diagnostic output format: text (default, unchanged) or json (machine-readable CRY-E####)')
    ap.add_argument('--no-banner', action='store_true', help='Hide the banner')
    args = ap.parse_args()

    if args.clear_cache:
        import cache as _cache
        n, size = _cache.clear()
        print(f"cache cleared: {n} entr(ies), {size} bytes")
        if not args.input:
            return
    if not args.input:
        ap.error("an input file is required")

    if args.diagnostics == 'json':
        import json as _json
        import diagnostics as _dx
        try:
            with open(args.input, 'r', encoding='utf-8') as _f:
                _src = _f.read()
        except OSError as e:
            payload = {
                "ok": False,
                "diagnostics": [_dx.make_diagnostic(
                    args.input, 1, str(e), category="modules", code="CRY-E0401")],
            }
            print(_json.dumps(payload, ensure_ascii=False))
            sys.exit(1)

        diags = _dx.collect_diagnostics(
            _src, path=args.input,
            audit=(args.audit or args.audit_only),
            base_dir=os.path.dirname(os.path.abspath(args.input)),
        )
        non_sec_errors = [d for d in diags if d['category'] != 'security' and d['severity'] == 'error']
        high_sec = [d for d in diags if d['category'] == 'security' and d['severity'] == 'error']

        if non_sec_errors:
            print(_json.dumps({"ok": False, "diagnostics": diags}, ensure_ascii=False))
            sys.exit(1)
        if args.audit_only:
            ok = not (args.strict and high_sec)
            print(_json.dumps({"ok": ok, "diagnostics": diags}, ensure_ascii=False))
            sys.exit(2 if (args.strict and high_sec) else 0)
        if args.strict and high_sec:
            print(_json.dumps({"ok": False, "diagnostics": diags}, ensure_ascii=False))
            sys.exit(2)

        # Front-end clean: run actual compilation silently so codegen refusals
        # also surface as structured JSON diagnostics.
        try:
            compile_file(
                args.input,
                output_path = args.output,
                backend     = args.backend,
                safe        = not args.unsafe,
                abi         = args.abi,
                verbose     = False,
                show_tokens = args.tokens,
                show_ast    = args.ast,
                audit       = False,
                audit_only  = False,
                strict      = False,
                sandbox     = args.sandbox,
                optimize    = not args.no_opt,
                use_cache   = not args.no_cache,
                emit_only   = args.emit_only,
                emit        = args.emit,
                assets      = collect_assets(args.assets) if args.assets else None,
                sign_key    = load_sign_key(args.sign) if args.sign else None,
                dis         = args.dis,
                run         = args.run,
                emit_pyroa  = args.emit_pyroa,
                profile     = args.profile,
                show_plan   = args.plan,
            )
        except (CodeGenAsmError, CodeGenGoError, CodeGenPyroError, CodeGenNodeError,
                CodeGenWasmError, CodeGenCppError, CodeGenCSharpError, CodeGenPythonError,
                CodeGenSTError, CodeGenError) as e:
            diags.append(_dx.make_diagnostic(
                args.input, 1, str(e), category="codegen", source=_src, code="CRY-E0600"))
            print(_json.dumps({"ok": False, "diagnostics": diags}, ensure_ascii=False))
            sys.exit(1)
        except Exception as e:
            cat = "traits" if "[Traits Error]" in str(e) else ("generics" if "[Generics Error]" in str(e) else "semantic")
            diags.append(_dx.make_diagnostic(args.input, 1, str(e), category=cat, source=_src))
            print(_json.dumps({"ok": False, "diagnostics": diags}, ensure_ascii=False))
            sys.exit(1)

        print(_json.dumps({"ok": True, "diagnostics": diags}, ensure_ascii=False))
        sys.exit(0)

    if not args.no_banner:
        print(BANNER)

    if args.backends:
        import time as _time
        targets = [b.strip().lower() for b in args.backends.split(',') if b.strip()]
        out_dir = args.output or 'build'
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(args.input))[0]
        rows = []
        any_fail = False
        for be in targets:
            ext = {'asm': '.s', 'go': '.go', 'pyro': '.pyro', 'node': '.js',
                   'python': '.py', 'st': '.scl' if args.emit == 'scl' else '.st',
                   'scl': '.scl', 'c': '.c', 'wasm': '.wasm', 'csharp': '.cs',
                   'cpp': '.cpp', 'frontend': '.html'}.get(be, '.' + be)
            out_path = os.path.join(out_dir, base + ext)
            t0 = _time.perf_counter()
            try:
                compile_file(
                    args.input,
                    output_path = out_path,
                    backend     = be,
                    safe        = not args.unsafe,
                    abi         = args.abi,
                    verbose     = False,
                    audit       = False,
                    sandbox     = args.sandbox,
                    optimize    = not args.no_opt,
                    use_cache   = not args.no_cache,
                    emit_only   = True,
                    emit        = args.emit,
                    assets      = collect_assets(args.assets) if args.assets else None,
                    sign_key    = load_sign_key(args.sign) if args.sign else None,
                    dis         = False,
                    run         = False,
                    opt_report  = False,
                    show_code   = args.show_code,
                )
                sz = os.path.getsize(out_path) if os.path.isfile(out_path) else 0
                rows.append((be, 'OK', sz, (_time.perf_counter() - t0) * 1000.0, out_path))
            except Exception as exc:
                any_fail = True
                rows.append((be, 'FAIL', 0, (_time.perf_counter() - t0) * 1000.0, str(exc).splitlines()[0]))
        print(f"── Multi-Backend Build: {args.input} ──")
        print(f"  {'BACKEND':<10} {'STATUS':<6} {'BYTES':>9} {'TIME':>9}  ARTIFACT / ERROR")
        for be, st, sz, ms, info in rows:
            print(f"  {be:<10} {st:<6} {sz:>9} {ms:>7.1f}ms  {info}")
        sys.exit(1 if any_fail else 0)

    try:
        compile_file(
            args.input,
            output_path = args.output,
            backend     = args.backend,
            safe        = not args.unsafe,
            abi         = args.abi,
            verbose     = True,
            show_tokens = args.tokens,
            show_ast    = args.ast,
            audit       = args.audit,
            audit_only  = args.audit_only,
            strict      = args.strict,
            sandbox     = args.sandbox,
            optimize    = not args.no_opt,
            use_cache   = not args.no_cache,
            emit_only   = args.emit_only,
            emit        = args.emit,
            assets      = collect_assets(args.assets) if args.assets else None,
            sign_key    = load_sign_key(args.sign) if args.sign else None,
            dis         = args.dis,
            run         = args.run,
            opt_report  = args.opt_report,
            show_code   = args.show_code,
            emit_pyroa  = args.emit_pyroa,
            profile     = args.profile,
            show_plan   = args.plan,
        )
    except LexerError     as e:
        # `path` is set when the error is in an imported module (L-15).
        print("\n" + _point_at(getattr(e, 'path', None) or args.input, str(e), '[Lexical Error]'),
              file=sys.stderr); sys.exit(1)
    except ParseError     as e:
        # 11.24 — these messages already carry "Line N"; showing that line with
        # a caret turns a coordinate into the mistake itself.
        #
        # 13.6 — the parser can now report several. Each gets its own rendered
        # line and caret: joining them into one string would leave `_point_at`
        # underlining the first error's line under all of them, which is worse
        # than showing one error properly.
        # The file the error is in: an imported module sets `path` (L-15);
        # otherwise it is the file being compiled.
        src_path = getattr(e, 'path', None) or args.input
        errs = getattr(e, 'errors', None)
        if errs:
            n = len(errs)
            # `truncated` is a notice about the LIST, not an entry in it: it
            # has no source line to point a caret at, and counting it as a
            # problem is what made a 12-mistake file announce 11.
            more = getattr(e, 'truncated', False)
            head = ("the parser found at least %d problem%s:" if more
                    else "the parser found %d problem%s:") % (
                        n, '' if n == 1 else 's')
            parts = ["\n[Syntax Error] " + head]
            parts += [_point_at(src_path, m, '[Syntax Error]') for m in errs]
            if more:
                parts.append("[Syntax Error] " + getattr(
                    type(e), 'CAP_NOTICE', '... stopping here'))
            print("\n\n".join(parts), file=sys.stderr); sys.exit(1)
        print("\n" + _point_at(src_path, str(e), '[Syntax Error]'),
              file=sys.stderr); sys.exit(1)
    except ForeignError   as e:
        print(f"\n[Foreign Error] {e}", file=sys.stderr); sys.exit(1)
    except ModuleError    as e:
        # Every raise site in modules.py already writes the tag into the
        # message, so prefixing unconditionally printed it twice:
        # "[Module Error] [Module Error] '_hidden' is not pub in module 'm'".
        _m = str(e)
        print("\n" + (_m if _m.startswith('[Module Error]') else f"[Module Error] {_m}"),
              file=sys.stderr); sys.exit(1)
    except SemanticError  as e:
        print(f"\n[Semantic Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenAsmError as e:
        print(f"\n[CodeGen ASM Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenGoError as e:
        print(f"\n[CodeGen Go Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenPyroError as e:
        print(f"\n[CodeGen Pyro Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenNodeError as e:
        print(f"\n[CodeGen Node Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenWasmError as e:
        print(f"\n[CodeGen Wasm Error] {e}", file=sys.stderr); sys.exit(1)
    # Without these two a DELIBERATE refusal from the cpp or csharp backend
    # fell through to `except Exception` below, which prints "[Internal
    # Error]" and re-raises — so a carefully worded "not supported yet, use
    # --backend go" arrived as a compiler crash with a Python traceback.
    # The message was right; the frame around it blamed the wrong party.
    except CodeGenCppError as e:
        print(f"\n[CodeGen C++ Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenCSharpError as e:
        print(f"\n[CodeGen C# Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenPythonError as e:
        print(f"\n[CodeGen Python Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenSTError as e:
        print(f"\n[CodeGen ST/SCL Error] {e}", file=sys.stderr); sys.exit(1)
    except CodeGenError   as e:
        print(f"\n[CodeGen Error]   {e}", file=sys.stderr); sys.exit(1)
    except Exception      as e:
        print(f"\n[Internal Error]   {e}", file=sys.stderr); raise


if __name__ == '__main__':
    main()
