"""Programs about which variable a name means, for test_scopes.py and for the
self-hosted compiler (test_selfhost_syntax.py)."""

# the module of ACROSS
MOD = r'''pub int a = 1;
pub int total = 7;
int b = 2;
enum Cor { Vermelho, Azul }
pub enum Mar { Calmo, Agitado, Azul }
enum R { Ok(int), Err(string) }
pub fn g() -> int ={ return a + b; }
pub fn a2() ={ a = 10; print(a); }
pub fn h(int x) -> int ={ int r = b; if (x > 0) { int b = 50; r = r + b; } for (int b in [1, 2]) { r += b; } return r + b; }
fn f(int x) -> int ={ return x; }
pub fn k(string s) -> string ={ try { throw("e"); } catch (string f) { return f + s; } return to_string(f(1)); }
pub fn cor() -> int ={ Cor c = Azul; Mar m = Azul; if (m == Azul && c == Azul) { return f(2); } return 0; }
pub fn mar() -> Mar ={ return Azul; }
pub fn nome(Mar m) -> string ={ match m { Azul => { return "azul"; } _ => { return "?"; } } return ""; }
pub fn dentro(int n) -> int ={ fn(int)->int q = (int f) => f * 2; int s = f(1); match Ok(5) { Ok(f) => { s += f; } Err(b) => { print(b); } } for (int f = 0; f < 2; f++) { s += f; } return s + q(n) + f(3) + b; }
'''

# A module whose functions use its own names for other things: each block says
# for itself which `b` and which `f` it means.
ACROSS = r'''import "scope_mod.cryo" as m
print(m::a + m::g()); m::a2(); print(m::h(3)); print(m::k("q")); print(m::cor()); print(m::dentro(4)); print(m::total);
m::Mar z = m::mar(); print(m::nome(z));
'''
ACROSS_OUT = '4 10 57 eq 2 20 7 azul'

# One name, several variables: a block, a loop, a case, a catch, a lambda, a pattern.
HIDING = r'''int x = 9;
string e = "mod";
fn f(int n) -> int ={
    int s = 0;
    if (n > 0) { int x = 5; s = s + x; }
    return s + x;
}
fn g() -> int ={ int y = 1; if (y > 0) { int y = 2; y = y + 1; } return y; }
fn h() -> int ={ x = x + 1; for (int x in [1,2]) { print(x); } x = x + 1; return x; }
fn k() -> int ={ int a = x; int x = 3; x += a; return x; }
fn sw(int n) -> string ={
    string r = "r";
    switch (n) { case 1: string r = "one"; print(r); break; default: print(r); }
    try { throw("boom"); } catch (string r) { print(r); }
    return r;
}
fn outer(int n) -> int ={ int n2 = n; for (int n = 0; n < 3; n++) { n2 += n; } return n + n2; }
fn cl(int z) -> int ={ fn(int)->int q = (int z) => z * 2; return q(5) + z; }
enum R { Ok(int), Err(string) }
fn m(R r) -> int ={ int v = 100; match r { Ok(v) if v > 1 => print(v); Ok(v) => print("one ${v}"); Err(e) => print(e); } return v; }
print(f(1)); print(g()); print(h()); print(x); print(k()); print(x);
print(sw(1)); print(sw(2)); print(outer(10)); print(cl(7));
print(m(Ok(2))); print(m(Ok(1))); print(m(Err("bad"))); print(e);
if (true) { int x = 77; print(x); if (x > 0) { int x = 78; print(x); } print(x); }
for (int x in [4]) { print(x); }
print(x);
int i = 50; for (int i = 0; i < 2; i++) { int w = i * 2; print(w); } print(i);
int[] c = [x * 2 for x in [1, 2]]; print(c); print(x);
'''
HIDING_OUT = ('14 1 1 2 11 11 14 11 one boom r r boom r 23 17 2 100 one 1 100 bad 100 mod '
              '77 78 77 4 11 0 2 50 [2, 4] 11')

# The same without lambdas and enums, which the c backend does not have.
PLAIN = r'''
int x = 9;
fn f(int n) -> int ={
    int s = 0;
    if (n > 0) { int x = 5; s = s + x; }
    return s + x;
}
fn g(int x) -> int ={ if (true) { int x = 2; print(x); } return x; }
fn sw(int n) ={
    switch (n) { case 1: string r = "one"; print(r); break; case 2: string r = "two"; print(r); break; default: print(n); }
}
print(f(1)); print(g(1)); sw(1); sw(2); sw(3);
if (true) { int x = 77; print(x); }
print(x);
int i = 50; for (int i = 0; i < 2; i++) { print(i); } print(i);
'''
PLAIN_OUT = '14 2 1 one two 3 77 9 0 1 50'
