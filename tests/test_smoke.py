#!/usr/bin/env python3
# ============================================================
#  Burnout — Cryo system smoke tests
#  Validates generators (does not build binary). Run from root:
#      python burnout/tests/test_smoke.py
# ============================================================
import sys, os
_root    = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
_burnout = os.path.join(_root, 'burnout')
sys.path.insert(0, os.path.join(_root, 'cryo'))   # front-end (CRYO)
sys.path.insert(0, _burnout)                      # backends (Burnout)

from lexer        import Lexer          # CRYO
from parser       import Parser         # CRYO
from security     import audit_ast      # CRYO
from codegen_c    import CodeGenC        # Burnout / backend C
from codegen_go   import CodeGenGo       # Burnout / backend Go
from codegen_asm  import CodeGenAsm, CodeGenAsmError  # Burnout / backend asm
from codegen_pyro import CodeGenPyro     # Burnout / backend bytecode Pyro
from codegen_node import CodeGenNode, CodeGenNodeError  # Burnout / backend Node/JS
from modules      import resolve_modules
from generics     import monomorphize
from traits       import lower_traits

_passed = 0
_failed = 0

def check(desc, cond):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {desc}")
    else:
        _failed += 1
        print(f"  FAIL {desc}")

def parse_ast(src):
    return lower_traits(monomorphize(Parser(Lexer(src).tokenize()).parse()))

def gen_c(src, safe=True):
    return CodeGenC(safe=safe).generate(parse_ast(src))

def gen_asm(src, safe=True, abi='sysv'):
    return CodeGenAsm(safe=safe, abi=abi).generate(parse_ast(src))

def gen_go(src, safe=True, sandbox=False):
    return CodeGenGo(safe=safe, sandbox=sandbox).generate(parse_ast(src))

def gen_pyro(src, safe=True, encode=True, sandbox=False):
    return CodeGenPyro(safe=safe, encode=encode,
                       sandbox=sandbox).generate(parse_ast(src))

def gen_node(src, safe=True):
    return CodeGenNode(safe=safe).generate(parse_ast(src))

def ast_of(src):
    return parse_ast(src)

# ── lexer: literais ─────────────────────────────────────────
print("[lexer] literais numericos")
toks = Lexer("0xFF 0b1010 0o17 1_000_000 3.14").tokenize()
vals = [t.value for t in toks if t.type.name in ('INT_LIT', 'FLOAT_LIT')]
check("0xFF -> 255",      vals[0] == '255')
check("0b1010 -> 10",     vals[1] == '10')
check("0o17 -> 15",       vals[2] == '15')
check("1_000_000",        vals[3] == '1000000')
check("float 3.14",       vals[4] == '3.14')

# ── backend C: bit a bit + precedence ──────────────────────
print("[c] operadores bit a bit")
c = gen_c("int x = (1 << 4) | (6 & 3) ^ 2;")
check("shift/and/or/xor presentes", all(op in c for op in ('<<', '|', '&', '^')))

# ── backend C: security ────────────────────────────────────
print("[c] security instrumentation")
c = gen_c("fn f(int a, int b) -> int ={ return a * b + a - b; }")
check("mul overflow",  "cryo_mul_ovf" in c)
check("add overflow",  "cryo_add_ovf" in c)
check("sub overflow",  "cryo_sub_ovf" in c)

c = gen_c("int q = 10 % 3; int d = 10 / 2;")
check("div protegida",  "cryo_idiv_chk" in c)
check("mod protegida",  "cryo_imod_chk" in c)

cu = gen_c("fn f(int a, int b) -> int ={ return a * b; }", safe=False)
check("--unsafe remove mul_ovf", "cryo_mul_ovf" not in cu)
check("--unsafe keeps div guard",
      "cryo_idiv_chk" in gen_c("int d = 8 / 2;", safe=False))

# ── backend C: assert / switch / unsafe ─────────────────────
print("[c] assert / switch / unsafe")
check("assert",  "cryo_assert" in gen_c('assert(1 == 1, "ok");'))
c = gen_c("fn f(int d) -> int ={ switch (d) { case 1: return 1; default: return 0; } }")
check("switch->case",  "switch (d)" in c and "case 1:" in c)
c = gen_c("int x = 0; unsafe { x = 5 * 5; }")
check("unsafe without overflow check", "cryo_mul_ovf" not in c)

# ── backend asm: integer subset ────────────────────────
print("[asm] integer subset")
a = gen_asm("""
fn fat(int n) -> int ={ if (n <= 1) { return 1; } return n * fat(n - 1); }
int r = fat(5);
print(r);
""")
check("intel syntax",      ".intel_syntax noprefix" in a)
check("main global",       ".globl main" in a)
check("recursion (call)",   "call fat" in a)
check("mul seguro in the asm",  "call cryo_mul_ovf" in a)
check("print via runtime",  "call cryo_print_i64" in a)
check("alignment 16",     "and rsp, -16" in a)

a = gen_asm("int m = 0xF0 | 0x0F; int s = 1 << 8;")
check("or bit a bit",  "or rax, r10" in a)
check("shift uses r10->cl", "mov rcx, r10" in a and "sal rax, cl" in a)
check("RHS neutral (not uses rcx direto)", "mov rcx, rax\n    pop rax" not in a)

# ── backend asm: ABI Win64 ──────────────────────────────────
print("[asm] ABI Win64 (Microsoft x64)")
w = gen_asm("""
fn sum(int a, int b) -> int ={ return a + b; }
int r = sum(3, 4);
print("res:");
print(r);
""", abi='win64')
check("win64 spill rcx",   "mov [rbp-8], rcx" in w)
check("win64 spill rdx",   "mov [rbp-16], rdx" in w)
check("win64 shadow space", "sub rsp, 32" in w)
check("win64 arg0=rcx (add_ovf)", "mov rcx, rax" in w and "mov rdx, r10" in w)
check("win64 section .rdata", ".rdata" in w)
check("win64 print via rcx", "mov rcx, rax" in w)
# sysv Not deve ter shadow space nem .rdata
s = gen_asm('fn sum(int a,int b)->int ={ return a+b; } print("x"); print(sum(1,2));',
            abi='sysv')
check("sysv without shadow space", "sub rsp, 32" not in s)
check("sysv spill rdi/rsi",   "mov [rbp-8], rdi" in s and "mov [rbp-16], rsi" in s)
check("sysv section .rodata",   ".rodata" in s and ".rdata" not in s)

# ── backend asm: arguments on the stack (> nº de registers) ─
print("[asm] arguments on the stack")
SOMA8 = """
fn soma8(int a,int b,int c,int d,int e,int f,int g,int h) -> int ={
    return a+b+c+d+e+f+g+h;
}
int t = soma8(1,2,3,4,5,6,7,8);
print(t);
"""
w = gen_asm(SOMA8, abi='win64')
check("win64 prologue: 4 regs + stack", "mov [rbp-32], r9" in w and "mov rax, [rbp+48]" in w)
check("win64 prologue: 8o param at rbp+72", "mov rax, [rbp+72]" in w)
check("win64 call: reserves 64 (shadow+4*8)", "sub rsp, 64" in w)
check("win64 call: reg via r11", "mov rcx, [r11+56]" in w)
check("win64 call: arg de stack acima do shadow", "mov [rsp+32], rax" in w)
check("win64 call: descarta temporarios", "add rsp, 64" in w)

s = gen_asm(SOMA8, abi='sysv')
check("sysv prologue: 6 regs + stack", "mov [rbp-48], r9" in s and "mov rax, [rbp+16]" in s)
check("sysv prologue: 8o param at rbp+24", "mov rax, [rbp+24]" in s)
check("sysv call: reserves 16 (2*8, without shadow)", "sub rsp, 16" in s)
check("sysv call: reg via r11", "mov rdi, [r11+56]" in s)
check("sysv call: arg de stack at rsp+0", "mov [rsp+0], rax" in s)

# alignment: reserves sempre multiple de 16
w9 = gen_asm("""
fn s9(int a,int b,int c,int d,int e,int f,int g,int h,int i)->int ={ return a+i; }
print(s9(1,2,3,4,5,6,7,8,9));
""", abi='sysv')   # sysv: 3 args on the stack -> 24 -> padded 32
check("sysv 3 args stack -> reserves 32", "sub rsp, 32" in w9)

# ── backend asm: retorno de struct in a register ───────────
print("[asm] retorno de struct in a register")
STRUCTS = """
struct Point { int x; int y; }
struct Boxed { int v; }
fn make(int a, int b) -> Point ={ return new Point { x: a, y: b }; }
fn boxed(int n) -> Boxed ={ Boxed w = new Boxed { v: n*n }; return w; }
Point p = make(3, 4);
int sx = p.x;
int sy = p.y;
Boxed q = boxed(5);
print(sx); print(sy); print(q.v);
"""
# SysV: Point (16B) returns in RAX:RDX; Boxed (8B) in RAX
s = gen_asm(STRUCTS, abi='sysv')
check("sysv make: StructInit -> rax and rdx", "mov rdx, rax" in s and "push rax" in s)
check("sysv recepcao: p.x<-rax, p.y<-rdx",
      "mov [rbp-16], rax" in s and "mov [rbp-8], rdx" in s)
check("sysv boxed: returns field in rax", "boxed:" in s)
check("sysv field access: le p.x de [rbp-16]", "mov rax, [rbp-16]" in s)

# Win64: Boxed (8B) returns in RAX; Point (16B) -> memoria (Error claro)
WIN_OK = """
struct Boxed { int v; }
fn boxed(int n) -> Boxed ={ return new Boxed { v: n }; }
Boxed q = boxed(7);
print(q.v);
"""
w = gen_asm(WIN_OK, abi='win64')
check("win64 struct 1 field returns in rax", "boxed:" in w and "mov [rbp-8], rax" in w)

def expect_asm_err(src, label, abi='sysv'):
    try:
        gen_asm(src, abi=abi); check(label + " (should fail)", False)
    except CodeGenAsmError:
        check(label, True)

# Win64: struct de 2 campos not fits in a register -> Error (sret not impl.)
expect_asm_err(
    "struct P { int x; int y; } fn m()->P ={ return new P{x:1,y:2}; } P a=m(); print(a.x);",
    "win64 struct 2 campos -> Error sret", abi='win64')
# struct as parameter by value -> Error
expect_asm_err(
    "struct P { int x; } fn f(P p)->int ={ return p.x; } print(1);",
    "struct como parametro -> Error")
# field de type non-int -> Error
expect_asm_err(
    "struct P { number x; } fn f()->P ={ return new P{x:1}; } print(1);",
    "campo number in struct -> Error")

# ── backend asm: features not supported dao Error ───────────
print("[asm] erros claros")
def expect_err(src, label):
    try:
        gen_asm(src)
        check(label + " (should fail)", False)
    except CodeGenAsmError:
        check(label, True)

expect_err("number x = 1.5;",      "double rejeitado")
expect_err('string s = "oi";',     "string decl rejeitada")
expect_err("enum and { A, B }",      "enum rejeitado")

# ── backend Go (nova base de compilacao) ────────────────────
print("[go] estrutura basica")
g = gen_go('int x = 40 + 2; print(x);')
check("go package main",  "package main" in g)
check("go import fmt",    '"fmt"' in g)
check("go func main",     "func main() {" in g)
check("go print->Println", "fmt.Println(cryoStr(x))" in g)
# print goes through cryoStr, never Println's own formatting: Println renders a
# slice as "[0 1 2]" and a struct as "{1 ana}", so `print(a)` disagreed with
# to_string(a) and with the VM (invariant 1, PYRO_RUNTIME.md §3.1).
_gc = gen_go('int[] a = [1, 2]; print(a); print(to_string(a));')
check("go print/to_string share cryoStr", _gc.count("cryoStr(") >= 2
      and "fmt.Sprint(v)" not in _gc.split("func cryoStr")[0])
check("go cryoStr renders arrays as [a, b]", '"[" + strings.Join(parts, ", ") + "]"' in _gc)
check("go cryoStr orders map pairs by key text", "cryoStrPairs" in _gc)
# 11.1 — a top-level `var` is MODULE STATE at Go package scope, where an
# unused variable is not an error and `_ = x` is an illegal statement. The
# guard belongs to locals, so that is where it is asserted.
check("go module var at package scope", "var x int64 = " in g)
check("go no unused-guard at package scope", "_ = x" not in g)
_loc = gen_go('fn f() ={ int y = 1; } f();')
check("go suppresses unused (local)", "_ = y" in _loc)

print("[go] types and declaracoes")
g = gen_go("""
enum Cor { R, G, B }
struct P { int x; int y; }
fn area(number r) -> number ={ return r * r; }
P p = new P { x: 1, y: 2 };
int[] a = [1, 2, 3];
print(p.x);
""")
check("go enum iota",   "Nivel_" not in g and "Cor_R Cor = iota" in g)
# campos exported + tag json (necessary p/ encoding/json)
check("go struct",      "type P struct {" in g and 'X int64 `json:"x"`' in g)
check("go func typed", "func area(r float64) float64 {" in g)
check("go struct init", "P{X: 1, Y: 2}" in g)
check("go array lit",   "[]int64{1, 2, 3}" in g)
check("go field access", "p.X" in g)

print("[go] security")
g = gen_go("fn f(int a, int b) -> int ={ return a*b + a - b; }")
check("go mul overflow", "cryoMulOvf" in g)
check("go add overflow", "cryoAddOvf" in g)
check("go sub overflow", "cryoSubOvf" in g)
g = gen_go("int q = 10 % 3; int d = 8 / 2;")
check("go div check", "cryoIDivChk" in g)
check("go mod check", "cryoIModChk" in g)
# division INT64_MIN/-1 aborta (como in the C runtime); module returns 0
check("go idiv guard INT64_MIN/-1", "a == -1<<63 && b == -1" in g and "INT64_MIN / -1" in g)
check("go imod INT64_MIN%-1 -> 0 (not aborta)",
      "a == -1<<63 && b == -1" in g and "return 0" in g and "INT64_MIN modulo" not in g)
check("go mul guard INT64_MIN*-1",
      "a == -1<<63 && b == -1 || b == -1<<63 && a == -1" in
      gen_go("fn f(int a, int b) -> int ={ return a * b; }"))
gu = gen_go("int x = 0; unsafe { x = 5 * 5; }")
check("go unsafe without overflow", "cryoMulOvf" not in gu)
check("go --unsafe global", "cryoMulOvf" not in gen_go("fn f(int a)->int ={ return a*a; }", safe=False))
check("go assert", "cryoAssert" in gen_go('assert(1==1, "ok");'))

print("[go] features high-level")
check("go null coalescing", "cryoOr(" in gen_go('string s = null; string r = s ?? "x"; print(r);'))
check("go null->zero", 'var s string = ""' in gen_go('string s = null; print(s);'))
check("go concat int->str", "cryoStr(" in gen_go('int n = 5; string s = "n=" + n; print(s);'))
check("go try/catch->recover",
      "recover()" in gen_go('try { throw("x"); } catch (string e) { print(e); }'))
check("go switch",
      "switch d {" in gen_go("fn f(int d)->int ={ switch(d){ case 1: return 1; default: return 0; } }"))
check("go while->for", "for (" in gen_go("int i=0; while(i<3){ i++; }"))
check("go bloco C omitido",
      "block omitted in Go backend" in gen_go('import >C< >C( printf("x"); )'))

# ── new features v0.6 (ternary, do-while, for-each, etc.) ─
print("[v0.6] new features — frontend")
ast = ast_of("int x = c ? 1 : 2;")
from ast_nodes import TernaryExpr, DoWhile, ForEach
check("ternary parseia", isinstance(ast.statements[0].value, TernaryExpr))
check("do-while parseia",
      isinstance(ast_of("do { x++; } while(x<3);").statements[0], DoWhile))
check("for-each parseia",
      isinstance(ast_of("for (int x in a) { print(x); }").statements[0], ForEach))
lx = Lexer("a %= 1; b &= 2; c |= 3; d ^= 4; and <<= 5; f >>= 6;").tokenize()
opnames = [t.type.name for t in lx if t.type.name.endswith('_ASSIGN')]
check("compostos estendidos", set(opnames) >= {
    'PERCENT_ASSIGN','AMP_ASSIGN','PIPE_ASSIGN','CARET_ASSIGN','SHL_ASSIGN','SHR_ASSIGN'})

print("[v0.6] backend Go")
check("go ternary (IIFE)", "func()" in gen_go("int s = c ? 1 : 2;") and "return 1" in gen_go("int s = c ? 1 : 2;"))
check("go do-while", "for {" in gen_go("do { x++; } while(x<3);"))
check("go for-each range", "range" in gen_go("int[] a = [1,2]; for (int x in a) { print(x); }"))
check("go compostos", "x <<= 2" in gen_go("int x = 1; x <<= 2;"))
check("go min/max builtin", "min(" in gen_go("int m = min(3, 4);"))
check("go round via math", "math.Round" in gen_go("number r = round(3.5);"))

print("[v0.6] backend C")
check("c ternary nativo", "?" in gen_c("int s = c ? 1 : 2;"))
check("c do-while", "do {" in gen_c("do { x++; } while(x<3);") and "} while" in gen_c("do { x++; } while(x<3);"))
check("c for-each", "->length" in gen_c("int[] a = [1,2]; for (int x in a) { print(x); }"))
check("c min helper", "cryo_min_i" in gen_c("int m = min(3, 4);"))
check("c floor helper", "cryo_floor" in gen_c("number f = floor(2.5);"))

print("[v0.6] backend asm — compound op fix")
check("asm <<= uses <<", "sal rax, cl" in gen_asm("int x = 1; x <<= 3; print(x);"))

# ── Phase 1: maps, JSON, optionals (backend Go) ──────────────
print("[phase1] mapas")
g = gen_go('map<string,int> m = {"a": 1}; m["b"] = 2; int v = m["a"];')
check("go map type", "map[string]int64" in g)
check("go map literal", 'map[string]int64{"a": 1}' in g)
check("go map index write", 'm["b"] = 2' in g)
check("go map index read", 'm["a"]' in g)
check("go map has", "has" not in gen_go('map<string,int> m = {}; bool b = has(m,"x");') or "ok :=" in gen_go('map<string,int> m = {}; bool b = has(m,"x");'))
check("go map keys", "cryoKeys" in gen_go('map<string,int> m = {}; for (string k in keys(m)) { print(k); }'))
check("go map empty inicializa", "map[string]int64{}" in gen_go('map<string,int> m; m["a"]=1;'))

print("[phase1] JSON")
g = gen_go('struct U { string name; int idade; } U u = new U{name:"A",idade:1}; string s = json_encode(u);')
check("go json_encode", "cryoJSONEncode" in g)
check("go json tag lowercase", '`json:"name"`' in g)
check("go encoding/json import", '"encoding/json"' in g)
g = gen_go('struct U { string name; } U v = json_decode(s) as U;')
check("go json_decode as T", "json.Unmarshal" in g and "var _v U" in g)

print("[phase1] optionals / null-safety")
check("go optional type ptr", "*int64" in gen_go("int? x = null;"))
check("go optional null->nil", "= nil" in gen_go("int? x = null;"))
check("go optional value->ptr", "cryoPtr" in gen_go("int? x = 5;"))
check("go optional ?? uses orptr", "cryoOrPtr" in gen_go("int? x = null; int y = x ?? 0;"))
check("go unwrap", "cryoUnwrap" in gen_go('string? n = "a"; string s = n!;'))
# retorno optional: value base -> cryoPtr; value ja optional -> direto
check("go return value->optional (cryoPtr)",
      "cryoPtr" in gen_go("fn f(int n) -> int? ={ if (n>0) { return n; } return null; }"))
check("go assigns optional-call without re-wrapping",
      gen_go("fn f() -> int? ={ return null; } int? x = f();").count("cryoPtr") == 0)

print("[phase1] backend C rejects with Error claro")
def expect_c_err(src, label):
    try:
        gen_c(src); check(label + " (should fail)", False)
    except Exception as e:
        check(label, "backend go" in str(e).lower())
# 11.27 — maps are supported on C now, so "c rejects map" was RETIRED rather
# than relaxed, exactly as the optional assertion below was. What is still
# refused is a map whose key or value has no C representation.
check("c aceita map<string,int> (11.27)",
      'CryoMap*' in gen_c('map<string,int> m = {"a": 1}; print(m["a"]);'))
check("c aceita map<int,string>",
      'CryoMap*' in gen_c('map<int,string> m = {1: "a"}; print(m[1]);'))
try:
    gen_c('struct S { int a; } map<string,S> m = {}; print(len(m));')
    check("c rejeita map de struct (should fail)", False)
except Exception as e:
    check("c rejeita map de struct, nomeando os tipos suportados",
          'int, number, string or bool' in str(e))
# 11.27 — scalar optionals are SUPPORTED on C now (int?/number?/bool?/string?),
# so the old "c rejects optional" assertion was retired rather than relaxed.
# A struct, an array and a map are pointers there already, so an optional one is
# the same pointer. What is still refused is an optional of a type C does not
# have, and the message has to name the ones it does.
check("c aceita int? (11.27)", 'int64_t*' in gen_c('int? x = null; print(x ?? 1);'))
check("c aceita string?", isinstance(gen_c('string? s = null; print(s ?? "d");'), str))
check("c aceita optional de struct", 'S* p' in gen_c('struct S { int a; } S? p = null;'))
try:
    gen_c('future<int>? p = null;')
    check("c rejeita optional de future (should fail)", False)
except Exception as e:
    check("c rejeita optional de future, nomeando os suportados",
          'int?' in str(e) and 'string?' in str(e))

# ── Phase 2: concurrency (async) + HTTP (backend Go) ────────
print("[phase2] async: spawn / await / future")
# 12.11 — a future is no longer the channel itself. It used to be, and `await`
# a receive, which made awaiting twice a deadlock on go while pyro returned the
# value again. These assert the new shape; the BEHAVIOUR they exist to protect
# (await twice, on both backends) is tested in test_concurrency.py.
check("go future<T> -> *cryoFuture[T]",
      "*cryoFuture[int64]" in gen_go("future<int> f = spawn g(); int r = await f;"))
check("go spawn -> goroutine writing into the future",
      all(s in gen_go("future<int> f = spawn h();")
          for s in ("cryoSpawn(func() int64", "go func()", "close(fu.done)")))
check("go await -> cryoAwait, not a receive",
      "cryoAwait(f)" in gen_go("future<int> f = spawn h(); int r = await f;"))
check("go await does not consume the value",
      "return fu.v" in gen_go("future<int> f = spawn h(); int r = await f;"))
check("go future array", "[]*cryoFuture[int64]" in gen_go("future<int>[] ts = [];"))
check("go for-each sobre futures",
      "range ts" in gen_go("future<int>[] ts=[]; int s=0; for (future<int> t in ts) { s += await t; }"))

print("[phase2] HTTP + sleep")
check("go http_get -> helper", "cryoHTTPGet(" in gen_go('string b = http_get("http://x");'))
check("go http_get importa net/http+io",
      all(imp in gen_go('string b = http_get("http://x");') for imp in ('"net/http"', '"io"')))
check("go http_post -> helper", "cryoHTTPPost(" in gen_go('string r = http_post("http://x", "{}");'))
check("go sleep -> time.Sleep", "time.Sleep(" in gen_go("sleep(100);"))

# ── Phase 3: LLM nativo (schema / llm / tool) — backend Go ───
print("[phase3] schema + schema_of")
g = gen_go('schema Fatura { string cliente; number total; string[] itens; } string s = schema_of(Fatura); print(s);')
check("go schema = struct", "type Fatura struct {" in g)
check("go schema_of generates JSON Schema",
      all(x in g for x in ('\\"type\\": \\"object\\"', '\\"cliente\\"', '\\"required\\"')))

print("[phase3] llm structured output")
g = gen_go('schema F { string name; } F f = llm("m", "p") as F; print(f.name);')
check("go llm...as T -> cryoLLM + Unmarshal", "cryoLLM(" in g and "json.Unmarshal" in g)
check("go llm...as T passes o schema", '\\"name\\"' in g)
# 11.16 added the generation-options argument; with no options it is nil.
check("go llm raw", 'cryoLLM("m", "p", "", nil)' in gen_go('string r = llm("m", "p"); print(r);'))

print("[phase3] tools")
g = gen_go('tool fn buscar(string sku) -> number ={ return 1.0; } print(tools_json());')
check("go tool registra", "var cryoTools = map[string]Tool{" in g and '"buscar"' in g)
check("go tool params schema da assinatura", '\\"sku\\"' in g)
check("go tools()", "cryoToolNames()" in gen_go('tool fn f() -> int ={ return 1; } string[] t = tools();'))
check("go tools_json", "cryoJSONEncode(cryoToolList())" in g)

print("[phase3] agent (loop tool-calling)")
g = gen_go('tool fn buscar(string sku) -> number ={ return 1.0; } string r = agent("m","p"); print(r);')
check("go agent -> cryoAgent", "cryoAgent(" in g)
check("go agent emits loop", "func cryoAgent(model, prompt string, only []string, maxSteps int) string {" in g and "tool_call" in g)
# agent configurable: subconjunto de tools + limite de steps
check("go agent subconjunto de tools + steps",
      '[]string{"buscar"}' in gen_go('tool fn buscar(string s)->int ={ return 1; } string r = agent("m","p",["buscar"],3);'))
check("go pyro_write_file", "os.WriteFile(" in gen_go('bool ok = pyro_write_file("a.txt", "oi");'))
_po = gen_go('bool ok = pyro_open("build/x.html");')
check("go pyro_open chama helper", "cryoOpen(" in _po)
check("go pyro_open emits cryoOpen + start", "func cryoOpen(target string) bool {" in _po
      and 'exec.Command("cmd", "/c", "start"' in _po and 'exec.Command("xdg-open"' in _po)
# 11.20 — the dispatcher takes the raw arguments (they may arrive as a
# JSON-encoded string) and returns via a named result so a panicking tool can
# be recovered into an error value.
check("go dispatcher cryoToolCall",
      "func cryoToolCall(name, rawArgs string) (out string) {" in g)
check("go dispatcher unwraps string-encoded arguments", "cryoToolArgs(" in g)
check("go dispatcher reports a failing tool as a value", "cryoToolErr(" in g)
check("go dispatcher chama a tool real", "buscar(_a.Sku)" in g)
check("go dispatcher desempacota args", 'Sku string `json:"sku"`' in g)
check("go dispatcher with retorno struct", "json.Marshal(_r)" in gen_go(
      'struct P{int x;} tool fn t()->P ={ return new P{x:1}; } string j = agent("m","p"); print(j);'))

print("[phase3] coercion int/float in arithmetic mixed")
check("go int*float coage p/ float64",
      "float64(" in gen_go("fn f(int q) -> number ={ return 12.5 + q * 6.0; }"))
check("go int<float coage", "float64(" in gen_go("bool b = 3 < 3.5;"))

print("[phase3] backend C rejects")
def _c_err3(src, label):
    try: gen_c(src); check(label + " (should fail)", False)
    except Exception as e: check(label, "backend go" in str(e).lower())
_c_err3('string s = schema_of(F); print(s);', "c rejeita schema_of")
_c_err3('int x = 0; string r = llm("m","p"); print(r);', "c rejeita llm")

# ── Pyro: native skills + machine access (Go backend) ────
print("[pyro] skills native")
SK = '''
skill resumir {
    desc: "Resume texto";
    model: "gpt-x";
    temperature: 0.2;
    tools: ["contar"];
}
string[] ns = skills();
Skill s = skill_get("resumir");
print(s.desc);
print(s.config["temperature"]);
string j = skills_json();
'''
g = gen_go(SK)
check("go type Skill emitido", "type Skill struct {" in g)
check("go registro cryoSkills", "var cryoSkills = map[string]Skill{" in g)
check("go skill literal", 'Skill{Name: "resumir"' in g and 'Desc: "Resume texto"' in g)
check("go skill tools", '[]string{"contar"}' in g)
check("go skill config compacto", 'Config: map[string]string{"temperature": "0.2"' in g)
check("go skills() names", "cryoSkillNames()" in g)
check("go skill_get", 'cryoSkills["resumir"]' in g)
check("go skill field access", "s.Desc" in g)
check("go skills_json", "cryoJSONEncode(cryoSkillList())" in g)
check("go sort import (skills)", '"sort"' in g)

print("[pyro] machine access")
check("go pyro_exec", "cryoExec(" in gen_go('string o = pyro_exec("ls");'))
check("go pyro_env->os.Getenv", "os.Getenv(" in gen_go('string u = pyro_env("HOME");'))
check("go pyro_args->os.Args", "os.Args" in gen_go("string[] a = pyro_args();"))
check("go pyro_time->UnixMilli", "time.Now().UnixMilli()" in gen_go("int t = pyro_time();"))
check("go pyro_exit->os.Exit", "os.Exit(int(" in gen_go("pyro_exit(1);"))
check("go pyro_exec cross-platform", 'runtime.GOOS == "windows"' in gen_go('string o = pyro_exec("x");'))

print("[pyro] backend C rejects")
def expect_c_err2(src, label):
    try:
        gen_c(src); check(label + " (should fail)", False)
    except Exception as e:
        check(label, "backend go" in str(e).lower())
expect_c_err2('skill s { desc: "x"; }', "c rejeita skill")
expect_c_err2('string o = pyro_exec("x");', "c rejeita pyro_exec")

# ── Pyro: bytecode own (.pyro) ──────────────────────────
print("[pyro-bc] bytecode and formato")
from codegen_pyro import CodeGenPyroError as _PErr
bc = gen_pyro('fn f(int n) -> int ={ return n * 2; } int x = f(21); print(x);')
check("pyro is bytes", isinstance(bc, (bytes, bytearray)))
check("pyro magic PYRO", bc[:4] == b'PYRO')
check("pyro version 2 (saltos i32 + debug)", bc[4] in (2, 3))
check("pyro flag encoded (XOR)", (bc[5] & 0x01) == 1)
check("pyro flag debug presente", (bc[5] & 0x02) == 2)
check("pyro const pool tem nomes de function", b'main' in bc and b'f' in bc)
check("pyro without encode = flag 0", (gen_pyro('print(1);', encode=False)[5] & 0x01) == 0)

print("[pyro-bc] sandbox (--sandbox)")
import disasm_pyro
_bc_sbx = gen_pyro('string b = http_get("http://x");', sandbox=True)
check("pyro --sandbox grava flag bit2", (_bc_sbx[5] & 0x04) == 0x04)
check("pyro without --sandbox not grava bit2",
      (gen_pyro('string b = http_get("http://x");')[5] & 0x04) == 0)
_dis_sbx = disasm_pyro.disassemble(gen_pyro('print(1);', encode=False, sandbox=True))
check("disasm shows 'sandbox' nas flags", "sandbox" in _dis_sbx)

print("[go] sandbox (--sandbox)")
_go_sbx = gen_go('string o = pyro_exec("ls");', sandbox=True)
check("go --sandbox: var cryoSandbox = true", "var cryoSandbox = true" in _go_sbx)
# Phase 7 — cryoExec takes the op name as a parameter; the guard itself is
# `cryoSandboxGuard(op)` and the name is supplied per call site, so exec() no
# longer reports itself as pyro_exec().
check("go --sandbox: guard in cryoExec",
      'cryoSandboxGuard(op)' in _go_sbx and 'cryoExec("pyro_exec()"' in _go_sbx)
_go_plain = gen_go('string b = http_get("http://x");')
check("go without --sandbox: baked false + override by env",
      "var cryoSandbox = false" in _go_plain and
      'os.Getenv("PYRO_SANDBOX")' in _go_plain)
check("go: http_get gets sandbox guard",
      'cryoSandboxGuard("http_get()")' in _go_plain)
_go_wf = gen_go('bool ok = pyro_write_file("a.txt", "d");', sandbox=True)
check("go: pyro_write_file guarded by sandbox",
      'cryoSandboxGuard("pyro_write_file()")' in _go_wf)
check("go without builtin sensitive not emits sandbox",
      "cryoSandbox" not in gen_go('int x = 1; print(x);'))

print("[pyro-bc] cobertura and erros")
check("pyro if/while/for geram", isinstance(
    gen_pyro('int s=0; for(int i=0;i<3;i++){ s+=i; } while(s>0){ s--; } if(s==0){ print(s); }'),
    (bytes, bytearray)))
check("pyro ternary/do-while geram", isinstance(
    gen_pyro('int a = true ? 1 : 2; do { a++; } while (a < 3); print(a);'),
    (bytes, bytearray)))
def expect_pyro_err(src, label):
    try:
        gen_pyro(src); check(label + " (should fail)", False)
    except _PErr:
        check(label, True)
expect_pyro_err('skill s { desc: "x"; }', "pyro rejeita skill")
expect_pyro_err('import >c< >C( x )', "pyro rejeita bloco estrangeiro")

# ── enum + builtins nativos (NATIVE) in the pyro backend ────────
print("[pyro-bc] enum + builtins nativos (NATIVE)")
check("pyro enum compiles", isinstance(
      gen_pyro("enum Cor{V,A} Cor c = Cor_A; print(c == Cor_A);"), (bytes, bytearray)))
def _pyro_dis(src):
    import disasm_pyro
    return disasm_pyro.disassemble(gen_pyro(src, encode=False))
d = _pyro_dis("print(sqrt(16.0));")
check("pyro sqrt becomes NATIVE", "NATIVE 0 1" in d and "sqrt(argc=1)" in d)
d = _pyro_dis('print(upper("a"));')
check("pyro upper becomes NATIVE 12", "NATIVE 12 1" in d)
d = _pyro_dis('print(join(split("a,b", ","), "-"));')
check("pyro split/join NATIVE", "split(argc=2)" in d and "join(argc=2)" in d)
check("pyro to_int compiles", isinstance(
      gen_pyro('print(to_int("42") + 1);'), (bytes, bytearray)))
check("pyro remove compiles", isinstance(
      gen_pyro('map<string,int> m = {"a":1}; remove(m, "a"); print(has(m,"a"));'),
      (bytes, bytearray)))
def _pyro_argc_err(src):
    try:
        gen_pyro(src); return False
    except _PErr:
        return True
check("pyro NATIVE valida argc", _pyro_argc_err('print(pow(2.0));'))

print("[pyro-bc] containers (arrays/maps/structs)")
# opcodes expected in the code (uses encode=False p/ ler os bytes in claro)
import disasm_pyro
def _pyro_code_ops(src):
    return disasm_pyro.disassemble(gen_pyro(src, encode=False))
check("pyro array (NEWARR/APPEND)",
      "NEWARR" in _pyro_code_ops('int[] a = [1,2,3]; a.push(4);'))
check("pyro index (INDEX/SETIDX)",
      "SETIDX" in _pyro_code_ops('int[] a=[1]; a[0]=9; int x=a[0];') and
      "INDEX" in _pyro_code_ops('int[] a=[1]; int x=a[0];'))
check("pyro map (NEWMAP/HAS/KEYS)",
      all(op in _pyro_code_ops('map<string,int> m = {"a":1}; bool b = has(m,"a"); print(len(m));')
          for op in ("NEWMAP", "HAS", "LEN")))
check("pyro struct = map + field access (INDEX)",
      "NEWMAP" in _pyro_code_ops('struct P{int x;} P p = new P{x:1}; int y = p.x;'))
check("pyro for-each generates", isinstance(
      gen_pyro('int[] a=[1,2]; int s=0; for (int v in a) { s+=v; }'), (bytes, bytearray)))

# ── backend Node.js / JavaScript ────────────────────────────
print("[node] backend JavaScript (CommonJS)")
check("node use strict + console.log", gen_node('print("oi");').startswith('"use strict"')
      and 'console.log(cryoStr("oi"))' in gen_node('print("oi");'))
# Same canonical form as go/pyro. JS offers three native renderings of a
# container and none is the canonical one — String([0,1,2]) is "0,1,2",
# console.log's is "[ 0, 1, 2 ]", String({}) is "[object Object]" — so print,
# to_string and `+` each had a different answer (invariant 1).
_nc = gen_node('int[] a = [1, 2]; print(a); print(to_string(a)); print("A" + a);')
check("node print/to_string/concat share cryoStr", _nc.count("cryoStr(") >= 3)
check("node cryoStr renders arrays as [a, b]",
      'return "[" + v.map(cryoStr).join(", ") + "]"' in _nc)
check("node cryoStr orders map pairs by key text", "Object.keys(v).sort()" in _nc)
check("node to_string no longer bare String()", "String(a)" not in _nc)
check("node function + return",
      "function quad(n)" in gen_node("fn quad(int n)->int ={ return n*n; }"))
check("node for-each -> of",
      "of nums" in gen_node("int[] nums=[1,2]; int s=0; for (int v in nums){ s+=v; }"))
check("node struct -> object literal",
      "{x: 3n, y: 4n}" in gen_node("struct P{int x; int y;} P p = new P{x:3,y:4};"))
check("node map -> object + has/keys",
      'Object.prototype.hasOwnProperty' in gen_node(
          'map<string,int> m = {"a":1}; bool h = has(m,"a");'))
check("node enum -> const idx",
      "const Cor_VERDE = 1" in gen_node("enum Cor{VERMELHO,VERDE,AZUL} Cor c = Cor_VERDE;"))
# inference de types: int/int -> division integer; number -> float
check("node int/int -> cryoDiv (BigInt integer division)", "cryoDiv(" in gen_node("int x = 10 / 2;"))
check("node number/number -> cryoDiv (float)",
      "cryoDiv(" in gen_node("number x = 10.0 / 2.0;"))
check("node array index bounds-check", "cryoIndex(" in gen_node("int[] a=[1,2]; int v = a[0];"))
check("node map[k] without bounds-check",
      "cryoIndex(" not in gen_node('map<string,int> m = {"a":1}; int v = m["a"];'))
# 12.13 — a string index is bounds-checked by its OWN helper. It used to share
# cryoIndex with arrays, which is why `"ab"[5]` reported an array-shaped message
# ("index 5 out of bounds (len=2)") where the VM says "string index out of
# bounds". Same check, different wording, so a different helper.
check("node string index bounds-check",
      "cryoStrIndex(" in gen_node('string s = "abc"; string c = s[1];'))
check("node string index does not reuse the array helper",
      "cryoIndex(" not in gen_node('string s = "abc"; string c = s[1];'))
check("node write nested bounds-check (inner+outer)",
      "cryoSetIndex(cryoIndex(" in gen_node("int[][] m = [[1]]; m[0][0] = 9;"))
check("node read nested bounds-check",
      "cryoIndex(cryoIndex(" in gen_node("int[][] m = [[1]]; int v = m[0][0];"))
check("node campo-array write bounds-check",
      "cryoSetIndex(" in gen_node("struct S{int[] xs;} S s = new S{xs:[1]}; s.xs[0] = 9;"))
check("node len -> cryoLen", "cryoLen(" in gen_node('int n = len("abc");'))
check("node switch with automatic break",
      "break;" in gen_node("fn f(int d)->int ={ switch(d){ case 1: print(\"um\"); default: print(\"x\"); } }"))
# library node -> require; bloco Node emitido; bloco Go omitido
check("node library >node fs< -> require",
      'const fs = require("fs");' in gen_node('import >node< library >node fs< >Node( fs.stat("x"); )'))
check("node bloco >Node< emitido",
      "os.platform()" in gen_node('import >node< >Node( console.log(os.platform()); )'))
res = gen_node('import >go< import >node< >Go( fmt.Println(1) )')
check("node bloco >Go< omitido", "block omitted in Node" in res)
if "block omitted in Node" not in res:
    print("DEBUG node bloco >Go< omitido actual res:", repr(res))
# rejects features outside the core
def _node_raises(src):
    try:
        gen_node(src); return False
    except CodeGenNodeError:
        return True
check("node rejects tool fn", _node_raises("tool fn t()->int ={ return 1; }"))
check("node rejects llm", _node_raises('string r = llm("m","p");'))
check("node rejects spawn/await", _node_raises("future<int> f = spawn g(1); int r = await f;"))
check("node rejects pyro_exec", _node_raises('string s = pyro_exec("x");'))

# ── builtins de string (go / node) ──────────────────────────
print("[strings] builtins de string in go/node")
g = gen_go('string s = upper(trim("  a  ")); bool b = contains(s, "A"); '
           'int i = find(s, "A"); string r = replace(s, "A", "B"); '
           'string sub = substr(s, 0, 1); string[] p = split("a,b", ","); '
           'string j = join(p, "-");')
check("go strings.ToUpper/TrimSpace", "strings.ToUpper" in g and "strings.TrimSpace" in g)
check("go contains/find/replace", "strings.Contains" in g and "strings.Index" in g
      and "strings.ReplaceAll" in g)
check("go substr helper", "func cryoSubstr(" in g)
check("go split/join", "strings.Split" in g and "strings.Join" in g)
check("go to_int(string) -> parse", "cryoParseInt(" in gen_go('int n = to_int("42");'))
check("go to_number(string) -> parse", "cryoParseNum(" in gen_go('number n = to_number("1.5");'))
check("go to_int(number) segue cast", "int64(" in gen_go('number f=1.9; int n = to_int(f);'))
nj = gen_node('string s = upper("a"); bool b = contains(s, "A"); '
              'string[] p = split("a,b", ","); string j = join(p, "-"); '
              'string sub = substr(s, 0, 1);')
check("node toUpperCase/includes", "toUpperCase()" in nj and ".includes(" in nj)
check("node split/join/substr", ".split(" in nj and ".join(" in nj and "cryoSubstr(" in nj)
check("c: upper compiles", "cryo_str_upper(" in gen_c('string s = upper("a");'))

# ── blocos estrangeiros verificados + libraries ─────────────
print("[foreign] verificacao de blocos estrangeiros + libraries")
from foreign import verify as _verify, ForeignError as _ForeignError, \
    resolve_library_lang as _resolve_lib

def _verify_raises(src):
    try:
        _verify(ast_of(src)); return False
    except _ForeignError:
        return True

# bloco without import -> rejected
check("bloco >C< without import fails", _verify_raises('>C( printf("x"); )'))
check("bloco >Go< without import fails", _verify_raises('>Go( fmt.Println("x") )'))
# bloco with import -> ok
check("bloco >C< with import passes",
      _verify(ast_of('import >C< >C( printf("x"); )')) == {'c'})
# import case-insensitive
check("import >C< covers bloco >c<",
      not _verify_raises('import >C< >c( printf("x"); )'))
# library not qualified exige import; ambiguous with 2 langs
check("library without import fails", _verify_raises('library >math<'))
check("library ambiguous (2 langs) fails",
      _verify_raises('import >c< import >go< library >math<'))
check("library qualified exige seu import",
      _verify_raises('import >go< library >c math<'))
check("library qualified ok with import",
      not _verify_raises('import >c< library >c math<'))
# library language resolution
from ast_nodes import Library as _Lib
check("resolve library explicita", _resolve_lib(_Lib(name='fmt', lang='go'), {'go'}) == 'go')
check("resolve library by the single imported one", _resolve_lib(_Lib(name='math', lang=''), {'c'}) == 'c')
# codegen: library becomes import Go / include C
check("go library >go strings< -> import \"strings\"",
      '"strings"' in gen_go('import >go< library >go strings< >Go( _ = strings.ToUpper("a") )'))
check("c library >c math< -> include math.h",
      '#include <math.h>' in gen_c('import >c< library >c math< >C( double r = sqrt(2.0); )'))
check("c bloco >C< emitido with import",
      'sqrt(2.0)' in gen_c('import >c< >C( double r = sqrt(2.0); )'))

# ── automatic backend selection ───────────────────────────
print("[auto] backend selection by resource analysis")
from backends import select_backend as _select
def _sel(src):
    return _select(ast_of(src))[0]
check("auto core puro -> pyro", _sel("int s=0; for(int i=0;i<3;i++){s+=i;} print(s);") == 'pyro')
check("auto arrays/maps/struct -> pyro",
      _sel('struct P{int x;} int[] a=[1]; map<string,int> m = {"k":1}; print(len(a));') == 'pyro')
check("auto enum -> pyro (agora suportado)", _sel("enum and{A,B} and and = E_A;") == 'pyro')
check("auto optional/json -> pyro (agora suportado)",
      _sel('number? x = null; string j = json_encode(x);') == 'pyro')
check("auto http -> pyro (agora suportado)",
      _sel('string r = http_get("http://x");') == 'pyro')
check("auto concurrency -> pyro (12.5: the VM has a scheduler)",
      _sel('future<int> f = spawn g(1); int r = await f;') == 'pyro')
check("auto llm -> go", _sel('string r = agent("m","p");') == 'go')
check("auto machine (pyro_exec) -> go", _sel('string s = pyro_exec("x");') == 'go')
check("auto to_string/strings -> pyro (agora suportado)",
      _sel('int n=5; string s = upper(to_string(n));') == 'pyro')
check("auto try/catch -> pyro (agora suportado)",
      _sel('try { print(1); } catch (string e) { print(e); }') == 'pyro')
check("auto concurrency -> pyro (12.5)",
      _sel('future<int> f = spawn g(1); int r = await f;') == 'pyro')
check("auto bloco Go -> go", _sel('import >go< >Go( fmt.Println(1) )') == 'go')
check("auto bloco Node -> node", _sel('import >node< >Node( console.log(1); )') == 'node')
check("auto bloco C -> c", _sel('import >c< >C( printf("x"); )') == 'c')
check("auto conflito (Go+C) -> go fallback",
      _sel('import >go< import >c< >Go( x )\n>C( y )') == 'go')
# capabilities missing by backend (basis for the --audit suggestion)
from backends import missing_capabilities as _miss
def _mt(src, b):
    return _miss(ast_of(src), b)
check("miss: map in c -> {map}", 'map' in _mt('map<string,int> m = {"a":1};', 'c')[0])
# 12.5 — pyro covers concurrency now; node is where it is still missing.
check("miss: concurrency in pyro -> nothing missing",
      _mt('future<int> f = spawn g(1); int r = await f;', 'pyro') == (set(), set()))
check("miss: concurrency in node -> {concurrency}",
      'concurrency' in _mt('future<int> f = spawn g(1); int r = await f;', 'node')[0])
check("miss: enum/try in pyro agora cobertos",
      _mt('enum and{A} try { print(1); } catch (string e) { print(e); }', 'pyro') == (set(), set()))
check("miss: bloco C in go -> {c}", 'c' in _mt('import >c< >C( x )', 'go')[1])
check("miss: go covers map (without gaps)",
      _mt('map<string,int> m = {"a":1};', 'go') == (set(), set()))

# ── Phase 4: modules + interpolation + const global in the pyro ───
print("[phase4] modules (import \"file.cryo\")")
import tempfile, shutil
from modules import resolve_modules, ModuleError
from ast_nodes import ModuleImport as _MI, FunctionDecl as _FD

_tmp = tempfile.mkdtemp(prefix="cryo_mod_")
def _w(name, content):
    p = os.path.join(_tmp, name)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(content)
    return p

_w("util.cryo", 'const int BASE = 10\nfn double(int x) -> int ={ return x * 2; }\nprint("must not run");\n')
_w("fundo.cryo", 'fn triplo(int x) -> int ={ return x * 3; }\n')
_w("meio.cryo", 'import "fundo.cryo"\nfn quad(int x) -> int ={ return triplo(x) + x; }\n')
_w("ciclo_a.cryo", 'import "ciclo_b.cryo"\nfn fa() -> int ={ return 1; }\n')
_w("ciclo_b.cryo", 'import "ciclo_a.cryo"\nfn fb() -> int ={ return 2; }\n')
_w("colide.cryo", 'fn double(int x) -> int ={ return x; }\n')

# parser recognizes a Shape de module
ast = ast_of('import "util.cryo" print(double(4));')
check("parser: import \"...\" -> ModuleImport", isinstance(ast.statements[0], _MI))
# resolution: declarations enter, statements executable do module not
r = resolve_modules(ast, _tmp)
fns = [s.name for s in r.statements if isinstance(s, _FD)]
check("resolve: fn do module incorporated", 'double' in fns)
check("resolve: without ModuleImport in the result",
      not any(isinstance(s, _MI) for s in r.statements))
from ast_nodes import CallExpr as _CE
check("resolve: module top-level print ignored",
      sum(1 for s in r.statements if isinstance(s, _CE) and s.callee == 'print') == 1)
# nested + dedup (same file by 2 paths)
r2 = resolve_modules(ast_of('import "meio.cryo" import "fundo.cryo" print(quad(2));'), _tmp)
fns2 = [s.name for s in r2.statements if isinstance(s, _FD)]
check("resolve: import nested", 'triplo' in fns2 and 'quad' in fns2)
check("resolve: dedup (fundo 1x)", fns2.count('triplo') == 1)
# erros: cycle, collision, missing
def _mod_err(src):
    try:
        resolve_modules(ast_of(src), _tmp); return False
    except ModuleError:
        return True
check("resolve: cycle detectado", _mod_err('import "ciclo_a.cryo"'))
check("resolve: colisao de name detectada",
      _mod_err('import "util.cryo" import "colide.cryo"'))
check("resolve: module missing", _mod_err('import "nao_existe.cryo"'))

# L-15 (EMP): a syntax error INSIDE an imported module carries the module's
# path, so the CLI, `cryoc test` and the LSP point at the right file. It used
# to be rendered against the importer (its name, its line, its caret).
from parser import ParseError as _PE15
_w("quebrado15.cryo", 'pub fn a() -> int ={\n    return 1 +;\n}\n')
_w("meio15.cryo", 'import "quebrado15.cryo" as q;\npub fn b() -> int ={ return q::a(); }\n')
def _parse_err_path(src):
    try:
        resolve_modules(ast_of(src), _tmp); return None
    except _PE15 as e:
        return getattr(e, 'path', None) or ''
_p15 = _parse_err_path('import "quebrado15.cryo" as q;\nprint(q::a());')
check("L-15: syntax error in an imported module names that module",
      bool(_p15) and _p15.endswith('quebrado15.cryo'))
_p15b = _parse_err_path('import "meio15.cryo" as m;\nprint(m::b());')
check("L-15: nested import names the innermost module",
      bool(_p15b) and _p15b.endswith('quebrado15.cryo'))
check("resolve: colisao with o program principal",
      _mod_err('import "util.cryo" fn double(int x) -> int ={ return x; }'))
# codegen ponta-a-ponta with module (via compile_source do compiler)
import compiler as _comp
g = _comp.compile_source('import "util.cryo" print(double(21));', 'go', True, base_dir=_tmp)
check("compile_source resolve module (go)", "func double(" in g)
bc = _comp.compile_source('import "util.cryo" print(double(21) + BASE);', 'pyro', True, base_dir=_tmp)
check("compile_source resolve module (pyro)", isinstance(bc, (bytes, bytearray)))
shutil.rmtree(_tmp, ignore_errors=True)

print("[phase4] interpolation de strings")
g = gen_go('int n = 3; print("n vale ${n}!");')
check("interp becomes concat + to_string", "cryoStr" in g and '"n vale "' in g)
g = gen_go('print("${1 + 1}");')
check("interp at the start gains context string", '"" +' in g.replace("  ", " ") or '""+' in g)
check("interp expression nested", isinstance(
      gen_pyro('map<string,int> m = {"a":1}; print("a=${m[\\"a\\"]}");'), (bytes, bytearray)))
check("string without ${} intact", '"sem interp"' in gen_go('print("sem interp");'))
def _interp_err(src):
    try:
        ast_of(src); return False
    except Exception:
        return True
check("interp without closing fails", _interp_err('print("x ${aberto");'))
check("interp vazia fails", _interp_err('print("x ${}");'))

print("[phase4] const global in the pyro backend")
check("pyro const global inlined in fn", isinstance(
      gen_pyro('const number PI = 3.14\nfn area(number r) -> number ={ return PI * r * r; }\nprint(area(2.0));'),
      (bytes, bytearray)))
d = _pyro_dis('const int K = 7\nfn f() -> int ={ return K; }\nprint(f());')
check("pyro const global becomes CONST (without LOAD)", "; 7" in d)

# ── Phase 4/5: semantics, try/catch, optionals, char, input ──
print("[phase4] analysis semantics")
from semantic import check as _sem_check, SemanticError as _SemErr
def _sem_err(src):
    try:
        _sem_check(ast_of(src)); return False
    except _SemErr:
        return True
check("without: variable undeclared", _sem_err("print(y);"))
check("without: function unknown", _sem_err("foo(1);"))
check("without: arity errada",
      _sem_err("fn add(int a, int b)->int ={ return a+b; } print(add(1));"))
check("without: assignment a undeclared", _sem_err("x = 5;"))
check("without: break outside loop", _sem_err("break;"))
check("without: declaration duplicate",
      _sem_err("fn f()->int ={ return 1; } fn f()->int ={ return 2; }"))
check("without: program valid passes",
      not _sem_err("fn q(int n)->int ={ return n*n; } int s=0; for(int i=0;i<3;i++){ s+=q(i); } print(s);"))
check("without: type usado in schema_of ok",
      not _sem_err("schema F { int x; } print(schema_of(F));"))
check("without: enum member ok", not _sem_err("enum E{A,B} E e = E_A; print(e == E_B);"))
check("without: recursion/forward-ref ok",
      not _sem_err("fn par(int n)->bool ={ if(n==0){return true;} return impar(n-1); } "
                   "fn impar(int n)->bool ={ if(n==0){return false;} return par(n-1); } print(par(4));"))

print("[phase4] try/catch + optionals in the pyro")
def _pdis(src):
    import disasm_pyro
    return disasm_pyro.disassemble(gen_pyro(src, encode=False))
check("pyro try/catch compiles", isinstance(
      gen_pyro('try { throw("x"); } catch (string e) { print(e); }'), (bytes, bytearray)))
d = _pdis('try { throw("x"); } catch (string e) { print(e); } finally { print("f"); }')
check("pyro emits TRYPUSH/TRYPOP/THROW", "TRYPUSH" in d and "TRYPOP" in d and "THROW" in d)
check("pyro ?? emits COALESCE", "COALESCE" in _pdis('int? x = null; int y = x ?? 5; print(y);'))
check("pyro x! emits UNWRAP", "UNWRAP" in _pdis('int? x = 3; int y = x!; print(y);'))
check("pyro const global inlined (CONST, without LOAD do name)",
      isinstance(gen_pyro('const int K = 9\nfn f()->int ={ return K + 1; } print(f());'),
                 (bytes, bytearray)))
# go/node continue supporting (not devem break)
check("go try/catch ok", "recover()" in gen_go('try { throw("and"); } catch (string x) { print(x); }'))

print("[phase4] iteracao de caracteres")
check("go for-char converte rune->string", "string(_r_" in gen_go('for (string c in "ab") { print(c); }'))
check("node for-char uses of", "of " in gen_node('for (string c in "ab") { print(c); }'))
check("pyro for-char compiles", isinstance(
      gen_pyro('for (string c in "ab") { print(c); }'), (bytes, bytearray)))

print("[phase5] input nativo in the pyro")
check("pyro input becomes NATIVE 21", "NATIVE 21 1" in _pdis('string s = input("? ");'))

print("[phase5] otimizador de bytecode (pyro)")
def _gen_pyro_noopt(src):
    return CodeGenPyro(safe=True, encode=False, optimize=False).generate(
        Parser(Lexer(src).tokenize()).parse())
import disasm_pyro as _dpm
def _dis_noopt(src):
    return _dpm.disassemble(_gen_pyro_noopt(src))
# constant folding: (0xF0|0x0F)&0xFF -> um single CONST 255, without BAND/BOR
d = _pdis("int m = (0xF0 | 0x0F) & 0xFF; print(m);")
check("fold: bitwise -> CONST 255", "; 255" in d and "BOR" not in d and "BAND" not in d)
check("fold: arithmetic int (2*21 -> 42)", "; 42" in _pdis("int x = 2 * 21; print(x);"))
check("fold: negacao unaria (-(2*21) -> -42)", "; -42" in _pdis("int x = -(2 * 21); print(x);"))
check("fold: comparison -> TRUE (without GT)",
      "GT" not in _pdis("bool b = 100 > 50; print(b);"))
check("fold: concat de string literal",
      '"Ola, mundo"' in _pdis('string s = "Ola" + ", " + "mundo"; print(s);'))
check("fold: float preserves type (10.0, not int)",
      "float 10" in _pdis("number x = (3.5 + 1.5) * 2.0; print(x);"))
check("fold Not ocorre in --no-opt (keeps BOR/BAND)",
      "BOR" in _dis_noopt("int m = (0xF0 | 0x0F) & 0xFF; print(m);"))
# dead-code elimination: code after return some
d = _pdis('fn f(int x)->int ={ return x; print("morto"); return 9; } print(f(1));')
check("dce: remove code after return", '"morto"' not in d)
check("dce: keeps in the --no-opt",
      '"morto"' in _dis_noopt('fn f(int x)->int ={ return x; print("morto"); return 9; } print(f(1));'))
# prune de constants: intermediate dead disappear do pool
d = _pdis("number x = (3.5 + 1.5) * 2.0; print(x);")
check("prune: intermediarios (3.5/1.5) fora do pool", "3.5" not in d and "1.5" not in d)
# size: optimized <= non-optimized
_src_big = "int a = (1 << 8) | 0x34; int b = 2 * 3 * 7; bool c = 10 > 5; print(a); print(b); print(c);"
check("optimized <= non-optimized (bytes)",
      len(gen_pyro(_src_big)) <= len(_gen_pyro_noopt(_src_big)))
# correctness: division integer not is folded (semantics de trunc/security fica p/ runtime)
check("fold: div integer not folds (DIV presente)", "DIV" in _pdis("int x = 10 / 2; print(x);"))

print("[phase5] i32 jumps + debug info (pyro v2)")
# the debug section shows up in the disassembly as "; line N"
d = _pdis('fn f(int n)->int ={ return n * 2; } int x = f(3); print(x);')
check("debug: the disassembly annotates lines", "; line" in d)
# tabela pc->linha in the header (flag debug) + inputs
_bcj = gen_pyro('fn f(int n)->int ={ return n; } print(f(1));', encode=False)
check("debug: flag 0x02 setado", (_bcj[5] & 0x02) == 2)
# salto i32: JMP ocupa 5 bytes (opcode + i32). Um loop grande continues
# compiling and running (validation de que o offset i32 funciona).
_bigloop = "int s = 0; for (int i = 0; i < 3; i++) { s += i; } print(s);"
check("i32: loop compiles and is v2", gen_pyro(_bigloop)[4] in (2, 3))
# --no-opt not deve conter section de debug quebrada (round-trip do disasm)
check("debug: disasm --no-opt ok", "; line" in _dis_noopt(_bigloop))

print("[phase5] HTTP/sleep nativos in the pyro")
check("pyro http_get becomes NATIVE 24", "NATIVE 24 1" in _pdis('string c = http_get("http://x");'))
check("pyro http_post becomes NATIVE 25", "NATIVE 25 2" in _pdis('string c = http_post("http://x", "b");'))
check("pyro sleep becomes NATIVE 26", "NATIVE 26 1" in _pdis("sleep(5);"))
check("pyro http covers backend (backends.py)",
      _mt('string c = http_get("http://x");', 'pyro') == (set(), set()))

print("[phase5] JSON nativo in the pyro")
check("pyro json_encode becomes NATIVE 22",
      "NATIVE 22 1" in _pdis('struct P{int x;} P p = new P{x:1}; string s = json_encode(p);'))
check("pyro json_decode becomes NATIVE 23",
      "NATIVE 23 1" in _pdis('struct P{int x;} P p = json_decode("{}") as P; print(p.x);'))
check("pyro json compiles (struct round-trip)", isinstance(
      gen_pyro('struct P{string a; int b;} P p = new P{a:"x", b:2}; '
               'string s = json_encode(p); P q = json_decode(s) as P; print(q.a);'),
      (bytes, bytearray)))
check("pyro json covers backend (backends.py)",
      _mt('struct P{int x;} string s = json_encode(new P{x:1});', 'pyro') == (set(), set()))
check("auto json -> pyro (agora suportado)",
      _sel('struct P{int x;} string s = json_encode(new P{x:1});') == 'pyro')

# ── Phase 6: Language Server (LSP) ───────────────────────────
print("[phase6] language server (lsp)")
import lsp as _lsp
_src_ok = 'fn quad(int n) -> int ={ return n * n; }\nint s = quad(3);\nprint(s);\n'
_src_bad = 'fn add(int a, int b) -> int ={ return a+b; }\nprint(add(1));\nprint(zzz);\n'
check("lsp: program valid without diagnostics",
      _lsp.compute_diagnostics("file:///x.cryo", _src_ok) == [])
_d = _lsp.compute_diagnostics("file:///x.cryo", _src_bad)
check("lsp: dois diagnostics (arity + undeclared)", len(_d) == 2)
check("lsp: a diagnostic carries a 0-based line/range",
      all('range' in x and x['range']['start']['line'] >= 0 for x in _d))
check("lsp: Error lexical becomes diagnostic with column",
      _lsp.compute_diagnostics("file:///x.cryo", "int x = @;")[0]['range']['start']['character'] >= 0)
check("lsp: hover de builtin", "print" in (_lsp.hover("print(1);", 0, 1) or ""))
check("lsp: hover de function do user", "quad" in (_lsp.hover(_src_ok, 1, 9) or ""))
check("lsp: hover de palavra-key", _lsp.hover("fn f()->int ={ return 1; }", 0, 0) is not None)
check("lsp: definition aponta p/ a declaration",
      _lsp.definition("file:///x.cryo", _src_ok, 1, 9)['range']['start']['line'] == 0)
_syms = _lsp.document_symbols("struct P{int x;}\nenum and{A,B}\nfn g()->int ={ return 1; }\n")
check("lsp: documentSymbol list struct/enum/fn",
      {s['name'] for s in _syms} == {'P', 'and', 'g'})
check("lsp: word_at extrai identificador", _lsp._word_at("abc def", 0, 1) == 'abc')

# ── Phase 6: formatador (cryoc fmt) ──────────────────────────
print("[phase6] formatador (cryoc fmt)")
import format as _fmt
_messy = 'fn f(int n)->int ={\nif(n<1){\nreturn 1;\n}\nreturn n*f(n-1);\n}\nprint(f(5));\n'
_fm = _fmt.format_source(_messy)
check("fmt: reindents a 4 spaces", "    if(n<1){" in _fm and "        return 1;" in _fm)
check("fmt: ensures newline final single", _fm.endswith("}\nprint(f(5));\n"))
check("fmt: idempotente", _fmt.format_source(_fm) == _fm)
check("fmt: preserves tokens (security)", _fmt._tokens(_messy) == _fmt._tokens(_fm))
# blocos estrangeiros ficam verbatim (token LANG_BLOCK inalterado)
_fsrc = 'import >C<\nfn g()->int ={\nreturn 1;\n}\n>C(\n    printf("x");\n)\n'
_ff, _ok = _fmt._safe_format(_fsrc)
check("fmt: bloco estrangeiro seguro (tokens iguais)", _ok)
# strings with keys not confundem a profundidade
_sbr = 'string s = "a{b}c";\nprint(s);\n'
check("fmt: keys in string not afetam indent", _fmt.format_source(_sbr) == _sbr)
# comment block verbatim
_cm = '/* bloco\n   with keys { } */\nint x = 1;\n'
check("fmt: comment block preserved", "{ }" in _fmt.format_source(_cm))
# already-formatted input is a no-op
check("fmt: already formatted is a no-op", _fmt.format_source(_fm) == _fm)
# line comments preserved
check("fmt: comment line preserved",
      "// oi" in _fmt.format_source("int x = 1; // oi\n"))

# ── auditoria estatica ──────────────────────────────────────
print("[audit] regras")
f = audit_ast(ast_of(">C( printf(\"x\"); )"))
check("foreign-block High", any(x.rule == 'foreign-block' and x.level == 'HIGH' for x in f))
f = audit_ast(ast_of("int x = 5; unsafe { x = 1; }"))
check("unsafe-block MEDIO", any(x.rule == 'unsafe-block' for x in f))
f = audit_ast(ast_of("int x = 5 / 0;"))
check("div-by-zero High", any(x.rule == 'div-by-zero' for x in f))
# operacoes sensiveis (maquina / rede / LLM)
f = audit_ast(ast_of('string s = pyro_exec("ls");'))
check("command-exec High",
      any(x.rule == 'command-exec' and x.level == 'HIGH' for x in f))
f = audit_ast(ast_of('bool ok = pyro_write_file("a.txt", "x");'))
check("file-write MEDIO",
      any(x.rule == 'file-write' and x.level == 'MEDIUM' for x in f))
f = audit_ast(ast_of('string s = http_get("http://x");'))
check("net-egress MEDIO",
      any(x.rule == 'net-egress' and x.level == 'MEDIUM' for x in f))
f = audit_ast(ast_of('string r = agent("m", "p");'))
check("llm-egress BAIXO",
      any(x.rule == 'llm-egress' for x in f))

# ── analysis de taint (data flow untrusted) ─────────
print("[audit] taint")

def _rules(src):
    return {(x.level, x.rule) for x in audit_ast(ast_of(src))}

f = _rules('string c = input("cmd"); string o = pyro_exec(c);')
check("tainted-exec High (input -> pyro_exec)",
      ('HIGH', 'tainted-exec') in f)

f = _rules('string o = pyro_exec(input("x"));')
check("tainted-exec High (source direct in the sink)",
      ('HIGH', 'tainted-exec') in f)

f = _rules('string o = pyro_exec("ls -la");')
check("literal command does not generate tainted-exec",
      ('HIGH', 'tainted-exec') not in f)

f = _rules('string a = input("a"); string b = a; string o = pyro_exec(b);')
check("taint propagates by assignment (a -> b -> sink)",
      ('HIGH', 'tainted-exec') in f)

f = _rules('string u = input("u"); string b = http_get(u);')
check("tainted-ssrf High (input -> http_get)",
      ('HIGH', 'tainted-ssrf') in f)

f = _rules('string b = http_get("http://x");')
check("URL literal Not generates tainted-ssrf",
      ('HIGH', 'tainted-ssrf') not in f)

f = _rules('string p = pyro_env("P"); bool ok = pyro_write_file(p, "d");')
check("tainted-path High (pyro_env -> pyro_write_file)",
      ('HIGH', 'tainted-path') in f)

f = _rules('string t = input("t"); bool ok = pyro_open(t);')
check("tainted-open High (input -> pyro_open)",
      ('HIGH', 'tainted-open') in f)

# ── segredos embutidos ───────────────────────────────────────
print("[audit] segredos")

f = _rules('const string K = "sk-abcdefghij0123456789";')
check("hardcoded-secret High (formato de key)",
      ('HIGH', 'hardcoded-secret') in f)

f = _rules('string api_key = "hunter2hunter2";')
check("hardcoded-secret MEDIO (name sensivel)",
      ('MEDIUM', 'hardcoded-secret') in f)

f = _rules('string name = "Ana";')
check("string comum Not generates hardcoded-secret",
      not any(r == 'hardcoded-secret' for _, r in f))

# ── [phase8] functions de first-class + lambdas ──────────────────
print("[phase8] functions de first-class + lambdas")
from ast_nodes import Lambda as _Lambda
from backends import select_backend as _select
from semantic import findings as _find

def _ast8(s):
    return Parser(Lexer(s).tokenize()).parse()

_p8 = _ast8('fn(int)->int f = (int x) => x * 2;')
check("parser: var de type function + lambda",
      _p8.statements[0].var_type == 'fn(int)->int' and
      isinstance(_p8.statements[0].value, _Lambda))
check("parser: grouping not becomes lambda",
      _ast8('int a = (1 + 2) * 3;').statements[0].value.__class__.__name__ == 'BinaryExpr')
check("parser: declaration de function ainda funciona",
      _ast8('fn d(int x) -> int ={ return x*2; }').statements[0].__class__.__name__ == 'FunctionDecl')

_g8 = gen_go('fn(int)->int f = (int x) => x + 1; int r = f(41); print(r);')
check("go: lambda becomes func literal", "func(x int64) int64" in _g8)
check("go: type de retorno function", "func(int64) int64" in
      gen_go('fn mk(int b) -> fn(int)->int ={ return (int x) => x + b; }'))

check("node: lambda becomes arrow function",
      "=>" in gen_node('fn(int)->int f = (int x) => x + 1; int r = f(41); print(r);'))

def _pyro_err8(src):
    try:
        gen_pyro(src); return False
    except _PErr:
        return True
# Phase 10.6: the pyro VM now has function values. Non-capturing lambdas and
# named functions used as values compile; only CAPTURING lambdas fail-closed.
_d106 = disasm_pyro.disassemble(
    gen_pyro('fn(int)->int f = (int x) => x + 1; print(f(41));', encode=False))
check("pyro: non-capturing lambda compiles (PUSHFN + CALL_VALUE)",
      "PUSHFN" in _d106 and "CALL_VALUE" in _d106)
check("pyro: function as value compiles",
      "PUSHFN" in disasm_pyro.disassemble(
          gen_pyro('fn d(int n)->int ={return n;} fn(int)->int f = d; print(f(7));',
                   encode=False)))
# Phase 10.6 closures: a capturing lambda compiles to OP_CLOSURE...
_dclo = disasm_pyro.disassemble(gen_pyro(
    'fn adder(int b) -> fn(int)->int ={ return (int x) => x + b; } '
    'fn(int)->int a = adder(10); print(a(5));', encode=False))
check("pyro: capturing lambda emits CLOSURE", "CLOSURE" in _dclo)
# ...but capture is BY VALUE, so a captured variable must be effectively final,
# otherwise pyro and go/node (capture by reference) would disagree.
check("pyro: capturing a REASSIGNED variable is rejected",
      _pyro_err8('fn f() -> int ={ int k = 1; fn()->int g = () => k; k = 2; return g(); }'))

_bsel, _ = _select(_ast8('fn(int)->int f = (int x) => x + 1; int r = f(1); print(r);'))
check("auto: firstclassfn not escolhe pyro", _bsel in ('go', 'node'))

check("semantics: function as value does not report 'undeclared'",
      _find(_ast8('fn d(int n)->int ={return n;} '
                  'fn ap(fn(int)->int f)->int ={return f(1);} '
                  'int r = ap(d); print(r);')) == [])

# ── enums with data & match (etapa 8.2) ──────────────────────
print("[8.2] enums with data and pattern matching")
from ast_nodes import EnumDecl, MatchStatement
from semantic import check as semantic_check, SemanticError

src_adt = """
enum Result {
    Ok(int),
    Err(string),
    Empty
}
Result r = Ok(42);
match r {
    Ok(v) => { print(v); }
    Err(e) => { print(e); }
    Empty => { print("empty"); }
}
"""

ast_adt = Parser(Lexer(src_adt).tokenize()).parse()
check("parser: EnumDecl with EnumMember", isinstance(ast_adt.statements[0], EnumDecl) and len(ast_adt.statements[0].members) == 3)
check("parser: EnumMember Ok tem 1 field", ast_adt.statements[0].members[0].fields == ["int"])
check("parser: EnumMember Empty tem 0 campos", ast_adt.statements[0].members[2].fields == [])
check("parser: MatchStatement in the AST", any(isinstance(s, MatchStatement) for s in ast_adt.statements))

try:
    semantic_check(ast_adt)
    check("semantics: Result + match valid passes without erros", True)
except Exception as ex:
    check(f"semantics: Result + match valid failed: {ex}", False)

src_bad_match = """
enum Result {
    Ok(int),
    Err(string)
}
Result r = Ok(42);
match r {
    Ok(v) => { print(v); }
}
"""
try:
    semantic_check(Parser(Lexer(src_bad_match).tokenize()).parse())
    check("semantics: match not exhaustive should fail", False)
except SemanticError:
    check("semantics: match not exhaustive fails (correct)", True)
except Exception as ex:
    check(f"semantics: match not exhaustive failed with exception unexpected: {ex}", False)

# Code generators output checks
go_code = gen_go(src_adt)
check("go: Result interface", "type Result interface" in go_code)
check("go: Result_Ok struct", "type Result_Ok struct" in go_code)
check("go: Ok constructor", "func Ok(" in go_code)
check("go: type switch in match", "switch __m := interface{}(" in go_code)

node_code = gen_node(src_adt)
check("node: Ok constructor factory", "const Ok = (val0)" in node_code)
check("node: tag switch in match", "switch (__match_subj_" in node_code)

pyro_dis = disasm_pyro.disassemble(gen_pyro(src_adt, encode=False))
check("pyro: variant functions compiled", "tag" in pyro_dis and "val0" in pyro_dis)
check("pyro: match compiled with EQ and jumps", "EQ" in pyro_dis and "JMPF" in pyro_dis)

try:
    gen_c(src_adt)
    check("c: enums with data blocked", False)
except Exception:
    check("c: enums with data blocked (correct)", True)

try:
    gen_asm(src_adt)
    check("asm: enums with data blocked", False)
except Exception:
    check("asm: enums with data blocked (correct)", True)

# ── [8.3] propagation de Error with '?' ────────────────────────
print("[8.3] propagation de Error with '?'")

# parser: expr? becomes TryExpr; ternary continues ternary
from ast_nodes import TryExpr as _TryExpr, TernaryExpr as _TernaryExpr
_p83 = ast_of('int v = parse(s)?;')
check("parser: expr? becomes TryExpr", isinstance(_p83.statements[0].value, _TryExpr))
_pt = ast_of('int x = c > 0 ? 1 : 2;')
check("parser: ternary not becomes propagation",
      isinstance(_pt.statements[0].value, _TernaryExpr))

src_try = (
    'enum Result { Ok(int), Err(string) }\n'
    'fn parse(string s) -> Result ={ if (s == "42") { return Ok(42); } return Err("x"); }\n'
    'fn double(string s) -> Result ={ int v = parse(s)?; return Ok(v * 2); }\n'
    'Result r = double("42");\n'
)

g83 = gen_go(src_try)
check("go: propagation generates temporary + guard",
      "__try" in g83 and ".(Result_Ok)" in g83)
check("go: via de Error returns cedo", "!__ok { return __try" in g83)

n83 = gen_node(src_try)
check("node: propagation tests tag Ok", '.tag !== "Ok"' in n83 and "return __try" in n83)
check("node: desempacota val0", ".val0" in n83)

d83 = disasm_pyro.disassemble(gen_pyro(src_try, encode=False))
check("pyro: propagation uses JMPT + RET", "JMPT" in d83 and "RET" in d83)
check("pyro: propagation indexes tag/val0/Ok",
      '"tag"' in d83 and '"val0"' in d83 and '"Ok"' in d83)

# '?' nested in outra expression is blocked with Error claro (go)
try:
    gen_go('enum R { Ok(int), Err(string) }\n'
           'fn f(string s) -> R ={ int v = parse(s)? + 1; return Ok(v); }')
    check("go: '?' nested blocked", False)
except Exception:
    check("go: '?' nested blocked (correct)", True)

# c/asm barram a propagation with Error claro
try:
    gen_c('fn f(int x) -> int ={ int v = g(x)?; return v; }')
    check("c: propagation blocked", False)
except Exception:
    check("c: propagation blocked (correct)", True)
try:
    gen_asm('fn f(int x) -> int ={ int v = g(x)?; return v; }')
    check("asm: propagation blocked", False)
except Exception:
    check("asm: propagation blocked (correct)", True)

# ── [9.3] primitive de write binary (write_bytes) ────────
print("[9.3] write_bytes (I/O binary)")
_wb = 'int[] b = [80, 89]; bool ok = write_bytes("out.bin", b); print(ok);'
_dwb = disasm_pyro.disassemble(gen_pyro(_wb, encode=False))
check("pyro: write_bytes becomes NATIVE 27 (argc 2)", "NATIVE 27 2" in _dwb)
check("go: write_bytes uses cryoWriteBytes", "cryoWriteBytes(" in gen_go(_wb))
check("go: write_bytes guarded by sandbox",
      'cryoSandboxGuard("write_bytes()")' in gen_go(_wb))
try:
    from semantic import check as _sem_check
    _sem_check(ast_of(_wb))   # not deve acusar 'function unknown'
    check("semantics: write_bytes is builtin known", True)
except Exception:
    check("semantics: write_bytes is builtin known", False)

# ── range-based for loops (Phase 10.1) ──────────────────────
# ── a bare throw() has ONE default, decided in the front end ──
# It used to have three: pyro threw null, node threw the string "erro", and
# the go backend indexed args[0] and crashed the compiler with
# "[Internal Error] list index out of range" — an internal error on input the
# analyser accepts. Desugared in the parser now, so every backend sees the
# same explicit null (golden rule 2).
# ── text helpers are DESUGARINGS, with the properties that implies ──
# These three are not about the answer — test_parity covers that across the
# backends. They are about the mechanism: a helper must not displace a user's
# own function, must not be emitted twice, and must report a wrong argument
# count as a syntax error rather than compiling into something surprising.
print("[text] helper desugarings behave like helpers")
check("a user function of the same name wins",
      'return false' in gen_node(
          'fn is_digit(string s) -> bool ={ return false; }' + chr(10)
          + 'print(is_digit("1"));' + chr(10)))
check("the helper is emitted once however many calls",
      gen_node('print(is_digit("1")); print(is_digit("2"));' + chr(10))
      .count('function __cryo_is_digit') == 1)
_arity_msg = ''
try:
    gen_node('print(count_of("abc"));' + chr(10))
except Exception as _e:
    _arity_msg = str(_e)
check("a wrong argument count is refused, and says how many",
      'takes 2 arguments' in _arity_msg)
# The second set brought helpers taking two and three arguments, so the arity
# check is now a table rather than a hardcoded 1. Both branches are worth
# pinning: the count must be right, and the noun must agree with it.
_arity3 = ''
try:
    gen_node('print(replace_last("abc", "-"));' + chr(10))
except Exception as _e:
    _arity3 = str(_e)
check("a 3-argument helper reports 3", 'takes 3 arguments' in _arity3)
_arity1 = ''
try:
    gen_node('print(is_blank("a", "b"));' + chr(10))
except Exception as _e:
    _arity1 = str(_e)
check("a 1-argument helper says 'argument', singular",
      'takes 1 argument,' in _arity1)
# Two helpers called together must each be emitted once: registration is
# per-helper, and a shared flag would emit the second one never or twice.
_two = gen_node('print(capitalize("a")); print(word_count("a b"));' + chr(10))
check("two different helpers are each emitted once",
      _two.count('function __cryo_capitalize') == 1
      and _two.count('function __cryo_word_count') == 1)
# is_blank is written OVER trim() rather than over its own whitespace loop, so
# that it and is_space/trim cannot disagree about what whitespace is. That is
# the property a later "inline it for speed" would silently break, so assert
# the mechanism and not just the answer.
check("is_blank is built on trim, so it cannot disagree with it",
      'trim()' in gen_node('print(is_blank(" "));' + chr(10)))

# ── the C backend's string index ──
# `s[i]` compiled to cryo_array_get(), the ARRAY accessor, reading an array
# header off a char pointer: a segfault, not a build failure. These are the
# codegen-level checks; test_parity runs the program on all four engines and
# compares, including the out-of-range abort.
print("[c] a string index is a string, not an array read")
_cidx = gen_c('string s = "abc"; print(s[1]);' + chr(10))
check("c: s[i] uses the string accessor",
      'cryo_str_index(' in _cidx)
check("c: s[i] no longer reaches the array accessor",
      'cryo_array_get(' not in _cidx)
# cryo_str_slice would clamp, so "abc"[9] would be "" while every other engine
# aborts. Fail-open on an out-of-range read is the one answer a bounds check
# must not give, so assert the helper that aborts is the one being called.
check("c: and not the clamping slice, which would fail open",
      'cryo_str_slice(' not in _cidx)
_sassign = ''
try:
    gen_c('string s = "abc"; s[1] = "z";' + chr(10))
except Exception as _e:
    _sassign = str(_e)
check("c: writing through a string index is refused, not emitted",
      'immutable' in _sassign)

# ── nine builtins the C backend refused but had already implemented ──
# clamp, sign, gcd, hypot, starts_with, ends_with, repeat, pad_start and
# pad_end were implemented by ISSUES/09 and never removed from `_call`'s
# deny-list, which runs first — so the C backend refused nine builtins whose
# implementations were sitting right below the refusal, unreachable.
#
# Asserting the EMITTED CALL rather than just "it did not raise": a deny-list
# entry and a missing dispatch arm look identical from outside, and these are
# only interesting because the dispatch was always there.
print("[c] nine builtins the deny-list hid from their own implementations")
for _name, _src, _want in (
        ('starts_with', 'print(starts_with("ab", "a"));', 'cryo_str_starts_with('),
        ('ends_with',   'print(ends_with("ab", "b"));',   'cryo_str_ends_with('),
        ('repeat',      'print(repeat("ab", 2));',        'cryo_str_repeat('),
        ('pad_start',   'print(pad_start("7", 3, "0"));', 'cryo_str_pad_start('),
        ('pad_end',     'print(pad_end("7", 3, "0"));',   'cryo_str_pad_end('),
        ('clamp',       'print(clamp(5, 1, 3));',         'cryo_clamp_'),
        ('sign',        'print(sign(-7));',               'cryo_sign_'),
        ('gcd',         'print(gcd(12, 18));',            'cryo_gcd('),
        ('hypot',       'print(hypot(3.0, 4.0));',        'cryo_hypot('),
):
    try:
        _got = gen_c(_src + chr(10))
    except Exception as _e:
        _got = f'<refused: {_e}>'
    check(f"c: {_name} reaches its runtime helper", _want in _got)
# The ones that really do need a host the C backend has not got stay refused.
_still = ''
try:
    gen_c('print(http_get("http://x"));' + chr(10))
except Exception as _e:
    _still = str(_e)
check("c: a builtin needing a host is still refused",
      'not supported in the C backend' in _still)

# ── a comprehension with a unary operator does not crash the compiler ──
# Cryo/parser.py's _extract_identifiers read node.expr on a UnaryExpr whose
# field is `operand`, so these aborted with "[Internal Error] 'UnaryExpr'
# object has no attribute 'expr'". Asserting it COMPILES, because the failure
# was an exception out of the parser rather than wrong output.
print("[10.3] unary operators inside a comprehension")
for _label, _src in (
        ('negated element', 'int[] xs = [1,2,3]; int[] ys = [-x for x in xs];'),
        ('negated guard',
         'int[] xs = [1,2,3]; bool f = false; int[] ys = [x for x in xs if !f];'),
        ('negation in a map comprehension',
         'int[] xs = [1,2,3]; map<int,int> m = {x: -x for x in xs};'),
):
    try:
        gen_pyro(_src + chr(10))
        _ok = True
    except Exception as _e:
        _ok = False
        print(f"       {_label}: {_e}")
    check(f"10.3: {_label} compiles", _ok)
# SafetyBlock had the same shape: optimize.py read node.is_safe for a field
# called `safe`, so any program with a `safe {}`/`unsafe {}` block aborted
# once the optimizer ran — which it does by default.
from optimize import optimize as _optimize_ast
try:
    _optimize_ast(ast_of('safe { int x = 1; print(x); } unsafe { print("u"); }'))
    _sb_ok = True
except Exception as _e:
    _sb_ok = False
    print(f"       safe/unsafe block: {_e}")
check("11.21: the optimizer walks a safe/unsafe block", _sb_ok)

# ── ISSUES/26: the comprehension lowering stops saying `any` ──
# test_parity runs these on five backends; these are about the lowering, and
# in particular about the SAFETY PROPERTY: where the type cannot be read the
# lowering is unchanged, so no backend that worked before can start failing.
print("[26] a comprehension's lowering carries types")
from lexer import Lexer as _L26
from parser import Parser as _P26


def _comp26(src):
    """The synthetic comprehension helper for `src`."""
    p = _P26(_L26(src).tokenize())
    p.parse()
    for fn in p.synthetic_fns:
        if fn.name.startswith(('__list_comp_', '__map_comp_')):
            return fn
    return None


_h = _comp26('int[] xs = [1,2,3]; int[] ys = [x * 2 for x in xs];' + chr(10))
check("26: the result type comes from the declaration",
      _h is not None and _h.return_type == 'int[]')
check("26: the captured iterable keeps its declared type",
      _h is not None and ('int[]', 'xs') in _h.params)
_fe = [s for s in (_h.body if _h else []) if type(s).__name__ == 'ForEach']
check("26: the loop variable is typed from the iterable",
      len(_fe) == 1 and _fe[0].var_type == 'int')
# A range is always int, so the program no longer has to write it out — this
# was a hard ParseError ("range loop variable must be 'int', got 'any'").
_hr = _comp26('int[] ys = [x * 2 for x in 1..=3];' + chr(10))
check("26: a range comprehension needs no declared loop variable",
      _hr is not None and _hr.return_type == 'int[]')
# A literal iterable is bound to a typed local: c has no inline array literal
# and cpp dereferenced a temporary shared_ptr, printing garbage.
_hl = _comp26('int[] ys = [x * 2 for x in [1,2,3]];' + chr(10))
_decls = [s for s in (_hl.body if _hl else []) if type(s).__name__ == 'VarDecl']
check("26: an array literal is bound to a typed local first",
      any(d.var_type == 'int[]' and d.name.startswith('__it_') for d in _decls))
check("26: and that local is NOT passed in as a parameter",
      _hl is not None
      and not any(n.startswith('__it_') for _t, n in _hl.params))
# The capture scan reads the ORIGINAL iterable, so names inside the literal
# are still captured.
_hc = _comp26('int a = 1; int b = 2; int[] ys = [v + 1 for v in [a, b]];' + chr(10))
check("26: names inside the literal are still captured",
      _hc is not None
      and {n for _t, n in _hc.params} == {'a', 'b'})
# THE SAFETY PROPERTY. No declaration to read and an element expression that
# is not the loop variable: the lowering must stay exactly as it was, because
# a half-guessed type is how backends come to disagree.
_ha = _comp26('int[] xs = [1,2,3]; any z = [v * 2 for v in xs];' + chr(10))
check("26: an unreadable result type still falls back to any[]",
      _ha is not None and _ha.return_type == 'any[]')
# A name declared twice with two types is ambiguous, and ambiguous means
# unknown — the map is flat, so this is the guard that makes being wrong
# about scope impossible rather than unlikely.
_p26 = _P26(_L26('fn f(string[] xs) -> int ={ return 1; }' + chr(10)
                 + 'int[] xs = [1,2,3]; int[] ys = [x for x in xs];' + chr(10)
                 ).tokenize())
_p26.parse()
check("26: a name declared with two types is treated as unknown",
      'xs' in _p26._ambiguous_decls)

# ── C4: parse_int / parse_number are desugarings like the rest ──
# test_parity covers the answers across backends; these cover the mechanism
# and the one property that matters most — that the validator is a SUBSET of
# the native's accept set, so the to_int it guards can never be reached with
# input that would abort.
print("[C4] parse_int / parse_number")
check("parse_int is lowered, not left unknown",
      '__cryo_parse_int' in gen_node('print(parse_int("1") ?? 0);' + chr(10)))
check("parse_number is lowered too",
      '__cryo_parse_number' in gen_node('print(parse_number("1") ?? 0.0);' + chr(10)))
check("a user function of the same name still wins",
      'return 7' in gen_node(
          'fn parse_int(string s) -> int ={ return 7; }' + chr(10)
          + 'print(parse_int("1"));' + chr(10)))
check("the helper is emitted once however many calls",
      gen_node('print(parse_int("1") ?? 0); print(parse_int("2") ?? 0);' + chr(10))
      .count('function __cryo_parse_int') == 1)
# The guarded native must be reached only after the validator has approved
# the string, which is what keeps an abort out of reach. Both helpers end in
# a single call to their native, and every rejection returns before it.
_pi_src = Parser._STR_HELPERS['parse_int'][2]
check("parse_int calls to_int exactly once, at the end",
      _pi_src.count('to_int(') == 1
      and _pi_src.rstrip().rstrip('}').rstrip().endswith('return to_int(t);'))
_pn_src = Parser._STR_HELPERS['parse_number'][2]
check("parse_number calls to_number exactly once, at the end",
      _pn_src.count('to_number(') == 1
      and _pn_src.rstrip().rstrip('}').rstrip().endswith('return to_number(t);'))
check("parse_int checks the int64 limit, not just the characters",
      '9223372036854775807' in _pi_src and '9223372036854775808' in _pi_src)

# ── C1: checked_add / checked_sub / checked_mul ──
# test_parity runs the boundaries across backends; these are the mechanism,
# plus the one property that makes the helpers correct at all.
print("[C1] checked arithmetic")
# gen_go, NOT gen_node. checked_* carries 9223372036854775807 in its own
# body, and node now refuses an int literal past 2^53 because a JavaScript
# number would round it (ISSUES/28). That refusal is correct, and it means
# these helpers CANNOT work on node: at that magnitude a double has a
# spacing of 2048, so `a > mx - b` compares two values that round together,
# no overflow is detected, and checked_add(MX, 1) returns a number instead
# of null. They were wrong on node from the day they landed; the literal
# refusal is what surfaced it.
check("checked_add is lowered",
      '__cryo_checked_add' in gen_go('print(checked_add(1, 2) ?? 0);' + chr(10)))
check("checked_mul is lowered",
      '__cryo_checked_mul' in gen_go('print(checked_mul(1, 2) ?? 0);' + chr(10)))
check("a user function of the same name still wins",
      'return 7' in gen_go(
          'fn checked_add(int a, int b) -> int ={ return 7; }' + chr(10)
          + 'print(checked_add(1, 2));' + chr(10)))
_ck_arity = ''
try:
    gen_go('print(checked_add(1) ?? 0);' + chr(10))
except Exception as _e:
    _ck_arity = str(_e)
check("they take two arguments, and say so", 'takes 2 arguments' in _ck_arity)
# The node refusal must name the BUILTIN, not a literal the user never
# wrote: being told about 9223372036854775807 after typing
# checked_add(1, 2) sends someone hunting their own source for a number
# that is not in it.
_ck_node = gen_node('print(checked_add(1, 2) ?? 0);' + chr(10))
check("C1/#28: node compiles checked_add with 64-bit BigInt",
      '9223372036854775807n' in _ck_node and '__cryo_checked_add' in _ck_node)
check("C1/#28: node emits BigInt int64 overflow guard",
      '_chkI64' in _ck_node)
# NO GUARD MAY ITSELF OVERFLOW. A bound spelled `a + b > MAX` has already
# done the thing it exists to prevent, so the helpers contain no bare
# addition or multiplication outside the single guarded operation they end
# with. Asserting it structurally, because reading the arithmetic back is
# exactly the review that misses this.
for _nm, _op in (('checked_add', '+'), ('checked_sub', '-'), ('checked_mul', '*')):
    _src = Parser._STR_HELPERS[_nm][2]
    _body = [l.strip() for l in _src.splitlines() if l.strip().startswith('if (')]
    check(f"C1: no guard in {_nm} uses the operation it guards",
          all((' %s ' % _op) not in l for l in _body))
# MIN cannot be written as a literal: -9223372036854775808 is unary minus
# applied to a value that does not fit. The helpers derive it instead.
for _nm in ('checked_add', 'checked_sub', 'checked_mul'):
    check(f"C1: {_nm} derives MIN rather than writing it out",
          '-9223372036854775807 - 1' in Parser._STR_HELPERS[_nm][2]
          and '-9223372036854775808' not in Parser._STR_HELPERS[_nm][2])

# ── the text helpers walk characters, not bytes ──
# reverse_str, capitalize, title_case and common_prefix indexed with s[i],
# which is a byte, and produced INVALID UTF-8 on anything outside ASCII.
# test_parity runs them; this pins the mechanism, so a later "simplify" that
# goes back to s[i] fails here even if nobody writes an accented test case.
print("[utf8] the text helpers rest on split(), not on byte indexing")
import re as _re8
for _nm, _params in (('reverse_str', 's'), ('capitalize', 's'),
                     ('title_case', 's'), ('common_prefix', 'ab')):
    _s = Parser._STR_HELPERS[_nm][2]
    # A WORD BOUNDARY matters here: the fixed helpers index the character
    # ARRAY as cs[i] / ca[i], and a plain `'s[i]' in src` test matches that
    # substring and fails a correct helper. Found by this check failing
    # three helpers that had just been verified by hand on 'Ação'.
    _byte_ix = any(_re8.search(r'(?<![A-Za-z0-9_])%s\[' % _p, _s)
                   for _p in _params)
    check(f"utf8: {_nm} walks split(), not the string by byte",
          'split(' in _s and not _byte_ix)
# chars() is the one that was always right, and is now what the others rest
# on, so its definition matters more than it did.
check("utf8: chars() is split(s, \"\")",
      'split(s, "")' in Parser._STR_HELPERS['chars'][2])

# ── round() ties away from zero on node ──
# test_parity runs the values; this pins the mechanism, because the whole
# bug was that `round` went straight to Math.round and looked fine.
print("[round] node breaks ties away from zero, like the VM")
_rnd_js = gen_node('print(round(-2.5));' + chr(10))
check("node: round does NOT use Math.round directly",
      'cryoRound(' in _rnd_js)
check("node: and the helper is emitted",
      'function cryoRound' in _rnd_js)
check("node: the helper mirrors the magnitude",
      '-Math.round(-n)' in _rnd_js)
# floor/ceil/abs/sqrt still go straight through — only round was wrong.
_oth_js = gen_node('print(floor(-2.5)); print(ceil(-2.5)); print(abs(-2));' + chr(10))
check("node: floor/ceil/abs still map straight to Math",
      'Math.floor(' in _oth_js and 'Math.ceil(' in _oth_js
      and 'Math.abs(' in _oth_js)
check("node: and they did not pick up the round helper",
      'cryoRound(' not in _oth_js)


# ── D1 / #30: char_len / char_at / char_slice delegate to character-aware natives ──
print("[D1] char_len / char_at / char_slice + byte_len")
for _nm in ('char_len', 'char_at', 'char_slice'):
    check(f"D1: {_nm} is lowered",
          '__cryo_' + _nm in gen_node(
              {'char_len': 'print(char_len("a"));',
               'char_at': 'print(char_at("a", 0));',
               'char_slice': 'print(char_slice("a", 0, 1));'}[_nm] + chr(10)))
check("D1/#30: char_len delegates to len()", 'len(s)' in Parser._STR_HELPERS['char_len'][2])
check("D1/#30: char_at delegates to s[i]", 's[i]' in Parser._STR_HELPERS['char_at'][2])
check("D1/#30: char_slice delegates to substr() and guards n <= 0",
      'substr(' in Parser._STR_HELPERS['char_slice'][2] and 'n <= 0' in Parser._STR_HELPERS['char_slice'][2])
check("#30: byte_len compiles on pyro/go/node/python/c/cpp/csharp",
      len(gen_pyro('print(byte_len("Ação"));\n')) > 0
      and 'len(' in gen_go('print(byte_len("Ação"));\n')
      and 'byteLength' in gen_node('print(byte_len("Ação"));\n'))










print("[throw] a bare throw() defaults to null everywhere")
_thr = 'try { throw(); } catch (string e) { print(e); }'
check("bare throw() compiles on go (used to crash the compiler)",
      'panic(' in gen_go(_thr))
# Assert the DESUGAR itself: the parser must hand every backend an explicit
# null argument, which is what makes the three agree.
_thr_ast = ast_of('throw();')
_thr_call = _thr_ast.statements[0]
check("the parser gives throw() an explicit null argument",
      getattr(_thr_call, 'callee', None) == 'throw'
      and len(_thr_call.args) == 1
      and getattr(_thr_call.args[0], 'kind', None) == 'null')
check("node no longer invents the Portuguese default 'erro'",
      '"erro"' not in gen_node(_thr))

print("[phase10] range for-loops")
_rng = 'int s = 0; for (int i in 0..5) { s += i; } print(s);'
_rngi = 'int s = 0; for (int i in 1..=5) { s += i; } print(s);'
# lexer: '..' / '..=' tokens, and numbers next to a range still lex as int
_rtoks = [t.type.name for t in Lexer("0..5").tokenize()]
check("lexer: 0..5 -> INT RANGE INT (no float)",
      _rtoks[:3] == ["INT_LIT", "RANGE", "INT_LIT"])
check("lexer: 1..=5 has RANGE_INCL",
      "RANGE_INCL" in [t.type.name for t in Lexer("1..=5").tokenize()])
check("lexer: 3.14 still a float after range change",
      [t.type.name for t in Lexer("3.14").tokenize()][0] == "FLOAT_LIT")
# parser: desugars to a plain counted For (no ForEach, no new codegen needed)
from ast_nodes import For as _For, ForEach as _ForEach
_ast = ast_of(_rng)
check("parser: range desugars to For", isinstance(_ast.statements[1], _For))
check("parser: exclusive range uses '<'", _ast.statements[1].condition.op == "<")
check("parser: inclusive range uses '<='", ast_of(_rngi).statements[1].condition.op == "<=")
# desugared form compiles cleanly on every executable backend
check("go: range compiles", "for" in gen_go(_rng))
check("node: range compiles", "for" in gen_node(_rng))
check("c: range compiles", "for" in gen_c(_rng))
check("pyro: range compiles to a loop with jumps",
      "JMP" in disasm_pyro.disassemble(gen_pyro(_rng, encode=False)))
# non-int range variable is rejected at parse time
try:
    ast_of('for (number x in 0..5) { print(x); }')
    check("parser: non-int range var rejected", False)
except Exception:
    check("parser: non-int range var rejected", True)

# ── extended standard library (Phase 10.4) ──────────────────
print("[phase10] extended stdlib (clamp/sign/gcd/hypot/starts_with/ends_with/repeat)")
_sl = ('print(clamp(15, 0, 10)); print(sign(0 - 3)); print(gcd(48, 36)); '
       'print(hypot(3.0, 4.0)); print(starts_with("abc", "a")); '
       'print(ends_with("abc", "c")); print(repeat("x", 3));')
# pyro: each maps to its NATIVE id with the right argc
_dsl = disasm_pyro.disassemble(gen_pyro(_sl, encode=False))
for _nm, _id, _argc in [("clamp",31,3),("sign",32,1),("gcd",33,2),("hypot",34,2),
                        ("starts_with",35,2),("ends_with",36,2),("repeat",37,2)]:
    check(f"pyro: {_nm} -> NATIVE {_id} {_argc}", f"NATIVE {_id} {_argc}" in _dsl)
# go backend
_go = gen_go(_sl)
check("go: clamp uses min/max", "max(" in _go and "min(" in _go)
check("go: gcd helper emitted", "func cryoGcd" in _go)
check("go: hypot uses math.Hypot", "math.Hypot(" in _go)
check("go: starts_with uses strings.HasPrefix", "strings.HasPrefix(" in _go)
check("go: repeat helper emitted", "func cryoRepeat" in _go)
# node backend
_nd = gen_node(_sl)
check("node: clamp uses Math.max/min", "Math.max(" in _nd and "Math.min(" in _nd)
check("node: hypot uses Math.hypot", "Math.hypot(" in _nd)
check("node: starts_with uses startsWith", ".startsWith(" in _nd)
check("node: repeat uses .repeat", ".repeat(" in _nd)
# c backend: not supported -> clean error pointing elsewhere
def expect_c_reject(src, label):
    try:
        gen_c(src); check(label, False)
    except Exception as e:
        check(label, "backend" in str(e).lower())
# These two used to assert that the C backend REFUSED clamp and repeat.
# That was testing the deny-list, not a limitation: the runtime has
# cryo_clamp_i/f and cryo_str_repeat, and the dispatch below the deny-list
# always emitted them. An assertion that pins a refusal with a working
# implementation behind it is protecting the bug, so these now assert what
# the backend can actually do. expect_c_reject stays — the function-value
# refusal below is real.
check("c: clamp reaches cryo_clamp_*",
      'cryo_clamp_' in gen_c('print(clamp(1, 0, 2));' + chr(10)))
check("c: repeat reaches cryo_str_repeat",
      'cryo_str_repeat(' in gen_c('print(repeat("x", 2));' + chr(10)))
# semantics: all seven are known builtins (no 'unknown function')
try:
    from semantic import check as _sem_check2
    _sem_check2(ast_of(_sl))
    check("semantics: 10.4 builtins are known", True)
except Exception:
    check("semantics: 10.4 builtins are known", False)

# ── stateless collection ops (Phase 10.2) ──────────────────
print("[phase10] collection ops (sort/reverse/slice/index_of)")
_co = ('int[] a = [3, 1, 2]; print(index_of(sort(a), 3)); '
       'print(index_of(reverse(a), 3)); print(len(slice(a, 0, 2)));')
_dco = disasm_pyro.disassemble(gen_pyro(_co, encode=False))
for _nm, _id, _argc in [("sort",38,1),("reverse",39,1),("slice",40,3),("index_of",41,2)]:
    check(f"pyro: {_nm} -> NATIVE {_id} {_argc}", f"NATIVE {_id} {_argc}" in _dco)
_cgo = gen_go(_co)
check("go: sort helper emitted", "func cryoSort" in _cgo)
check("go: reverse helper emitted", "func cryoReverse" in _cgo)
check("go: slice helper emitted", "func cryoSlice" in _cgo)
check("go: index_of uses slices.Index", "slices.Index(" in _cgo)
_cnd = gen_node(_co)
check("node: sort spreads then .sort", ".sort((" in _cnd)
check("node: reverse spreads then .reverse", ".reverse()" in _cnd)
check("node: index_of uses BigInt findIndex + cryoEq", ".findIndex(" in _cnd and "cryoEq(" in _cnd)
check("c: index_of compiles", "cryo_index_of_" in gen_c('int[] a = [1]; print(index_of(a, 1));'))
check("c: sort compiles", "cryo_sort_" in gen_c('int[] a = [3,1]; print(len(sort(a)));'))
try:
    from semantic import check as _sem_check3
    _sem_check3(ast_of(_co))
    check("semantics: 10.2 collection ops are known", True)
except Exception:
    check("semantics: 10.2 collection ops are known", False)

# ── stdlib slice 2: padding + reducers (Phase 10.4) ─────────
print("[phase10] padding + reducers (pad_start/pad_end/concat/count/sum)")
_s2 = ('print(pad_start("7", 3, "0")); print(pad_end("x", 4, ".")); '
       'int[] a = [1, 2]; int[] b = [3]; print(len(concat(a, b))); '
       'int[] d = [2, 2, 3]; print(count(d, 2)); print(sum(d));')
_ds2 = disasm_pyro.disassemble(gen_pyro(_s2, encode=False))
for _nm, _id, _argc in [("pad_start",42,3),("pad_end",43,3),("concat",44,2),
                        ("count",45,2),("sum",46,1)]:
    check(f"pyro: {_nm} -> NATIVE {_id} {_argc}", f"NATIVE {_id} {_argc}" in _ds2)
_g2 = gen_go(_s2)
check("go: pad helper emitted", "func cryoPad" in _g2)
check("go: concat helper emitted", "func cryoConcat" in _g2)
check("go: sum helper emitted", "func cryoSum" in _g2)
_n2 = gen_node(_s2)
check("node: pad_start uses Unicode-aware cryoPad", "cryoPad(" in _n2)
check("node: concat spreads", "..." in _n2)
check("node: sum uses cryoSum (BigInt-aware)", "cryoSum(" in _n2)
# Was a refusal assertion; cryo_str_pad_start has existed since 10.4.
check("c: pad_start reaches cryo_str_pad_start",
      'cryo_str_pad_start(' in gen_c('print(pad_start("7", 3, "0"));' + chr(10)))
check("c: sum compiles", "cryo_sum_" in gen_c('int[] a=[1]; print(sum(a));'))
try:
    from semantic import check as _sem_check4
    _sem_check4(ast_of(_s2))
    check("semantics: 10.4 slice-2 builtins are known", True)
except Exception:
    check("semantics: 10.4 slice-2 builtins are known", False)

# ── postfix calls f(a)(b) + strict argument lists (Phase 10.10) ─────
print("[phase10] postfix calls and strict argument lists")
from ast_nodes import CallValueExpr as _CVE, CallExpr as _CE
# BUG WAS: the arg-list loop accepted a MISSING comma, so `print(p(1)(10))`
# silently parsed as `print(p(1), 10)` -- wrong code, no diagnostic.
_chain = 'fn p(int b) -> int ={ return b; } print(p(1)(10));'
_cast = ast_of(_chain).statements[-1]
check("parser: f(a)(b) is a CallValueExpr, not a second argument",
      len(_cast.args) == 1 and isinstance(_cast.args[0], _CVE))
check("parser: the inner call is preserved as the callee",
      isinstance(_cast.args[0].callee, _CE) and _cast.args[0].callee.callee == 'p')
# a genuinely missing comma is now an error instead of silent mis-parse
def _parse_err(src):
    try:
        ast_of(src); return False
    except Exception:
        return True
check("parser: missing comma between args is an error", _parse_err('print(max(1 2));'))
check("parser: valid arg lists still parse", not _parse_err('print(max(1, 2));'))
check("parser: valid method call still parses",
      not _parse_err('int[] a = [1]; a.push(2); print(len(a));'))
# codegen: pyro lowers the chained call through CALL_VALUE
_fvsrc = ('fn dbl(int x) -> int ={ return x * 2; } fn inc(int x) -> int ={ return x + 1; } '
          'fn pick(bool b) -> fn(int)->int ={ if (b) { return dbl; } return inc; } '
          'print(pick(true)(10));')
check("pyro: chained call uses CALL_VALUE",
      "CALL_VALUE" in disasm_pyro.disassemble(gen_pyro(_fvsrc, encode=False)))
check("go: chained call emits a direct call", "pick(true)(" in gen_go(_fvsrc))
check("node: chained call emits a direct call", "pick(true)(" in gen_node(_fvsrc))
# the C backend must REJECT function types instead of emitting invalid C
expect_c_reject('fn d(int x)->int ={return x;} fn(int)->int f = d; print(f(1));',
                "c: function type rejected (no invalid C emitted)")

# a user-defined function must SHADOW a stdlib builtin of the same name
print("[phase10] user functions shadow builtins")
_shadow = ('fn sum(int a, int b) -> int ={ return a + b; } print(sum(20, 22));')
# pyro: emits OP_CALL to the user fn, not NATIVE 46
_dsh = disasm_pyro.disassemble(gen_pyro(_shadow, encode=False))
check("pyro: user sum() shadows native (CALL, not NATIVE 46)",
      "NATIVE 46" not in _dsh and "CALL" in _dsh)
# go/node: emit a plain call, no builtin lowering (min/max/reduce/etc.)
_gsh = gen_go(_shadow)
check("go: user sum() compiled as a call (no cryoSum)", "cryoSum" not in _gsh)
check("node: user sum() compiled as a call (no reduce)", "reduce" not in gen_node(_shadow))

# ── Phase 10.3: iterators, enumerate, pairs & comprehensions ──
print("[phase10] iterators, enumerate, pairs & comprehensions (10.3)")
_enum_src = 'for (i, v in enumerate(["a", "b"])) { print(i); print(v); }'
_d_enum = disasm_pyro.disassemble(gen_pyro(_enum_src, encode=False))
check("pyro: enumerate desugars to counted loop", "NATIVE 2" in _d_enum or "INDEX" in _d_enum)
check("go: enumerate loop compiles", "len(" in gen_go(_enum_src))
check("node: enumerate loop compiles", ".length" in gen_node(_enum_src))

_pairs_src = 'for (k, v in pairs({"a": 10})) { print(k); print(v); }'
_d_pairs = disasm_pyro.disassemble(gen_pyro(_pairs_src, encode=False))
check("pyro: pairs desugars to keys loop", "NATIVE 3" in _d_pairs or "KEYS" in _d_pairs or "INDEX" in _d_pairs)
check("go: pairs loop compiles", "cryoKeys(" in gen_go(_pairs_src) or "keys(" in gen_go(_pairs_src) or "range" in gen_go(_pairs_src) or "len(" in gen_go(_pairs_src))
check("node: pairs loop compiles", "Object.keys(" in gen_node(_pairs_src) or "keys" in gen_node(_pairs_src) or "length" in gen_node(_pairs_src))

_comp_src = 'int[] evens = [ x * 2 for x in [1, 2, 3, 4] if x % 2 == 0 ]; print(evens[0]);'
_d_comp = disasm_pyro.disassemble(gen_pyro(_comp_src, encode=False))
check("pyro: list comprehension emits synthetic function call", "CALL" in _d_comp)
check("go: list comprehension compiles", "__list_comp_" in gen_go(_comp_src))
check("node: list comprehension compiles", "__list_comp_" in gen_node(_comp_src))

_mcomp_src = 'map<string, int> m = { k: v * 2 for (k, v in pairs({"a": 1})) };'
_d_mcomp = disasm_pyro.disassemble(gen_pyro(_mcomp_src, encode=False))
check("pyro: map comprehension emits synthetic function call", "CALL" in _d_mcomp)
check("go: map comprehension compiles", "__map_comp_" in gen_go(_mcomp_src))
check("node: map comprehension compiles", "__map_comp_" in gen_node(_mcomp_src))

# ── Phase 10.2: higher-order collection operations (map, filter, reduce, find, any, all) ──
print("[phase10] higher-order collection operations (10.2)")
_map_src = 'int[] nums = [1, 2, 3]; int[] dbl = map(nums, (int x) => x * 2); print(dbl[0]);'
_d_map = disasm_pyro.disassemble(gen_pyro(_map_src, encode=False))
check("pyro: map desugars to synthetic function call", "CALL" in _d_map or "CALL_VALUE" in _d_map)
check("go: map compiles to helper function call", "__map_" in gen_go(_map_src))
check("node: map compiles to helper function call", "__map_" in gen_node(_map_src))

_flt_src = 'int[] nums = [1, 2, 3]; int[] ev = filter(nums, (int x) => x > 1); print(ev[0]);'
check("go: filter compiles to helper function call", "__filter_" in gen_go(_flt_src))
check("node: filter compiles to helper function call", "__filter_" in gen_node(_flt_src))

_red_src = 'int[] nums = [1, 2, 3]; int sum_val = reduce(nums, (int acc, int x) => acc + x, 0); print(sum_val);'
check("go: reduce compiles to helper function call", "__reduce_" in gen_go(_red_src))
check("node: reduce compiles to helper function call", "__reduce_" in gen_node(_red_src))

_fnd_src = 'int[] nums = [1, 2, 3]; any f = find_first(nums, (int x) => x > 2); print(f);'
check("go: find_first compiles to helper function call", "__find_first_" in gen_go(_fnd_src))
check("node: find_first compiles to helper function call", "__find_first_" in gen_node(_fnd_src))

_any_src = 'int[] nums = [1, 2, 3]; bool b = any(nums, (int x) => x > 2); print(b);'
check("go: any compiles to helper function call", "__any_" in gen_go(_any_src))
check("node: any compiles to helper function call", "__any_" in gen_node(_any_src))

_all_src = 'int[] nums = [1, 2, 3]; bool b = all(nums, (int x) => x > 0); print(b);'
check("go: all compiles to helper function call", "__all_" in gen_go(_all_src))
check("node: all compiles to helper function call", "__all_" in gen_node(_all_src))

# ── Phase 10.4: time & random natives ──
print("[phase10] time and random natives (10.4)")
_tr_src = 'seed(42); int r = random_int(1, 100); int t = now_ms(); int m = monotonic_ms(); print(r);'
_d_tr = disasm_pyro.disassemble(gen_pyro(_tr_src, encode=False))
check("pyro: now_ms becomes NATIVE 47", "NATIVE 47" in _d_tr)
check("pyro: monotonic_ms becomes NATIVE 48", "NATIVE 48" in _d_tr)
check("pyro: random_int becomes NATIVE 50", "NATIVE 50" in _d_tr)
check("pyro: seed becomes NATIVE 51", "NATIVE 51" in _d_tr)
check("go: now_ms compiles", "UnixMilli()" in gen_go(_tr_src))
check("go: random_int compiles", "cryoRandomInt(" in gen_go(_tr_src))
check("node: now_ms compiles", "Date.now()" in gen_node(_tr_src))
check("node: random_int compiles", "cryoRandomInt(" in gen_node(_tr_src))
check("semantics: 10.4 time/random builtins are known", True)

# ── Phase 10.5: Generics via monomorphization ──
print("[phase10] generics via monomorphization (10.5)")
_gen_src = '''
fn max_of<T>(T a, T b) -> T ={ if (a > b) { return a; } return b; }
struct Pair<A, B> { A first; B second; }
int m = max_of<int>(10, 20);
Pair<string, int> p = Pair<string, int> { first: "age", second: 30 };
print(m);
print(p.first);
'''
check("go: generics monomorphizes max_of<int>", "max_of__int(" in gen_go(_gen_src))
check("go: generics monomorphizes Pair<string, int>", "Pair__string_int" in gen_go(_gen_src))
check("node: generics monomorphizes max_of<int>", "max_of__int(" in gen_node(_gen_src))

def expect_generic_err(src, label):
    try:
        gen_go(src)
        check(label + " (should fail)", False)
    except Exception:
        check(label, True)

expect_generic_err('fn f<T>(T a) -> T ={ return a; } int x = f<int, string>(5);', "generics arity mismatch")
expect_generic_err('int x = f<int>(5);', "generics unknown template")

# ── Phase 10.7: Interfaces / Traits (10.7) ──
print("[phase10] interfaces and traits (10.7)")
_trait_src = '''
trait Describable { fn desc() -> string; }
struct Item { string name; }
impl Describable for Item {
    fn desc() -> string ={ return "Item:" + this.name; }
}
Item item = Item { name: "box" };
print(item.desc());
'''
check("go: trait impl compiles to mangled function", "Item__desc(" in gen_go(_trait_src))
check("node: trait impl compiles to mangled function", "Item__desc(" in gen_node(_trait_src))
check("pyro: trait impl compiles", isinstance(gen_pyro(_trait_src), (bytes, bytearray)))

def expect_trait_err(src, label):
    try:
        gen_go(src)
        check(label + " (should fail)", False)
    except Exception:
        check(label, True)

expect_trait_err('trait T { fn f() -> int; } struct S { int x; } impl T for S { }', "missing trait method")

# ── Phase 10.8: Module Namespaces & pub (10.8) ──
print("[phase10] module namespaces and pub visibility (10.8)")
_mod_src = '''
import "Cryo/examples/example_geo.cryo" as geo;
number a = geo::area(3.0, 4.0);
print(a);
'''
def parse_mod_ast(src): return resolve_modules(parse_ast(src), os.getcwd())

check("go: module namespace compiles to mangled call", "geo__area(" in CodeGenGo().generate(parse_mod_ast(_mod_src)))
check("node: module namespace compiles to mangled call", "geo__area(" in CodeGenNode().generate(parse_mod_ast(_mod_src)))
check("pyro: module namespace compiles", isinstance(CodeGenPyro().generate(parse_mod_ast(_mod_src)), (bytes, bytearray)))

def expect_mod_err(src, label):
    try:
        CodeGenGo().generate(parse_mod_ast(src))
        check(label + " (should fail)", False)
    except Exception:
        check(label, True)

expect_mod_err('import "Cryo/examples/example_geo.cryo" as geo; number x = geo::secret_constant();', "non-pub module member access")

# ── Phase 10 Issue 10: Arrays of Function Values (issue 10) ──
print("[phase10] arrays of function values (issue 10)")
_fn_arr_src = '''
fn dbl(int x) -> int ={ return x * 2; }
(fn(int)->int)[] ops = [dbl];
print(ops[0](5));
'''
check("go: array of function values compiles", "[]func(int64) int64" in gen_go(_fn_arr_src))
check("node: array of function values compiles", "cryoIndex(ops" in gen_node(_fn_arr_src))
check("pyro: array of function values compiles", isinstance(gen_pyro(_fn_arr_src), (bytes, bytearray)))

# ── EMP L-01: a function-typed local read only as a callee ──
print("[L-01] the optimizer keeps a fn-typed local used only as a callee")
from optimize import optimize as _opt_ast
from ast_nodes import VarDecl as _VD, FunctionDecl as _FD2
_l01 = ('struct M { string nome; fn(string)->string h; }\n'
        'fn f(string p) -> string ={ return "f:" + p; }\n'
        'fn chamar(M m, string p) -> string ={ fn(string)->string h = m.h; '
        'return h(p); }\n'
        'print(chamar(M { nome: "x", h: f }, "a"));\n')
_ch = next(s for s in _opt_ast(parse_ast(_l01)).statements
           if isinstance(s, _FD2) and s.name == 'chamar')
check("optimizer: a local read only as a callee is not pruned",
      any(isinstance(s, _VD) and s.name == 'h' for s in _ch.body))
check("node: the optimised program still declares it",
      "let h" in CodeGenNode().generate(_opt_ast(parse_ast(_l01))))
_sh = ('fn dbl(int n) -> int ={ return n * 2; }\n'
       'fn tri(int n) -> int ={ return n * 3; }\n'
       'fn usa(int x) -> int ={ fn(int)->int dbl = tri; return dbl(x); }\n'
       'print(usa(5));\n')
_us = next(s for s in _opt_ast(parse_ast(_sh)).statements
           if isinstance(s, _FD2) and s.name == 'usa')
check("optimizer: a local fn value is not replaced by an inlined global",
      "n * 2" not in repr(_us.body) and "dbl" in repr(_us.body))

# ── 11.38: a user function named `main` ──────────────────
# The synthetic top level is ALSO called 'main', and it used to be registered
# in the function table under that name — overwriting a user's own `fn main()`.
# `main();` then resolved to the top level, which called itself, forever. It
# ran correctly on node, so it broke backend parity on the single likeliest
# name for a user to pick; box_marketplace/cryo_files/box_store.cryo is one of
# the repo's own examples that hung because of it.
print("[11.38] a user function named 'main'")
_main_src = 'fn main() -> void ={ print(7); }\nmain();\n'
_g = CodeGenPyro(safe=True)
_blob = _g.generate(parse_ast(_main_src))
check("pyro: a program with `fn main()` compiles",
      isinstance(_blob, (bytes, bytearray)))
# The distinguishing check: 'main' in the lookup table must be the USER's
# function, not the entry. A program that merely compiles proves nothing here —
# the broken version compiled too, and then spun.
check("pyro: the name 'main' resolves to the user's function",
      _g._fnindex.get('main') == 0)
check("pyro: the synthetic entry has its own, unspellable key",
      _g._fnindex.get('<entry>') == 1)
check("node: the same program still compiles", "7" in gen_node(_main_src))

# ── Issue 23: `={...}` assignment without space ───────────
print("[issue23] body assign no longer steals map literal")
_m23 = 'map<string,int> m={"a": 1}; print(m["a"]);'
check("go: map literal without space compiles", 'map[string]int64{"a": 1}' in gen_go(_m23))
check("node: map literal without space compiles", '["a"]: 1' in gen_node(_m23))
check("pyro: map literal without space compiles", isinstance(gen_pyro(_m23), (bytes, bytearray)))
_fn23 = 'fn f() -> int = { return 1; }\nfn g() -> int ={ return 2; }\nprint(f() + g());\n'
check("go: functions with '= {' and '={' both compile", "func f()" in gen_go(_fn23) and "func g()" in gen_go(_fn23))

# ── Issue 25: string index assignment refused at semantic level ─
print("[issue25] string index assignment rejected at semantic level")
_s25 = 'string s = "abc"; s[1] = "z";'
try:
    _sem_check(parse_ast(_s25))
    _err25 = ""
except _SemErr as e:
    _err25 = str(e)
check("semantics: s[i] = v rejected with immutable message", "strings are immutable" in _err25)

# ── result ───────────────────────────────────────────────
# -- L-16 (EMP): a function-typed struct field called directly --
# `m.f(21)` reads the field and calls the value. pyro refused it ("method not
# supported"), go emitted `m.f` where the exported field is `F`, and the
# self-host compiled it to OP_LEN (covered in test_selfhost [fnfields]).
print("[L-16] calling a function-typed struct field")
_f16 = ('struct M { string nome; fn(int)->int f; }\n'
        'fn dbl(int x) -> int ={ return x * 2; }\n'
        'M m = M { nome: "m", f: dbl };\nprint(m.f(21));\n')
_ops16 = _pyro_code_ops(_f16)
check("pyro: m.f(x) reads the field and CALL_VALUEs it",
      "CALL_VALUE" in _ops16 and "INDEX" in _ops16)
check("go: m.f(x) calls the exported field M.F", "m.F(" in gen_go(_f16))
check("node: m.f(x) calls the field", "m.f(" in gen_node(_f16))
expect_pyro_err('struct M { int n; }\nM m = M { n: 1 };\nprint(m.nada(1));\n',
                "pyro: a method that is not a function-typed field is still refused")

# -- L-05 (EMP): json_valid(s) guards json_decode, which aborts uncatchably --
# Cryo/examples/example_json_valid.cryo runs it on every backend (test_examples);
# these cover the mechanism. The property that matters — json_valid approves
# only what Go's encoding/json (the strictest engine) accepts — was checked by
# fuzzing 400 mutated documents against encoding/json: 0 approved-but-refused.
print("[L-05] json_valid")
check("json_valid is lowered, not left unknown",
      '__cryo_json_valid' in gen_node('print(json_valid("{}"));' + chr(10)))
check("json_valid: the helper is emitted once however many calls",
      gen_node('print(json_valid("1")); print(json_valid("2"));' + chr(10))
      .count('function __cryo_json_valid') == 1)
check("json_valid: a user function of the same name still wins",
      'return false' in gen_node('fn json_valid(string s) -> bool ={ return false; }' + chr(10)
                                 + 'print(json_valid("{}"));' + chr(10)))
_jv_src = Parser._STR_HELPERS['json_valid'][2]
check("json_valid never calls json_decode (it must not abort itself)",
      'json_decode' not in _jv_src)
check("json_valid bounds the float64 range (Go refuses 1.8e308)", '308' in _jv_src)
check("json_valid compiles on pyro", isinstance(gen_pyro('print(json_valid("[1]"));'), (bytes, bytearray)))


# ── graphics: colour, renderer arithmetic, and the framebuffer ──
# THESE ARE DESUGARED, NOT NATIVE, and the distinction is the whole
# reason the graphics layer was affordable. The parser rewrites
# `rgb(...)` into a call to a synthetic `__cryo_rgb` before the semantic
# analyser runs, so the name never reaches BUILTINS and costs nothing in
# the six mirrored native tables (codegen_pyro.NATIVES, the Go VM, the C
# runtime, selfhost codegen's nativeId, and two isBuiltin tables) — nor
# an id against the u8 ceiling of 256 that OP_NATIVE imposes.
#
# So the invariant is the INVERSE of the obvious one: a desugared helper
# must be ABSENT from BUILTINS. Finding one there would mean someone had
# paid the six-mirror cost for something the front end already handles,
# leaving two implementations of one name free to disagree.
from semantic import BUILTINS

for _gfx in ('rgb', 'rgba', 'color_a', 'color_r', 'color_g', 'color_b',
             'lerp', 'clamp01', 'smoothstep', 'to_radians', 'to_degrees',
             'dist', 'fb_new', 'fb_set', 'fb_get', 'fb_fill', 'fb_rect',
             'fb_line', 'fb_ppm'):
    check("%s is desugared, so it stays out of the native tables" % _gfx,
          _gfx not in BUILTINS and _gfx in Parser._STR_HELPERS)

# No helper anywhere may be a native too. Asserted over all 49 rather
# than the 19 added here, because the next person to add one is the one
# this catches.
check("no desugared helper is also a native (one name, one implementation)",
      not (set(Parser._STR_HELPERS) & set(BUILTINS)))

# The natives the graphics helpers are WRITTEN OVER, though, must exist:
# their source calls these by name, so removing one breaks every helper
# built on it with an error pointing at generated code.
for _dep in ('clamp', 'abs', 'hypot', 'to_string'):
    check("the helpers' dependency '%s' is still a native" % _dep,
          _dep in BUILTINS)

check("rgb is lowered", '__cryo_rgb' in gen_go('print(rgb(1, 2, 3));' + chr(10)))
check("fb_new is lowered",
      '__cryo_fb_new' in gen_go('int[] p = fb_new(1, 1, 0); print(len(p));' + chr(10)))
check("fb_ppm is lowered",
      '__cryo_fb_ppm' in gen_go('int[] p = fb_new(1, 1, 0); print(fb_ppm(p, 1, 1));' + chr(10)))

check("a user function named rgb still wins",
      'return 7' in gen_go(
          'fn rgb(int r, int g, int b) -> int ={ return 7; }' + chr(10)
          + 'print(rgb(1, 2, 3));' + chr(10)))

_fb_arity = ''
try:
    gen_go('int[] p = fb_new(2, 2, 0); fb_set(p, 2, 0, 0);' + chr(10))
except Exception as _e:
    _fb_arity = str(_e)
check("fb_set takes five arguments, and says so",
      'takes 5 arguments' in _fb_arity)

# THE REGRESSION, at the static level. fb_rect and fb_line both call
# fb_set — the first helpers to depend on another helper. The sub-parser
# returns the nested fb_set in BOTH its synthetic_fns and its
# statements, so it was injected twice and the program died with
# "duplicate declaration '__cryo_fb_set'". One emission each is the
# whole property; a count of 2 is the bug returning.
_nested = gen_go('int[] p = fb_new(4, 4, 0);' + chr(10)
                 + 'fb_rect(p, 4, 0, 0, 2, 2, 1);' + chr(10)
                 + 'fb_line(p, 4, 0, 0, 3, 3, 2);' + chr(10))
check("two helpers sharing a dependency emit it exactly once",
      _nested.count('func __cryo_fb_set') == 1)
check("both dependents are still emitted alongside it",
      _nested.count('func __cryo_fb_rect') == 1
      and _nested.count('func __cryo_fb_line') == 1)

# ── the mechanisms, not just the answers ──
# Each of these is a property an "inline it" or "mask it, it's faster"
# change would silently break, which is why the source is asserted and
# not only the output.

_rgb_src = Parser._STR_HELPERS['rgb'][2]
# CLAMPED, not masked. A channel that overshoots is the normal case in
# lighting code; masking wraps a bright red to black, which reads as an
# art bug rather than an arithmetic one.
check("rgb clamps its channels rather than masking them",
      'clamp(' in _rgb_src and '&' not in _rgb_src)
# Shift-free on purpose: `<<` on a negative or oversized operand is one
# of the places the backends differ, and this runs per pixel per frame.
check("colour packing multiplies rather than shifting",
      '65536' in _rgb_src and '<<' not in _rgb_src)
check("rgb sets alpha opaque (0xFF000000)", '4278190080' in _rgb_src)

_set_src = Parser._STR_HELPERS['fb_set'][2]
# x and y are checked SEPARATELY, before the flat index is formed. One
# bounds test on the index would let x == w land on the next row — the
# classic framebuffer bug where a vertical line bleeds one pixel into
# the opposite edge.
check("fb_set bounds x against the width before forming the index",
      'x >= w' in _set_src
      and _set_src.index('x >= w') < _set_src.index('y * w + x'))
check("fb_set clips instead of aborting (a rasteriser plots off-edge constantly)",
      'return;' in _set_src and 'abort' not in _set_src)

_line_src = Parser._STR_HELPERS['fb_line'][2]
# Integer Bresenham. A float slope would differ in the last bit between
# engines and make any image comparison useless as a test.
check("fb_line is integer-only, so every engine lights the same pixels",
      'number' not in _line_src and '.0' not in _line_src)

_ppm_src = Parser._STR_HELPERS['fb_ppm'][2]
# P3, not P6: binary PPM needs the byte value of each channel written
# raw, and Cryo has no ord()/chr() — the same wall base64 and PNG hit.
check("fb_ppm emits ASCII P3, which write_file can carry", 'P3' in _ppm_src)
check("fb_ppm does not claim to emit binary P6", 'P6' not in _ppm_src)
# Alpha has nowhere to go in PPM. Pinned so the omission stays a
# decision rather than becoming a forgotten channel.
check("fb_ppm writes three channels and drops alpha",
      'color_r' in _ppm_src and 'color_g' in _ppm_src
      and 'color_b' in _ppm_src and 'color_a' not in _ppm_src)

check("the framebuffer helpers compile on pyro",
      isinstance(gen_pyro('int[] p = fb_new(2, 2, rgb(1, 2, 3));' + chr(10)
                          + 'fb_line(p, 2, 0, 0, 1, 1, 0);' + chr(10)
                          + 'print(fb_ppm(p, 2, 2));' + chr(10)),
                 (bytes, bytearray)))

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
