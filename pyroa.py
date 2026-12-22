#!/usr/bin/env python3
# ============================================================
#  Burnout — PYROA Compiler, Decoder & Integrity Verifier
#
#  Compiles:
#   1. Markdown agent instructions (.md) -> compact binary .pyroa
#   2. Cryo AI programs (.cryo) -> companion .pyroa emitted
#      alongside .pyro (dual output: <stem>.pyro + <stem>.pyroa)
#
#  Binary format mirrors Pyro/PYROA_FORMAT.md and Cryo's native
#  self-hosted implementation (`Cryo/selfhost/burnout_pyroa.cryo`)
#  byte-for-byte.
# ============================================================
import hashlib
import json
import os
import re
import struct
import sys
from typing import Any, Dict, List, Optional, Tuple

PYROA_MAGIC = b"PYROA"
PYROA_VERSION = 1

FLAG_HAS_DICT   = 0x01
FLAG_FROM_CRYO  = 0x02
FLAG_HAS_TOOLS  = 0x04
FLAG_HAS_SCHEMA = 0x08
FLAG_HAS_PERMS  = 0x10
FLAG_HAS_SHA256 = 0x20

# Filler phrases stripped when compressing human Markdown into AI-native directives
_FILLER_RE = re.compile(
    r'\b(please\s+make\s+sure\s+(?:to|that)|please\s+ensure\s+(?:that)?|'
    r'it\s+is\s+(?:very\s+)?important\s+(?:to|that)|you\s+should\s+always|'
    r'por\s+favor\s+garanta\s+que|certifique-se\s+de\s+que|voce\s+deve\s+sempre|'
    r'você\s+deve\s+sempre|note\s+that|remember\s+to|lembre-se\s+de)\b',
    re.IGNORECASE,
)

_DENY_RE = re.compile(
    r'\b(never|do\s+not|don\'t|must\s+not|forbid(?:den)?|prohibit(?:ed)?|'
    r'nunca|jamais|proibido|nao\s+deve|não\s+deve|nao\s+fa[çc]a|não\s+fa[çc]a)\b',
    re.IGNORECASE,
)

_P0_RE = re.compile(
    r'\b(must|always|critical|mandatory|required|strictly|invariant|'
    r'sempre|obrigat[óo]rio|cr[íi]tico|exigido|invariante)\b',
    re.IGNORECASE,
)


def _clean_text(s: str) -> str:
    s = re.sub(r'\*\*([^*]+)\*\*', r'\1', s)
    s = re.sub(r'__([^_]+)__', r'\1', s)
    s = re.sub(r'`([^`]+)`', r'\1', s)
    s = _FILLER_RE.sub('', s)
    s = re.sub(r'\s+', ' ', s).strip()
    s = s.lstrip(':-•* ').strip()
    return s


def _canonical_hash(flags: int, dict_terms: List[str], ir_text: str) -> str:
    canon = f"PYROA1|{flags}|{'|'.join(dict_terms)}|{ir_text}"
    return hashlib.sha256(canon.encode('utf-8')).hexdigest()


def _strip_leading_modal(text: str, prefixes: Tuple[str, ...]) -> str:
    lo = text.lower()
    for p in prefixes:
        if lo.startswith(p):
            rest = text[len(p):].strip()
            if rest:
                return rest
    return text


def _build_dict_and_compress(ir_lines: List[str]) -> Tuple[List[str], str]:
    """Intern frequently repeated tokens (>= 5 chars, freq >= 2) into $0..$N."""
    raw = '\n'.join(ir_lines)
    counts: Dict[str, int] = {}
    for tok in re.findall(r'[A-Za-z_][A-Za-z0-9_./:-]{4,}', raw):
        if tok.startswith(('PYROA', 'http://', 'https://')):
            continue
        counts[tok] = counts.get(tok, 0) + 1
    # Rank by net bytes saved in IR + dict table
    ranked = sorted(
        [(t, (len(t) - 2) * c - (len(t) + 2)) for t, c in counts.items() if c >= 2],
        key=lambda x: (-x[1], -len(x[0]), x[0]),
    )
    dict_terms = [t for t, gain in ranked[:48] if gain > 2]
    compressed = raw
    for idx, term in enumerate(dict_terms):
        compressed = re.sub(rf'(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])', f'${idx}', compressed)
    return dict_terms, compressed


def encode_pyroa(ir_lines: List[str], raw_bytes: int, flags: int) -> bytes:
    dict_terms, ir_text = _build_dict_and_compress(ir_lines)
    if dict_terms:
        flags |= FLAG_HAS_DICT
    flags |= FLAG_HAS_SHA256
    ir_b = ir_text.encode('utf-8')
    digest_hex = _canonical_hash(flags, dict_terms, ir_text).encode('ascii')

    out = bytearray()
    out += PYROA_MAGIC
    out.append(PYROA_VERSION)
    out.append(flags & 0xFF)
    out.append(0)
    out += struct.pack('<IIH', max(0, int(raw_bytes)), len(ir_b), len(dict_terms))
    for term in dict_terms:
        tb = term.encode('utf-8')
        out += struct.pack('<H', len(tb))
        out += tb
    out += ir_b
    out += digest_hex
    return bytes(out)


def decode_pyroa_bytes(data: bytes) -> Dict[str, Any]:
    if len(data) < 18 + 64 or data[:5] != PYROA_MAGIC:
        raise ValueError("invalid .pyroa file: bad magic or truncated header")
    ver = data[5]
    if ver != PYROA_VERSION:
        raise ValueError(f"unsupported .pyroa version: {ver}")
    flags = data[6]
    raw_bytes, ir_len, ndict = struct.unpack_from('<IIH', data, 8)
    off = 18
    dict_terms: List[str] = []
    for _ in range(ndict):
        if off + 2 > len(data):
            raise ValueError("truncated .pyroa dictionary")
        tlen = struct.unpack_from('<H', data, off)[0]
        off += 2
        if off + tlen > len(data):
            raise ValueError("truncated .pyroa dictionary entry")
        dict_terms.append(data[off:off + tlen].decode('utf-8'))
        off += tlen
    if off + ir_len + 64 != len(data):
        raise ValueError("corrupted .pyroa payload length")
    ir_compact = data[off:off + ir_len].decode('utf-8')
    stored_sha = data[off + ir_len:off + ir_len + 64].decode('ascii', errors='replace').lower()
    calc_sha = _canonical_hash(flags, dict_terms, ir_compact).lower()
    sha_ok = (stored_sha == calc_sha)

    # Expand $N dictionary symbols back to full AI-native instruction stream
    expanded = ir_compact
    for idx in range(len(dict_terms) - 1, -1, -1):
        expanded = re.sub(rf'\${idx}(?![0-9])', dict_terms[idx], expanded)

    est_raw_toks = max(1, raw_bytes // 4)
    est_ir_toks = max(1, len(ir_compact.encode('utf-8')) // 4)
    savings_pct = round((1.0 - (len(ir_compact.encode('utf-8')) / max(1, raw_bytes))) * 100.0, 1)

    return {
        'version': ver,
        'flags': flags,
        'from_cryo': bool(flags & FLAG_FROM_CRYO),
        'has_tools': bool(flags & FLAG_HAS_TOOLS),
        'has_schemas': bool(flags & FLAG_HAS_SCHEMA),
        'has_perms': bool(flags & FLAG_HAS_PERMS),
        'sha256_valid': sha_ok,
        'sha256': stored_sha,
        'raw_bytes': raw_bytes,
        'ir_bytes': len(ir_compact.encode('utf-8')),
        'file_bytes': len(data),
        'dict_size': len(dict_terms),
        'dict': dict_terms,
        'est_raw_tokens': est_raw_toks,
        'est_ir_tokens': est_ir_toks,
        'savings_pct': savings_pct,
        'ir_compact': ir_compact,
        'ir_expanded': expanded,
    }


# ── Route A: Markdown (.md) -> .pyroa ────────────────────────

def compile_markdown_to_pyroa(md_text: str, src_name: str = 'agent.md') -> bytes:
    raw_bytes = len(md_text.encode('utf-8'))
    lines = md_text.replace('\r\n', '\n').split('\n')

    ir: List[str] = [
        'PYROA/1',
        f'@SRC:{os.path.basename(src_name)} @MODE:md',
    ]
    section = ''
    flow_steps: List[str] = []
    in_code = False

    def flush_flow():
        nonlocal flow_steps
        if flow_steps:
            ir.append('!FLOW:' + '>>>'.join(flow_steps))
            flow_steps = []

    for raw in lines:
        tr = raw.strip()
        if tr.startswith('```'):
            in_code = not in_code
            continue
        if in_code or not tr or tr in ('---', '***', '___'):
            continue

        # Headings define role/section context
        if tr.startswith('#'):
            flush_flow()
            hdr = _clean_text(tr.lstrip('#').strip())
            if tr.startswith('# ') and not any(x.startswith('@ROLE:') for x in ir):
                ir.append(f'@ROLE:{hdr}')
            else:
                section = hdr.lower()
            continue

        # Numbered steps -> compressed !FLOW graph
        m_num = re.match(r'^\d+[.)]\s+(.*)$', tr)
        if m_num:
            step = _clean_text(m_num.group(1))
            if step:
                flow_steps.append(step)
            continue

        # Bullets -> classified into !DENY / !RULE[P0|P1] / !GOAL / !CTX
        m_bul = re.match(r'^[-*+]\s+(.*)$', tr)
        text = _clean_text(m_bul.group(1) if m_bul else tr)
        if not text:
            continue
        flush_flow()

        # Explicit key: value metadata
        if ':' in text and not text.startswith(('http://', 'https://')):
            k, _, v = text.partition(':')
            ks = k.strip().lower()
            vs = v.strip()
            if ks in ('role', 'papel', 'persona') and vs:
                ir.append(f'@ROLE:{vs}')
                continue
            if ks in ('goal', 'objetivo', 'mission', 'missao', 'missão') and vs:
                ir.append(f'!GOAL:{vs}')
                continue
            if ks in ('tool', 'ferramenta') and vs:
                ir.append(f'!TOOL:{vs}')
                continue
            if ks in ('schema', 'esquema') and vs:
                ir.append(f'!SCHEMA:{vs}')
                continue

        if _DENY_RE.search(text) or 'deny' in section or 'proib' in section or 'never' in section or 'forbid' in section:
            cleaned = _strip_leading_modal(text, ('never ', 'do not ', "don't ", 'must not ', 'nunca ', 'jamais ', 'proibido '))
            ir.append(f'!DENY:{cleaned}')
        elif 'goal' in section or 'objetivo' in section or 'mission' in section:
            ir.append(f'!GOAL:{text}')
        elif _P0_RE.search(text) or 'rule' in section or 'regra' in section or 'invari' in section:
            prio = 'P0' if _P0_RE.search(text) else 'P1'
            cleaned = _strip_leading_modal(text, ('always ', 'must ', 'strictly ', 'sempre '))
            ir.append(f'!RULE[{prio}]:{cleaned}')
        else:
            ir.append(f'!CTX:{text}')

    flush_flow()
    flags = 0
    if any(x.startswith('!TOOL:') for x in ir):
        flags |= FLAG_HAS_TOOLS
    if any(x.startswith('!SCHEMA:') for x in ir):
        flags |= FLAG_HAS_SCHEMA
    return encode_pyroa(ir, raw_bytes, flags)


# ── Route B: Cryo (.cryo) AI constructs -> companion .pyroa ──

_AI_DIRECTIVE_RE = re.compile(
    r'^\s*///?\s*@(agent|role|goal|rule|deny|flow|ctx)\b[:\s]*(.*)$',
    re.IGNORECASE,
)


def has_cryo_ai_instructions(source: str, ast=None) -> bool:
    """Return True if a .cryo file declares AI directives, skills, schemas, tools, or LLM calls."""
    for ln in source.splitlines():
        if _AI_DIRECTIVE_RE.match(ln):
            return True
    if ast is not None:
        for st in getattr(ast, 'statements', []):
            cls = type(st).__name__
            if cls in ('SkillDecl', 'SchemaDecl'):
                return True
            if cls == 'FunctionDecl' and getattr(st, 'is_tool', False):
                return True
    if re.search(r'\b(skill\s+[A-Za-z_]|schema\s+[A-Za-z_]|tool\s+fn\s+|llm_try\s*\(|llm\s*\(|agent_call\s*\(|agent\s*\()', source):
        return True
    return False


def compile_cryo_to_pyroa(source: str, src_name: str, ast=None,
                          pyro_path: Optional[str] = None,
                          pyro_bytes: Optional[bytes] = None) -> bytes:
    raw_bytes = len(source.encode('utf-8'))
    header_meta = f'@SRC:{os.path.basename(src_name)} @MODE:cryo'
    if pyro_path:
        header_meta += f' @BIN:{os.path.basename(pyro_path)}'
    if pyro_bytes:
        header_meta += f' @BSHA:{hashlib.sha256(pyro_bytes).hexdigest()[:16]}'

    ir: List[str] = ['PYROA/1', header_meta]
    flags = FLAG_FROM_CRYO
    flow_steps: List[str] = []

    # 1. Extract explicit `@agent/@role/@goal/@rule/@deny/@flow/@ctx` comment directives
    for ln in source.replace('\r\n', '\n').split('\n'):
        m = _AI_DIRECTIVE_RE.match(ln)
        if not m:
            continue
        kind = m.group(1).lower()
        body = _clean_text(m.group(2))
        if not body:
            continue
        if kind in ('role', 'agent'):
            ir.append(f'@ROLE:{body}')
        elif kind == 'goal':
            ir.append(f'!GOAL:{body}')
        elif kind == 'deny':
            ir.append(f'!DENY:{body}')
        elif kind == 'rule':
            prio = 'P0' if _P0_RE.search(body) else 'P1'
            ir.append(f'!RULE[{prio}]:{body}')
        elif kind == 'flow':
            flow_steps.append(body)
        elif kind == 'ctx':
            ir.append(f'!CTX:{body}')
    if flow_steps:
        ir.append('!FLOW:' + '>>>'.join(flow_steps))

    # 2. Extract AST-level tools, pub functions, schemas/structs, skills, and permissions
    if ast is not None:
        for st in getattr(ast, 'statements', []):
            cls = type(st).__name__
            if cls == 'FunctionDecl':
                if getattr(st, 'name', '').startswith('__cryo_'):
                    continue
                if getattr(st, 'is_tool', False) or getattr(st, 'is_pub', False):
                    ps = ','.join(f'{pn}:{pt}' for pt, pn in (st.params or []))
                    rt = st.return_type or 'void'
                    tag = '!TOOL' if getattr(st, 'is_tool', False) else '!FN'
                    ir.append(f'{tag}:{st.name}({ps})->{rt}')
                    flags |= FLAG_HAS_TOOLS
            elif cls in ('StructDecl', 'SchemaDecl'):
                fs = ','.join(f'{f.name}:{f.field_type}' for f in getattr(st, 'fields', []))
                ir.append(f'!SCHEMA:{st.name}{{{fs}}}')
                flags |= FLAG_HAS_SCHEMA
            elif cls == 'SkillDecl':
                parts = []
                for k, v in getattr(st, 'fields', []):
                    val = getattr(v, 'value', str(v))
                    parts.append(f'{k}={_clean_text(str(val))}')
                ir.append(f'!SKILL:{st.name}{{{",".join(parts)}}}')
            elif cls == 'PermissionsDecl':
                for cap, vals in getattr(st, 'grants', {}).items():
                    ir.append(f'!PERM:{cap}={",".join(str(x) for x in vals)}')
                    flags |= FLAG_HAS_PERMS

    return encode_pyroa(ir, raw_bytes, flags)


# ── CLI Entrypoint (`cryoc pyroa <build|decode|inspect|verify>`) ──

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ('-h', '--help'):
        print("Usage:")
        print("  cryoc pyroa build <file.md|.cryo> [-o out.pyroa]")
        print("  cryoc pyroa inspect <file.pyroa> [--json]")
        print("  cryoc pyroa decode <file.pyroa> [--compact]")
        print("  cryoc pyroa verify <file.pyroa>")
        return 0

    cmd = argv[0]
    if cmd == 'build' and len(argv) >= 2:
        in_path = argv[1]
        out_path = None
        i = 2
        while i < len(argv):
            if argv[i] == '-o' and i + 1 < len(argv):
                out_path = argv[i + 1]; i += 2
            else:
                i += 1
        stem, ext = os.path.splitext(in_path)
        if out_path is None:
            out_path = stem + '.pyroa'
        with open(in_path, 'r', encoding='utf-8') as f:
            src = f.read()
        if ext.lower() == '.md':
            blob = compile_markdown_to_pyroa(src, in_path)
        else:
            import compiler as _cc
            ast = _cc.load_ast(src, base_dir=os.path.dirname(os.path.abspath(in_path)))
            blob = compile_cryo_to_pyroa(src, in_path, ast=ast)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, 'wb') as f:
            f.write(blob)
        info = decode_pyroa_bytes(blob)
        print(f"✓ [PYROA v1] generated: {in_path} → {out_path} "
              f"({info['file_bytes']}B, AI-IR {info['ir_bytes']}B vs raw {info['raw_bytes']}B, "
              f"savings {info['savings_pct']}%, sha256={info['sha256'][:16]}...)")
        return 0

    if cmd in ('inspect', 'decode', 'verify') and len(argv) >= 2:
        p = argv[1]
        with open(p, 'rb') as f:
            info = decode_pyroa_bytes(f.read())
        if cmd == 'verify':
            if info['sha256_valid']:
                print(f"[PYROA] OK valid sha256={info['sha256']} ({p})")
                return 0
            print(f"[PYROA] INVALID TAMPERED SHA-256 ({p})", file=sys.stderr)
            return 1
        if cmd == 'decode':
            compact = '--compact' in argv[2:]
            print(info['ir_compact'] if compact else info['ir_expanded'])
            return 0
        if '--json' in argv[2:]:
            print(json.dumps(info, ensure_ascii=False))
            return 0
        print(f"=== PYROA INSPECT ({p}) ===")
        print(f"  version      : {info['version']} ({'cryo companion' if info['from_cryo'] else 'markdown compiled'})")
        print(f"  integrity    : {'VALID' if info['sha256_valid'] else 'TAMPERED'} (sha256={info['sha256'][:16]}...)")
        print(f"  size         : file={info['file_bytes']}B  ai_ir={info['ir_bytes']}B  raw={info['raw_bytes']}B  savings={info['savings_pct']}%")
        print(f"  est. tokens  : raw~{info['est_raw_tokens']} -> pyroa~{info['est_ir_tokens']} (dict={info['dict_size']} terms)")
        print(f"  capabilities : tools={info['has_tools']} schemas={info['has_schemas']} perms={info['has_perms']}")
        return 0

    print(f"[pyroa] unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
