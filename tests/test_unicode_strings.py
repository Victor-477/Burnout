#!/usr/bin/env python3
"""ISSUES/30 verification: Unicode code-point string ops, byte_len (native 74),
ASCII fast paths, constant folding of len/byte_len, and Pyro peephole opts."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Cryo"))
sys.path.insert(0, str(ROOT / "Burnout"))

from lexer import Lexer
from parser import Parser
from optimize import optimize
from codegen_pyro import CodeGenPyro, OP_JMPT, OP_JMPF, OP_NOT, OP_TRUE, OP_FALSE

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


def run_cryo(tmp, src, backend):
    fp = Path(tmp) / f"case_{backend}.cryo"
    fp.write_text(src, encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    r = subprocess.run(
        [sys.executable, str(ROOT / "Burnout" / "cryoc.py"), str(fp),
         "--backend", backend, "--run"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env,
    )
    out = r.stdout.replace("\r\n", "\n")
    marker = "───────────────────\n"
    if marker in out:
        out = out.split(marker, 1)[1]
    return r.returncode, out.strip(), r.stderr.strip()


print("[#30] Unicode code-point semantics across pyro (Go VM + C# VM), go, node, python")
SRC = '''
string s = "Ação Ônibus";
print(len(s));
print(byte_len(s));
print(char_len(s));
print(substr("Ação", 0, 2));
print(substr("Ação Ônibus", 5, 6));
print(substr("Ação", 1, -1));
print("Ação"[0]);
print("Ação"[1]);
print("Ação"[2]);
print("Ação"[0..2]);
print("[" + pad_start("Ação", 6, ".") + "]");
print("[" + pad_end("Ação", 6, ".") + "]");
print("[" + pad_start("A", 4, "éx") + "]");
print(find("Ação:1", ":"));
print(find("Ação", "ç"));
string em = "😀a😀";
print(len(em));
print(byte_len(em));
print(em[0]);
print(em[1]);
print(em[2]);
print(substr(em, 0, 2));
print(em[1..3]);
print(find(em, "a"));
print(len(split(em, "")));
print(replace("Ação", "", "-"));
'''
EXPECT = "\n".join([
    "11", "14", "11",
    "Aç", "Ônibus", "ção",
    "A", "ç", "ã", "Aç",
    "[..Ação]", "[Ação..]", "[éxéA]",
    "4", "1",
    "3", "9", "😀", "a", "😀", "😀a", "a😀", "1", "3",
    "-A-ç-ã-o-",
])

with tempfile.TemporaryDirectory(prefix="cryo_u30_") as tmp:
    for be in ("pyro", "go", "node", "python"):
        if be == "go" and not shutil.which("go"):
            skipped += 1
            print("  skip go (not installed)")
            continue
        if be == "node" and not shutil.which("node"):
            skipped += 1
            print("  skip node (not installed)")
            continue
        rc, out, err = run_cryo(tmp, SRC, be)
        check(f"#30 parity on {be}", rc == 0 and out == EXPECT,
              f"rc={rc} out={out!r} err={err!r}")

    # Also test C# VM directly on the compiled .pyro bytecode
    cs_dll = ROOT / "build" / "pyrovm_cs.dll"
    if cs_dll.exists() and shutil.which("dotnet"):
        fp = Path(tmp) / "cs_u30.cryo"
        bc = Path(tmp) / "cs_u30.pyro"
        fp.write_text(SRC, encoding="utf-8")
        c = subprocess.run(
            [sys.executable, str(ROOT / "Burnout" / "cryoc.py"), str(fp),
             "--backend", "pyro", "-o", str(bc)],
            capture_output=True, text=True, encoding="utf-8",
        )
        env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1")
        r = subprocess.run(
            ["dotnet", str(cs_dll), str(bc)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, env=env,
        )
        out = r.stdout.replace("\r\n", "\n").strip()
        check("#30 parity on C# PyroVM", c.returncode == 0 and r.returncode == 0 and out == EXPECT,
              f"rc={r.returncode} out={out!r} err={r.stderr!r}")
    else:
        skipped += 1
        print("  skip C# PyroVM (dotnet or build/pyrovm_cs.dll missing)")

print("\n[#30] Optimizer constant folding & Pyro peephole optimizations")
rep = []
ast = Parser(Lexer('print(len("Ação Ônibus")); print(byte_len("Ação Ônibus"));').tokenize()).parse()
opt_ast = optimize(ast, report=rep)
check("optimize folds len(\"Ação Ônibus\") -> 11",
      any("len('Ação Ônibus') -> 11" in e["detail"] for e in rep), repr(rep))
check("optimize folds byte_len(\"Ação Ônibus\") -> 14",
      any("byte_len('Ação Ônibus') -> 14" in e["detail"] for e in rep), repr(rep))

# Bytecode peephole: `while (true)` drops OP_TRUE + OP_JMPF; `if (!flag)` folds OP_NOT + OP_JMPF -> OP_JMPT
ast2 = Parser(Lexer('bool flag = false; if (!flag) { print(1); }').tokenize()).parse()
cg = CodeGenPyro(optimize=True)
cg.generate(ast2)
ops = [op for f in cg._funcs for (op, _arg) in f.code if op >= 0]
check("peephole folds NOT+JMPF into JMPT", OP_JMPT in ops and OP_NOT not in ops, repr(ops))

ast3 = Parser(Lexer('int i = 0; while (true) { i = i + 1; if (i == 3) { break; } } print(i);').tokenize()).parse()
cg3 = CodeGenPyro(optimize=True)
bc3 = cg3.generate(ast3)
ops3 = [op for f in cg3._funcs for (op, _arg) in f.code if op >= 0]
check("peephole eliminates OP_TRUE+OP_JMPF in while(true)", OP_TRUE not in ops3, repr(ops3))

print(f"\n{passed} passed, {failed} failed, {skipped} skipped")
sys.exit(1 if failed else 0)
