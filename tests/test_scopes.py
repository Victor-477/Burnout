#!/usr/bin/env python3
# ============================================================
#  test_scopes.py — a variable of an inner block hides the one outside, and only
#  inside that block, on every backend.
#
#  The pyro and python backends keep one variable per name in a function, and the
#  optimizer reasons by name for all of them, so `if (true) { int x = 2; }`
#  changed the x around it. Module resolution had the same fault: a name declared
#  anywhere in a function was that function's everywhere.
#
#  With it, what was found next to it: `pub` on a module's variable, a member of
#  two enums inside a module, `[...xs]` that was xs itself, a builtin after `|>`
#  and the \r that is_space forgot.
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
            _s.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
BURNOUT = os.path.dirname(HERE)
ROOT = os.path.dirname(BURNOUT)
CRYOC = os.path.join(BURNOUT, 'cryoc.py')
VM = os.path.join(ROOT, 'build', 'pyrovm.exe' if sys.platform == 'win32' else 'pyrovm')
sys.path.insert(0, os.path.join(ROOT, 'cryo'))
sys.path.insert(0, HERE)

from scope_programs import (                                            # noqa: E402
    MOD, ACROSS, ACROSS_OUT, HIDING, HIDING_OUT, PLAIN, PLAIN_OUT)

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


# needs of each backend, and the extension its output takes
TOOLS = {'pyro': (VM, 'pyro'), 'node': ('node', 'js'), 'python': (sys.executable, 'py'),
         'go': ('go', 'go'), 'c': ('gcc', 'c'), 'cpp': ('g++', 'cpp')}
have = [b for b, (tool, _e) in TOOLS.items() if os.path.isfile(tool) or shutil.which(tool)]
DYNAMIC = ('pyro', 'node', 'python', 'go')
ALL = DYNAMIC + ('cpp',)
EVERY = ALL + ('c',)

CASES = [
    ('blocks, loops, cases, catch, lambda, pattern', HIDING, HIDING_OUT, ALL),
    ('without what c does not have', PLAIN, PLAIN_OUT, EVERY),
    ("a module's own names, block by block", ACROSS, ACROSS_OUT, DYNAMIC),
    ('`[...xs]` is a new array',
     'int[] xs = [1, 2]; int[] ys = [...xs]; ys.push(3); print(len(xs)); print(len(ys));', '2 3', EVERY),
    ('`{...m}` is a new map',
     'map<string,int> m = {"a": 1}; map<string,int> n = {...m}; n["b"] = 2; print(len(m)); print(len(n));',
     '1 2', DYNAMIC),
    ('a builtin written in Cryo after `|>`',
     'print(("42" |> parse_int) ?? 0); print("ab" |> capitalize |> pad_start(5, "."));', '42 ...Ab', DYNAMIC),
    ('filter, map and reduce after `|>`',
     'print([3, 1, 2] |> filter((int x) => x > 1) |> map((int x) => x * 2) |> reduce((int a, int b) => a + b, 0));',
     '10', DYNAMIC),
    ('a lone \\r is a space', 'print(is_space("\\r")); print(is_space(" \\t\\r\\n")); print(is_space("a"));',
     'true true false', DYNAMIC),
    ('a comprehension over two names',
     '''fn show(int[] xs) ={ print(xs); }
print([i * v for (i, v in enumerate([5, 6]))]);
show([i + v for (int i, int v in enumerate([5, 6])) if v > 5]);
map<string,int> m = {"q": 4, "r": 5};
print([v * 2 for (string k, int v in m)]); print({k: v + 1 for (string k, int v in m)});''',
     '[0, 6] [7] [8, 10] {q: 5, r: 6}', ALL),
]

TMP = tempfile.mkdtemp(prefix='cryo_scopes_')


def run(job):
    i, backend, src, level = job
    d = os.path.join(TMP, f'{backend}{i}{level}')
    os.makedirs(d)
    with open(os.path.join(d, 'scope_mod.cryo'), 'w', encoding='utf-8') as f:
        f.write(MOD)
    path = os.path.join(d, 'p.cryo')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(src)
    out = os.path.join(d, 'out.' + TOOLS[backend][1])
    r = subprocess.run([sys.executable, CRYOC, path, '--backend', backend, *level.split(), '--run', '-o', out, '--no-banner'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace',
                       timeout=300, cwd=d, stdin=subprocess.DEVNULL)
    lines = [x for x in r.stdout.split('\n') if x and not x.startswith(('✓', '──', '→', '  '))]
    return ' '.join(lines), r.stdout + r.stderr


try:
    jobs, what = [], []
    for i, (label, src, want, backends) in enumerate(CASES):
        for b in backends:
            if b not in have:
                continue
            # without the optimizer too, where the two backends stand alone
            for level in ('', '--no-opt') if b in ('pyro', 'python') else ('',):
                jobs.append((i, b, src, level))
                what.append((f'{b}{level and " " + level}: {label}', want))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for (label, want), (got, full) in zip(what, pool.map(run, jobs)):
            check(label, got == want, f'want {want}\n       got  {got}\n       {full[-400:] if got != want else ""}')
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
