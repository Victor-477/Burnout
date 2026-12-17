#!/usr/bin/env python3
"""A1 — Honest Python version compatibility tests (>=3.10)."""
import io
import os
import pathlib
import re
import sys
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'Cryo'))
sys.path.insert(0, os.path.join(ROOT, 'Burnout'))

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


print("[A1] Python 3.10 minimum-version compatibility")

# 1. No PEP 701 (Python 3.12-only) f-string features anywhere in Cryo/Burnout/Pyro
bad = []
for folder in ('Cryo', 'Burnout', 'Pyro'):
    for p in sorted(pathlib.Path(ROOT, folder).rglob('*.py')):
        text = p.read_text(encoding='utf-8', errors='replace')
        if not hasattr(tokenize, 'FSTRING_START'):
            continue
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
        quotes = []
        for tok in toks:
            if tok.type == tokenize.FSTRING_START:
                q = tok.string.lstrip('fFrRuUbB')
                delim = q[:3] if q.startswith(('"""', "'''")) else q[:1]
                quotes.append((delim, tok.start[0]))
            elif tok.type == tokenize.FSTRING_END:
                if quotes:
                    quotes.pop()
            elif quotes:
                outer_delim, _ = quotes[-1]
                if tok.type == tokenize.STRING and len(outer_delim) == 1 and outer_delim in tok.string:
                    bad.append(f"{p.relative_to(ROOT)}:{tok.start[0]} nested quote in f-string")
                if tok.type != tokenize.FSTRING_MIDDLE and '\\' in tok.string:
                    bad.append(f"{p.relative_to(ROOT)}:{tok.start[0]} backslash in f-string expr")
                if tok.type == tokenize.NL and len(outer_delim) == 1:
                    bad.append(f"{p.relative_to(ROOT)}:{tok.start[0]} newline in single-line f-string")

check("no Python 3.12-only PEP 701 f-strings in Cryo/Burnout/Pyro", not bad, '; '.join(bad[:5]))

# 2. pyproject.toml files match and CI tests the minimum declared version
root_py = pathlib.Path(ROOT, 'pyproject.toml').read_text(encoding='utf-8')
burn_py = pathlib.Path(ROOT, 'Burnout', 'pyproject.toml').read_text(encoding='utf-8')
m1 = re.search(r'requires-python\s*=\s*"([^"]+)"', root_py)
m2 = re.search(r'requires-python\s*=\s*"([^"]+)"', burn_py)
check("root and Burnout pyproject.toml declare requires-python >=3.10",
      bool(m1 and m2 and m1.group(1) == '>=3.10' and m2.group(1) == '>=3.10'),
      f"root={m1 and m1.group(1)} burnout={m2 and m2.group(1)}")

ci_yml = pathlib.Path(ROOT, '.github', 'workflows', 'ci.yml').read_text(encoding='utf-8')
check("CI workflow has min-python job targeting Python 3.10",
      'min-python:' in ci_yml and "python-version: '3.10'" in ci_yml)

# 3. codegen_csharp imports and emits ToString() for both non-empty and empty structs
from lexer import Lexer
from parser import Parser
from codegen_csharp import CodeGenCSharp

ast1 = Parser(Lexer('struct Point { int x; int y; } Point p = Point { x: 1, y: 2 }; print(p);').tokenize()).parse()
cs1 = CodeGenCSharp().generate(ast1)
check("codegen_csharp emits struct ToString for non-empty struct", 'public override string ToString()' in cs1)

ast2 = Parser(Lexer('struct Empty { } Empty e = Empty { }; print(e);').tokenize()).parse()
cs2 = CodeGenCSharp().generate(ast2)
check("codegen_csharp emits struct ToString for empty struct", 'return "{" + "" + "}";' in cs2)

# 4. packages._parse_toml_minimal matches expected structure on Python 3.10
import packages
sample = '''
# sample manifest
[package]
name = "demo"
version = "0.1.0"

[dependencies]
geo = "../geo"
util = { path = "../util" }
'''
parsed = packages._parse_toml_minimal(sample, 'cryo.toml')
check("packages._parse_toml_minimal parses [package] and [dependencies]",
      parsed == {'package': {'name': 'demo', 'version': '0.1.0'},
                 'dependencies': {'geo': '../geo', 'util': {'path': '../util'}}},
      repr(parsed))

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
