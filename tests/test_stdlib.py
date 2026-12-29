#!/usr/bin/env python3
# ============================================================
#  test_stdlib.py — `import "@std/..."` and the library itself
#
#    * RESOLUTION: @std needs no cryo.toml, cannot be replaced by
#      a dependency called `std`, and is not a way to read files.
#    * THE LIBRARY: Cryo/lib/tests/*.cryo, the same suites on
#      pyro, go, node and python. The library is plain Cryo, so a
#      difference between two backends is a compiler bug.
#    * WHAT WRITING IT FOUND: generics inside try/switch/assert,
#      `fn(T)->U` in a template, keys() order on python, string
#      ordering on c and c#, for-each over a temporary on c++, a
#      BOM in a Go literal. Each is pinned by comparing backends
#      against the Pyro VM.
#
#  The backends run in parallel: they share nothing but the VM
#  binary, which is built once before they start.
# ============================================================
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CRYOC = os.path.join(os.path.dirname(HERE), 'cryoc.py')
FRONT = next(p for p in (os.path.join(ROOT, 'Cryo'), os.path.join(ROOT, 'cryo'))
             if os.path.isfile(os.path.join(p, 'packages.py')))
sys.path.insert(0, FRONT)
import packages                                          # noqa: E402

TOOL = {'pyro': 'go', 'go': 'go', 'node': 'node', 'python': sys.executable,
        'c': 'gcc', 'cpp': 'g++', 'csharp': 'dotnet'}
EXT = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py',
       'c': '.c', 'cpp': '.cpp', 'csharp': '.cs'}
_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


def cryoc(args, cwd):
    r = subprocess.run([sys.executable, CRYOC] + args, cwd=cwd, timeout=600,
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout, r.stderr


def run(work, name, src, backend):
    """The program's own output lines, or the tail of what went wrong."""
    d = os.path.join(work, f"{name}_{backend}")       # own directory: go and
    os.makedirs(d, exist_ok=True)                     # dotnet glob their cwd
    path = os.path.join(d, name + '.cryo')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(src)
    _rc, out, err = cryoc([path, '--backend', backend, '--run', '--no-banner', '--no-cache',
                           '-o', os.path.join(d, 'out' + EXT[backend])], d)
    lines = out.replace('\r\n', '\n').split('\n')
    for i, ln in enumerate(lines):
        if ln.startswith('── Running'):
            return [x for x in lines[i + 1:] if x.strip()]
    return ['<did not run>', (out + err)[-500:]]


# backends, program. Expected output is written out, not taken from pyro, so a
# defect shared by every engine still fails.
CASES = {
    'generics': (('pyro', 'go', 'node', 'python'), '''
fn id<T>(T x) -> T ={ return x; }
fn each<T,U>(T[] xs, fn(T)->U f) -> U[] ={ U[] out = []; for (T x in xs) { out.push(f(x)); } return out; }
fn nest<T>(map<string,map<string,T>> m) -> T ={ return m["a"]["b"]; }
try { print(id<int>(3)); } catch (string e) { print(e); }
switch (id<int>(1)) { case 1: print("one"); break; default: print("no"); }
assert(id<int>(3) == 3, "x");
print(join(each<int,string>([1, 2], (int v) => "n" + to_string(v)), ","));
map<string,map<string,int>> m = {};
map<string,int> inner = {"b": 7};
m["a"] = inner;
print(nest<int>(m));
''', ['3', 'one', 'n1,n2', '7']),
    'key_order': (('pyro', 'go', 'node', 'python'),
                  'map<string,int> m = {"b": 1, "a": 2}; m["C"] = 3; print(join(keys(m), ","));\n',
                  ['C,a,b']),
    'string_order': (('pyro', 'go', 'node', 'python', 'c', 'cpp', 'csharp'), '''
fn between(string c, string lo, string hi) -> bool ={ return c >= lo && c <= hi; }
print(between(substr("xmx", 1, 1), "a", "z"));
print(between(substr("xMx", 1, 1), "a", "z"));
print(substr("abc", 0, 2) < substr("abd", 0, 3));
''', ['true', 'false', 'true']),
    'foreach_temporary': (('pyro', 'go', 'node', 'python', 'c', 'cpp', 'csharp'), '''
fn strip(string s) -> string ={
    string r = s;
    for (string p in split("./-", "")) { r = replace(r, p, ""); }
    return r;
}
print(strip("1.2/3-4"));
for (string p in split("a,b,c", ",")) { if (p == "b") { continue; } print(p); }
''', ['1234', 'a', 'c']),
    'bool_array': (('pyro', 'go', 'cpp', 'csharp'), '''
bool[] b = [true, false];
b[1] = true;
b.push(false);
print(b[1]);
print(b[2]);
for (string c in "ação") { print(c); }
''', ['true', 'false', 'a', 'ç', 'ã', 'o']),
    # break leaves the switch, continue belongs to the loop around it
    'switch_jumps': (('pyro', 'go', 'node', 'python', 'c', 'cpp', 'csharp'), '''
fn f(int x) -> string ={
    switch (x) { case 0: case 1: return "low"; case 2: break; default: return "other"; }
    return "after";
}
print(f(1) + f(2) + f(3));
for (int i in 0..5) {
    switch (i) {
        case 0: if (i == 0) { break; } print("never");
        case 1: continue;
        case 2: switch (i) { default: continue; }
        case 3: for (int j in 0..3) { if (j == 1) { break; } print("inner"); }
        default: print("default");
    }
    print("end " + to_string(i));
}
''', ['lowafterother', 'end 0', 'inner', 'end 3', 'default', 'end 4']),
    'bom_literal': (('pyro', 'go', 'node', 'python'),
                    'print(strip_prefix("\ufeffok", "\ufeff"));\n', ['ok']),
    # The modules that need neither callbacks nor JSON run on the native
    # backends too.
    'std_native': (('pyro', 'c', 'cpp', 'csharp'), '''
import "@std/validate.cryo"
import "@std/path.cryo"
import "@std/text.cryo"
print(is_cpf("529.982.247-25"));
print(is_cnpj("12.ABC.345/01DE-35"));
print(is_cpf("529.982.247-26"));
print(path_join("data/tmp", "../app.log"));
print(text_slug("Hello, World 2"));
print(text_distance("kitten", "sitting"));
''', ['true', 'true', 'false', 'data/app.log', 'hello-world-2', '3']),
    'std_namespaced': (('pyro', 'go', 'node'), '''
import "@std/validate.cryo" as v;
import "@std/collections.cryo" as col;
print(v::is_cep("01310-100"));
print(col::arr_find<int>([4, 5], (int x) => x == 5));
''', ['true', '1']),
}


def resolution(work):
    print("\n── resolving @std ──")
    got = packages.resolve_import('@std/csv.cryo', work, None)
    check("resolves with no cryo.toml", got == os.path.join(packages.STD_DIR, 'csv.cryo'), got)

    def refused(label, needle, fn):
        try:
            fn()
            check(label, False, "accepted")
        except packages.PackageError as e:
            check(label, needle in str(e), str(e))

    refused("an unknown module lists the real ones", 'csv.cryo',
            lambda: packages.resolve_import('@std/nope.cryo', work, None))
    refused("a path out of the library is refused", 'escapes',
            lambda: packages.resolve_import('@std/../packages.py', work, None))
    p = os.path.join(work, 'shadow')
    os.makedirs(p, exist_ok=True)
    with open(os.path.join(p, 'cryo.toml'), 'w', encoding='utf-8') as f:
        f.write('[package]\nname = "x"\n\n[dependencies]\nstd = "../evil"\n')
    refused("a dependency called std is refused", 'reserved', lambda: packages.load(p))


def self_hosted(work):
    """The compiler written in Cryo wrote '?' for every non-ASCII character of
    a literal — and it is the one the documentation playground runs."""
    exe = '.exe' if sys.platform == 'win32' else ''
    vm = os.path.join(ROOT, 'build', 'pyrovm' + exe)
    comp = os.path.join(work, 'pyroc.pyro')
    cryoc([os.path.join(FRONT, 'selfhost', 'pyroc.cryo'), '--backend', 'pyro', '-o', comp,
           '--no-banner', '--no-cache'], work)
    src, out = os.path.join(work, 'u.cryo'), os.path.join(work, 'u.pyro')
    with open(src, 'w', encoding='utf-8') as f:
        f.write('print("Olá, ação €😀"); print(len("ação"));\n'
                'map<string,map<string,int>> a = {}; map<string,int> i = {"x": 5};\n'
                'a["k"] = i; print(a["k"]["x"]); int q = 64; print(q >> 2);\n')
    subprocess.run([vm, comp, src, out], capture_output=True, timeout=120)
    r = subprocess.run([vm, out], capture_output=True, text=True, encoding='utf-8', timeout=60)
    return r.stdout.replace('\r\n', '\n').splitlines()


def main():
    print("[stdlib] @std and the library behind it")
    work = tempfile.mkdtemp(prefix='cryo_std_')
    try:
        resolution(work)
        if not shutil.which('go'):
            print("  skip: go not found, so there is no Pyro VM to compare with")
            print(f"\n{_passed} passed, {_failed} failed")
            sys.exit(1 if _failed else 0)
        run(work, 'warm', 'print(1);\n', 'pyro')          # builds the VM once

        jobs = {}
        suites = os.path.join(FRONT, 'lib', 'tests')
        with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
            for be in ('pyro', 'go', 'node', 'python'):
                if shutil.which(TOOL[be]):
                    jobs[('suite', be)] = pool.submit(
                        cryoc, ['test', suites, '--backend', be], work)
                else:
                    print(f"  skip {be}: {TOOL[be]} not found")
            for name, (backends, src, _want) in CASES.items():
                for be in backends:
                    if shutil.which(TOOL[be]):
                        jobs[(name, be)] = pool.submit(run, work, name, src, be)

        got = self_hosted(work)
        check("the self-hosted compiler keeps non-ASCII literals, and `>>` in a type",
              got == ['Olá, ação €😀', '4', '5', '16'], str(got))
        print("\n── the library's own suites ──")
        suites = len([f for f in os.listdir(os.path.join(FRONT, 'lib', 'tests')) if f.endswith('_test.cryo')])
        for (name, be), job in jobs.items():
            if name == 'suite':
                rc, out, err = job.result()
                check(f"{be}: every suite in Cryo/lib/tests passes",
                      rc == 0 and out.count(', 0 failed') == suites, (out + err)[-900:])
        print("\n── what writing it found ──")
        for (name, be), job in jobs.items():
            if name != 'suite':
                got = job.result()
                check(f"{name}: {be}", got == CASES[name][2], '\n       '.join(got[-12:]))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{_passed} passed, {_failed} failed")
    sys.exit(1 if _failed else 0)


if __name__ == '__main__':
    main()
