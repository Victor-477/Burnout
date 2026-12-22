#!/usr/bin/env python3
"""B6 — Verify every `cryo` code example in the EBNF grammar doc parses cleanly."""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'Cryo'))

from lexer import Lexer
from parser import Parser

GRAMMAR_MD = os.path.join(ROOT, 'Cryo Pyro Documentation', 'assets', 'content', 'reference', 'grammar.md')

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


print("[B6] EBNF grammar documentation conformance")

check("grammar.md exists in documentation site", os.path.isfile(GRAMMAR_MD), GRAMMAR_MD)
text = open(GRAMMAR_MD, 'r', encoding='utf-8').read()

ebnf_blocks = re.findall(r'```ebnf\s*\n(.*?)```', text, re.S)
cryo_blocks = re.findall(r'```cryo\s*\n(.*?)```', text, re.S)

check("grammar.md contains EBNF production blocks (>= 5)", len(ebnf_blocks) >= 5, f"found {len(ebnf_blocks)}")
check("grammar.md contains Cryo example blocks (>= 5)", len(cryo_blocks) >= 5, f"found {len(cryo_blocks)}")

for idx, block in enumerate(cryo_blocks, 1):
    try:
        toks = Lexer(block).tokenize()
        ast = Parser(toks).parse()
        check(f"grammar.md example #{idx} lexes & parses ({len(ast.statements)} stmt(s))", len(ast.statements) > 0)
    except Exception as e:
        check(f"grammar.md example #{idx} lexes & parses", False, f"{type(e).__name__}: {e}\n{block[:200]}")

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
