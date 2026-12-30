#!/usr/bin/env python3
# ============================================================
#  test_selfhost_syntax.py — the syntax of Phase 28 in the compiler written in
#  Cryo: aliases, `var`, named arguments, defaults, `if` as a value, labels,
#  text blocks, `...base`, enum members and reflection.
#
#    1. parser.cryo gives the tree the reference parser gives;
#    2. programs compiled by the self-hosted compiler print what the reference's
#       print, the ones of test_language_wave.py among them;
#    3. what the language does not allow is refused, with the reference's words
#       (test_selfhost_types.py goes through the type rules);
#    4. what this compiler cannot do yet is REFUSED, never built into a
#       different program.
# ============================================================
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

from selfhost_ast import reference_ast                                  # noqa: E402
from scope_programs import MOD, ACROSS, HIDING, PLAIN                      # noqa: E402
from wave_programs import ACCEPTED, DECL, MODULES, REFUSED, RUN         # noqa: E402

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


# A label's flags carry a number, and each parser counts its own way.
SHAPES = [
    ('a type alias, and `type` as a name',
     'type Id = int; type Ops = map<string, int>; type H = fn(int)->int; Id a = 1; Id[] b = [1]; Id? c = null; int type = 1; type = 2;'),
    ('an array of functions', '(fn(int)->int)[] fs = [f, g]; fs[0](3);'),
    ('var and let', 'var x = 1; let s = "a"; for (var i in xs) { print(i); }'),
    ('named arguments', 'soma(b: 1, a: f(2)); soma(1, b: 2);'),
    ('defaults, written in at the call',
     'fn f(int a, int b = 2, string c = "z") -> int ={ return a; } f(1); f(1, 5); f(c: "x", a: 1); print(f(f(1), 3)); x.f(1); f(1, g(1, 2));'),
    ('a default used before it is declared', 'g(); fn g(int[] a = [1, 2]) ={ }'),
    ('`if` as a value', 'int a = if (x > 1) { 1 } else if (x > 0) { 2; } else { 3 }; print(if (b) { "s" } else { "n" });'),
    ('a label', 'fora: for (int i = 0; i < 3; i++) { while (true) { if (i == 1) { continue fora; } break fora; } }'),
    ('labels through a switch, a try and a match',
     'a: while (true) { switch (x) { case 1: break a; default: print(1); } try { b: while (c) { while (d) { continue a; } break b; } } catch (string e) { break a; } match r { Ok(v) => break a; _ => { while (e) { break a; } } } }'),
    ('a label on the loop it leaves', 'z: while (true) { break z; } w: while (true) { continue w; }'),
    ('struct defaults', 'struct S { int a = 1; string b; int[] c = [1, 2]; }'),
    ('a spread', 'S t = S { ...s.a, b: 1 }; S u = new S { ...mk(1), c: [] }; S v = S {};'),
    ('names of a module', 'import "m.cryo" as g; g::Ret r = g::novo(b: 1); g::Ret q = g::Ret { a: g::X }; for (g::Ret k in ks) { }'),
    ('calls on a value', 'xs.push(1); a.b(1).c[0].d(2, 3); f(1)(2); x!; m["a"]!.b;'),
    ('pub, const and do', 'pub const int A = 1; pub fn f() ={ } pub struct S { int a; } do { a = a + 1; } while (a < 3);'),
    ('impl', 'impl T for S { fn m(int a = 1) -> int ={ return this.x; } } impl S { fn n() ={ } }'),
    ('an assignment two levels deep', 'm[a][b] = 1; a.b[0] = 2;'),
    ('an escaped dollar', 'string s = "\\${x} ${y} \\$z";'),
    ('a text block', 'string s = """ a "b" ${c} """;'),
]

# (what it shows, program). The reference's output is the expected one.
PROGRAMS = [
    ('one name, several variables', HIDING),
    ('one name, several variables, without lambdas', PLAIN),
    ("a module's own names, block by block", ACROSS),
    ('the same names in two modules',
     'import "outro.cryo" as g; import "outro2.cryo" as h; fn s() -> int ={ return 3; } print("${g::d()} ${h::d()} ${s()}");'),
    ('a type in parentheses', '''fn f((int?)[] v) -> (int?)[] ={ return v; } struct S { (int?)[] a; }
fn g((fn(int)->int)[] v) -> int ={ return v[0](4); } (int?)[] q; q = f([1, null]); print(q);
if (len(q) > 1) { (string?)[][] w = [["a", null], []]; print(w); } S s = S { a: q }; print(len(s.a));
map<string,(int?)[]> m = {}; m["a"] = [null]; print(m); (fn(int)->int)[] fs = [(int x) => x + 1]; print(fs[0](2) + g(fs));
int soma = 0; for (int? o in q) { if (o != null) { soma += o; } } print(soma);'''),
    ('slices', 'int[] a = [1, 2, 3, 4]; print(a[0..2]); print(a[1..]); print(a[..=2]); print("abcdef"[2..4]); string s = "xyz"; print(s[1..]);'),
    ('spreads', '''int[] a = [1, 2]; int[] b = [0, ...a, 3, ...a]; print(b); int[] c = [...a]; c.push(9); print(a);
map<string,int> m = {"a": 1}; map<string,int> n = {"z": 0, ...m, "b": 2, "a": 5}; print(n); map<string,int> q = {...m}; q["w"] = 1; print(m);'''),
    ('an array with a comma missing', 'print(["a" "b"]);'),
    ('a range as a value', 'int[] r = 0..4; print(r); print(1..=3);'),
    ('pipes', '''fn add(int a, int b = 5) -> int ={ return a + b; }
print(10 |> add() |> add(1) |> add); print(5 |> (int x) => x * x |> add(1)); print("  a " |> trim |> len);
print(("42" |> parse_int) ?? 0); print("ab" |> capitalize |> pad_start(5, "."));
print([3, 1, 2] |> filter((int x) => x > 1) |> map((int x) => x * 2));'''),
    ('comprehensions', '''int k = 10; print([x * 2 for x in [1, 2, 3] if x > 1]); print([x + k for (int x in 0..3)]);
map<string,int> m = {s: len(s) for s in ["a", "bb"]}; print(m); print([i * v for (i, v in enumerate([5, 6]))]);'''),
    ('loops over two names', '''for (i, x in enumerate(["a", "b"])) { print("${i}${x}"); }
map<string,int> m = {"q": 4}; for (string k, int v in m) { print("${k}${v}"); } for (k, v in pairs(m)) { print(k); }
fn f() -> int ={ for (k, v in {"a": 1, "b": 2}) { if (v == 2) { return v; } } return 0; } print(f());'''),
    ('lambdas', '''fn mk(int n) -> fn(int)->fn(int)->int ={ int k = n * 2; return (int x) => (int y) => x + y + k; } print(mk(1)(2)(3));
fn(string)->string h = (string s) => { string t = upper(s); return t + "!"; }; print(h("a"));
struct P { int a; fn(int)->int f; } int w = 3; P p = P { a: 1, f: (int x) => x * w }; print(p.f(5));
int z = 5; fn(int)->int g = (int x) => x + z; z = 7; print(g(1)); const string A = "a" + "b"; fn()->string q = () => A; print(q());'''),
    ('functions that take one', '''int[] xs = [3, 1, 2]; fn dbl(int x) -> int ={ return x * 2; } print(map(xs, dbl));
print(reduce(xs, (int a, int b) => a + b, 0)); print(any(xs, (int x) => x > 2)); print(all(xs, (int x) => x > 2));
print(find_first(xs, (int x) => x < 3)); fn filter(int a) -> int ={ return a; } print(filter(3));'''),
    ('module variables', 'int x = 1; fn f() -> int ={ x += 1; return x; } print(f()); print(x); x++; print(f());'),
    ('statements without their `;`', '''int[] v = [1, 2]
int s = 0
for (int i = 0; i < 2; i++) { s += v[i] }
string t = "a" + to_string(s)
print(t)
fn f() -> int ={ int a = 1
 a += 2
 return a }
print(f())'''),
    ('a guard in parentheses', '''enum R { Ok(int), Err(string) }
fn f(R r) ={ match r { Ok(v) if (v > 1) => print("big"); Ok(v) => print(v); Err(e) => print(e) } } f(Ok(2)); f(Ok(1)); f(Err("x"));'''),
    ('builtins written in Cryo', '''print((parse_int("42") ?? 0) + 1); print(is_digit("4a")); print(title_case("ola mundo")); print(is_space("\\r"));'''),
    ('labels out of a switch, a try with finally and a match', r"""
enum R { Ok(int), Err(string) }
fn f(int n) -> string ={
    string s = "";
    fora: for (int i = 0; i < 5; i++) {
        for (int j in 0..5) {
            switch (j) { case 1: s += "x"; case 3: if (i == n) { break fora; } continue fora; default: s += to_string(j); }
            try { if (i == 1) { continue fora; } } finally { s += "f"; }
            match Ok(j) { Ok(v) => { if (v > 9) { break fora; } } _ => break fora; }
        }
    }
    return s;
}
print(f(2)); print(f(9));
dentro: do { while (true) { break dentro; } } while (true);
int k = 0; w: while (k < 3) { k++; while (true) { continue w; } }
print(k);
"""),
    ('defaults and names, at any depth, evaluated in the order of the parameters', r"""
const int BASE = 10;
fn t(string s) -> string ={ print("-> ${s}"); return s; }
fn f(string a, string b = "b", int n = BASE + 1) -> string ={ return "${a}${b}${n}"; }
fn g(int[] xs = [1, 2], map<string, int> m = {"k": 3}) -> int ={ return len(xs) + m["k"]; }
print(f("a")); print(f(b: t("1"), a: t("2"))); print(f(f("x", n: 1), n: g()));
print("${f(b: to_string(1), a: to_string(g(xs: [])))}"); print(g(m: {"k": 5}));
"""),
    ('a number where a number is declared', r"""
struct P { number x; number y = 2; int z; }
fn meio(number a, number b = 1) -> number ={ return (a + b) / 2; }
fn um() -> number ={ return 1; }
int i = 3; number n = i; print(n / 2); print(meio(i)); print(meio(2, i)); print(um() / 2);
P p = P { x: i }; print(p.x / 2); print(p.y / 4); print(p.z); p.x = 5; print(p.x / 2);
number[] ns = [1, i]; print(ns[0] / 2); ns.push(7); print(ns[2] / 2);
map<string, number> m = {"a": 1}; m["b"] = i; print(m["a"] / 2); print(m["b"] / 2);
number t = i > 2 ? 1 : 2; print(t / 2); number u = if (i > 5) { 1 } else { i }; print(u / 2);
int c = ceil(2.1); print(c); int d = floor(7 / 2.0); print(d / 2); number neg = -1; print(neg / 2);
"""),
    ('aliases of everything', r"""
type Id = int; type Nome = string; type Op = fn(int)->int; type Ops = Op[]; type Mapa = map<Nome, Id[]>;
type Ponto = P; struct P { Id a; Nome b = "p"; Op? f; }
fn dobro(Id x) -> Id ={ return x * 2; }
fn aplica(Op f, Id v) -> Id ={ return f(v); }
Ops fs = [dobro]; print(fs[0](4)); print(aplica(dobro, 5));
Mapa m = {"a": [1, 2]}; print(m["a"][1]); m["a"][1] = 9; print(m["a"][1]);
Ponto p = Ponto { a: 1 }; print(p.b); print(p.f == null); P[] ps = [p]; ps[0].a = 4; print(p.a);
Op g = dobro; print(g(1)); Id? nada = null; print(nada ?? 7); print(join(fields_of(P), "|"));
"""),
    ('text blocks and escapes', r'''
string nome = "Ana";
string s = """
    Oi, "${nome}":
      tudo
    bem? \${x} \\ \t.
    """;
print(s); print(len(s)); print("""uma"""); print("custa \$5 \${n} ${nome}"); print("""
  a

  b""");
'''),
    ('a spread, of a value and of a call', r"""
struct S { int a = 1; string b = "b"; int[] c; S? prox; }
fn mk(int a) -> S ={ print("mk"); return S { a: a }; }
S s = S {}; print(s.a); print(s.b); print(len(s.c)); print(s.prox == null);
S t = S { ...s, b: "t" }; t.a = 5; print(s.a); print(t.b);
S u = S { ...mk(8), b: "u" }; print(u.a); print(u.b); print(S { ...mk(3) }.a);
S v = new S { prox: t }; print(v.prox.b); S w = S { ...v.prox!, a: 0 }; print(w.a); print(w.b);
"""),
    ('a variable declared without a value', r"""
enum E { A, B } struct P { int x; }
int i; number n; string s; bool b; int[] xs; map<string, int> m; E e; P p; int? o;
print(i); print(n); print(s + "."); print(b); print(len(xs)); print(len(m)); print(e == A); print(p == null); print(o == null);
fn f() -> int ={ int[] ys; ys.push(1); return len(ys); } print(f()); print(f());
"""),
    ('var takes the type of its value', r"""
struct P { int x; } fn mk() -> P ={ return P { x: 2 }; }
var a = 1; let b = 2.5; var c = "s"; var p = mk(); var xs = [1, 2]; var m = {"k": 1};
a = a + 1; print(a); print(b); print("${c}!"); p.x = 7; print(p.x); xs.push(3); print(len(xs)); print(m["k"]);
for (var i in xs) { print(i); } for (v in xs) { a += v; } print(a);
any q = mk(); q.x = 4; print(q.x);
"""),
    ('enum members are their numbers', r"""
enum Cor { VERDE, AZUL, ROXO }
enum Forma { Circulo(number), Ponto }
struct Item { Cor cor = AZUL; Forma f; }
fn nome(Cor c) -> string ={ match c { VERDE => { return "v"; } AZUL | ROXO => { return "outra"; } } return ""; }
print(AZUL); print(Cor.ROXO); print(Cor_VERDE); print(AZUL == Cor.AZUL); print(nome(ROXO)); print(nome(VERDE));
map<string, Cor> m = {"a": ROXO}; print(name_of(m["a"])); Item it = Item { f: Ponto }; print(name_of(it.cor)); print(name_of(it.f));
for (Cor c in members_of(Cor)) { print(name_of(c)); }
Cor? lida = parse_enum(Cor, "AZUL"); print(lida == AZUL); print(parse_enum(Cor, "x") == null);
match it.f { Circulo(r) => { print(r); } Ponto => { print("ponto"); } }
Forma[] fs = [Circulo(2), Ponto]; for (Forma f in fs) { match f { Circulo(r) if r > 5 => print("grande"); Circulo(r) => print(r / 4); _ => print("-"); } }
"""),
    ('match on values', r"""
fn f(int n) -> string ={ match n { 1 => { return "um"; } 2 | 3 => { return "dois ou tres"; } -1 => { return "menos"; } _ => { return "?"; } } return ""; }
print(f(1)); print(f(3)); print(f(-1)); print(f(9));
match "b" { "a" => print("A"); "b" => print("B"); _ => print("C"); }
"""),
    ('a variable of the module after a function', r"""
int x = 4; string s = "ab";
fn f(int n, string x) -> int ={ int s = n; try { return s + len(x); } finally { print("fim"); } }
print(x + f(1, "abc")); print(s[0]); for (int i = 0; i < 2; i++) { try { if (i == 0) { continue; } print(i); } finally { print("f"); } }
"""),
    ('names of the module and the same names in a function', r"""
int a = 1; map<string, int> m = {"k": 2};
fn g(int a) -> int ={ int m = a * 2; return m; }
a = a + g(3); m["k"] = 5; print(a); print(m["k"]);
string s = "x"; fn h(int[] s) -> int ={ s[0] = 9; return s[0]; } print(h([1])); print(s);
"""),
    ('a tool and a schema', r"""
schema Pedido { int id; string nome; }
tool fn buscar(int id) -> string ={ return "p${id}"; }
print(buscar(3));
"""),
    ('text that is not ASCII, in and out of strings', r"""
// ação — çãé
string s = "ação"; print(s); print(len(s)); print("${s} ✓"); print(s[1]);
"""),
    ('assignments to an element, at any depth', r"""
struct P { int[] xs; map<string, int[]> m; }
P p = P { xs: [1, 2], m: {"a": [1]} }; int[][] g = [[1], [2, 3]];
p.xs[1] = 5; print(p.xs); g[1][0] = 8; g[1][1] = g[0][0] - 1; print(g); p.m["a"][0] = 3; print(p.m["a"][0]);
int b = 6; b &= 3; print(b); b |= 8; print(b); b <<= 1; print(b); b ^= 1; print(b); b >>= 2; print(b);
"""),
    ('assert, as and do', r"""
assert(1 + 1 == 2, "conta"); any a = 5; int i = a as int; print(i + 1);
do { i--; if (i == 3) { continue; } } while (i > 0); print(i);
map<string, any> m = json_decode("{\"a\": 1}") as map<string, any>; print(m["a"]);
struct C { int id; string? nome; } C c = json_decode("{\"id\": 3}") as C; print(c.id); print(c.nome == null);
try { C d = json_decode("{\"id\": \"3\"}") as C; print("leu"); } catch (string e) { print(e); }
try { C[] d = json_decode("[{}]") as C[]; print("leu"); } catch (string e) { print(e); }
"""),
    ('match as a value', r"""
fn f(int a) -> string ={ return match a { 1 => { print("x"); "a" } 2 => { return "dois"; } _ => { string z = "z"; z + "!" } }; } print(f(1)); print(f(2)); print(f(3));
int x = match 3 { 2 => 5 }; print(x); x = match x + 2 { 1 => 3, 2 => match "a" { "a" => 7, _ => 8 }, _ => 4 }; print(x);
number n = match 1 { 1 => 7, _ => 1.5 }; print(n / 2); any y = match 1 { 1 => 7, _ => "s" }; print(y); int? z = match 1 { 1 => null, _ => 3 }; print(z ?? 9);
int[] v = match 1 { 1 => [e * 2 for e in [1, 2]], _ => [] }; print(v); struct S { int a; int b; } S s = match 2 { 2 => S { a: 3, b: 1 }, _ => S {} }; s = match s.a { 3 => S { ...s, b: 9 }, _ => s }; print(s.b);
for (int i in 0..5) { string t = match i { 1 => { continue; } 3 => { break; } _ => "v${i}" }; print(t); }
int o = match 1 { 1 => { print("oi"); } _ => 2 } print(o); fn vazia(int a) -> void ={ return match a { 1 => print("um"), _ => print("outro") }; print("nunca"); } vazia(1); vazia(2);
int c = 0; fn k() -> int ={ c++; return c; } int r = match k() { 2 => 2, 1 | 3 => 13, _ => 0 }; print(r + c);
fora: for (int i in 0..4) { for (int j in 0..4) { int q = match j { 2 => { continue fora; } _ => i * 10 + j }; print(q); } }"""),
    ('match on an enum, as a value', r"""
enum R { Ok(int), Err(string) } enum C { A, B, D }
fn f(R r) -> int ={ return match r { Ok(v) if v > 9 => 9, Ok(v) => v, Err(e) => throw(e) }; } print(f(Ok(2))); print(f(Ok(20))); try { f(Err("ops")); } catch (string e) { print(e); }
fn g(C c) -> string ={ string s = match c { A | B => "ab", D => "d" }; return s; } print(g(A) + g(B) + g(D)); C k = match 1 { 1 => D, _ => A }; print(name_of(k));
R r = Ok(3); string s = match r { Ok(v) | Err(v) => "v" }; print(s); fn h(C? c) -> int ={ if (c == null) { return 0; } return match c { A => 1, B | D => 2 }; } print(h(null)); print(h(D));"""),
    ('ranges, and names, in a pattern', r"""
fn f(int a) -> int ={ return match a { -5..-1 => 1, 0..=0 => 2, 1..3 | 8 | 9..=10 => 3, n if n > 100 => n, _ => 4 }; } print([f(-5), f(-1), f(0), f(1), f(3), f(8), f(10), f(101), f(50)]);
number q = match 2.5 { 0.5..2.5 => 1, 2.5..3 => 2, _ => 3 }; print(q); match "c" { "a".."d" => print("r"); _ => print("n"); } int? a = null; match a { 1..5 => print("s"); null => print("nulo"); _ => print("n"); }
fn g(int n) -> string ={ return match n { n if n < 0 => "neg", 0 => "zero", _ => "pos" }; } print(g(-1)); print(g(0)); print(g(3)); fn h(int a) -> int ={ int b = 50; return match a { b if b > 100 => 1, 6 => b, _ => 0 }; } print(h(6)); print(h(101));
fn m(int n) -> string ={ return match n + 1 { k if k > 9 => { int k = 9; "a${k}${n}" } 3 => "tres", k => { k = k + 1; "b${k}${n}" } }; } print(m(1)); print(m(2)); print(m(30)); number w = match sqrt(16) { 1 => 1, x => x / 8 }; print(w);"""),
    ('what a match gives, in its block', r"""
int y = 5; if (true) { int y = match y { 5 => 1, _ => 2 }; print(y); } print(y); fn f(int a) -> fn(int)->int ={ int k = match a { 1 => 10, _ => 20 }; return (int y) => y + k; } print(f(1)(2)); print(f(2)(2));
int a = 1; int b = match a { 1 => { int a = 5; a + 1 } _ => a }; print(b + a); int c = match b { 6 => { fn(int)->int g = (int y) => y + b; g(1) } _ => 0 }; print(c);
fn t<T>(T x, int n) -> T[] ={ T[] r = match n { 1 => [x], 2..4 => [x, x], _ => [] }; return r; } print(t<int>(3, 1)); print(t<string>("a", 3));
struct P { int x; } impl P { fn tipo() -> string ={ return match this.x { 0 => "zero", 1..=9 => "um digito", _ => "maior" }; } } print(P { x: 4 }.tipo()); fn(int)->string l = (int a) => { return match a { 1 => "um", _ => "x" }; }; print(l(1));"""),
    ('a comparison before a type with a `>`', 'int a = 1; int b = 2; print(a < b); map<string, int> g = {}; print(len(g));'),
    ("the library's collections", 'import "%s";' % os.path.join(ROOT, 'cryo', 'lib', 'collections.cryo').replace('\\', '/') + r"""
struct Item { string nome; string tipo; number preco; }
Item[] xs = [Item { nome: "a", tipo: "k", preco: 3 }, Item { nome: "b", tipo: "z", preco: 1.5 }, Item { nome: "c", tipo: "k", preco: 2 }];
print(arr_map<Item, string>(xs, (Item i) => i.nome)); print(len(arr_filter<Item>(xs, (Item i) => i.preco < 2.5))); print(arr_find<int>([4, 5], (int x) => x == 5));
print(arr_sort_by<Item>(xs, (Item a, Item b) => a.preco < b.preco)[0].nome); map<string, Item[]> g = arr_group_by<Item>(xs, (Item i) => i.tipo); print(len(g["k"]));
print(arr_reduce<int, number>([1, 2], 0, (number a, int b) => a + b)); print(arr_any<int>([4], (int x) => x == 5)); print(arr_all<int>([4, 5], (int x) => x > 3));
print(arr_count_by<Item>(xs, (Item i) => i.tipo)); print(arr_sum_by<Item>(xs, (Item i) => i.preco)); print(arr_index_by<Item>(xs, (Item i) => i.nome)["b"].preco);
print(arr_union<int>([1, 2], [2, 3])); print(arr_intersect<string>(["a", "b"], ["b"])); print(arr_difference<int>([1, 2], [2]));
"""),
    ('generic functions', r"""
fn id<T>(T x) -> T ={ return x; }
fn maior<T>(T a, T b) -> T ={ if (a > b) { return a; } return b; }
fn metade<T>(T x) -> number ={ T y = x; return y / 2; }
fn mapa<T, U>(T[] xs, fn(T)->U f) -> U[] ={ return [f(x) for T x in xs]; }
fn chaves<K, V>(map<K, V> m) -> K[] ={ K[] out = []; for (K k in m) { V v = m[k]; out.push(k); } return out; }
fn ou<T>(T? x, T d = 7) -> T ={ return x ?? d; }
fn conta<T>(T x, int n) -> int ={ if (n == 0) { return 0; } return 1 + conta<T>(x, n - 1); }
fn aplica<T, U>(T x, fn(T)->U f) -> U ={ return f(x); }
fn texto<T>(T x) -> string ={ return "<${id<T>(x)}> ${x as T}"; }
print(maior<int>(2, 3)); print(maior<number>(1, 2)); print(maior<string>("a", "b") + "!"); print(metade<int>(3)); print(metade<number>(3));
print(mapa<int, string>([1, 2], (int a) => "n${a}")); print(chaves<string, int>({"a": 1, "b": 2})); print(ou<int>(null)); print(ou<number>(null, d: 3));
print(conta<string[]>(["x"], 4)); print(aplica<int, fn(int)->int>(3, (int a) => (int b) => a + b)(4)); print(texto<string[]>(["q"])); print("${id<string>('z')}");
print(2 |> maior<int>(9)); int a = 1; int b = 5; if (a < b >> (2)) { print("menor"); } else { print("igual"); }
"""),
    ('generic structs', r"""
struct Par<A, B> { A a; B b; } type Nota = Par<int, string>;
struct No<T> { T v; No<T>? prox; } struct Pilha<T> { T[] xs; int n = 2; map<string, T> m; } schema Cx<T> { T v; }
fn troca<A, B>(Par<A, B> p) -> Par<B, A> ={ return Par<B, A> { a: p.b, b: p.a }; }
fn poe<T>(Pilha<T> p, T x) ={ p.xs.push(x); } fn topo<T>(Pilha<T> p) -> T? ={ if (len(p.xs) == 0) { return null; } return p.xs[0]; }
Par<int, string> p = new Par<int, string> { a: 1, b: "x" }; print(troca<int, string>(p)); Par<int, string> q = Par<int, string> { ...p, a: 9 }; print(q);
Nota n = Nota { a: 2, b: "k" }; print(n.b); No<int> l = No<int> { v: 1, prox: No<int> { v: 2 } }; print(l.prox!.v); print(l);
Pilha<number> s = Pilha<number> {}; print(topo<number>(s) == null); poe<number>(s, 3); print(topo<number>(s)); print(s);
Cx<Cx<int>>[] cs = [Cx<Cx<int>> { v: Cx<int> { v: 5 } }]; print(cs[0].v.v); map<string, Cx<int>> m = {"a": Cx<int> { v: 7 }}; print(m["a"].v);
Cx<number> j = json_decode("{\"v\": 3}") as Cx<number>; print(j.v);
"""),
    ('traits and methods', r"""
trait Mostra { fn mostra() -> string; } trait Soma { fn mais(int k) -> int; }
struct P { int x; fn(int)->int f; } struct Q { int x; } enum Forma { Circ(int), Nada }
impl Mostra for P { fn mostra() -> string ={ return "P${this.x}"; } } impl Mostra for Q { fn mostra() -> string ={ return "Q${this.x}"; } }
impl Mostra for Forma { fn mostra() -> string ={ match this { Circ(r) => { return "c${r}"; } Nada => { return "-"; } } } }
impl Soma for P { fn mais(int k) -> int ={ return this.x + k; } }
impl P { fn inc(int n = 1) -> P ={ this.x += n; return this; } fn meio() -> number ={ return this.x; } fn qualquer<U>(U a) -> U ={ return a; } fn push(int k) ={ this.x = k; } }
fn todos<T: Mostra>(T[] xs) -> string ={ string s = ""; for (T x in xs) { s += x.mostra(); } return s; }
P p = P { x: 1, f: (int a) => a * 10 }; Q q = Q { x: 2 }; print(p.mostra() + q.mostra()); print(Mostra.mostra(q)); print(Soma.mais(p, 4)); print("${p.mais(k: 5)}");
print(p.inc().inc(n: 3).x); print(p.meio() / 2); print(p.f(2)); print(p.qualquer("z")); print(todos<Q>([q, q]) + todos<P>([p])); print(Circ(3).mostra() + Nada.mostra());
p.push(8); print(p.x); print(3 |> p.mais()); P? o = p; if (o != null) { print(o.mostra()); } any z = p; print(z.mais(1)); fn(P)->int g = (P r) => r.mais(2); print(g(p));
map<string, P[]> m = {"a": [p]}; print(m["a"][0].inc().x); while (p.mais(0) < 11) { p.inc(); } print(p.x); var w = Q { x: 6 }; print(w.mostra());
"""),
    ('what can be walked', r"""
struct R { int n; } struct M { map<string, int> d; } struct Cx { R r; }
impl R { fn iter() -> int[] ={ int[] o = []; for (int i = 0; i < this.n; i++) { o.push(i); } return o; } } impl M { fn iter() -> map<string, int> ={ return this.d; } }
R r = R { n: 3 }; for (int x in r) { print(x); } for (x in R { n: 1 }) { print(x); } Cx c = Cx { r: r }; for (x in c.r) { print(x + 1); } print([x * 2 for x in r]);
for (string k in M { d: {"a": 1} }) { print(k); } map<string, int> d = {"p": 1, "q": 2}; for (string k in d) { print(k); } fn f(map<int, int> m) -> int ={ int s = 0; for (k in m) { s += k; } return s; }
print(f({4: 1, 5: 1})); print([k + "!" for k in d]);
"""),
    ('generics and traits of a module', r"""
import "gen_mod.cryo" as g;
g::Caixa<int> c = g::Caixa<int> { v: 4 }; print(g::abre<int>(c)); print(g::dobro<string>("a")); print("${g::dobro<int>(3)}");
g::Bicho b = g::Bicho { nome: "rex" }; print(b.fala()); struct Gato { int n; } impl g::Fala for Gato { fn fala() -> string ={ return "miau${this.n}"; } }
Gato t = Gato { n: 2 }; print(t.fala()); print(g::ouve<Gato>(t) + g::ouve<g::Bicho>(b)); print(g::Fala.fala(t)); g::Bicho d = new g::Bicho { nome: "bob" }; print(d.fala());
"""),
]

MORE_REFUSED = [
    ('var without a value', 'var x;', 'needs an initial value'),
    ('a match inside an expression', 'print(match 1 { 1 => "a", _ => "b" });', "'match' gives a value only after"),
    ('a match given to a field', 'struct S { int a; } S s = S { a: 1 }; s.a = match 2 { 2 => 5, _ => 1 };', "'match' gives a value only after"),
    ('a const from a match', 'const int X = match 2 { 2 => 5, _ => 1 };', "'match' gives a value only after"),
    ('a for that begins with a match', 'for (int i = match 1 { 1 => 0, _ => 2 }; i < 2; i++) { print(i); }', "'match' gives a value only after"),
    ('a var from a match', 'var x = match 2 { 2 => 5, _ => 1 };', "cannot take its type from a `match`"),
    ('a member without an arm', 'enum C { A, B } C c = B; match c { A => { print("a"); } }', "Missing variants: B"),
    ('a member without an arm, and a value', 'enum C { A, B } fn f(C c) -> int ={ return match c { A => 1 }; }', "Missing variants: B"),
    ('a match that may give nothing back', 'fn f(int a) -> string ={ return match a { 1 => "a" }; }', "can reach its end without a return"),
    ('an arm that gives nothing back', 'fn f(int a) -> string ={ return match a { 1 => { print("x"); } _ => "b" }; }', "empty return in a function"),
    ('a pattern of another type', 'int a = 3; match a { "a" => print("s"); _ => print("n"); }', "comparing int with string is always false"),
    ('a range up to a name', 'int x = 3; match 3 { 1..x => print("s"); _ => print("n"); }', "expected upper bound literal"),
    ('a name among values', 'int x = match 1 { 2 | a => 3, _ => 4 };', "a name cannot be one of the alternatives"),
    ('a label used twice', 'a: while (true) { a: while (true) { break; } }', "label 'a' is already used"),
    ('an enum member that is not there', 'enum E { A } print(E.B);', "'E' has no member 'B'"),
    ('a required parameter after a default', 'fn f(int a = 1, int b) ={ }', "'b' cannot follow"),
    ('a name that is not declared, inside a string', 'print("a ${nada}");', "undeclared variable 'nada'"),
    ('the same function in two modules without an alias', 'import "outro.cryo"; import "outro2.cryo"; print(d());',
     "duplicate declaration 'd'"),
    ('a function that is not pub', 'import "outro.cryo" as h; print(h::s());', "'s' is not pub in module 'h'"),
    ('a function the module does not have', 'import "outro.cryo" as h; print(h::z());', "unknown function 'z' in module 'h'"),
    ('two modules that import each other', 'import "volta1.cryo" as v; print(v::f());', 'import cycle detected'),
    ('a name of an inner block, after it', 'if (true) { int x = 1; } print(x);', "undeclared variable 'x'"),
    ('a generic function that does not exist', 'print(g<int>(1));', "Unknown generic function template 'g'"),
    ('a generic struct that does not exist', 'print(G<int> { a: 1 });', "Unknown generic struct template 'G'"),
    ('too few types', 'fn f<T, U>(T x) -> int ={ return 1; } print(f<int>(1));', "Generic function 'f' expects 2 type arguments, got 1"),
    ('too many types', 'struct B<T> { T v; } B<int, int> x = null;', "Generic struct 'B' expects 1 type arguments, got 2"),
    ('a generic function called without its types', 'fn f<T>(T x) -> T ={ return x; } print(f(1));', "unknown function 'f'"),
    ('a copy that asks for another, for ever', 'fn f<T>(T x, int n) -> int ={ return f<T[]>([x], n - 1); } print(f<int>(1, 3));',
     'Exceeded maximum generic monomorphization depth'),
    ('a body that is wrong for the type given', 'fn f<T>(T x) -> int ={ int s = x; return s; } print(f<string>("a"));',
     "cannot initialise 's', which is int, with string"),
    ('an argument of another type', 'fn f<T>(T x) -> int ={ return 1; } print(f<int>("a"));',
     "cannot pass string as argument 1 of 'f::int', which is int"),
    ('two copies of a struct are two types', 'struct B<T> { T v; } B<int> b = B<string> { v: "s" };',
     "cannot initialise 'b', which is B::int, with B::string"),
    ('a trait that does not exist', 'struct P { int x; } impl Nada for P { fn a() ={ } }', "Unknown trait 'Nada' in impl for 'P'"),
    ('a method the trait asks for', 'trait S { fn a(); fn b(); } struct P { int x; } impl S for P { fn a() ={ } }',
     "Type 'P' does not implement method 'b' required by trait 'S'"),
    ('a method with other parameters', 'trait S { fn a(int k); } struct P { int x; } impl S for P { fn a() ={ } }',
     "Method 'a' in impl 'S' for 'P' expects 1 parameters, got 0"),
    ('a method that several types have, on a value of no known type',
     'struct A { int a; } struct B { int b; } impl A { fn n() ={ } } impl B { fn n() ={ } } any z = A { a: 1 }; z.n();',
     "cannot tell which 'n' this calls: A, B all have one"),
    ('a method nobody has', 'struct P { int x; } P p = P { x: 1 }; p.nada();', "method '.nada()' not supported"),
    ('a method called with too little', 'struct P { int x; } impl P { fn m(int a) ={ } } P p = P { x: 1 }; p.m();',
     "function 'P__m' expects 2 argument(s), got 1"),
    ('the result of a method is not what is declared', 'struct P { int x; } impl P { fn m() -> int ={ return 1; } } P p = P { x: 1 }; string s = p.m();',
     "cannot initialise 's', which is string, with int"),
    ('a parameter used outside its function', 'fn f(int n) -> int ={ return n; } print(n);', "undeclared variable 'n'"),
]

# Programs of the wave that need what this compiler does not have.
NOT_YET = {}

MORE_NOT_YET = [
    ('a format spec', 'number x = 1.5; print("${x:.2f}");'),
    ('an optional field access', 'struct U { int a; } U? u = null; print(u?.a ?? 3);'),
    ('a lambda that uses a variable assigned after it',
     'fn f() -> int ={ int x = 1; fn(int)->int g = (int y) => x + y; x = 2; return g(1); } print(f());'),
    ('permissions', 'permissions { net: ["a.com"] }\nprint(1);'),
    ('defer', 'fn f() ={ defer { print(1); } print(2); } f();'),
]

TMP = tempfile.mkdtemp(prefix='cryo_shsyn_')


def sh(cmd, timeout=300):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=timeout, cwd=TMP, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.replace('\r\n', '\n'), r.stderr


def put(name, text):
    path = os.path.join(TMP, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def tool(name, source):
    """A tool written in Cryo, compiled once by the reference."""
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


def selfhosted(job):
    """(built?, what it printed, what the compiler said)."""
    i, src = job
    path = put(f'p{i}.cryo', src)
    out = path[:-5] + '.pyro'
    _rc, so, se = sh([VM, PYROC, path, out])
    if not os.path.isfile(out):
        return False, '', so + se
    _rc, ro, re_ = sh([VM, out])
    return True, ro, re_


def reference(job):
    i, src = job
    path = put(f'r{i}.cryo', src)
    out = path[:-5] + '.pyro'
    _rc, so, se = sh([sys.executable, CRYOC, path, '--backend', 'pyro', '-o', out, '--no-banner'])
    if not os.path.isfile(out):
        return 'the reference refused it: ' + (so + se)[-400:]
    return sh([VM, out])[1]


def shapes(lines):
    return [re.sub(r'(__(?:brk|cnt)_\w+?)_\d+', r'\1', x) for x in lines]


try:
    if not os.path.isfile(VM):
        print(f"SKIP: no Pyro VM at {VM}")
        sys.exit(0)
    for name, text in MODULES.items():
        put(name, text)
    put('outro.cryo', 'fn s() -> int ={ return 1; } pub fn d() -> int ={ return s(); }')
    put('outro2.cryo', 'fn s() -> int ={ return 2; } pub fn d() -> int ={ return s(); }')
    put('volta1.cryo', 'import "volta2.cryo" as w; pub fn f() -> int ={ return w::g(); }')
    put('volta2.cryo', 'import "volta1.cryo" as v; pub fn g() -> int ={ return v::f(); }')
    put('scope_mod.cryo', MOD)
    put('gen_mod.cryo', 'pub struct Caixa<T> { T v; } pub fn abre<T>(Caixa<T> c) -> T ={ return dentro<T>(c.v); } '
        'fn dentro<T>(T x) -> T ={ return x; } pub fn dobro<T>(T x) -> T ={ return dentro<T>(x) + x; } '
        'pub trait Fala { fn fala() -> string; } pub struct Bicho { string nome; } '
        'impl Fala for Bicho { fn fala() -> string ={ return "au " + this.nome; } } '
        'pub fn ouve<T: Fala>(T x) -> string ={ return x.fala() + ";"; }')

    print("\n-- the same tree")
    PARSE = tool('_syntax_parse', 'import "parser.cryo"\nparse(read_file(args()[0]));\n')
    with ThreadPoolExecutor(max_workers=4) as pool:
        outs = pool.map(lambda t: sh([VM, PARSE, put(f's{t[0]}.txt', t[1][1])]), enumerate(SHAPES))
        for (label, src), (_rc, so, se) in zip(SHAPES, outs):
            got, want = shapes(so.rstrip('\n').split('\n')), shapes(reference_ast(src))
            bad = next((f"want {w}\n       got  {g}" for w, g in
                        zip(want + ['(nothing)'] * 9, got + ['(nothing)'] * 9) if w != g), '')
            check(label, got == want, bad + se[-300:])

        print("\n-- the same output")
        PYROC = tool('pyroc', None)
        n = 0
        builds = list(pool.map(selfhosted, enumerate(s for _l, s in PROGRAMS)))
        wants = list(pool.map(reference, enumerate(s for _l, s in PROGRAMS)))
        for (label, _s), (ok, out, err), want in zip(PROGRAMS, builds, wants):
            check(label, ok and out == want, f"want {want!r}\n       got  {out!r}\n       {err[-400:]}")
        n = len(PROGRAMS)

        jobs = [(n + i, src) for i, (_l, _b, src, _w) in enumerate(RUN)]
        for (label, _b, _s, want), (ok, out, err) in zip(RUN, pool.map(selfhosted, jobs)):
            if label in NOT_YET:
                check(f"not yet, and said so: {label}", not ok and NOT_YET[label] in err, err[-300:])
            else:
                check(label, ok and out.rstrip('\n') == want.rstrip('\n'),
                      f"want {want!r}\n       got  {out!r}\n       {err[-400:]}")
        n += len(RUN)

        print("\n-- refused")
        cases = [(l, DECL + s, needles) for l, s, needles in REFUSED]
        cases += [(l, s, (needle,)) for l, s, needle in MORE_REFUSED]
        for (label, _s, needles), (ok, _o, err) in zip(
                cases, pool.map(selfhosted, ((n + i, c[1]) for i, c in enumerate(cases)))):
            check(label, not ok and all(x in err for x in needles), err[-300:])
        n += len(cases)

        print("\n-- accepted")
        for (label, _s), (ok, _o, err) in zip(
                ACCEPTED, pool.map(selfhosted, ((n + i, DECL + s) for i, (_l, s) in enumerate(ACCEPTED)))):
            check(label, ok, err[-300:])
        n += len(ACCEPTED)

        print("\n-- the builtins written in Cryo")
        sys.path.insert(0, SELFHOST)
        import gen_helpers
        with open(gen_helpers.OUT, encoding='utf-8') as f:
            check('helpers.cryo is what gen_helpers.py writes', f.read() == gen_helpers.generate(),
                  'run: python3 selfhost/gen_helpers.py')

        print("\n-- not yet, and said so")
        for (label, _s), (ok, _o, err) in zip(
                MORE_NOT_YET, pool.map(selfhosted, ((n + i, s) for i, (_l, s) in enumerate(MORE_NOT_YET)))):
            check(label, not ok and 'self-hosted compiler' in err, err[-300:])
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
