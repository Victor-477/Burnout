#!/usr/bin/env python3
"""ISSUES/37 verification: unified catchable runtime faults + canonical messages
across Pyro Go VM, Pyro C# VM, go, node, and python — while keeping --sandbox
unconditionally fatal (never catchable by try/catch)."""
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


def run_artifact(tmp, name, src, backend, extra_flags=()):
    """Compile via cryoc -o and execute the generated artifact directly so we observe its real exit code."""
    ext = {"pyro": ".pyro", "go": ".go", "node": ".js", "python": ".py"}[backend]
    fp = Path(tmp) / f"{name}_{backend}.cryo"
    art = Path(tmp) / f"{name}_{backend}{ext}"
    fp.write_text(src, encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", GO111MODULE="off")
    c = subprocess.run(
        [sys.executable, str(ROOT / "Burnout" / "cryoc.py"), str(fp),
         "--backend", backend, "-o", str(art), *extra_flags],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env,
    )
    if c.returncode != 0:
        return c.returncode, c.stdout.strip(), c.stderr.strip()
    if backend == "pyro":
        cmd = [str(ROOT / "build" / ("pyrovm.exe" if os.name == "nt" else "pyrovm")), str(art)]
    elif backend == "go":
        exe = Path(tmp) / f"{name}_{backend}.exe"
        b = subprocess.run(["go", "build", "-o", str(exe), str(art)],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=env, timeout=60)
        if b.returncode != 0:
            return b.returncode, b.stdout.strip(), b.stderr.strip()
        cmd = [str(exe)]
    elif backend == "node":
        cmd = ["node", str(art)]
    else:
        cmd = [sys.executable, str(art)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30, env=env)
    return r.returncode, r.stdout.replace("\r\n", "\n").strip(), r.stderr.replace("\r\n", "\n").strip()


def run_cs_vm(tmp, name, src, extra_flags=()):
    cs_dll = ROOT / "build" / "pyrovm_cs.dll"
    if not cs_dll.exists() or not shutil.which("dotnet"):
        return None
    fp = Path(tmp) / f"{name}_cs.cryo"
    bc = Path(tmp) / f"{name}_cs.pyro"
    fp.write_text(src, encoding="utf-8")
    c = subprocess.run(
        [sys.executable, str(ROOT / "Burnout" / "cryoc.py"), str(fp),
         "--backend", "pyro", "-o", str(bc), *extra_flags],
        capture_output=True, text=True, encoding="utf-8",
    )
    if c.returncode != 0:
        return c.returncode, "", c.stderr
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1")
    r = subprocess.run(["dotnet", str(cs_dll), str(bc)],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30, env=env)
    return r.returncode, r.stdout.replace("\r\n", "\n").strip(), r.stderr.replace("\r\n", "\n").strip()


# 6 faults tested across ALL 5 engines (pyro, go, node, python, C# VM)
MATRIX_ALL = [
    ("div_by_zero",
     'try { int d = 0; int z = 1 / d; print(z); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: [Cryo Security] DivByZero: integer division\nSURVIVED"),
    ("mod_by_zero",
     'try { int d = 0; int z = 7 % d; print(z); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: [Cryo Security] DivByZero: modulo\nSURVIVED"),
    ("array_oob",
     'try { int[] xs = [10, 20]; print(xs[9]); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: [Cryo Security] IndexError: index 9 out of bounds (len=2)\nSURVIVED"),
    ("string_oob",
     'try { string s = "Ação"; print(s[9]); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: [Cryo Security] IndexError: string index out of bounds\nSURVIVED"),
    ("null_unwrap",
     'try { int? o = null; print(o!); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: [Cryo Security] unwrap of null value\nSURVIVED"),
    ("failed_assert",
     'try { assert(false, "boom-assert"); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: [Cryo Assert] boom-assert\nSURVIVED"),
    ("throw_str",
     'try { throw("boom"); } catch (string e) { print("CAUGHT: " + e); }\nprint("SURVIVED");\n',
     "CAUGHT: boom\nSURVIVED"),
]

# Overflow fault (all 64-bit engines; node joins after #28 BigInt)
OVERFLOW_SRC = (
    'try { int a = 9223372036854775807; int b = 1; int c = a + b; print(c); }\n'
    'catch (string e) { print("CAUGHT: " + e); }\n'
    'try { int a = -9223372036854775807; int b = 5; int c = a - b; print(c); }\n'
    'catch (string e) { print("CAUGHT: " + e); }\n'
    'try { int a = 9223372036854775807; int b = 2; int c = a * b; print(c); }\n'
    'catch (string e) { print("CAUGHT: " + e); }\n'
    'print("SURVIVED");\n'
)
OVERFLOW_EXPECT = (
    "CAUGHT: [Cryo Security] Overflow: integer addition\n"
    "CAUGHT: [Cryo Security] Overflow: integer subtraction\n"
    "CAUGHT: [Cryo Security] Overflow: integer multiplication\n"
    "SURVIVED"
)

# Uncaught fault must still abort with non-zero exit code
UNCAUGHT_SRC = 'int d = 0; int z = 1 / d; print(z);\n'

# Security boundary: --sandbox violation must NEVER be catchable by try/catch!
SANDBOX_SRC = (
    'try { bool ok = write_file("should_not_exist.txt", "x"); print(ok); }\n'
    'catch (string e) { print("ESCAPED: " + e); }\n'
    'print("SURVIVED");\n'
)

backends = ["pyro", "python"]
if shutil.which("go"):
    backends.append("go")
else:
    skipped += 1
if shutil.which("node"):
    backends.append("node")
else:
    skipped += 1

with tempfile.TemporaryDirectory(prefix="cryo_f37_") as tmp:
    print("[#37] 7-fault catchability & canonical message matrix")
    for fname, src, expect in MATRIX_ALL:
        for be in backends:
            rc, out, err = run_artifact(tmp, fname, src, be)
            check(f"{fname} caught identically on {be}",
                  rc == 0 and out == expect,
                  f"rc={rc} out={out!r} err={err!r}")
        cs = run_cs_vm(tmp, fname, src)
        if cs is None:
            skipped += 1
        else:
            rc, out, err = cs
            check(f"{fname} caught identically on C# PyroVM",
                  rc == 0 and out == expect,
                  f"rc={rc} out={out!r} err={err!r}")

    print("\n[#37/#35] int64 overflow catchable with canonical messages (all engines incl. node BigInt)")
    for be in backends:
        rc, out, err = run_artifact(tmp, "overflow", OVERFLOW_SRC, be)
        check(f"overflow (+ - *) caught identically on {be}",
              rc == 0 and out == OVERFLOW_EXPECT,
              f"rc={rc} out={out!r} err={err!r}")
    cs = run_cs_vm(tmp, "overflow", OVERFLOW_SRC)
    if cs is None:
        skipped += 1
    else:
        rc, out, err = cs
        check("overflow (+ - *) caught identically on C# PyroVM",
              rc == 0 and out == OVERFLOW_EXPECT,
              f"rc={rc} out={out!r} err={err!r}")

    print("\n[#37] uncaught fault still aborts with exit != 0")
    for be in backends:
        rc, out, err = run_artifact(tmp, "uncaught", UNCAUGHT_SRC, be)
        check(f"uncaught div-by-zero aborts on {be}",
              rc != 0 and "DivByZero: integer division" in (out + "\n" + err),
              f"rc={rc} out={out!r} err={err!r}")

    print("\n[#37] security boundary: --sandbox stays unconditionally fatal (never caught)")
    for be in backends:
        rc, out, err = run_artifact(tmp, "sandbox", SANDBOX_SRC, be, extra_flags=("--sandbox",))
        check(f"--sandbox cannot be caught on {be}",
              rc != 0 and "ESCAPED" not in out and "SURVIVED" not in out
              and "Sandbox" in (out + "\n" + err),
              f"rc={rc} out={out!r} err={err!r}")

print(f"\n{passed} passed, {failed} failed, {skipped} skipped")
sys.exit(1 if failed else 0)
