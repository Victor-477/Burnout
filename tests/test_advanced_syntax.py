#!/usr/bin/env python3
# ============================================================
#  Phase 18.1 — defer, optional chaining ?., value/range/OR
#               match, array destructuring & bit-logic helpers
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


def run_cryo(src: str, backend: str = 'pyro'):
    with tempfile.NamedTemporaryFile('w', suffix='.cryo', delete=False, encoding='utf-8') as f:
        f.write(src)
        path = f.name
    try:
        r = subprocess.run(
            [sys.executable, CRYOC, path, '--backend', backend, '--run'],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=60, cwd=ROOT,
        )
        raw = (r.stdout or '').replace('\r\n', '\n')
        err = (r.stderr or '').replace('\r\n', '\n')
        marker = '── Running'
        if marker in raw:
            idx = raw.find(marker)
            nl = raw.find('\n', idx)
            out = raw[nl + 1:] if nl >= 0 else ''
        else:
            out = raw
        return r.returncode, out, err
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


BACKENDS = ('pyro', 'go', 'node', 'python')


def check_all(name: str, src: str, expected: str, backends=BACKENDS):
    for be in backends:
        rc, out, err = run_cryo(src, backend=be)
        check(
            f"{name} [{be}]",
            rc == 0 and out == expected,
            f"rc={rc} out={out!r} expected={expected!r} err={err!r}",
        )


# ── 1. defer (LIFO, early return, block & loop scope) ────────
print("[18.1] defer statement")

SRC_DEFER = """
fn work(int x, string[] log) -> int ={
    defer log.push("outer-1");
    defer {
        log.push("outer-2");
    }
    if (x < 0) {
        defer log.push("early-inner");
        log.push("before-early-return");
        return x * 10;
    }
    int i = 0;
    while (i < 3) {
        int cur = i;
        defer log.push("loop-" + to_string(cur));
        if (i == 1) {
            break;
        }
        i = i + 1;
    }
    return x + 1;
}

string[] lg1 = [];
int r1 = work(-2, lg1);
print(r1);
print(join(lg1, ","));

string[] lg2 = [];
int r2 = work(5, lg2);
print(r2);
print(join(lg2, ","));
"""
check_all(
    "defer LIFO on early return & loop break",
    SRC_DEFER,
    "-20\nbefore-early-return,early-inner,outer-2,outer-1\n6\nloop-0,loop-1,outer-2,outer-1\n",
)


# ── 2. Optional chaining ?. + ?? ─────────────────────────────
print("[18.1] optional chaining ?.")

SRC_OPT_CHAIN = """
struct Addr {
    string city;
}
struct User {
    string name;
    Addr? addr;
}

User? u1 = User { name: "Ada", addr: Addr { city: "Londres" } };
User? u2 = User { name: "Bob", addr: null };
User? u3 = null;

print(u1?.name ?? "none");
print(u1?.addr?.city ?? "no-city");
print(u2?.name ?? "none");
print(u2?.addr?.city ?? "no-city");
print(u3?.name ?? "none");
print(u3?.addr?.city ?? "no-city");

int[]? xs = [10, 20, 30];
int[]? ys = null;
print(xs?.[1] ?? -1);
print(ys?.[1] ?? -1);
"""
check_all(
    "optional chaining ?. with structs, nested optionals & arrays",
    SRC_OPT_CHAIN,
    "Ada\nLondres\nBob\nno-city\nnone\nno-city\n20\n-1\n",
    backends=('pyro', 'node', 'python'),
)

# Also verify 1-level optional chaining on Go with typed nullable struct
SRC_OPT_GO = """
struct Box {
    string label;
}
Box? b1 = Box { label: "ok" };
Box? b2 = null;
print(b1?.label ?? "empty");
print(b2?.label ?? "empty");
"""
check_all("optional chaining ?. [all 4 incl. go]", SRC_OPT_GO, "ok\nempty\n")


# ── 3. Value, OR, and Range pattern matching in match ────────
print("[18.1] value, OR, and range pattern matching")

SRC_VALUE_MATCH = """
fn classify(int score) -> string ={
    return match score {
        -1 => "sentinel",
        n if n < 0 => "neg:" + to_string(n),
        0 => "zero",
        1 | 2 | 3 => "tiny",
        4..10 => "mid",
        10..=20 => "high",
        _ => "huge"
    };
}

fn route(string cmd) -> string ={
    string kind = match cmd {
        "start" | "run" => "exec",
        "stop" | "halt" => "term",
        _ => "other"
    };
    return kind;
}

print(classify(-1));
print(classify(-9));
print(classify(0));
print(classify(2));
print(classify(9));
print(classify(10));
print(classify(20));
print(classify(21));
print(route("run"));
print(route("halt"));
print(route("noop"));
"""
check_all(
    "value/OR/range/guard match in return & var decl",
    SRC_VALUE_MATCH,
    "sentinel\nneg:-9\nzero\ntiny\nmid\nhigh\nhigh\nhuge\nexec\nterm\nother\n",
)


# ── 4. Array destructuring with skip & rest (...) ────────────
print("[18.1] array destructuring")

SRC_DESTR = """
int[] data = [10, 20, 30, 40, 50];
[int first, _, int third, ...int[] rest] = data;
print(first);
print(third);
print(len(rest));
print(rest[0]);
print(rest[1]);

string[] pair = ["chave", "valor"];
[string k, string v] = pair;
print(k + "=" + v);
"""
check_all(
    "array destructuring with _ skip and ...rest",
    SRC_DESTR,
    "10\n30\n2\n40\n50\nchave=valor\n",
)


# ── 5. Advanced bit-level & logic helpers (0 natives) ────────
print("[18.1] bit-level & logic helpers")

SRC_BITS_LOGIC = """
print(popcount(0));
print(popcount(255));
print(popcount(-1));
print(rotl32(1, 31));
print(rotr32(1, 1));
print(rotl32(305419896, 8));
print(in_range(5, 1, 10));
print(in_range(11, 1, 10));
print(lerp(10.0, 20.0, 0.25));
print(implies(false, false));
print(implies(true, false));
print(xor_bool(true, false));
print(xor_bool(true, true));
"""
check_all(
    "popcount, rotl32, rotr32, in_range, lerp, implies, xor_bool",
    SRC_BITS_LOGIC,
    "0\n8\n64\n2147483648\n2147483648\n878082066\ntrue\nfalse\n12.5\ntrue\nfalse\ntrue\nfalse\n",
)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(0 if _failed == 0 else 1)
