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

DECL = '''struct Op { int id; string nome; number custo; int? nota; }
enum Cor { VERDE, AZUL }
enum Res { Ok(int), Err(string) }
type Id = int;
fn soma(int a, int b = 2) -> int ={ return a + b; }
fn talvez(int x) -> int? ={ if (x > 0) { return x; } return null; }
'''

REFUSED = [
    ('assigning a string to an int', 'int x = "a";', ['int', 'string']),
    ('number to int needs a rounding', 'number n = 1.5; int x = n;', ['number', 'to_int']),
    ('an argument of the wrong type', 'print(soma("a", 1));', ['soma', 'string']),
    ('the wrong element in an array', 'int[] xs = [1, "b"];', ['string', 'int']),
    ('push of the wrong type', 'int[] xs = []; xs.push("b");', ['string', 'int']),
    ('returning the wrong type', 'fn f() -> int ={ return "a"; }', ['int', 'string']),
    ('a function that may not return', 'fn f(int x) -> int ={ if (x > 0) { return 1; } }', ["'f'"]),
    ('an unknown field', 'fn g(Op o) -> void ={ print(o.nme); }', ["'nme'", 'nome']),
    ('an unknown field in a literal', 'Op o = Op { idd: 1 };', ["'idd'"]),
    ('a field given twice', 'Op o = Op { id: 1, id: 2 };', ["'id'"]),
    ('an unknown type', 'Opp o = null;', ["'Opp'"]),
    ('an optional used as a value', 'int x = talvez(1);', ['int?', '??']),
    ('null into an int', 'int x = null;', ['null', 'int?']),
    ('an alias is its target', 'Id i = "x";', ['int', 'string']),
    ('an unknown parameter name', 'print(soma(a: 1, c: 2));', ["'c'", 'soma']),
    ('a parameter given twice', 'print(soma(1, a: 2));', ["'a'", 'twice']),
    ('a missing argument', 'print(soma(b: 2));', ["'a'"]),
    ('names on a builtin', 'print(upper(s: "a"));', ['upper', 'position']),
    ('positional after named', 'print(soma(a: 1, 2));', ['positional']),
    ('a spread of another struct', 'struct P { int id; } P p = P { id: 1 }; Op o = Op { ...p };',
     ['Op', 'P']),
    ('an unknown label', 'while (true) { break fora; }', ["'fora'"]),
    ('an `if` value without else', 'int x = if (true) { 1 };', ['else']),
    ('statements in an `if` value', 'int x = if (true) { print(1); 1 } else { 2 };', ['single expression']),
    ('fields_of something else', 'print(fields_of(3));', ['struct']),
    ('members_of an enum with data', 'print(members_of(Res));', ["'Res'"]),
    ('an alias of itself', 'type A = B; type B = A; A x = 1;', ['A', 'B', 'itself']),
]

print("\n-- refused")
for label, src, needles in REFUSED:
    err = front(DECL + src)
    check(label, err is not None and all(n in err for n in needles), f"got: {err}")

err = front(DECL + '\n\nint x = "a";')
check("the error names its line", err is not None and 'Line 9' in err, str(err))


# ── 2. accepted ─────────────────────────────────────────────

ACCEPTED = [
    ('int where a number goes', 'number n = 1; n = 2; Op o = Op { custo: 3 }; print(o.custo + n);'),
    ('a null check narrows', 'int? x = talvez(1); if (x != null) { int y = x; print(y); }'),
    ('an early return narrows', 'fn f(int? x) -> int ={ if (x == null) { return 0; } return x; }'),
    ('?? unwraps', 'int x = talvez(0) ?? 3; print(x);'),
    ('every branch returns', 'fn f(int x) -> int ={ if (x > 0) { return 1; } else { return 2; } }'),
    ('a loop without end needs no return', 'fn f() -> int ={ while (true) { return 1; } }'),
    ('throw ends a function', 'fn f() -> int ={ throw("x"); }'),
    ('any takes anything', 'any a = 1; a = "b"; print(a);'),
    ('an empty literal fits', 'int[] a = []; map<string, Op> m = {}; print(len(a));'),
    ('a field left out has its zero', 'Op o = Op { id: 1 }; print(o.nome);'),
    ('`type` is still a name', 'string type = "a"; print(type);'),
]

print("\n-- accepted")
for label, src in ACCEPTED:
    err = front(DECL + src)
    check(label, err is None, str(err))


# ── 3. the same answer everywhere ───────────────────────────

ALL = ('pyro', 'go', 'node', 'python', 'cpp', 'c')
NO_C = ALL[:-1]

# Files the programs below import.
MODULES = {
    'wave_geo.cryo': r'''pub type Metro = number;
pub struct Ret { Metro a; Metro b; string nome = "ret"; }
struct Priv { int x; }
pub trait Forma { fn area() -> number; fn dobro(int vezes) -> number; }
impl Forma for Ret { fn area() -> number ={ return this.a * this.b; } fn dobro(int vezes) -> number ={ return this.area() * vezes; } }
pub fn novo(Metro a, Metro b = 2, string nome = "novo") -> Ret ={ return Ret { a: a, b: b, nome: nome }; }
pub enum Lado { ESQ, DIR }
pub type Lista = Ret[];
pub fn soma(Lista xs) -> Metro ={ Metro t = 0; for (Ret r in xs) { t = t + r.area(); } return t; }
''',
    'wave_enums.cryo': r'''pub enum Lado { ESQ, DIR }
pub enum R { Ok(int), Nao_Achou(string), Vazio }
pub fn d() -> Lado ={ return DIR; }
pub fn r(int x) -> R ={ if (x > 0) { return Ok(x); } if (x == 0) { return Vazio; } return Nao_Achou("n"); }
pub fn t(R v) -> string ={ match v { Ok(a) => { return "ok ${a}"; } Nao_Achou(s) => { return "nao ${s}"; } _ => { return "vazio"; } } }
''',
}

RUN = [
    ('a mixed object read as map<string,string> loses nothing', ('pyro', 'go', 'node', 'python'),
     r'''map<string,string> m = json_decode("{\"a\": 1, \"b\": \"x\", \"c\": true}") as map<string,string>;
print("a=" + m["a"] + m["b"]); print(m["c"]); print(len(m));
''',
     'a=1x\ntrue\n3'),
    ('two enums with a member of the same name', ALL,
     r'''enum Pedido { ABERTO, EM_CURSO, FECHADO }
enum Ordem { NOVA, FECHADO, ABERTO }
fn txt(Ordem o) -> string ={ switch (o) { case ABERTO: return "o-aberto"; case FECHADO: return "o-fechado"; default: return "nova"; } }
fn ped(Pedido p) -> string ={ if (p == FECHADO) { return "p-fechado"; } return name_of(p); }
Pedido p = ABERTO; Ordem o = ABERTO;
print(name_of(p)); print(name_of(o)); print(txt(FECHADO)); print(ped(FECHADO)); print(ped(EM_CURSO)); print(txt(o));
Ordem[] os = [ABERTO, NOVA]; print(txt(os[0]));
print(ped(Pedido.FECHADO)); print(txt(Ordem_ABERTO));
''',
     'ABERTO\nABERTO\no-fechado\np-fechado\nEM_CURSO\no-aberto\no-aberto\np-fechado\no-aberto'),
    ('two data enums with a variant of the same name, and one with an underscore', NO_C,
     r'''enum Busca { Achou(int), Nao_Achou(string), Erro(string) }
enum Grava { Gravou, Erro(string) }
fn b(int x) -> Busca ={ if (x > 0) { return Achou(x); } if (x == 0) { return Nao_Achou("zero"); } return Erro("neg"); }
fn g(bool ok) -> Grava ={ if (ok) { return Gravou; } return Erro("disco"); }
fn tb(Busca r) -> string ={ match r { Achou(v) => { return "achou ${v}"; } Nao_Achou(s) => { return "nao ${s}"; } Erro(m) => { return "berro ${m}"; } } return ""; }
fn tg(Grava r) -> string ={ match r { Gravou => { return "ok"; } Erro(m) => { return "gerro ${m}"; } } return ""; }
print(tb(b(1))); print(tb(b(0))); print(tb(b(-1))); print(tg(g(true))); print(tg(g(false)));
print(tb(Busca_Nao_Achou("w"))); print(tg(Grava_Gravou)); print(g(false)); print(b(0));
''',
     'achou 1\nnao zero\nberro neg\nok\ngerro disco\nnao w\nok\n{tag: Erro, val0: disco}\n{tag: Nao_Achou, val0: zero}'),
    ('a module exports its types, traits, impls, defaults and enum members', NO_C,
     r'''import "wave_geo.cryo" as g;
struct Sq { number l; }
impl g::Forma for Sq { fn area() -> number ={ return this.l * this.l; } fn dobro(int vezes) -> number ={ return 0; } }
g::Metro m = 3;
g::Ret r = g::novo(b: 4, a: m);
print(r.area()); print(r.dobro(2)); print(r.nome);
g::Ret s = g::Ret { ...r, nome: "s" }; print(s.nome); print(s.b);
g::Ret d = g::Ret { a: 1 }; print(d.nome); print(d.b);
print(g::novo(1).b / 4);
Sq q = Sq { l: 5 }; print(q.area());
g::Lista l = [r, s]; print(g::soma(l));
print(join(fields_of(g::Ret), ",")); print(name_of(g::DIR)); print(parse_enum(g::Lado, "ESQ") == null);
''',
     '12\n24\nnovo\ns\n4\nret\n0\n0.5\n25\n24\na,b,nome\nDIR\nfalse'),
    ('the variants of an enum in a module, built and matched', NO_C,
     r'''import "wave_enums.cryo" as g;
enum Meu { CIMA, BAIXO, DIR }
print(g::d() == g::DIR); print(g::d() == g::Lado_DIR); print(g::d() == g::ESQ);
Meu m = DIR; print(name_of(m)); print(name_of(g::d()));
print(g::t(g::r(1))); print(g::t(g::r(0))); print(g::t(g::r(-1))); print(g::t(g::Ok(5))); print(g::t(g::Vazio));
switch (g::d()) { case g::ESQ: print("e"); case g::DIR: print("d"); }
g::R q = g::Nao_Achou("w"); match q { Nao_Achou(s) => { print(s); } _ => { print("?"); } }
print(name_of(q)); print(name_of(g::r(0)));
match q { g::Nao_Achou(s) => { print("full ${s}"); } _ => { print("?"); } }
''',
     'true\ntrue\nfalse\nDIR\nDIR\nok 1\nvazio\nnao n\nok 5\nvazio\nd\nw\nNao_Achou\nVazio\nfull w'),
    ('a decoded `number` is a number, however deep, a map value too', ('pyro', 'go', 'node', 'python'),
     r'''struct I { number q; number? opt; string n; }
struct P { int id; I[] itens; map<string, number> px; map<string, I> por; number[] xs; }
string s = "{\"id\": 1, \"itens\": [{\"q\": 3, \"n\": \"a\", \"opt\": 5}, {\"q\": 1, \"n\": \"b\"}], \"px\": {\"a\": 3, \"b\": 1.5}, \"por\": {\"z\": {\"q\": 7, \"n\": \"c\", \"opt\": null}}, \"xs\": [1, 2.5]}";
P p = json_decode(s) as P;
print(p.itens[0].q / 2); print((p.itens[0].opt ?? 0) / 2); print(p.itens[1].opt == null);
print(p.px["a"] / 2); print(p.por["z"].q / 2); print(p.xs[0] / 2); print(p.id / 2);
number n = json_decode("7") as number; print(n / 2);
number[] ns = json_decode("[1,2]") as number[]; print(ns[0] / 2);
map<string, number> mm = json_decode("{\"a\": 1}") as map<string, number>; print(mm["a"] / 2);
try { P q = json_decode("{\"id\": \"x\"}") as P; print("aceitou"); } catch (string e) { print(e); }
''',
     "1.5\n2.5\ntrue\n1.5\n3.5\n0.5\n0\n3.5\n0.5\n0.5\n[Cryo JSON] invalid field 'id' for type 'P': expected int"),
    ('an int becomes a number where one is declared', ALL, '''
struct S { number v; number[] h; }
fn half(number x) -> number ={ return x / 2; }
fn seven() -> number ={ return 7; }
number n = 1; print(n / 2); print(half(1)); print(seven() / 2);
S s = S { v: 3, h: [1, 2] }; print(s.v / 2); s.v = 5; print(s.v / 2); print(s.h[0] / 2);
number[] xs = [1]; xs.push(3); print(xs[1] / 2); xs[0] = 9; print(xs[0] / 2);
int i = 5; n = i; print(n / 2); print(i / 2);
''', '0.5\n0.5\n3.5\n1.5\n2.5\n0.5\n1.5\n4.5\n2.5\n2'),

    ('a value nobody gave is the zero of its type', ALL, '''
struct Q { int[] a; string[] s; map<string,int> m; int? o; bool ok; string t; }
Q q = Q { a: [1, 2] };
print(len(q.a)); print(len(q.s)); q.m["k"] = 4; print(q.m["k"]); print(q.o == null);
print(q.ok); print("[" + q.t + "]");
int k; print(k); string st; print(len(st)); bool b; print(b); number n; print(n); int[] ar; print(len(ar));
''', '2\n0\n4\ntrue\nfalse\n[]\n0\n0\nfalse\n0\n0'),

    ('field defaults and ...base', ALL, '''
struct P { int id; int desconto = 7; string nome = "x"; }
fn mk() -> P ={ print("mk"); return P { id: 9, nome: "mk" }; }
P p = P { id: 1 };
P q = P { ...p, desconto: 5 };
P m = P { ...mk(), id: 10 };
print("${p.id} ${p.desconto} ${p.nome}"); print("${q.id} ${q.desconto} ${q.nome}");
print("${m.id} ${m.desconto} ${m.nome}");
''', 'mk\n1 7 x\n1 5 x\n10 7 mk'),

    ('aliases, var and named arguments', ALL, '''
type Id = int;
type Tab = map<string,Id>;
fn novo(Id id, int qtd = 2, string nome = "def") -> string ={ return "${id}/${qtd}/${nome}"; }
print(novo(1)); print(novo(1, nome: "n")); print(novo(qtd: 7, id: 3));
Tab t = {"a": 1}; print(t["a"]);
var x = 3; let y = "a"; print(x / 2); print(y + "b");
for (var i = 0; i < 2; i++) { print(i); }
''', '1/2/def\n1/2/n\n3/7/def\n1\n1\nab\n0\n1'),

    ('if as a value, labels', ALL, '''
fn sinal(int x) -> string ={ return if (x > 0) { "pos" } else if (x < 0) { "neg" } else { "zero" }; }
fn busca(int[][] m, int alvo) -> string ={
    string r = "nada";
    fora: for (int i in 0..len(m)) {
        for (int j in 0..len(m[i])) {
            if (m[i][j] < 0) { continue fora; }
            if (m[i][j] == alvo) { r = "${i},${j}"; break fora; }
        }
    }
    return r;
}
fn sw(int n) -> int ={
    int c = 0;
    a: while (true) { c = c + 1; switch (c) { case 3: break a; default: continue a; } }
    return c + n;
}
print(sinal(3)); print(sinal(-3)); print(sinal(0));
print(busca([[1, 2], [-1, 5], [3, 5]], 5)); print(busca([[1]], 5)); print(sw(1));
''', 'pos\nneg\nzero\n2,1\nnada\n4'),

    ('text over several lines', ALL, '''
int x = 3;
string s = """
    linha ${x}
      recuo "aspas"
    fim\\tok
    """;
print(s); print("""a"b""");
''', 'linha 3\n  recuo "aspas"\nfim\tok\na"b'),

    ('reflection over structs and enums', ALL, '''
struct P { int id; string nome; }
enum Cor { VERDE, AZUL }
print(join(fields_of(P), ","));
Cor c = AZUL; print(name_of(c)); print(len(members_of(Cor)));
for (Cor k in members_of(Cor)) { print(name_of(k)); }
''', 'id,nome\nAZUL\n2\nVERDE\nAZUL'),

    ('parse_enum, and name_of with data', NO_C, '''
enum Cor { VERDE, AZUL }
enum Res { Ok(int), Err(string) }
print(parse_enum(Cor, "AZUL") == null); print(parse_enum(Cor, "ROXO") == null);
Res r = Err("x"); print(name_of(r)); print(name_of(Ok(1)));
''', 'false\ntrue\nErr\nOk'),

    ('a method goes to the type of its receiver', NO_C, '''
trait Area { fn area() -> number; }
struct Q { int l; }
struct R { int a; int b; }
impl Area for Q { fn area() -> number ={ return this.l * this.l; } }
impl Area for R { fn area() -> number ={ return this.a * this.b; } }
R r = R { a: 2, b: 3 }; Q q = Q { l: 5 };
print(r.area()); print(q.area());
R[] rs = [r]; print(rs[0].area()); for (R x in rs) { print(x.area()); }
''', '6\n25\n6\n6'),

    ('generics reach every kind of statement', NO_C, '''
struct Box<T> { T v; }
struct Duo<A> { Box<A> a; Box<A>[] bs; }
fn id<T>(T x) -> T ={ return x; }
fn first<T>(T[] xs, T d) -> T ={ try { T y = xs[0]; return id<T>(y); } catch (string e) { return d; } }
fn half<T>(T x) -> T ={ T h = x / 2; return h; }
fn sw(int k) -> int ={ switch (k) { case 1: return id<int>(4); default: return id<int>(k); } return 0; }
print(first<int>([7, 8], 0)); int[] vazio = []; print(first<int>(vazio, 9)); print(sw(1));
map<string,Box<int>> mb = {"a": Box<int>{ v: 5 }}; print(mb["a"].v);
print(half<int>(7)); print(half<number>(7));
Duo<int> d = Duo<int>{ a: Box<int>{ v: 8 }, bs: [Box<int>{ v: 1 }] }; print(d.bs[0].v + d.a.v);
int k = 20; print(k >> 2);
''', '7\n9\n4\n5\n3\n3.5\n9\n5'),

    ('return, break and continue out of a try', ALL, '''
fn a(int n) -> int ={
    for (int i in 0..5) {
        try {
            if (i == n) { return i * 10; }
            if (i == 1) { continue; }
            if (i == 3) { break; }
            print(i);
        } catch (string e) { return -1; }
    }
    return 99;
}
fn b(string s) -> string ={
    try {
        try { if (s == "x") { throw("boom"); } return "ok " + s; }
        catch (string e) { if (e == "boom") { throw("again"); } return "in"; }
    } catch (string e) { return "out " + e; }
}
fn solto() -> string ={
    try {
        for (int i in 0..3) { try { break; } catch (string e) { return "velho"; } }
        throw("novo");
    } catch (string e) { return e; }
}
print(a(0)); print(a(2)); print(a(9)); print(b("x")); print(b("y")); print(solto());
''', '0\n0\n20\n0\n2\n99\nout again\nok y\nnovo'),

    ('finally runs on every way out', ALL, '''
fn f(int k) -> int ={
    for (int i in 0..3) {
        try {
            if (k == 1) { return 1; }
            if (k == 2) { break; }
            if (k == 3) { continue; }
            if (k == 4) { throw("e"); }
        } catch (string e) { throw("de novo"); }
        finally { print("f${k}"); }
    }
    return 0;
}
print(f(1)); print(f(2)); print(f(3));
try { print(f(4)); } catch (string e) { print(e); }
''', 'f1\n1\nf2\n0\nf3\nf3\nf3\n0\nf4\nde novo'),

    ('a local changed in a try keeps its value', ALL, '''
fn c() -> int ={
    int n = 0;
    while (true) {
        try { n++; if (n > 3) { throw("e"); } } catch (string e) { break; } finally { n = n + 10; }
    }
    return n;
}
print(c());
''', '22'),

    ('break leaves the switch, continue the loop', ALL, '''
fn d(string s) -> int ={
    int n = 0;
    for (int i in 0..4) {
        switch (s) {
            case "a": if (i == 1) { break; } n = n + 1;
            case "b": if (i == 2) { continue; } n = n + 5;
            default: n = n + 100;
        }
        n = n + 1000;
    }
    return n;
}
fn e2(int s) -> int ={
    int n = 0;
    for (int i in 0..4) {
        switch (s) { case 1: if (i == 1) { break; } n = n + 1; case 2: if (i == 2) { continue; } n = n + 5; }
        n = n + 1000;
    }
    return n;
}
print(d("a")); print(d("b")); print(d("z")); print(e2(1)); print(e2(2));
''', '4003\n3015\n4400\n4003\n3015'),

    ('break in a match leaves the loop', NO_C, '''
enum R { Ok(int), Err(string) }
int n = 0;
for (int i in 0..5) {
    R r = Ok(i);
    if (i == 2) { r = Err("k"); }
    match r { Ok(v) => { if (i == 1) { continue; } n = n + 1; } Err(m) => { break; } }
    n = n + 100;
}
print(n);
''', '101'),

    ('a comprehension captures a function', NO_C, '''
fn mapa(int[] xs, fn(int)->int f) -> int[] ={ return [f(x) for x in xs]; }
int[] r = mapa([1, 2, 3], (int v) => v * 10); print(r[2]);
''', '30'),
]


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
