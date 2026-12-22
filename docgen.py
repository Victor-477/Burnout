#!/usr/bin/env python3
"""Cryo documentation generator (`cryoc doc`) — Phase 16 / A5.

Generates Markdown and HTML documentation for `pub` items in Cryo modules
from doc comments (`///`, `/** ... */`, or adjacent `//` comment blocks) and
AST signatures (functions, structs, enums, traits, constants, generics, and
impl blocks on public types).

Privacy invariant: non-`pub` items are NEVER included in the output.
"""
import argparse
import html as _html
import os
import sys
from typing import Dict, List, Optional

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.dirname(_here)
for _p in ('cryo', 'pyro'):
    _d = os.path.join(_root, _p)
    if os.path.isdir(_d) and _d not in sys.path:
        sys.path.insert(0, _d)
if _here not in sys.path:
    sys.path.insert(0, _here)

from lexer import Lexer
from parser import Parser
from ast_nodes import (
    FunctionDecl, StructDecl, EnumDecl, ConstDecl, TraitDecl, ImplDecl, Literal,
)


def _extract_doc_comment(lines: List[str], decl_line: int) -> str:
    """Extract contiguous doc comment block immediately preceding `decl_line` (1-based)."""
    if not decl_line or decl_line < 2 or decl_line > len(lines) + 1:
        return ''
    idx = decl_line - 2
    collected: List[str] = []

    # Check block comment ending right above declaration: /** ... */
    if idx >= 0 and lines[idx].strip().endswith('*/'):
        j = idx
        block: List[str] = []
        while j >= 0:
            raw = lines[j].strip()
            block.append(raw)
            if raw.startswith('/**') or raw.startswith('/*'):
                break
            j -= 1
        if block and block[-1].startswith('/**'):
            block.reverse()
            cleaned = []
            for ln in block:
                ln = ln.removeprefix('/**').removesuffix('*/').strip()
                if ln.startswith('*'):
                    ln = ln[1:].lstrip()
                cleaned.append(ln)
            return '\n'.join(cleaned).strip()
        return ''

    # Line comments: /// or adjacent // lines (stop at blank line or separator banner)
    while idx >= 0:
        s = lines[idx].strip()
        if s.startswith('///'):
            collected.append(s[3:].lstrip())
            idx -= 1
        elif s.startswith('//'):
            body = s[2:].lstrip()
            if body.startswith('====') or body.startswith('──') or body.startswith('----'):
                break
            collected.append(body)
            idx -= 1
        else:
            break
    collected.reverse()
    return '\n'.join(collected).strip()


def _fmt_generics(type_params: List[str], type_bounds: Dict[str, str]) -> str:
    if not type_params:
        return ''
    parts = []
    for tp in type_params:
        b = (type_bounds or {}).get(tp)
        parts.append(f"{tp}: {b}" if b else tp)
    return '<' + ', '.join(parts) + '>'


def _fmt_fn_sig(fn: FunctionDecl, prefix: str = 'pub ') -> str:
    kw = 'tool fn' if fn.is_tool else 'fn'
    gen = _fmt_generics(fn.type_params, fn.type_bounds)
    params = ', '.join(f"{pt} {pn}" for pt, pn in fn.params)
    ret = f" -> {fn.return_type}" if fn.return_type else ''
    return f"{prefix}{kw} {fn.name}{gen}({params}){ret}"


def _fmt_const_val(val) -> str:
    if isinstance(val, Literal):
        if val.kind == 'string':
            return f'"{val.value}"'
        if val.kind == 'bool':
            return 'true' if val.value else 'false'
        if val.kind == 'null':
            return 'null'
        return str(val.value)
    return '...'


def extract_module_doc(source: str, module_name: str) -> dict:
    """Parse `source` and return structured documentation for `pub` items only."""
    lines = source.splitlines()
    ast = Parser(Lexer(source).tokenize()).parse()

    pub_consts = []
    pub_structs = []
    pub_enums = []
    pub_traits = []
    pub_fns = []
    pub_struct_names = set()
    pub_trait_names = set()
    impls_by_target: Dict[str, List[dict]] = {}

    # Top-of-file module doc comment
    mod_doc_lines = []
    for ln in lines:
        s = ln.strip()
        if s.startswith('///'):
            mod_doc_lines.append(s[3:].lstrip())
        elif s.startswith('//'):
            b = s[2:].lstrip()
            if not (b.startswith('====') or b.startswith('----')):
                mod_doc_lines.append(b)
        else:
            break
    mod_doc = '\n'.join(mod_doc_lines).strip()

    for node in ast.statements:
        if isinstance(node, ConstDecl) and node.is_pub:
            pub_consts.append({
                'name': node.name,
                'signature': f"pub const {node.var_type} {node.name} = {_fmt_const_val(node.value)}",
                'doc': _extract_doc_comment(lines, node.line),
                'line': node.line,
            })
        elif isinstance(node, StructDecl) and node.is_pub:
            pub_struct_names.add(node.name)
            gen = _fmt_generics(node.type_params, node.type_bounds)
            pub_structs.append({
                'name': node.name,
                'signature': f"pub struct {node.name}{gen}",
                'fields': [{'name': f.name, 'type': f.field_type} for f in node.fields],
                'doc': _extract_doc_comment(lines, node.line),
                'line': node.line,
                'impls': [],
            })
        elif isinstance(node, EnumDecl) and node.is_pub:
            variants = []
            for m in node.members:
                if m.fields:
                    variants.append(f"{m.name}({', '.join(m.fields)})")
                else:
                    variants.append(m.name)
            pub_enums.append({
                'name': node.name,
                'signature': f"pub enum {node.name}",
                'variants': variants,
                'doc': _extract_doc_comment(lines, node.line),
                'line': node.line,
            })
        elif isinstance(node, TraitDecl) and node.is_pub:
            pub_trait_names.add(node.name)
            msigs = []
            for m in node.methods:
                ps = ', '.join(f"{pt} {pn}" for pt, pn in m.params)
                rt = f" -> {m.return_type}" if m.return_type else ''
                msigs.append(f"fn {m.name}({ps}){rt};")
            pub_traits.append({
                'name': node.name,
                'signature': f"pub trait {node.name}",
                'methods': msigs,
                'doc': _extract_doc_comment(lines, node.line),
                'line': node.line,
            })
        elif isinstance(node, FunctionDecl) and node.is_pub and not node.is_test:
            pub_fns.append({
                'name': node.name,
                'signature': _fmt_fn_sig(node, prefix='pub '),
                'doc': _extract_doc_comment(lines, node.line),
                'line': node.line,
            })

    # Attach impl blocks ONLY for public structs (and never private methods unless trait impl)
    for node in ast.statements:
        if isinstance(node, ImplDecl) and node.target_type in pub_struct_names:
            header = (f"impl {node.trait_name} for {node.target_type}"
                      if node.trait_name else f"impl {node.target_type}")
            methods = []
            for m in node.methods:
                if node.trait_name or m.is_pub or not m.name.startswith('_'):
                    methods.append({
                        'name': m.name,
                        'signature': _fmt_fn_sig(m, prefix=''),
                        'doc': _extract_doc_comment(lines, m.line),
                    })
            if methods:
                impls_by_target.setdefault(node.target_type, []).append({
                    'header': header,
                    'methods': methods,
                })

    for st in pub_structs:
        st['impls'] = impls_by_target.get(st['name'], [])

    return {
        'module': module_name,
        'doc': mod_doc,
        'constants': pub_consts,
        'structs': pub_structs,
        'enums': pub_enums,
        'traits': pub_traits,
        'functions': pub_fns,
    }


def render_markdown(doc: dict) -> str:
    out = [f"# Module `{doc['module']}`", ""]
    if doc['doc']:
        out += [doc['doc'], ""]

    if doc['constants']:
        out += ["## Constants", ""]
        for c in doc['constants']:
            out += [f"### `{c['name']}`", "", f"```cryo\n{c['signature']};\n```", ""]
            if c['doc']:
                out += [c['doc'], ""]

    if doc['traits']:
        out += ["## Traits", ""]
        for t in doc['traits']:
            out += [f"### `{t['name']}`", "", "```cryo", f"{t['signature']} {{"]
            for ms in t['methods']:
                out.append(f"    {ms}")
            out += ["}", "```", ""]
            if t['doc']:
                out += [t['doc'], ""]

    if doc['structs']:
        out += ["## Structs", ""]
        for s in doc['structs']:
            out += [f"### `{s['name']}`", "", "```cryo", f"{s['signature']} {{"]
            for fld in s['fields']:
                out.append(f"    {fld['type']} {fld['name']};")
            out += ["}", "```", ""]
            if s['doc']:
                out += [s['doc'], ""]
            for imp in s['impls']:
                out += [f"#### `{imp['header']}`", ""]
                for m in imp['methods']:
                    out += [f"- `{m['signature']}`" + (f" — {m['doc']}" if m['doc'] else "")]
                out.append("")

    if doc['enums']:
        out += ["## Enums", ""]
        for e in doc['enums']:
            out += [f"### `{e['name']}`", "", "```cryo",
                    f"{e['signature']} {{ {', '.join(e['variants'])} }}", "```", ""]
            if e['doc']:
                out += [e['doc'], ""]

    if doc['functions']:
        out += ["## Functions", ""]
        for f in doc['functions']:
            out += [f"### `{f['name']}`", "", f"```cryo\n{f['signature']}\n```", ""]
            if f['doc']:
                out += [f['doc'], ""]

    if not any(doc[k] for k in ('constants', 'traits', 'structs', 'enums', 'functions')):
        out += ["_No `pub` items exported by this module._", ""]

    return "\n".join(out)


def render_html(doc: dict) -> str:
    esc = _html.escape
    sections = []

    if doc['constants']:
        cards = []
        for c in doc['constants']:
            d = f"<p>{esc(c['doc'])}</p>" if c['doc'] else ""
            cards.append(f"<article class='item'><h3>{esc(c['name'])}</h3><pre><code>{esc(c['signature'])};</code></pre>{d}</article>")
        sections.append("<section><h2>Constants</h2>" + "".join(cards) + "</section>")

    if doc['traits']:
        cards = []
        for t in doc['traits']:
            body = t['signature'] + " {\n" + "\n".join("    " + m for m in t['methods']) + "\n}"
            d = f"<p>{esc(t['doc'])}</p>" if t['doc'] else ""
            cards.append(f"<article class='item'><h3>{esc(t['name'])}</h3><pre><code>{esc(body)}</code></pre>{d}</article>")
        sections.append("<section><h2>Traits</h2>" + "".join(cards) + "</section>")

    if doc['structs']:
        cards = []
        for s in doc['structs']:
            body = s['signature'] + " {\n" + "\n".join(f"    {f['type']} {f['name']};" for f in s['fields']) + "\n}"
            d = f"<p>{esc(s['doc'])}</p>" if s['doc'] else ""
            imp_html = ""
            for imp in s['impls']:
                lis = "".join(
                    f"<li><code>{esc(m['signature'])}</code>"
                    + (f" — {esc(m['doc'])}" if m['doc'] else "")
                    + "</li>"
                    for m in imp['methods']
                )
                imp_html += f"<h4>{esc(imp['header'])}</h4><ul>{lis}</ul>"
            cards.append(f"<article class='item'><h3>{esc(s['name'])}</h3><pre><code>{esc(body)}</code></pre>{d}{imp_html}</article>")
        sections.append("<section><h2>Structs</h2>" + "".join(cards) + "</section>")

    if doc['enums']:
        cards = []
        for e in doc['enums']:
            sig = f"{e['signature']} {{ {', '.join(e['variants'])} }}"
            d = f"<p>{esc(e['doc'])}</p>" if e['doc'] else ""
            cards.append(f"<article class='item'><h3>{esc(e['name'])}</h3><pre><code>{esc(sig)}</code></pre>{d}</article>")
        sections.append("<section><h2>Enums</h2>" + "".join(cards) + "</section>")

    if doc['functions']:
        cards = []
        for f in doc['functions']:
            d = f"<p>{esc(f['doc'])}</p>" if f['doc'] else ""
            cards.append(f"<article class='item'><h3>{esc(f['name'])}</h3><pre><code>{esc(f['signature'])}</code></pre>{d}</article>")
        sections.append("<section><h2>Functions</h2>" + "".join(cards) + "</section>")

    if not sections:
        sections.append("<p class='empty'>No <code>pub</code> items exported by this module.</p>")

    mod_desc = f"<p class='lead'>{esc(doc['doc'])}</p>" if doc['doc'] else ""
    return (
        "<!doctype html>\n"
        "<html lang='en'>\n<head>\n<meta charset='utf-8'>\n"
        f"<title>{esc(doc['module'])} — Cryo Docs</title>\n"
        "<style>"
        "body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;line-height:1.55;color:#1b1f24}"
        "pre{background:#f6f8fa;padding:.75rem 1rem;border-radius:6px;overflow-x:auto}"
        "code{font-family:ui-monospace,Consolas,monospace}"
        ".item{border-left:3px solid #0969da;padding-left:1rem;margin:1rem 0}"
        ".lead{color:#57606a;white-space:pre-line}.empty{color:#57606a;font-style:italic}"
        "</style>\n</head>\n<body>\n"
        f"<h1>Module <code>{esc(doc['module'])}</code></h1>\n"
        f"{mod_desc}\n"
        + "\n".join(sections)
        + "\n</body>\n</html>\n"
    )


def _collect_cryo_files(inputs: List[str]) -> List[str]:
    files = []
    for p in inputs:
        if os.path.isdir(p):
            for dirpath, _dirnames, filenames in os.walk(p):
                for fn in sorted(filenames):
                    if fn.endswith('.cryo'):
                        files.append(os.path.join(dirpath, fn))
        elif os.path.isfile(p):
            files.append(p)
        else:
            raise FileNotFoundError(f"input not found: {p}")
    return files


def generate_docs(inputs: List[str], out_dir: str, fmt: str = 'both') -> List[str]:
    files = _collect_cryo_files(inputs)
    os.makedirs(out_dir, exist_ok=True)
    written: List[str] = []
    index_entries = []

    for path in files:
        with open(path, 'r', encoding='utf-8') as f:
            src = f.read()
        mod_name = os.path.splitext(os.path.basename(path))[0]
        doc = extract_module_doc(src, mod_name)
        index_entries.append(mod_name)
        if fmt in ('md', 'both'):
            md_path = os.path.join(out_dir, f"{mod_name}.md")
            with open(md_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(render_markdown(doc))
            written.append(md_path)
        if fmt in ('html', 'both'):
            html_path = os.path.join(out_dir, f"{mod_name}.html")
            with open(html_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(render_html(doc))
            written.append(html_path)

    if len(index_entries) > 1:
        if fmt in ('md', 'both'):
            idx_md = os.path.join(out_dir, 'index.md')
            lines = ["# Cryo API Documentation", ""] + [f"- [`{m}`]({m}.md)" for m in index_entries]
            with open(idx_md, 'w', encoding='utf-8', newline='\n') as f:
                f.write("\n".join(lines) + "\n")
            written.append(idx_md)
        if fmt in ('html', 'both'):
            idx_html = os.path.join(out_dir, 'index.html')
            lis = "".join(f"<li><a href='{_html.escape(m)}.html'>{_html.escape(m)}</a></li>" for m in index_entries)
            with open(idx_html, 'w', encoding='utf-8', newline='\n') as f:
                f.write(f"<!doctype html><html><head><meta charset='utf-8'><title>Cryo Docs</title></head><body><h1>Cryo API Documentation</h1><ul>{lis}</ul></body></html>\n")
            written.append(idx_html)

    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog='cryoc doc',
        description='Generate Markdown and HTML documentation for `pub` items in Cryo modules.',
    )
    ap.add_argument('inputs', nargs='+', help='.cryo file(s) or directories')
    ap.add_argument('-o', '--output', default='docs_out', help='Output directory (default: docs_out)')
    ap.add_argument('--format', choices=('md', 'html', 'both'), default='both',
                    help='Output format: md, html, or both (default: both)')
    args = ap.parse_args(argv)
    try:
        written = generate_docs(args.inputs, args.output, fmt=args.format)
    except Exception as e:
        print(f"[cryoc doc] error: {e}", file=sys.stderr)
        return 1
    print(f"Generated {len(written)} doc file(s) in {os.path.abspath(args.output)}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
