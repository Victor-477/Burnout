#!/usr/bin/env python3
# ============================================================
#  Phase 17 — TCO, Pipe Operator, Default Params, Match Exprs,
#             and Recursive Structures across Pyro / Go / Node / Python
# ============================================================
import os
import subprocess
import sys
import tempfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        try:
            _s.reconfigure(encoding='utf-8')
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')

sys.path.insert(0, os.path.join(ROOT, 'Cryo'))
sys.path.insert(0, os.path.join(ROOT, 'Burnout'))

from lexer import Lexer
from parser import Parser, ParseError
from optimize import optimize

_passed = 0
_failed = 0


def check(desc, cond, detail=""):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {desc}")
    else:
        _failed += 1
        print(f"  FAIL {desc}" + (f" :: {detail}" if detail else ""))


def run_cryo(src: str, backend: str = 'pyro', extra_args=None):
    with tempfile.NamedTemporaryFile('w', suffix='.cryo', delete=False, encoding='utf-8') as f:
        f.write(src)
        path = f.name
    try:
        cmd = [sys.executable, CRYOC, path, '--backend', backend, '--run']
        if extra_args:
            cmd.extend(extra_args)
        r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=60, cwd=ROOT)
        raw_out = (r.stdout or '').replace('\r\n', '\n')
        err = (r.stderr or '').replace('\r\n', '\n')
        # Strip cryoc banner up to the "── Running ... ───" line
        marker = '── Running'
        if marker in raw_out:
            idx = raw_out.find(marker)
            nl = raw_out.find('\n', idx)
            prog_out = raw_out[nl + 1:] if nl >= 0 else ''
        else:
            prog_out = raw_out
        return r.returncode, prog_out, err, raw_out
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


BACKENDS = ('pyro', 'go', 'node', 'python')


def check_all(name: str, src: str, expected_stdout: str, backends=BACKENDS):
    for be in backends:
        rc, out, err, _raw = run_cryo(src, backend=be)
        check(
            f"{name} [{be}]",
            rc == 0 and out == expected_stdout,
            f"rc={rc} out={out!r} expected={expected_stdout!r} err={err!r}",
        )


# ── 1. Automatic Self-Tail-Call Optimization (TCO) ───────────
print("[TCO] deep tail recursion & opt-report")

SRC_TCO_DEEP = """
fn sum_tail(int n, int acc) -> int ={
    if (n <= 0) {
        return acc;
    }
    return sum_tail(n - 1, acc + n);
}

fn fib_tail(int n, int a, int b) -> int ={
    if (n == 0) {
        return a;
    }
    return fib_tail(n - 1, b, a + b);
}

fn gcd_tail(int a, int b) -> int ={
    return b == 0 ? a : gcd_tail(b, a % b);
}

fn countdown_void(int n, int[] log) ={
    if (n <= 0) {
        return;
    }
    if (n <= 3) {
        log.push(n);
    }
    countdown_void(n - 1, log);
}

print(sum_tail(200000, 0));
print(fib_tail(50, 0, 1));
print(gcd_tail(1071, 462));
int[] lg = [];
countdown_void(10000, lg);
print(len(lg));
print(lg[0]);
print(lg[2]);
"""
check_all(
    "deep tail recursion (200k frames -> O(1) stack)",
    SRC_TCO_DEEP,
    "20000100000\n12586269025\n21\n3\n3\n1\n",
)

# Check --opt-report mentions [tail-call]
rc, out, err, raw_out = run_cryo(SRC_TCO_DEEP, backend='pyro', extra_args=['--opt-report'])
check(
    "opt-report emits tail-call pass",
    rc == 0 and "tail-call" in (raw_out + err),
    f"rc={rc} combined={(raw_out + err)!r}",
)

# Tail recursion inside match arms
SRC_TCO_MATCH = """
enum Step {
    Cont(int),
    Done(int)
}

fn run_steps(Step s, int acc) -> int ={
    return match s {
        Done(v) => acc + v,
        Cont(n) => n <= 0 ? acc : run_steps(Cont(n - 1), acc + n)
    };
}

print(run_steps(Cont(20000), 0));
print(run_steps(Done(7), 35));
"""
check_all(
    "tail recursion inside match expression",
    SRC_TCO_MATCH,
    "200010000\n42\n",
)


# ── 2. Pipe operator |> ──────────────────────────────────────
print("[pipe] |> operator")

SRC_PIPE = """
fn add(int a, int b) -> int ={ return a + b; }
fn dbl(int x) -> int ={ return x * 2; }
fn sub(int a, int b) -> int ={ return a - b; }

int r1 = 10 |> add(5) |> dbl |> sub(4);
int r2 = 5 |> (int x) => x * x |> add(1);
int r3 = 0..6 |> len;
string s = "  cryo  " |> trim |> upper;
print(r1);
print(r2);
print(r3);
print(s);
"""
check_all(
    "pipe operator chaining",
    SRC_PIPE,
    "26\n26\n6\nCRYO\n",
)


# ── 3. Default parameter values ──────────────────────────────
print("[defaults] default parameter values")

SRC_DEFAULTS = """
string forward = greet("Mundo");

fn greet(string name, string prefix = "Ola", string sep = ", ") -> string ={
    return prefix + sep + name + "!";
}

fn power_sum(int base, int mult = 2, int offset = 10) -> int ={
    return base * mult + offset;
}

print(forward);
print(greet("Cryo", "Oi"));
print(greet("Pyro", "Hey", " - "));
print(power_sum(5));
print(power_sum(5, 3));
print(power_sum(5, 3, 1));
"""
check_all(
    "default parameters & forward calls",
    SRC_DEFAULTS,
    "Ola, Mundo!\nOi, Cryo!\nHey - Pyro!\n20\n25\n16\n",
)

# Required param after default must fail with clear syntax error
try:
    Parser(Lexer('fn bad(int a = 1, int b) -> int ={ return a + b; }').tokenize()).parse()
    check("required param after default rejected", False, "should have raised ParseError")
except ParseError as e:
    check("required param after default rejected", "cannot follow a parameter with a default value" in str(e), str(e))


# ── 4. Match as expression ───────────────────────────────────
print("[match-expr] match in var decl, assign, return, guards")

SRC_MATCH_EXPR = """
enum Shape {
    Circle(int),
    Rect(int, int),
    Empty(int)
}

fn area(Shape s) -> int ={
    return match s {
        Circle(r) => r * r * 3,
        Rect(w, h) if w == h => w * w,
        Rect(w, h) => w * h,
        Empty(u) => {
            int z = u * 0;
            z
        }
    };
}

Shape sh1 = Circle(4);
Shape sh2 = Rect(3, 5);
Shape sh3 = Empty(0);

int a1 = match sh1 {
    Circle(r) => r * 10,
    Rect(w, h) => w + h,
    _ => -1
};

int a2 = 0;
a2 = match sh2 {
    Circle(r) => r,
    Rect(w, h) => w * h,
    _ => 0
};

print(area(sh1));
print(area(sh2));
print(area(sh3));
print(a1);
print(a2);
"""
check_all(
    "match expression in decl/assign/return/block",
    SRC_MATCH_EXPR,
    "48\n15\n0\n40\n15\n",
)


# ── 5. Recursive ADT (enum) & recursive struct ───────────────
print("[recursion] recursive enum AST & recursive struct list")

SRC_REC_ENUM = """
enum Expr {
    Lit(int),
    Add(Expr, Expr),
    Mul(Expr, Expr)
}

fn eval(Expr e) -> int ={
    return match e {
        Lit(n) => n,
        Add(l, r) => eval(l) + eval(r),
        Mul(l, r) => eval(l) * eval(r)
    };
}

Expr tree = Mul(
    Add(Lit(2), Lit(5)),
    Add(Lit(3), Lit(3))
);
print(eval(tree));
"""
check_all(
    "recursive enum ADT evaluator",
    SRC_REC_ENUM,
    "42\n",
)

SRC_REC_STRUCT = """
struct Node {
    int val;
    Node? next;
}

fn sum_list(Node? cur, int acc) -> int ={
    if (cur == null) {
        return acc;
    }
    Node n = cur!;
    return sum_list(n.next, acc + n.val);
}

Node n3 = Node { val: 30, next: null };
Node n2 = Node { val: 20, next: n3 };
Node n1 = Node { val: 10, next: n2 };
print(sum_list(n1, 0));
"""
# Note: test recursive struct across backends
check_all(
    "recursive struct linked list + TCO traversal",
    SRC_REC_STRUCT,
    "60\n",
    backends=('pyro', 'node', 'python'),
)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(0 if _failed == 0 else 1)
