#!/usr/bin/env python3
"""Burnout `cryoc inspect` — inspect Cryo tokens, AST, Pyro IR/disassembly,
generated target code across any backend, and multi-backend comparisons
in human-readable text or structured JSON."""
import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List

import compiler as _comp
import disasm_pyro as _dis
from lexer import Lexer
from parser import Parser
from optimize import optimize as _optimize


_ALL_BACKENDS = (
    'pyro', 'go', 'node', 'python', 'c', 'cpp', 'csharp', 'asm', 'wasm', 'st', 'scl',
)


def _format_ast(node, indent: int = 0) -> List[str]:
    pad = "  " * indent
    if node is None:
        return [f"{pad}None"]
    if isinstance(node, list):
        out = []
        for item in node:
            out.extend(_format_ast(item, indent))
        return out
    if hasattr(node, '__dict__'):
        cls = type(node).__name__
        scalars = []
        children = []
        for k, v in vars(node).items():
            if k.startswith('_'):
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                scalars.append(f"{k}={v!r}")
            else:
                children.append((k, v))
        head = f"{pad}{cls}({', '.join(scalars)})"
        lines = [head]
        for k, v in children:
            if isinstance(v, list):
                if not v:
                    continue
                lines.append(f"{pad}  .{k}:")
                for item in v:
                    if isinstance(item, tuple):
                        lines.append(f"{pad}    {item!r}" if all(not hasattr(x, '__dict__') for x in item)
                                     else f"{pad}    ({item[0]!r}, ...)")
                        for sub in item:
                            if hasattr(sub, '__dict__'):
                                lines.extend(_format_ast(sub, indent + 3))
                    else:
                        lines.extend(_format_ast(item, indent + 2))
            elif hasattr(v, '__dict__'):
                lines.append(f"{pad}  .{k}:")
                lines.extend(_format_ast(v, indent + 2))
            else:
                lines.append(f"{pad}  .{k} = {v!r}")
        return lines
    return [f"{pad}{node!r}"]


def _ast_to_dict(node) -> Any:
    if node is None or isinstance(node, (str, int, float, bool)):
        return node
    if isinstance(node, list):
        return [_ast_to_dict(x) for x in node]
    if isinstance(node, tuple):
        return [_ast_to_dict(x) for x in node]
    if hasattr(node, '__dict__'):
        d = {"node": type(node).__name__}
        for k, v in vars(node).items():
            if not k.startswith('_'):
                d[k] = _ast_to_dict(v)
        return d
    return repr(node)


def _with_line_numbers(text: str) -> str:
    lines = text.splitlines()
    w = max(3, len(str(len(lines))))
    return "\n".join(f"{i + 1:>{w}} | {ln}" for i, ln in enumerate(lines))


def _inspect_pyro_bytes(data: bytes) -> Dict[str, Any]:
    parsed = _dis.load(data)
    dis_text = _dis.disassemble(data)
    return {
        "version": parsed["version"],
        "flags": parsed["flags"],
        "total_bytes": len(data),
        "code_bytes": len(parsed["code"]),
        "consts_count": len(parsed["consts"]),
        "funcs_count": len(parsed["funcs"]),
        "entry_fn": parsed["funcs"][parsed["entryfn"]]["name"] if parsed["funcs"] else "",
        "funcs": parsed["funcs"],
        "consts": [{"kind": k, "value": v} for (k, v) in parsed["consts"]],
        "assets": sorted(parsed.get("assets", {}).keys()),
        "disassembly": dis_text,
    }


def _compile_target(source: str, backend: str, base_dir: str,
                    safe: bool, sandbox: bool, opt: bool) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        out = _comp.compile_source(
            source, backend=backend, safe=safe, base_dir=base_dir,
            sandbox=sandbox, optimize=opt, use_cache=False,
        )
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if isinstance(out, bytes):
            info = _inspect_pyro_bytes(out) if backend == 'pyro' else {}
            return {
                "backend": backend,
                "ok": True,
                "binary": True,
                "bytes": len(out),
                "lines": len(info["disassembly"].splitlines()) if info else 0,
                "compile_ms": dt_ms,
                "disassembly": info.get("disassembly", ""),
                "pyro": info if info else None,
            }
        text = str(out)
        return {
            "backend": backend,
            "ok": True,
            "binary": False,
            "bytes": len(text.encode("utf-8")),
            "lines": len(text.splitlines()),
            "compile_ms": dt_ms,
            "code": text,
        }
    except Exception as exc:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "backend": backend,
            "ok": False,
            "error": str(exc),
            "bytes": 0,
            "lines": 0,
            "compile_ms": dt_ms,
        }


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(
        prog='cryoc inspect',
        description='Inspect Cryo source or Pyro bytecode (tokens, AST, IR/disassembly, generated code, multi-backend compare).',
    )
    ap.add_argument('input', help='Input .cryo source or .pyro bytecode file')
    ap.add_argument('--tokens', action='store_true', help='Show lexed token stream')
    ap.add_argument('--ast', action='store_true', help='Show parsed AST')
    ap.add_argument('--ir', '--dis', dest='ir', action='store_true',
                    help='Show Pyro bytecode IR & disassembly')
    ap.add_argument('--code', metavar='BACKEND',
                    help=f'Show generated code for a backend ({", ".join(_ALL_BACKENDS)})')
    ap.add_argument('--compare', metavar='B1,B2,...',
                    help='Compile to multiple comma-separated backends and compare output metrics')
    ap.add_argument('--full', action='store_true',
                    help='With --compare, also print generated code/disassembly for each backend')
    ap.add_argument('--no-lines', action='store_true',
                    help='Omit line numbers when printing generated code')
    ap.add_argument('--json', dest='as_json', action='store_true',
                    help='Emit structured JSON instead of human-readable text')
    ap.add_argument('--unsafe', action='store_true', help='Disable safety guards when compiling')
    ap.add_argument('--sandbox', action='store_true', help='Enable sandbox flag when compiling')
    ap.add_argument('--no-opt', action='store_true', help='Disable optimizer passes')
    args = ap.parse_args(argv)

    path = args.input
    if not os.path.isfile(path):
        msg = f"[Inspect Error] file not found: {path}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(msg, file=sys.stderr)
        return 1

    safe = not args.unsafe
    opt = not args.no_opt
    base_dir = os.path.dirname(os.path.abspath(path))

    # Direct .pyro binary inspection
    if path.lower().endswith('.pyro'):
        data = open(path, 'rb').read()
        try:
            info = _inspect_pyro_bytes(data)
        except Exception as exc:
            if args.as_json:
                print(json.dumps({"ok": False, "error": str(exc)}))
            else:
                print(f"[Inspect Error] {exc}", file=sys.stderr)
            return 1
        if args.as_json:
            print(json.dumps({"ok": True, "mode": "pyro", "file": path, **info}, ensure_ascii=False))
        else:
            print(info["disassembly"])
        return 0

    source = open(path, 'r', encoding='utf-8').read()

    # --tokens
    if args.tokens:
        toks = Lexer(source).tokenize()
        if args.as_json:
            payload = {
                "ok": True, "mode": "tokens", "file": path, "count": len(toks),
                "tokens": [
                    {"index": i, "line": getattr(t, 'line', 0), "col": getattr(t, 'col', 0),
                     "type": t.type.name if hasattr(t.type, 'name') else str(t.type),
                     "value": t.value}
                    for i, t in enumerate(toks)
                ],
            }
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"── Tokens: {path} ({len(toks)} tokens) ──")
            for i, t in enumerate(toks):
                tn = t.type.name if hasattr(t.type, 'name') else str(t.type)
                print(f"  {i:>4}  L{getattr(t, 'line', 0):<4} {tn:<16} {t.value!r}")
        return 0

    # --ast
    if args.ast:
        toks = Lexer(source).tokenize()
        ast = Parser(toks).parse()
        if opt:
            ast = _optimize(ast)
        if args.as_json:
            print(json.dumps({"ok": True, "mode": "ast", "file": path, "optimized": opt,
                              "ast": _ast_to_dict(ast)}, ensure_ascii=False))
        else:
            tag = "optimized" if opt else "raw"
            print(f"── AST ({tag}): {path} ──")
            print("\n".join(_format_ast(ast)))
        return 0

    # --ir / --dis
    if args.ir:
        res = _compile_target(source, 'pyro', base_dir, safe, args.sandbox, opt)
        if not res["ok"]:
            if args.as_json:
                print(json.dumps(res, ensure_ascii=False))
            else:
                print(f"[Inspect Error] {res['error']}", file=sys.stderr)
            return 1
        if args.as_json:
            print(json.dumps({"ok": True, "mode": "ir", "file": path, **res["pyro"]}, ensure_ascii=False))
        else:
            print(res["disassembly"])
        return 0

    # --code <backend>
    if args.code:
        be = args.code.lower().strip()
        if be not in _ALL_BACKENDS:
            msg = f"[Inspect Error] unknown backend '{be}'. Choose from: {', '.join(_ALL_BACKENDS)}"
            if args.as_json:
                print(json.dumps({"ok": False, "error": msg}))
            else:
                print(msg, file=sys.stderr)
            return 1
        res = _compile_target(source, be, base_dir, safe, args.sandbox, opt)
        if not res["ok"]:
            if args.as_json:
                print(json.dumps({"mode": "code", "file": path, **res}, ensure_ascii=False))
            else:
                print(f"[Inspect Error] ({be}) {res['error']}", file=sys.stderr)
            return 1
        if args.as_json:
            print(json.dumps({"mode": "code", "file": path, **res}, ensure_ascii=False))
        else:
            body = res["disassembly"] if res["binary"] else res["code"]
            if args.no_lines:
                print(body)
            else:
                kind = "SAFE" if safe else "UNSAFE"
                print(f"── Generated [{be} / {kind}]: {path} ({res['lines']} lines, {res['bytes']} bytes, {res['compile_ms']}ms) ──")
                print(_with_line_numbers(body))
        return 0

    # --compare b1,b2,...
    if args.compare:
        targets = [b.strip().lower() for b in args.compare.split(',') if b.strip()]
        results = []
        any_fail = False
        for be in targets:
            if be not in _ALL_BACKENDS:
                results.append({"backend": be, "ok": False, "error": f"unknown backend '{be}'",
                                "bytes": 0, "lines": 0, "compile_ms": 0.0})
                any_fail = True
                continue
            r = _compile_target(source, be, base_dir, safe, args.sandbox, opt)
            if not r["ok"]:
                any_fail = True
            results.append(r)
        if args.as_json:
            slim = results if args.full else [
                {k: v for k, v in r.items() if k not in ('code', 'disassembly', 'pyro')}
                for r in results
            ]
            print(json.dumps({"ok": not any_fail, "mode": "compare", "file": path,
                              "results": slim}, ensure_ascii=False))
        else:
            print(f"── Multi-Backend Comparison: {path} ──")
            print(f"  {'BACKEND':<10} {'STATUS':<8} {'BYTES':>9} {'LINES':>7} {'TIME':>9}  DETAIL")
            for r in results:
                st = "OK" if r["ok"] else "REFUSED"
                det = "" if r["ok"] else r.get("error", "").splitlines()[0][:72]
                print(f"  {r['backend']:<10} {st:<8} {r['bytes']:>9} {r['lines']:>7} {r['compile_ms']:>7.1f}ms  {det}")
            if args.full:
                for r in results:
                    if not r["ok"]:
                        continue
                    print(f"\n── [{r['backend']}] ──")
                    body = r["disassembly"] if r["binary"] else r["code"]
                    print(body if args.no_lines else _with_line_numbers(body))
        return 1 if any_fail else 0

    # Default summary view: source stats + top-level AST items + Pyro IR stats
    toks = Lexer(source).tokenize()
    ast = Parser(toks).parse()
    decls = [f"{type(s).__name__}({getattr(s, 'name', '')})" for s in ast.statements if hasattr(s, 'name')]
    pyro_res = _compile_target(source, 'pyro', base_dir, safe, args.sandbox, opt)
    if args.as_json:
        print(json.dumps({
            "ok": pyro_res["ok"], "mode": "summary", "file": path,
            "source_lines": len(source.splitlines()),
            "source_bytes": len(source.encode("utf-8")),
            "token_count": len(toks),
            "declarations": decls,
            "pyro": pyro_res.get("pyro"),
            "error": pyro_res.get("error"),
        }, ensure_ascii=False))
    else:
        print(f"── Cryo Inspect Summary: {path} ──")
        print(f"  Source:       {len(source.splitlines())} lines, {len(source.encode('utf-8'))} bytes, {len(toks)} tokens")
        print(f"  Declarations: {', '.join(decls) if decls else '(top-level script)'}")
        if pyro_res["ok"] and pyro_res.get("pyro"):
            pi = pyro_res["pyro"]
            print(f"  Pyro IR:      v{pi['version']}, {pi['total_bytes']} bytes ({pi['code_bytes']}B code, {pi['consts_count']} consts, {pi['funcs_count']} funcs)")
            print()
            print(pi["disassembly"])
        else:
            print(f"  Pyro IR:      error: {pyro_res.get('error')}")
    return 0 if pyro_res["ok"] else 1
