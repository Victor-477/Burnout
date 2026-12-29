#!/usr/bin/env python3
# ============================================================
#  test_language_wave.py — the type checker and the syntax that came with it
#
#  Three parts:
#    1. programs the checker must refuse, and what it must say;
#    2. programs it must NOT refuse — a false alarm is worse than a miss;
#    3. programs that must print the same on every engine this machine has.
#
#  Part 3 carries the expected output rather than comparing engines with each
#  other: most of the bugs it guards were engines disagreeing, and the rest
#  were all of them being wrong together.
# ============================================================
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        try:
            _s.reconfigure(encoding='utf-8')
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
BURNOUT = os.path.dirname(HERE)
ROOT = os.path.dirname(BURNOUT)
CRYOC = os.path.join(BURNOUT, 'cryoc.py')
sys.path.insert(0, os.path.join(ROOT, 'cryo'))
sys.path.insert(0, BURNOUT)

from lexer import Lexer                       # noqa: E402
from parser import Parser                     # noqa: E402
from generics import monomorphize             # noqa: E402
from traits import lower_traits               # noqa: E402
from semantic import check as semantic_check  # noqa: E402
from format import format_source              # noqa: E402
from wave_programs import ACCEPTED, DECL, MODULES, REFUSED, RUN   # noqa: E402

_passed = _failed = _skipped = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


def front(src):
    """The error of the front end on `src`, or None."""
    import diagnostics
    for f in diagnostics.collect_diagnostics(src):
        return f"Line {f['line']}: {f['message']} {f.get('suggestion') or ''}"
    try:
        program = Parser(Lexer(src).tokenize()).parse()
        semantic_check(lower_traits(monomorphize(program)))
    except Exception as e:
        return str(e)
    return None


# ── 1. refused, by name ─────────────────────────────────────

print("\n-- refused")
for label, src, needles in REFUSED:
    err = front(DECL + src)
    check(label, err is not None and all(n in err for n in needles), f"got: {err}")

err = front(DECL + '\n\nint x = "a";')
check("the error names its line", err is not None and 'Line 9' in err, str(err))


# ── 2. accepted ─────────────────────────────────────────────

print("\n-- accepted")
for label, src in ACCEPTED:
    err = front(DECL + src)
    check(label, err is None, str(err))


# ── 3. the same answer everywhere ───────────────────────────


def have(backend):
    if backend == 'pyro' or backend == 'go':
        return shutil.which('go') is not None
    if backend == 'c':
        return shutil.which('gcc') is not None
    if backend == 'cpp':
        return any(shutil.which(c) for c in ('g++', 'clang++'))
    return backend == 'python' or shutil.which(backend) is not None


def run(job):
    i, backend, src = job
    path = os.path.join(TMP, f"p{i}_{backend}.cryo")
    with open(path, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py',
           'cpp': '.cpp', 'c': '.c'}[backend]
    r = subprocess.run([sys.executable, CRYOC, path, '--backend', backend, '--run',
                        '-o', path[:-5] + ext],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=300, cwd=TMP)
    # The compiler reports on stdout too; the program's part is what follows
    # the marker line.
    return r.stdout, r.stderr


MARK = '@@inicio@@'
print("\n-- the same everywhere")
TMP = tempfile.mkdtemp(prefix='cryo_wave_')
try:
    for name, text in MODULES.items():
        with open(os.path.join(TMP, name), 'w', encoding='utf-8') as f:
            f.write(text)
    jobs = []
    for i, (label, backends, src, want) in enumerate(RUN):
        for b in backends:
            if have(b):
                jobs.append((i, b, f'print("{MARK}");' + src))
            else:
                _skipped += 1
    with ThreadPoolExecutor(max_workers=max(2, (os.cpu_count() or 2))) as pool:
        for (i, b, _src), (out, err) in zip(jobs, pool.map(run, jobs)):
            label, _bs, _s, want = RUN[i]
            lines = out.replace('\r\n', '\n').split(MARK + '\n', 1)
            got = '\n'.join(lines[1].split('\n')[:want.count('\n') + 1]) if len(lines) == 2 else None
            check(f"{label} [{b}]", got == want,
                  f"want {want!r}\n       got  {got!r}\n       {(err or out)[-600:]}")
finally:
    shutil.rmtree(TMP, ignore_errors=True)


# ── the formatter leaves a text block alone ─────────────────
print("\n-- format")
SRC = 'fn f() -> string ={\nreturn """\n   a {\n  b\n""";\n}\nprint(f());\n'
WANT = 'fn f() -> string ={\n    return """\n   a {\n  b\n""";\n}\nprint(f());\n'
check('the inside of """ is not re-indented', format_source(SRC) == WANT, repr(format_source(SRC)))

# ── two programs of the same name at the same time ──────────
print("\n-- pyro run")
TMP = tempfile.mkdtemp(prefix='cryo_wave_')
try:
    def run_same_name(i):
        d = os.path.join(TMP, str(i))
        os.mkdir(d)
        path = os.path.join(d, 'main.cryo')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(f'print("programa {i}");')
        return subprocess.run([sys.executable, os.path.join(BURNOUT, 'pyro.py'), 'run', path],
                              capture_output=True, text=True, encoding='utf-8', errors='replace',
                              timeout=300).stdout.strip()
    with ThreadPoolExecutor(max_workers=6) as pool:
        got = list(pool.map(run_same_name, range(12)))
    check('each `main.cryo` runs its own program', got == [f"programa {i}" for i in range(12)], str(got))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
