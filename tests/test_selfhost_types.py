#!/usr/bin/env python3
# ============================================================
#  test_selfhost_types.py — the type checker of the compiler written in Cryo
#  (cryo/selfhost/check.cryo) against the reference's (cryo/typecheck.py).
#
#    1. a program one refuses the other refuses, for the same reason on the same
#       line, and what one accepts the other accepts;
#    2. it knows the signature of every builtin the reference writes in Cryo;
#    3. a bracket without its pair, or an argument without its comma, is refused;
#    4. `check` shows the error where the user wrote it, in the right file.
#
#  A false alarm is worse than a miss: most of the accepted programs are here
#  because a simpler checker would have refused them.
# ============================================================
import json
import os
import re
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
sys.path.insert(0, os.path.join(ROOT, 'cryo'))
sys.path.insert(0, HERE)
CRYOC = os.path.join(BURNOUT, 'cryoc.py')
SELFHOST = os.path.join(ROOT, 'cryo', 'selfhost')
VM = os.path.join(ROOT, 'build', 'pyrovm.exe' if sys.platform == 'win32' else 'pyrovm')

import diagnostics                                                     # noqa: E402
from parser import Parser                                              # noqa: E402
from wave_programs import ACCEPTED, DECL, REFUSED                       # noqa: E402

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


D = '''struct P { int x; string s = "s"; P? prox; }
enum Cor { VERDE, AZUL }
enum R { Ok(int), Err(string) }
fn talvez(int n) -> int? ={ if (n > 0) { return n; } return null; }
fn soma(int a, int b = 2) -> int ={ return a + b; }
'''

# (what it shows, program)
BAD = [
    ('the line of an error far below', '\n\n\nint a = 1;\nstring b = a;'),
    ('an error inside a function, a loop and an if', 'fn f(int[] xs) ={\n  for (int x in xs) {\n    if (x > 1) {\n      string s = x;\n    }\n  }\n}'),
    ('+ of an array and an int', 'int[] xs = [1]; int y = xs + 1;'),
    ('a comparison that is always false', 'print(1 == "a");'),
    ('& of a number', 'number n = 1.5; print(n & 1);'),
    ('an index that is text', 'int[] xs = [1]; print(xs["a"]);'),
    ('a key of another type', 'map<string, int> m = {}; m[1] = 2;'),
    ('a value of another type in a map', 'map<string, int> m = {"a": "b"};'),
    ('an element stored', 'string[] xs = ["a"]; xs[0] = 3;'),
    ('a field stored', 'P p = P { x: 1 }; p.x = "a";'),
    ('a field of a field', 'P p = P { x: 1 }; print(p.prox!.y);'),
    ('a field in a literal', 'P p = P { x: "a" };'),
    ('a compound assignment', 'string s = "a"; s -= 1;'),
    ('a compound assignment to what may be null', 'int? n = talvez(1); n += 1;'),
    ('a null check undone by an assignment', 'int? n = talvez(1); if (n != null) { n = talvez(2); int k = n; }'),
    ('an `or` proves nothing', 'int? n = talvez(1); if (n != null || true) { int k = n; }'),
    ('an argument by name', 'print(soma(b: "x", a: 1));'),
    ('the argument of a call in a string', 'print("${soma(true ? \'x\' : \'y\')}");'),
    ('a return in only one branch', 'fn f(int a) -> int ={ while (a > 0) { return 1; } }'),
    ('a try whose catch goes on', 'fn f() -> int ={ try { return 1; } catch (string e) { } }'),
    ('a switch with a break', 'fn f(int a) -> int ={ switch (a) { case 1: break; default: return 0; } }'),
    ('an `if` value of another type', 'int a = if (true) { "a" } else { "b" };'),
    ('a ternary of another type', 'int a = true ? "a" : "b";'),
    ('a match value of another type', 'fn f(int a) -> string ={ return match a { 1 => "a", 2 => 3, _ => "b" }; }'),
    ('a match that leaves a variant out', 'match Ok(1) { Ok(v) => { print(v); } }'),
    ('a variant with too many names', 'match Ok(1) { Ok(v, w) => { print(v); } Err(e) => { print(e); } }'),
    ('?? on an enum with data', 'R r = Ok(1); print(r ?? 2);'),
    ('the value of a variant', 'match Ok(1) { Ok(v) => { string s = v; } Err(e) => { print(e); } }'),
    ('an argument of a variant', 'R r = Ok("a");'),
    ('the variable of a `for`', 'for (string s in [1, 2]) { print(s); }'),
    ('a range that starts at text', 'for (int i in "a"..3) { print(i); }'),
    ('what `map` gives', 'string[] ys = map([1, 2], (int x) => x + 1);'),
    ('what `filter` gives', 'int[] ys = filter(["a"], (string s) => s == "a");'),
    ('a function where another is wanted', 'fn ap(fn(int)->int f) -> int ={ return f(1); } print(ap((string s) => 1));'),
    ('the argument of a function value', 'fn(int)->int f = (int x) => x; print(f("a"));'),
    ('a pipe', 'string t = 1 |> soma(1);'),
    ('the first argument of a pipe', 'print("s" |> soma(1));'),
    ('a builtin that wants text', 'print(parse_int(3));'),
    ('a builtin that may give null', 'int x = parse_int("3");'),
    ('destructuring a struct', 'P p = P { x: 1 }; {string x} = p;'),
    ('destructuring an array', 'int[] xs = [1, 2]; [string a, int b] = xs;'),
    ('a map comprehension of a map', 'map<int, int> k = { k: v for (k, v in pairs({"a": 1})) };'),
    ('an array comprehension', 'string[] ys = [x * 2 for x in [1, 2]];'),
    ('an array of functions', 'fn d(string s) -> int ={ return 1; } (fn(int)->int)[] fs = [d];'),
    ('decimal is an int', 'decimal d = "a";'),
    ('text between single quotes', "int a = 'x';"),
    ('a test function', 'test fn t() ={ int a = "x"; }'),
    ('an unknown type in a parameter', 'fn f(Pp p) ={ }'),
    ('an unknown field, and the closest', 'P p = P { x: 1 }; print(p.proz);'),
    ('var keeps the type of its value', 'var a = 1; a = "x";'),
]

GOOD = [
    ('null checks: &&, else, not, early exits, loops', '''int? n = talvez(1); if (n != null && n > 0) { int k = n; }
if (n == null) { print("nada"); } else { int k = n; print(k); }
if (!(n == null)) { int k = n; print(k); }
fn f(int? a) -> int ={ if (a == null || a < 0) { return 0; } return a; }
fn g(int[] xs) -> int ={ int t = 0; for (int i in xs) { int? x = talvez(i); if (x == null) { continue; } t += x; } return t; }
int z = n == null ? 0 : n; print(f(z) + g([1, 0]));'''),
    ('a null check at module level reaches the next statements', 'int? n = talvez(1); if (n == null) { throw("x"); } int k = n; print(k);'),
    ('an optional that was just given a value', 'int? i = 10; int j = i; print(j);'),
    ('a compound assignment after a null check', 'int? n = talvez(1); if (n != null) { n += 1; print(n); }'),
    ('a null check of a field', 'P p = P { x: 1 }; if (p.prox != null) { print(p.prox.x); }'),
    ('`while` until it is null', 'P? p = P { x: 1 }; while (p != null) { print(p.x); p = p.prox; }'),
    ('an empty case goes on to the next', 'fn f(int a) -> int ={ switch (a) { case 1: case 2: return 1; default: return 0; } } print(f(1));'),
    ('a try that ends either way', 'fn f() -> int ={ try { return 1; } catch (string e) { return 2; } } print(f());'),
    ('a match that ends in every arm', 'fn f(R r) -> int ={ match r { Ok(v) => { return v; } Err(e) => { throw(e); } } } print(f(Ok(1)));'),
    ('a switch over every value, a return after it', 'fn f(Cor c) -> int ={ switch (c) { case VERDE: return 1; default: throw("x"); } } print(f(AZUL));'),
    ('an enum is an int, both ways', 'Cor c = AZUL; int i = c; c = 0; print(c == VERDE); print(c + i);'),
    ('ints in arrays of number', 'number[] a = [1, 2.5]; number[] b = [1, 2]; a.push(3); map<string, number> m = {"a": 1}; print(a); print(b); print(m);'),
    ('a map literal where a struct goes', 'P p = {"x": 1}; print(p.x);'),
    ('any on either side', 'any a = 1; int b = a; string c = a; map<string, any> m = {"a": 1, "b": "c"}; int d = m["a"]; print(b); print(d); print(c);'),
    ('json', 'map<string, any> m = json_decode("{}"); any[] xs = []; xs.push(m); print(len(xs)); P p = json_decode("{\\"x\\": 1}") as P; print(p.x);'),
    ('lambdas, taken and returned', 'fn mk(int n) -> fn(int)->int ={ return (int x) => x + n; } fn(int)->int f = mk(1); print(f(2)); print(map([1], (int x) => x * 2)); print(reduce([1, 2], (int a, int b) => a + b, 0));'),
    ('pipes', 'print(1 |> soma(2) |> to_string); string s = " a " |> trim |> upper; print(s);'),
    ('a variable named like the one of a comprehension', 'map<string, int> k = { k: v * 2 for (k, v in pairs({"a": 1})) }; int[] x = [x for x in [1]]; print(k["a"]); print(x);'),
    ('two names over pairs and enumerate', 'for (k, v in pairs({"a": 1})) { string s = k; int n = v; print(s + "${n}"); } for (i, s in enumerate(["a"])) { int n = i; string t = s; print(t); }'),
    ('destructuring', 'P p = P { x: 1 }; {int x, string s: nome} = p; [int a, ...int[] resto] = [1, 2, 3]; print(x + a + len(resto)); print(nome);'),
    ('a name bound by a match', 'fn f(int a) -> string ={ return match a { -1 => "m", n if n < 0 => to_string(n), 1 | 2 => "p", _ => "z" }; } print(f(-3));'),
    ('a match with null in an arm', 'fn f(int a) -> string? ={ return match a { 1 => "a", 2 => null, _ => "b" }; } print(f(1));'),
    ('a match on numbers', 'fn f(int a) -> number ={ return match a { 1 => 2, _ => 1.5 }; } print(f(1));'),
    ('code of another language', 'import >python<\nint n = 1;\n>python(\nprint(n == "a")\n)<n = n>\nstring s = "a"; print(s);'),
    ('generic functions and structs', 'fn id<T>(T x) -> T ={ return x; } struct Par<A, B> { A a; B b; } Par<int, string> p = new Par<int, string> { a: 1, b: "x" }; int k = id<int>(3); print(k); print(p.b);'),
    ('a trait and its impl', 'trait Area { fn area() -> int; } impl Area for P { fn area() -> int ={ return this.x * 2; } } P p = P { x: 2 }; print(p.area());'),
    ('declared after its use', 'fn f() -> int ={ return g(1); } fn g(int a) -> int ={ return a + total; } int total = 3; print(f());'),
    ('decimal', 'decimal d = 5; int i = d; decimal? n = null; print(d + i); print(n ?? 1);'),
    ('a parameter that hides a variable of another type', 'string a = "x"; fn f(int a) -> int ={ return a + 1; } print(f(1)); print(a + "y");'),
    ('blocks reuse a name', 'for (int i in 0..2) { int t = i; print(t); } for (int i in 0..2) { string t = "a"; print(t); }'),
    ('concatenating anything with text', 'print("a" + 1); print(1 + "a"); print("a" + true); string s = "n" + 1.5; print(s);'),
    ('threads and futures', 'fn t(int n) -> int ={ return n * n; } future<int> f = spawn t(3); int r = await f; print(r);'),
    ('division gives what the reference says', 'int a = 7 / 2; number b = 7 / 2.0; print(a); print(b);'),
]

# Wrong programs that the reference lets through: it reads a default only where a
# call leaves the argument out, and does not type two names over `pairs`.
STRICTER = [
    ('a default of another type', 'fn f(int a = "x") ={ }', "cannot default 'a', which is int, to string"),
    ('two names over a map', 'map<string, int> m = {"a": 1}; for (k, v in pairs(m)) { string t = v; }',
     "cannot initialise 't', which is string, with int"),
]

# Text that is not a program. Each compiler says it in its own words; the last
# column is the line this one gives.
SYNTAX = [
    ('a brace never closed', 'fn f() ={\n  if (true) {\n    print(1);\n}', "'{' is never closed", 1),
    ('a parenthesis never closed', 'int a = 1;\nint x = (a + 2;\nprint(x);', "'(' is never closed", 2),
    ('a bracket closed by another', 'int[] a = [1,\n 2);', "the '[' of line 1 is still open", 2),
    ('one closed too many', 'print(1);\n}', "Unexpected token RBRACE ('}')", 2),
    ('two arguments and no comma', '\nprint(1 2);', "expected ',' or ')' between call arguments, got INT_LIT ('2')", 2),
]

TMP = tempfile.mkdtemp(prefix='cryo_shtypes_')


def sh(cmd, timeout=300):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=timeout, cwd=TMP, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.replace('\r\n', '\n'), r.stderr


def put(name, text):
    path = os.path.join(TMP, name)
    # the lists the driver splits on "\n" keep it on Windows too
    with open(path, 'w', encoding='utf-8', newline='\n' if name.endswith('.txt') else None) as f:
        f.write(text)
    return path


def tool(name, source=None):
    src = os.path.join(SELFHOST, name + '.cryo')
    if source is not None:
        with open(src, 'w', encoding='utf-8') as f:
            f.write(source)
    out = os.path.join(TMP, name + '.pyro')
    try:
        rc, so, se = sh([sys.executable, CRYOC, src, '--backend', 'pyro', '-o', out, '--no-banner'])
    finally:
        if source is not None:
            os.remove(src)
    check(f"{name}.cryo compiles", rc == 0 and os.path.isfile(out), (so + se)[-600:])
    return out


# Every program in one run: starting the VM is what costs.
VERDICTS = r'''import "codegen.cryo"
fn one(string src) -> void ={
    string[] tt = [];
    string[] tv = [];
    string[] errs = [];
    try { frontEnd(src, tt, tv, errs); } catch (any e) { print("ERR crash " + to_string(e)); }
    int i = 0;
    while (i < len(errs)) { print("ERR " + replace(errs[i], "\n", " ")); i = i + 1; }
}
string[] ps = split(read_file(args()[0]), "\n====\n");
int i = 0;
while (i < len(ps)) { print("PROGRAM"); one(ps[i]); i = i + 1; }
string[] names = split(read_file(args()[1]), "\n");
i = 0;
while (i < len(names)) { print("SIG " + names[i] + " " + helperSig(names[i])); i = i + 1; }
'''


def plain(msg):
    """The claim of a message, without the advice after it."""
    msg = re.sub(r'^(\[\w+ Error\] )?(Line \d+: )?', '', msg)
    return re.split(r' — |\. \'\?\?\'', msg)[0].strip()


def reference(src):
    """[(line, message)] of the reference's front end."""
    return [(f['line'], plain(f['message'])) for f in diagnostics.collect_diagnostics(src)]


def helper_signature(source):
    """`fn name(T a, U b) -> R ={ …` as the type fn(T,U)->R."""
    depth, start, params, i = 0, source.index('(') + 1, [], source.index('(')
    while True:
        c = source[i]
        if c in '(<[':
            depth += 1
        elif c in ')]' or (c == '>' and source[i - 1] != '-'):
            depth -= 1
        if (c == ',' and depth == 1) or depth == 0:
            if source[start:i].strip():
                params.append(source[start:i].strip().rsplit(' ', 1)[0])
            start = i + 1
            if depth == 0:
                break
        i += 1
    ret = re.match(r'\s*->(.*?)=\s*\{', source[i + 1:], re.S)
    return re.sub(r'\s', '', f"fn({','.join(params)})->{ret.group(1) if ret else 'void'}")


try:
    if not os.path.isfile(VM):
        print(f"SKIP: no Pyro VM at {VM}")
        sys.exit(0)

    bad = [(l, D + s) for l, s in BAD] + [(l, DECL + s) for l, s, _n in REFUSED]
    good = [(l, D + s) for l, s in GOOD] + [(l, DECL + s) for l, s in ACCEPTED]
    more = [(l, D + s) for l, s, _w in STRICTER] + [(c[0], c[1]) for c in SYNTAX]
    names = sorted(Parser._STR_HELPERS)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(tool, '_types_verdicts', VERDICTS)
        b = pool.submit(tool, 'pyroc')
        DRIVER, PYROC = a.result(), b.result()
    rc, so, se = sh([VM, DRIVER, put('programs.txt', '\n====\n'.join(s for _l, s in bad + good + more)),
                     put('names.txt', '\n'.join(names))])
    check("the checker went through every program", rc == 0, se[-400:])
    parts = so.split('PROGRAM\n')[1:]
    verdicts = [[x[4:] for x in p.split('\n') if x.startswith('ERR ')] for p in parts]
    verdicts += [['(nothing came)']] * (len(bad) + len(good) + len(more) - len(verdicts))

    print("\n-- refused by both, for the same reason, on the same line")
    for (label, src), got in zip(bad, verdicts):
        want = reference(src)
        same = bool(want) and bool(got) and plain(got[0]) == want[0][1]
        at = re.match(r'Line (\d+): ', got[0]) if got else None
        same = same and (at is None or int(at.group(1)) == want[0][0])
        check(label, same, f"reference {want}\n       self-host {got}")

    print("\n-- accepted by both")
    for (label, src), got in zip(good, verdicts[len(bad):]):
        want = reference(src)
        check(label, not want and not got, f"reference {want}\n       self-host {got}")

    print("\n-- refused by this one alone")
    for (label, _s, needle), got in zip(STRICTER, verdicts[len(bad) + len(good):]):
        check(label, len(got) == 1 and needle in got[0], str(got))

    for (label, src, needle, line), got in zip(SYNTAX, verdicts[len(bad) + len(good) + len(STRICTER):]):
        check(label, bool(reference(src)) and len(got) == 1 and needle in got[0]
              and got[0].startswith(f'Line {line}: '), str(got))

    print("\n-- the builtins written in Cryo")
    sigs = dict(x[4:].split(' ', 1) for x in so.split('\n') if x.startswith('SIG '))
    wrong = {}
    for n in names:
        want = helper_signature(Parser._STR_HELPERS[n][2])
        if sigs.get(n, '').replace(' ', '') != want:
            wrong[n] = (want, sigs.get(n))
    check(f"helperSig agrees with the reference on all {len(names)}", not wrong,
          str(dict(list(wrong.items())[:5])))

    print("\n-- `check` shows where")
    put('m.cryo', 'fn dobro(int a) -> int ={\n    return a * 2;\n}\nfn ruim(int a) -> string ={\n\treturn a;\n}\n')
    put('vazio.cryo', '')
    main = put('a.cryo', '// dobro\nimport "vazio.cryo";\nimport "m.cryo"; import "m.cryo";\n'
                         'struct P { int alfa; }\nstring s = "a";\n  print(dobro(s));\n'
                         'P p = P { alfa: 1 };\nprint(p.alfo);\nint? q = null;\nint r = q;\n'
                         'Pp z = p;\nprnt(1);\n')
    rc, so, _se = sh([VM, PYROC, 'check', main, '--json'])
    found = [(os.path.basename(d['file']), d['line'], d['column'], d['code'], d['suggestion'])
             for d in json.loads(so.strip().split('\n')[0])['diagnostics']]
    want = [('m.cryo', 5, 2, 'CRY-E0210', ''),
            ('a.cryo', 6, 9, 'CRY-E0210', ''),
            ('a.cryo', 8, 9, 'CRY-E0104', 'alfa'),
            ('a.cryo', 10, 5, 'CRY-E0211', ''),
            ('a.cryo', 11, 1, 'CRY-E0212', 'P'),
            ('a.cryo', 12, 1, 'CRY-E0102', 'print')]
    check("the file, line, column and code of each", rc != 0 and found == want, f"got {found}")
    rc, so, _se = sh([VM, PYROC, 'check', main])
    check("the line itself, marked, with what to do",
          '   5 | \treturn a;\n     | \t^^^^^^^^^\n  help: convert it with to_string(…)' in so, so[:400])
    for code in ('CRY-E0100', 'CRY-E0206', 'CRY-E0210', 'CRY-E0211', 'CRY-E0212', 'CRY-E0213'):
        _rc, so, _se = sh([VM, PYROC, 'explain', code])
        check(f"explain {code}", f'[{code}]' in so and 'Fixed' in so, so[:200])
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
