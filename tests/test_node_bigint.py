#!/usr/bin/env python3
"""ISSUES/28 + ISSUES/35 verification: exact 64-bit BigInt integers, fail-fast
overflow checks, lossless JSON, checked_*, parse_int, and decimal on Node."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

passed = 0
failed = 0
skipped = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  ok   {name}")
        passed += 1
    else:
        print(f"  FAIL {name}" + (f" -- {detail}" if detail else ""))
        failed += 1


def run_be(tmp, name, src, be, extra=()):
    ext = {"pyro": ".pyro", "node": ".js"}[be]
    fp = Path(tmp) / f"{name}_{be}.cryo"
    art = Path(tmp) / f"{name}_{be}{ext}"
    fp.write_text(src, encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    c = subprocess.run(
        [sys.executable, str(ROOT / "Burnout" / "cryoc.py"), str(fp),
         "--backend", be, "-o", str(art), *extra],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env,
    )
    if c.returncode != 0:
        return c.returncode, c.stdout.strip(), c.stderr.strip()
    cmd = [str(ROOT / "build" / ("pyrovm.exe" if sys.platform == "win32" else "pyrovm")), str(art)] if be == "pyro" else ["node", str(art)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30, env=env)
    return r.returncode, r.stdout.replace("\r\n", "\n").strip(), r.stderr.replace("\r\n", "\n").strip()


if not shutil.which("node"):
    print("SKIP: node not installed")
    sys.exit(0)

CASES = [
    ("int64 literals past 2^53",
     'int a = 9223372036854775807;\n'
     'int b = 9007199254740993;\n'
     'int c = a - 1;\n'
     'print(a);\nprint(b);\nprint(c);\nprint(b == 9007199254740992);\n',
     "9223372036854775807\n9007199254740993\n9223372036854775806\nfalse"),

    ("checked_add / checked_sub / checked_mul at int64 boundaries",
     'int mx = 9223372036854775807;\n'
     'print(checked_add(mx, 0));\n'
     'print(checked_add(mx, 1));\n'
     'print(checked_sub(-mx, 1));\n'
     'print(checked_sub(-mx, 2));\n'
     'print(checked_mul(1000000000, 1000000000));\n'
     'print(checked_mul(mx, 2));\n',
     "9223372036854775807\nnull\n-9223372036854775808\nnull\n1000000000000000000\nnull"),

    ("parse_int and to_int at 64-bit precision",
     'print(parse_int("9223372036854775807"));\n'
     'print(parse_int("9007199254740993"));\n'
     'print(parse_int("9223372036854775808"));\n'
     'print(to_int("9007199254740993"));\n',
     "9223372036854775807\n9007199254740993\nnull\n9007199254740993"),

    ("ISSUES/35: runtime int64 overflow (+ - * / neg) caught with canonical messages",
     'try { int a = 9223372036854775807; int b = 1; print(a + b); } catch (string e) { print(e); }\n'
     'try { int a = -9223372036854775807; int b = 5; print(a - b); } catch (string e) { print(e); }\n'
     'try { int a = 9223372036854775807; int b = 2; print(a * b); } catch (string e) { print(e); }\n'
     'try { int a = -9223372036854775807 - 1; int b = -1; print(a / b); } catch (string e) { print(e); }\n'
     'try { int a = -9223372036854775807 - 1; print(-a); } catch (string e) { print(e); }\n'
     'print("SURVIVED");\n',
     "[Cryo Security] Overflow: integer addition\n"
     "[Cryo Security] Overflow: integer subtraction\n"
     "[Cryo Security] Overflow: integer multiplication\n"
     "[Cryo Security] Overflow: INT64_MIN / -1\n"
     "[Cryo Security] Overflow: integer negation\n"
     "SURVIVED"),

    ("mixed int/number arithmetic, comparisons, math, collections, SplitMix64",
     'int i = 10; number f = 2.5;\n'
     'print(i + f); print(i * f); print(i / f); print(i == 10.0); print(i < 10.5);\n'
     'print(abs(-7)); print(min(3, 9)); print(max(3, 9)); print(gcd(48, 18)); print(sign(-4));\n'
     'print(sum([1, 2, 3])); print(sort([30, 5, 10])); print(index_of([10, 20, 30], 20));\n'
     'seed(42); print(random_int(1, 100)); print(random_int(1, 100));\n',
     "12.5\n25\n4\ntrue\ntrue\n7\n3\n9\n6\n-1\n6\n[5, 10, 30]\n1\n14\n92"),

    ("lossless JSON round-trip & schema validation for 64-bit ints",
     'struct Rec { int id; number price; }\n'
     'Rec r = Rec { id: 9223372036854775807, price: 19.95 };\n'
     'string j = json_encode(r);\n'
     'print(j);\n'
     'Rec r2 = json_decode(j) as Rec;\n'
     'print(r2.id); print(r2.price);\n'
     'print(typeof(r2.id)); print(typeof(r2.price));\n'
     'try { Rec bad = json_decode("{\\"id\\": 1.5, \\"price\\": 2}") as Rec; print(bad.id); }\n'
     'catch (string e) { print(e); }\n',
     '{"id":9223372036854775807,"price":19.95}\n'
     '9223372036854775807\n19.95\nint\nnumber\n'
     "[Cryo JSON] invalid field 'id' for type 'Rec': expected int"),

    ("decimal arithmetic on Node matches Pyro",
     'decimal a = dec("0.10");\n'
     'decimal b = dec("0.20");\n'
     'print(dec_to_string(dec_add(a, b), 4));\n'
     'print(dec_to_string(dec_round(dec("-2.50"), 0), 4));\n'
     'print(dec_to_string(dec_round_even(dec("-2.50"), 0), 4));\n',
     "0.3000\n-3.0000\n-2.0000"),
]

print("[#28/#35] Node BigInt exact int64 parity vs Pyro VM")
with tempfile.TemporaryDirectory(prefix="cryo_bi28_") as tmp:
    for idx, (label, src, expect) in enumerate(CASES):
        rc_p, out_p, err_p = run_be(tmp, f"c{idx}", src, "pyro")
        rc_n, out_n, err_n = run_be(tmp, f"c{idx}", src, "node")
        check(f"{label} (pyro == node == expect)",
              rc_p == 0 and rc_n == 0 and out_p == expect and out_n == expect,
              f"pyro=({rc_p},{out_p!r},{err_p!r}) node=({rc_n},{out_n!r},{err_n!r})")

    # Uncaught overflow on node aborts with exit != 0
    rc_u, out_u, err_u = run_be(
        tmp, "uncaught_ovf",
        'int a = 9223372036854775807; int b = 1; print(a + b);\n', "node"
    )
    check("ISSUES/35: uncaught int64 overflow aborts on node",
          rc_u != 0 and "Overflow: integer addition" in (out_u + "\n" + err_u),
          f"rc={rc_u} out={out_u!r} err={err_u!r}")

    # --unsafe wraps 64-bit on node instead of aborting
    rc_w, out_w, err_w = run_be(
        tmp, "unsafe_wrap",
        'int a = 9223372036854775807; int b = 1; print(a + b);\n', "node",
        extra=("--unsafe",)
    )
    check("--unsafe wraps int64 on node",
          rc_w == 0 and out_w == "-9223372036854775808",
          f"rc={rc_w} out={out_w!r} err={err_w!r}")

print(f"\n{passed} passed, {failed} failed, {skipped} skipped")
sys.exit(1 if failed else 0)
