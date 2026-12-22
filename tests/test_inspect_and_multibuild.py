#!/usr/bin/env python3
"""Tests for `cryoc inspect` (tokens, AST, Pyro IR, generated target code,
multi-backend comparison, JSON output) and `cryoc --show-code` / `--backends`."""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CRYOC = [sys.executable, str(ROOT / "Burnout" / "cryoc.py")]

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  ok   {name}")
        passed += 1
    else:
        print(f"  FAIL {name}" + (f" -- {detail}" if detail else ""))
        failed += 1


def run_cli(*args):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    r = subprocess.run(CRYOC + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60, env=env)
    return r.returncode, r.stdout.replace("\r\n", "\n"), r.stderr.replace("\r\n", "\n")


SAMPLE = '''
fn double(int x) -> int ={
    return x * 2;
}
int r = double(21);
print(r);
'''

PLC_SAMPLE = '''
fn step_counter(int count, int limit) -> int ={
    if (count >= limit) { return 0; }
    return count + 1;
}
'''

print("[inspect & multi-build] cryoc inspect + --show-code + --backends")
with tempfile.TemporaryDirectory(prefix="cryo_insp_") as tmp:
    src = Path(tmp) / "sample.cryo"
    src.write_text(SAMPLE, encoding="utf-8")
    plc = Path(tmp) / "plc.cryo"
    plc.write_text(PLC_SAMPLE, encoding="utf-8")

    # 1. inspect default summary
    rc, out, err = run_cli("inspect", str(src))
    check("inspect summary exits 0 and shows Pyro IR",
          rc == 0 and "Cryo Inspect Summary" in out and "Pyro bytecode" in out, err or out[:200])

    # 2. inspect --tokens (text + JSON)
    rc, out, err = run_cli("inspect", str(src), "--tokens")
    check("inspect --tokens prints token table", rc == 0 and "Tokens:" in out and "FN" in out, err)
    rc, out, err = run_cli("inspect", str(src), "--tokens", "--json")
    j = json.loads(out) if rc == 0 else {}
    check("inspect --tokens --json returns structured tokens",
          rc == 0 and j.get("ok") and j.get("count", 0) > 10 and isinstance(j.get("tokens"), list), out[:200])

    # 3. inspect --ast (text + JSON)
    rc, out, err = run_cli("inspect", str(src), "--ast")
    check("inspect --ast prints AST tree", rc == 0 and "FunctionDecl" in out, err)
    rc, out, err = run_cli("inspect", str(src), "--ast", "--json")
    j = json.loads(out) if rc == 0 else {}
    check("inspect --ast --json returns structured AST",
          rc == 0 and j.get("ok") and j.get("ast", {}).get("node") == "Program", out[:200])

    # 4. inspect --ir on .cryo and direct .pyro
    rc, out, err = run_cli("inspect", str(src), "--ir")
    check("inspect --ir disassembles .cryo to Pyro bytecode",
          rc == 0 and "Pyro bytecode" in out and "PRINT" in out, err)
    bc_path = Path(tmp) / "sample.pyro"
    rc_c, _, err_c = run_cli(str(src), "--backend", "pyro", "-o", str(bc_path), "--no-banner")
    rc, out, err = run_cli("inspect", str(bc_path), "--json")
    j = json.loads(out) if rc == 0 else {}
    check("inspect directly reads .pyro binary and emits JSON metadata",
          rc_c == 0 and rc == 0 and j.get("ok") and j.get("mode") == "pyro" and j.get("funcs_count", 0) >= 2,
          err or err_c or out[:200])

    # 5. inspect --code <backend> (go, node, python, st) + --no-lines + --json
    for target, be, needle in (
        (src, "go", "func double"),
        (src, "node", "42n"),
        (src, "python", "def double"),
        (plc, "st", "FUNCTION"),
    ):
        rc, out, err = run_cli("inspect", str(target), "--code", be)
        check(f"inspect --code {be} shows numbered generated code",
              rc == 0 and needle in out and re.search(r'^\s*1 \| ', out, re.M) is not None,
              err or out[:200])

    rc, out, err = run_cli("inspect", str(src), "--code", "node", "--no-lines")
    check("inspect --code node --no-lines prints raw JS suitable for piping",
          rc == 0 and '"use strict";' in out and re.search(r'^\s*\d+ \| ', out, re.M) is None, out[:200])

    rc, out, err = run_cli("inspect", str(src), "--code", "python", "--json")
    j = json.loads(out) if rc == 0 else {}
    check("inspect --code python --json returns code + metrics",
          rc == 0 and j.get("ok") and j.get("bytes", 0) > 100 and "def double" in j.get("code", ""), out[:200])

    # 6. inspect --compare (text + JSON)
    rc, out, err = run_cli("inspect", str(plc), "--compare", "pyro,go,node,python,st")
    check("inspect --compare shows all 5 backends OK",
          rc == 0 and all(b in out for b in ("pyro", "go", "node", "python", "st")), out[:300])

    rc, out, err = run_cli("inspect", str(src), "--compare", "pyro,node,python", "--json")
    j = json.loads(out) if rc == 0 else {}
    check("inspect --compare --json returns per-backend metrics",
          rc == 0 and j.get("ok") and len(j.get("results", [])) == 3
          and all(r["ok"] and r["bytes"] > 0 for r in j["results"]), out[:200])

    # 7. cryoc --show-code (text backend & pyro IR)
    js_out = Path(tmp) / "shown.js"
    rc, out, err = run_cli(str(src), "--backend", "node", "--emit-only", "--show-code", "--no-banner", "-o", str(js_out))
    check("cryoc --show-code prints generated JS with line numbers",
          rc == 0 and "Generated [node / SAFE]" in out and "42n" in out and js_out.exists(), err or out[:200])

    pyro_out = Path(tmp) / "shown.pyro"
    rc, out, err = run_cli(str(src), "--backend", "pyro", "--emit-only", "--show-code", "--no-banner", "-o", str(pyro_out))
    check("cryoc --show-code prints Pyro IR disassembly for pyro backend",
          rc == 0 and "Generated Pyro IR" in out and "Pyro bytecode" in out and pyro_out.exists(), err or out[:200])

    # 8. cryoc --backends multi-backend build in one invocation
    multi_dir = Path(tmp) / "multi"
    rc, out, err = run_cli(str(plc), "--backends", "pyro,go,node,python,c,st", "-o", str(multi_dir), "--no-banner")
    expected_files = ["plc.pyro", "plc.go", "plc.js", "plc.py", "plc.c", "plc.st"]
    present = [f for f in expected_files if (multi_dir / f).is_file()]
    check("cryoc --backends compiles all 6 targets in one invocation",
          rc == 0 and len(present) == 6 and "Multi-Backend Build" in out,
          f"rc={rc} present={present} err={err!r} out={out[:300]!r}")

    # 9. refusal propagated cleanly in --backends
    bad_src = Path(tmp) / "with_str.cryo"
    bad_src.write_text('string s = "ola"; print(s);\n', encoding="utf-8")
    rc, out, err = run_cli(str(bad_src), "--backends", "pyro,st", "-o", str(multi_dir / "ref"), "--no-banner")
    check("cryoc --backends reports FAIL & exits non-zero when a target refuses",
          rc != 0 and "pyro" in out and "OK" in out and "st" in out and "FAIL" in out, out[:300])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
