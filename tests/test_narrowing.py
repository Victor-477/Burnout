#!/usr/bin/env python3
# ============================================================
#  test_narrowing.py — an optional whose null was tested is its value, on every
#  backend: `if (x != null) { print(x * 2); }`.
#
#  The checker accepts it, and go, c and c++ hold an `int?` as a pointer: the
#  program did not build there, nor did `f(3)` for an `int?` parameter in two of
#  them. typecheck.unwrap_narrowed() writes the `x!` that the test implies.
#
#  With it, what gave a wrong answer in silence: `x == y` compared addresses, and
#  `c ? 5 : null` was 0 in c. And what must keep working: a variable that is null
#  AGAIN after the test prints null, it does not stop the program.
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
    ('a variable',
     '''int? x = 5;
if (x != null) { print(x * 2); int y = x; print(y); }''',
     '10 5', EVERY),
    ('an early return',
     '''fn f(int? n) -> int ={ if (n == null) { return -1; } return n + 1; }
print(f(3)); print(f(null));''',
     '4 -1', EVERY),
    ('`&&` in a string? parameter',
     '''fn g(string? s) -> string ={ if (s != null && len(s) > 1) { return s + "!"; } return "none"; }
print(g("ab")); print(g("a")); print(g(null));''',
     'ab! none none', EVERY),
    ('a struct, and a field',
     '''struct P { int a; string? n; }
fn h(P? p) -> int ={ if (p == null) { return 0; } return p.a; }
P q = P { a: 4, n: "x" };
print(h(q)); print(h(null)); string? n = q.n; if (n != null) { print(upper(n)); }''',
     '4 0 X', EVERY),
    ('loops, a number, a bool, `??`',
     '''fn find2(int[] xs, int k) -> int? ={ for (int x in xs) { if (x == k) { return x; } } return null;
}
int? r = find2([1, 2, 3], 2);
if (r == null) { print("no"); } else { print(r + 10); }
while (r != null) { print(r); r = null; }
number? d = 1.5; if (d != null) { number z = d / 2; print(z); }
bool? b = true; if (b != null && b) { print("yes"); }
int t = r ?? 7; print(t);''',
     '12 2 0.75 yes 7', EVERY),
    ('`+=`, `++`, and `==`, `??`, `!` on a tested one',
     '''int? x = null; x = 4; if (x != null) { x = x + 1; print(x); print("v ${x}"); x++; print(x); }
int? y = x; print(y == null); print(y ?? 0); print(x! + 1);
map<string,int> m = {"a": 1}; int[] xs = [1]; int? w = 3; if (w != null) { xs.push(w);
m["b"] = w; print(xs); print(m["b"]); print(xs[0] + w); }''',
     '5 v 5 6 false 6 7 [1, 3] 3 4', EVERY),
    ('elements of an (int?)[], an int[]?, a map?',
     '''struct P { int a; string? n; int? k; }
fn h(P? p) -> int ={ if (p == null) { return 0; } return p.a; }
P q = P { a: 4, n: "x", k: null };
print(h(q)); print(h(null)); string? n = q.n; if (n != null) { print(upper(n)); }
if (q.n != null) { print(upper(q.n)); print(len(q.n)); }
q.k = 5; if (q.k != null) { print(q.k + 1); } q.n = null; print(q.n == null);
(int?)[] os = [1, null, 3]; int s = 0; for (int? o in os) { if (o != null) { s += o; } }
print(s);
int[]? xs = [1, 2]; if (xs != null) { print(len(xs)); print(xs[0]); for (int x in xs) { print(x);
} }
map<string,int>? m = {"a": 1}; if (m != null) { print(m["a"]); }''',
     '4 0 X X 1 6 true 4 2 1 1 2 1', EVERY),
    ('an (int?)[] and what is pushed to it',
     '''(int?)[] os = [1, null, 3]; int s = 0; for (int? o in os) { if (o != null) { s += o; } }
print(s); int? k = os[0]; if (k != null) { print(k + 1); } os.push(7); os.push(null);
print(len(os));''',
     '4 2 5', EVERY),
    ('an int[]? changed after the test',
     '''int[]? xs = [1, 2]; if (xs != null) { print(len(xs)); print(xs[0]); xs.push(9);
for (int x in xs) { print(x); } } map<string,int>? m = {"a": 1}; if (m != null) { print(m["a"]);
m["b"] = 2; print(len(m)); } int[]? no = null; print(no == null);
fn f(int[]? v) -> int ={ if (v == null) { return 0; } return len(v); } print(f([1,2,3]));
print(f(null)); print(f(xs));''',
     '2 1 1 2 9 1 2 true 3 0 3', EVERY),
    ('a list of nodes',
     '''struct No { int v; No? prox; } fn soma(No? n) -> int ={ if (n == null) { return 0; }
return n.v + soma(n.prox); } No a = No { v: 1, prox: null }; No b = No { v: 2, prox: a };
print(soma(b)); No? c = b; int t = 0; while (c != null) { t += c.v; c = c.prox; } print(t);
if (b.prox != null) { b.prox.v = 10; } print(a.v); print(c == null);''',
     '3 3 10 true', EVERY),
    ('a maximum so far, a switch',
     '''fn maior(int[] xs) -> int? ={ int? m = null; for (int x in xs) { if (m == null || x > m) { m = x;
} } return m; } print(maior([3, 9, 2]) ?? 0); print(maior([]) == null); int? q = maior([4]);
print(q == null ? "vazio" : "tem ${q}"); if (q != null) { switch (q) { case 4: print("quatro");
break; default: print("outro"); } }''',
     '9 true tem 4 quatro', EVERY),
    ('a variable of the module',
     '''int? conta = null; fn inc() -> int ={ if (conta == null) { conta = 1; return 1; }
conta = conta + 1; return conta; } print(inc()); print(inc()); print(inc());
fn zera() ={ conta = null; } conta = 8; zera(); print(conta);''',
     '1 2 3 null', EVERY),
    ('a string?',
     '''fn j(string? a, string? b) -> string ={ if (a == null && b == null) { return "nada"; }
if (a == null) { return b!; } if (b == null) { return a; } return a + "-" + b; }
print(j("x", "y")); print(j(null, "y")); print(j("x", null)); print(j(null, null));
string? w = "abc"; if (w != null) { print(w[1]); print(w < "abd"); print(contains(w, "b"));
print(w.length); print(w == "abc" && len(w) > 2); }''',
     'x-y y x nada b true true 3 true', EVERY),
    ('int? where a number goes, an index, a bound',
     '''number? d = 2; int? i = 2; print(d == i); number x = 2.5; if (d != null) { x = d; x += d * 2; }
print(x); if (i != null) { x = i; number[] ns = [1.5]; ns.push(i); print(ns); print(x / i);
int[] a = [1, 2, 3]; print(a[i]); a[i] = i; print(a); for (int z = 0; z < i; z++) { print(z); }
print(-i); print(max(i, 1)); print(abs(i)); }''',
     'true 6 [1.5, 2] 1 3 [1, 2, 2] 0 1 -2 2 2', EVERY),
    ('inside a lambda and a comprehension',
     '''fn ap(fn(int)->int f, int? v) -> int ={ if (v == null) { return 0; } return f(v); }
print(ap((int k) => k * 3, 4)); int? base = 2;
if (base != null) { fn(int)->int g = (int k) => k + base; print(g(5)); } int[] ys = [1, 2];
if (base != null) { print([y * base for (int y in ys)]); }''',
     '12 7 [2, 4]', ALL),
    ('the values of a map, the fields in an array',
     '''map<string,int?> m = {"a": 1, "b": null}; m["c"] = 3; m["d"] = null; int? c = m["c"];
if (c != null) { print(c * 2); } int? d = m["d"]; print(d == null); print(m["a"] == 1);
struct S { int? a; string? t; } S[] ss = [S { a: 1, t: null }];
for (S s in ss) { if (s.a != null && s.t == null) { print(s.a + 1); } s.a = 5; s.t = "k"; }
if (ss[0].a != null) { print(ss[0].a); } S z = ss[0]; if (z.t != null) { print("t=" + z.t);
print("${z.a}"); }''',
     '6 true true 2 5 t=k 5', ALL),
    ('throw, assert and try',
     '''map<string,int[]> m = {"a": [1, 2]}; print(m["a"]); map<string,number> k = {"x": 1}; print(k);
fn lim(int? n) -> string ={ if (n == null) { throw("sem n"); } int d = n - 1; assert(n > 0);
try { if (n > 5) { throw("grande"); } } catch (string e) { return e; } return "ok ${d}"; }
print(lim(3)); print(lim(9)); try { print(lim(null)); } catch (string e) { print(e); }''',
     '[1, 2] {x: 1} ok 2 grande sem n', ALL),
    ('a field of a field',
     '''enum Forma { Circ(number), Nada } struct Caixa { int? n; Caixa? dentro; }
fn prof(Caixa? c) -> int ={ int p = 0; Caixa? a = c; while (a != null) { p++; a = a.dentro; }
return p; } Caixa x = Caixa { n: 1, dentro: Caixa { n: null, dentro: null } }; print(prof(x));
print(prof(null)); if (x.dentro != null && x.dentro.n == null) { print("vazia"); x.dentro.n = 7;
} Caixa? y = x.dentro; if (y != null) { int? w = y.n; print(w);
if (y.n != null) { print(y.n * 2); } } print(x.dentro == null); Caixa? r = null;
Caixa s = r ?? x; print(s.n);''',
     '2 0 vazia 7 14 false 1', ALL),
    ('an enum',
     '''pub enum Cor { AZUL, VERDE } fn c(Cor? q) -> int ={ if (q == null) { return -1; }
if (q == VERDE) { return 2; } return 1; } print(c(AZUL)); print(c(VERDE)); print(c(null));''',
     '1 2 -1', EVERY),
    ('`c ? 5 : null`',
     '''fn t(bool ok) -> int? ={ return ok ? 5 : null; } int? a = t(true); print(a); print(t(false));
int? b = a != null ? a : 1; print(b); int? cc = a; if (cc != null && a != null) { print(cc + a);
} int x = a!; print(x + a!); if (!(a == null)) { print(a - 1); }
if (a == null || a < 3) { print("p"); } else { print(a * a); }''',
     '5 null 5 10 10 4 25', EVERY),
    ('a mix',
     '''fn w(string? s, int? d) -> string ={ string r = "-"; if (s != null) { r = s; }
if (d != null) { r = r + to_string(d); } return r; }
print(w("a", 1)); print(w(null, 2)); print(w("b", null));
int? x = 3; int y = x != null ? x * 2 : 0; print(y); print((x ?? 1) + 1); print(x == 3); 
if (x == null) { print("null"); } else { print("got ${x}"); }
fn v(int? n) -> int ={ int? k = n; while (k != null && k > 0) { k = k - 1; }
if (k == null) { return -1; } return k; } print(v(3)); print(v(null));
fn z(int? n) -> int? ={ if (n == null) { return null; } return n; } print(z(4) ?? 0);
print(z(null) == null);
number? f = 2.5; if (f != null) { f += 1; print(f); } bool? b = false;
if (b != null) { if (!b) { print("nao"); } }
int? g = parse_int("12"); if (g != null) { print(g + 1); }''',
     'a1 -2 b 6 4 true got 3 0 -1 4 true 3.5 nao 13', EVERY),
    ('printing one',
     '''fn f(int? x, string? s, bool? b, number? d) ={ print(x); print(s); print(b); print(d); }
f(1, "a", true, 2.5); f(null, null, null, null);''',
     '1 a true 2.5 null null null null', EVERY),
    ('joining one to a string',
     '''fn f(int? x, string? s, bool? b) ={ print("v ${x} ${s} ${b}"); print("a" + s); print(s + "b");
print("n" + x); print(to_string(x)); print(to_string(s)); } f(1, "a", true); f(null, null, null);''',
     'v 1 a true aa ab n1 1 a v null null null anull nullb nnull null null', EVERY),
    ('`x == 3`',
     '''fn f(int? x, string? s) ={ print(x == 3); print(x != 3); print(s == "a"); print(3 == x);
print("a" != s); } f(3, "a"); f(4, "b"); f(null, null);''',
     'true false true true false false true false false true false true false false true', EVERY),
    ('`x == y`',
     '''fn f(int? x, int? y, string? s, string? t) ={ print(x == y); print(x != y); print(s == t);
print(s != t); } f(3, 3, "a", "a"); f(4, null, "b", null); f(null, null, null, null);
f(null, 1, null, "a"); f(1, 2, "a", "b");''',
     'true false true false false true false true true false true false false true false true false true false true', EVERY),
    ('null again after the test',
     '''int? x = 5; if (len("a") == 1) { x = null; } int? y = x; print(y == null); print(x); int? z = 3;
for (int i = 0; i < 2; i++) { print(z); z = null; } print("${z}");
fn id(int? k) -> int? ={ return k; } int? q = 4; if (y == null) { q = null; }
print(id(q) == null); print(q == 4);''',
     'true null 3 null null true false', EVERY),
]

TMP = tempfile.mkdtemp(prefix='cryo_narrow_')


def run(job):
    i, backend, src, level = job
    d = os.path.join(TMP, f'{backend}{i}{level}')
    os.makedirs(d)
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
