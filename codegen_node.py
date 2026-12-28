# ============================================================
#  Cryo Compiler - Node.js / JavaScript Code Generator
#  .cryo  ->  .js  (JavaScript CommonJS, executable with `node`)
#
#  Covers the CORE of the language: scalars, strings, bool, arrays,
#  maps, structs (as objects), enums, functions, control flow,
#  operators, print/assert, JSON, and foreign blocks/libraries
#  of JavaScript (>Node( ... ) / >JS( ... ) and `library >node x<`).
#
#  LLM/agent/concurrency resources (schema/tool/llm/agent/
#  spawn/await) and machine access (pyro_*) are NOT supported
#  here — use --backend go. The generator emits a clear error in these cases.
# ============================================================
import json
from typing import Dict, List, Set

from ast_nodes import *
from control import LEVELS, LabelledLevels
from foreign import collect_imports, resolve_library_lang


class CodeGenNodeError(Exception):
    pass


# foreign languages treated as JavaScript by this backend
_JS_LANGS = ('node', 'js', 'javascript')

_JS_KEYWORDS = {
    'arguments', 'await', 'break', 'case', 'catch', 'class', 'const',
    'continue', 'debugger', 'default', 'delete', 'do', 'else', 'enum',
    'eval', 'export', 'extends', 'false', 'finally', 'for', 'function', 'if',
    'implements', 'import', 'in', 'instanceof', 'interface', 'let', 'new',
    'null', 'of', 'package', 'private', 'protected', 'public', 'return',
    'static', 'super', 'switch', 'this', 'throw', 'true', 'try', 'typeof',
    'var', 'void', 'while', 'with', 'yield',
}


def jsid(name: str) -> str:
    """Avoids collision of Cryo identifiers with JS reserved words."""
    return name + '_' if name in _JS_KEYWORDS else name


# Cryo builtins not supported in Node backend (route: --backend go)
_UNSUPPORTED = {
    'llm', 'agent', 'tools', 'tools_json', 'tool_get', 'schema_of',
    'llm_stream', 'llm_next', 'llm_token', 'llm_close',   # 11.17 — go-only
    'llm_call', 'llm_try',                                # 11.19 — go-only
    'agent_call', 'agent_try',                            # 11.20 — go-only
    'http_get', 'http_post', 'sleep', 'skills', 'skill_get', 'skill_has',
    'skills_json', 'pyro_exec', 'pyro_env', 'pyro_args', 'pyro_time',
    'pyro_read', 'pyro_write', 'pyro_write_file', 'pyro_open', 'pyro_exit',
    'input',
}


class _Types:
    """Lightweight type inference for the Node backend: distinguishes int/number
    (integer division vs. float) and array/map (index bounds-check)."""

    def __init__(self):
        self.scopes: List[dict] = [{}]
        self.fns: dict = {}
        self.structs: dict = {}
        self.enums: Set[str] = set()

    def push(self):
        self.scopes.append({})

    def pop(self):
        if len(self.scopes) > 1:
            self.scopes.pop()

    def set(self, name, typ):
        if typ:
            self.scopes[-1][name] = typ

    def get(self, name):
        for s in reversed(self.scopes):
            if name in s:
                return s[name]
        return 'unknown'

    def infer(self, node) -> str:
        if node is None:
            return 'unknown'
        if isinstance(node, Literal):
            return {'int': 'int', 'float': 'number', 'string': 'string',
                    'bool': 'bool', 'null': 'null'}.get(node.kind, 'unknown')
        if isinstance(node, Identifier):
            return self.get(node.name)
        if isinstance(node, BinaryExpr):
            if node.op in ('==', '!=', '<', '>', '<=', '>=', '&&', '||'):
                return 'bool'
            lt = self.infer(node.left)
            rt = self.infer(node.right)
            if node.op == '??':
                return lt if lt not in ('null', 'unknown') else rt
            if lt == 'string' or rt == 'string':
                return 'string'
            if lt == 'number' or rt == 'number':
                return 'number'
            if lt == 'int' and rt == 'int':
                return 'int'
            return lt if lt != 'unknown' else rt
        if isinstance(node, UnaryExpr):
            return 'bool' if node.op == '!' else self.infer(node.operand)
        if isinstance(node, TernaryExpr):
            t = self.infer(node.then_value)
            return t if t not in ('unknown', 'null') else self.infer(node.else_value)
        if isinstance(node, CallExpr):
            b = {'len': 'int', 'byte_len': 'int', 'read_bytes': 'int[]', 'self_exe': 'string',
                 'polyglot_exec': 'map<string,any>', 'cpu_count': 'int',
                 'sin': 'number', 'cos': 'number', 'tan': 'number', 'atan2': 'number', 'exp': 'number', 'log': 'number',
                 'monotonic_us': 'int', 'fbuf_new': 'int', 'fbuf_get': 'number', 'fbuf_len': 'int',
                 'surf_new': 'int', 'surf_get': 'int', 'surf_save_bmp': 'bool',
                 'to_int': 'int', 'to_string': 'string',
                 'to_number': 'number', 'sqrt': 'number', 'pow': 'number',
                 'abs': 'number', 'floor': 'number', 'ceil': 'number',
                 'round': 'number', 'min': 'number', 'max': 'number',
                 'clamp': 'number', 'sign': 'int', 'gcd': 'int', 'hypot': 'number',
                 'json_encode': 'string', 'has': 'bool',
                 'upper': 'string', 'lower': 'string', 'trim': 'string',
                 'contains': 'bool', 'find': 'int', 'replace': 'string',
                 'substr': 'string', 'split': 'string[]', 'join': 'string',
                 'starts_with': 'bool', 'ends_with': 'bool', 'repeat': 'string',
                 'index_of': 'int', 'count': 'int', 'sum': 'number',
                 'pad_start': 'string', 'pad_end': 'string',
                 'url_decode': 'string', 'url_encode': 'string',
                 'keys': 'string[]'}.get(node.callee)
            return b or self.fns.get(node.callee, 'unknown')
        if isinstance(node, StructInit):
            return node.struct_name
        if isinstance(node, ArrayLiteral):
            et = self.infer(node.elements[0]) if node.elements else 'unknown'
            return (et + '[]') if et != 'unknown' else 'array'
        if isinstance(node, MapLiteral):
            return 'map'
        if isinstance(node, CastExpr):
            return node.target_type
        if isinstance(node, UnwrapExpr):
            t = self.infer(node.operand)
            return t[:-1] if t.endswith('?') else t
        if isinstance(node, FieldAccess):
            if node.field == 'length':
                return 'int'
            return self.structs.get(self.infer(node.obj), {}).get(node.field, 'unknown')
        if isinstance(node, IndexAccess):
            ot = self.infer(node.obj)
            if ot.endswith('[]'):
                return ot[:-2]
            if ot == 'string':
                return 'string'
            return 'unknown'
        return 'unknown'

    def is_array(self, node) -> bool:
        return self.infer(node).endswith('[]')


class CodeGenNode(LabelledLevels):
    def __init__(self, safe: bool = True, sandbox: bool = False):
        self.safe = safe
        # Phase 7 — the runtime sandbox reaches node too. It used to be
        # pyro and go only, and node FAILED OPEN: the same --sandbox
        # program that pyro and go refused would happily write the file
        # here. Golden rule 1 is parity across pyro/go/node, and a
        # security control is the worst place to be the odd one out.
        self._sandbox = sandbox
        self._t = _Types()
        self._requires: List[str] = []
        self._enums:    List[str] = []
        self._funcs:    List[str] = []
        self._main:     List[str] = []
        self._helpers:  Set[str] = set()
        self._cur = self._main
        self._indent = 0
        self._ntmp = 0                 # fresh temporaries ('?' propagation)
        self._imported_langs: Set[str] = set()
        self._zero_arg_enums: Set[str] = set()
        self._member_enum: Dict[str, str] = {}      # member, both spellings -> enum
        self._struct_field_types: Dict[str, List[Tuple[str, str]]] = {}

    # ── util ────────────────────────────────────────────────
    def _emit(self, line: str):
        self._cur.append('  ' * self._indent + line if line else '')

    def _err(self, msg):
        raise CodeGenNodeError(msg)

    # ── main entry ───────────────────────────────────
    def _prescan(self, program: Program):
        for n in program.statements:
            if isinstance(n, FunctionDecl):
                self._t.fns[n.name] = n.return_type or 'void'
            elif isinstance(n, StructDecl):
                self._t.structs[n.name] = {f.name: f.field_type for f in n.fields}
            elif isinstance(n, EnumDecl):
                self._t.enums.add(n.name)
                for m in n.members:
                    self._member_enum[m.name] = self._member_enum[f"{n.name}_{m.name}"] = n.name
                has_data = any(len(m.fields) > 0 for m in n.members)
                if has_data:
                    for m in n.members:
                        if not m.fields:
                            self._zero_arg_enums.add(m.name)
                            self._zero_arg_enums.add(f"{n.name}_{m.name}")

    def generate(self, program: Program) -> str:
        self._imported_langs = collect_imports(program)
        self._prescan(program)

        for node in program.statements:
            if isinstance(node, FunctionDecl):
                if node.is_tool:
                    self._err("'tool fn' (LLM) is not supported in the node backend; "
                              "use --backend go.")
                self._cur, self._indent = self._funcs, 0
                self._function(node)
            elif isinstance(node, EnumDecl):
                self._cur, self._indent = self._enums, 0
                self._enum(node)
            elif isinstance(node, StructDecl):
                self._struct_field_types[node.name] = [(f.name, f.field_type) for f in node.fields]
                pass  # structs = literal objects; no declaration necessary
            elif isinstance(node, SkillDecl):
                self._err("'skill' (LLM) is not supported in the node backend; "
                          "use --backend go.")
            elif isinstance(node, Library):
                if resolve_library_lang(node, self._imported_langs) in _JS_LANGS:
                    self._require(node.name)
            elif isinstance(node, Import):
                pass
            else:
                self._cur, self._indent = self._main, 0
                self._stmt(node)

        return self._assemble()

    def _require(self, name: str):
        # library >node fs<  ->  const fs = require("fs");
        var = jsid(name.split('/')[-1].replace('-', '_').replace('.', '_'))
        line = f'const {var} = require("{name}");'
        if line not in self._requires:
            self._requires.append(line)

    def _enum(self, n: EnumDecl):
        has_data = any(len(m.fields) > 0 for m in n.members)
        if not has_data:
            for i, m in enumerate(n.members):
                self._emit(f"const {n.name}_{m.name} = {i}n;")
                # 12.9 — the BARE name too. Only the qualified constant was
                # emitted, so `enum E { A, B } E e = A;` referenced an
                # undefined `A` — it compiled and then failed at run time,
                # which is why a compile-only check reported it as supported.
                # The data-carrying branch below already emits both names;
                # this branch simply did not.
                # Unless another enum has the name: `const` twice is an error,
                # and the front-end has spelled the shared one out.
                if self._member_enum[m.name] == n.name:
                    self._emit(f"const {jsid(m.name)} = {n.name}_{m.name};")
        else:
            for m in n.members:
                params = ', '.join(f"val{idx}" for idx in range(len(m.fields)))
                args_object = ', '.join(f"val{idx}" for idx in range(len(m.fields)))
                comma = ", " if args_object else ""
                if self._member_enum[m.name] == n.name:
                    self._emit(f"const {jsid(m.name)} = ({params}) => ({{ tag: \"{m.name}\"{comma}{args_object} }});")
                self._emit(f"const {n.name}_{jsid(m.name)} = ({params}) => ({{ tag: \"{m.name}\"{comma}{args_object} }});")

    def _assemble(self) -> str:
        out: List[str] = ['"use strict";', '']
        if self._requires:
            out += self._requires + ['']
        out += self._helper_defs()
        if self._enums:
            out += self._enums + ['']
        if self._funcs:
            out += self._funcs + ['']
        out += self._main
        return '\n'.join(out).rstrip() + '\n'

    def _helper_defs(self) -> List[str]:
        H: List[str] = []
        if 'crypto_adv' in self._helpers:
            H += [
                "function _cryoPbkdf2Sha256(pw, salt, iters, dkLen) {",
                "  const it = Number(iters), dk = Number(dkLen);",
                "  if (!Number.isInteger(it) || it < 1 || it > 1000000 || !Number.isInteger(dk) || dk < 1 || dk > 64)",
                "    throw '[Cryo Crypto] pbkdf2_sha256: invalid parameters (iterations 1..1000000, dk_len 1..64)';",
                "  return crypto.pbkdf2Sync(String(pw), String(salt), it, dk, 'sha256').toString('hex');",
                "}",
                "function _cryoHexBytes(s) {",
                "  const t = String(s).trim();",
                "  if (t.length % 2 !== 0 || !/^[0-9a-fA-F]*$/.test(t)) return null;",
                "  return Buffer.from(t, 'hex');",
                "}",
                "function _cryoAesGcmEncrypt(keyHex, pt, aad) {",
                "  const key = _cryoHexBytes(keyHex);",
                "  if (!key || key.length !== 32) throw '[Cryo Crypto] aes_gcm: key must be 64 hex chars (32 bytes)';",
                "  const ptb = Buffer.from(String(pt), 'utf8');",
                "  if (ptb.length > 33554432) throw '[Cryo Security] ResourceLimit: aes_gcm_encrypt exceeds max plaintext (32MB)';",
                "  const nonce = crypto.randomBytes(12);",
                "  const cipher = crypto.createCipheriv('aes-256-gcm', key, nonce);",
                "  cipher.setAAD(Buffer.from(String(aad), 'utf8'));",
                "  const ct = Buffer.concat([cipher.update(ptb), cipher.final()]);",
                "  const tag = cipher.getAuthTag();",
                "  return 'v1:' + nonce.toString('hex') + ':' + ct.toString('hex') + ':' + tag.toString('hex');",
                "}",
                "function _cryoAesGcmDecrypt(keyHex, ctStr, aad) {",
                "  const key = _cryoHexBytes(keyHex);",
                "  if (!key || key.length !== 32) throw '[Cryo Crypto] aes_gcm: key must be 64 hex chars (32 bytes)';",
                "  const parts = String(ctStr).trim().split(':');",
                "  if (parts.length !== 4 || parts[0] !== 'v1') throw '[Cryo Crypto] aes_gcm_decrypt: authentication failed';",
                "  const nonce = _cryoHexBytes(parts[1]), ct = _cryoHexBytes(parts[2]), tag = _cryoHexBytes(parts[3]);",
                "  if (!nonce || nonce.length !== 12 || !ct || !tag || tag.length !== 16) throw '[Cryo Crypto] aes_gcm_decrypt: authentication failed';",
                "  try {",
                "    const dec = crypto.createDecipheriv('aes-256-gcm', key, nonce);",
                "    dec.setAAD(Buffer.from(String(aad), 'utf8'));",
                "    dec.setAuthTag(tag);",
                "    return Buffer.concat([dec.update(ct), dec.final()]).toString('utf8');",
                "  } catch (e) { throw '[Cryo Crypto] aes_gcm_decrypt: authentication failed'; }",
                "}",
                "function _cryoBase64UrlEncode(s) { return Buffer.from(String(s), 'utf8').toString('base64url'); }",
                "function _cryoBase64UrlDecode(s) {",
                "  const raw = String(s).trim().replace(/=+$/, '');",
                "  if (!/^[A-Za-z0-9_-]*$/.test(raw) || raw.length % 4 === 1) throw '[Cryo Crypto] base64url_decode: invalid base64url';",
                "  return Buffer.from(raw, 'base64url').toString('utf8');",
                "}",
                "",
            ]
        if 'gfx' in self._helpers:
            H += [
                "let _cryoGfxId = 0n; const _cryoFBufs = new Map(); const _cryoSurfs = new Map();",
                "function _cryo_fbuf_new(n) { const sz = Math.max(0, Number(n)); if (sz > 16777216) throw '[Cryo Security] ResourceLimit: fbuf_new exceeds max elements (16777216)'; const id = ++_cryoGfxId; _cryoFBufs.set(id, new Float64Array(sz)); return id; }",
                "function _cryo_fbuf_get(h, i) { const b = _cryoFBufs.get(BigInt(h)); const ix = Number(i); return (b && ix >= 0 && ix < b.length) ? b[ix] : 0.0; }",
                "function _cryo_fbuf_set(h, i, v) { const b = _cryoFBufs.get(BigInt(h)); const ix = Number(i); if (b && ix >= 0 && ix < b.length) b[ix] = Number(v); }",
                "function _cryo_fbuf_len(h) { const b = _cryoFBufs.get(BigInt(h)); return BigInt(b ? b.length : 0); }",
                "function _cryo_fbuf_free(h) { _cryoFBufs.delete(BigInt(h)); }",
                "function _cryoBlendARGB(dst, src) {",
                "  src = src >>> 0; dst = dst >>> 0;",
                "  const sa = (src >>> 24) & 255; if (sa === 255) return src; if (sa === 0) return dst;",
                "  const inv = 255 - sa;",
                "  const sr = (src >>> 16) & 255, sg = (src >>> 8) & 255, sb = src & 255;",
                "  const dr = (dst >>> 16) & 255, dg = (dst >>> 8) & 255, db = dst & 255, da = (dst >>> 24) & 255;",
                "  const orr = ((sr * sa + dr * inv + 127) / 255) | 0;",
                "  const og = ((sg * sa + dg * inv + 127) / 255) | 0;",
                "  const ob = ((sb * sa + db * inv + 127) / 255) | 0;",
                "  const oa = Math.min(255, sa + (((da * inv + 127) / 255) | 0));",
                "  return (((oa << 24) | (orr << 16) | (og << 8) | ob) >>> 0);",
                "}",
                "function _cryo_surf_new(w, h) {",
                "  w = Math.max(1, Number(w)); h = Math.max(1, Number(h));",
                "  if (w > 8192 || h > 8192 || w * h > 16777216) throw '[Cryo Security] ResourceLimit: surf_new exceeds safe limit (8192x8192 / 16777216 px)';",
                "  const n = w * h; const z = new Float32Array(n); z.fill(Infinity);",
                "  const id = ++_cryoGfxId; _cryoSurfs.set(id, { w, h, pix: new Uint32Array(n), zbuf: z }); return id;",
                "}",
                "function _cryo_surf_clear(h, col) { const s = _cryoSurfs.get(BigInt(h)); if (!s) return; s.pix.fill(Number(BigInt(col) & 0xFFFFFFFFn) >>> 0); s.zbuf.fill(Infinity); }",
                "function _cryo_surf_set(h, x, y, col) { const s = _cryoSurfs.get(BigInt(h)); if (!s) return; const xi = Number(x), yi = Number(y); if (xi >= 0 && yi >= 0 && xi < s.w && yi < s.h) { const i = yi * s.w + xi; s.pix[i] = _cryoBlendARGB(s.pix[i], Number(BigInt(col) & 0xFFFFFFFFn)); } }",
                "function _cryo_surf_get(h, x, y) { const s = _cryoSurfs.get(BigInt(h)); if (!s) return 0n; const xi = Number(x), yi = Number(y); return (xi >= 0 && yi >= 0 && xi < s.w && yi < s.h) ? BigInt(s.pix[yi * s.w + xi]) : 0n; }",
                "function _cryo_surf_rect(h, x, y, rw, rh, col) {",
                "  const s = _cryoSurfs.get(BigInt(h)); if (!s) return;",
                "  const x0 = Math.max(0, Number(x)), y0 = Math.max(0, Number(y)), x1 = Math.min(s.w, Number(x) + Number(rw)), y1 = Math.min(s.h, Number(y) + Number(rh));",
                "  const c = Number(BigInt(col) & 0xFFFFFFFFn) >>> 0;",
                "  for (let py = y0; py < y1; py++) { const b = py * s.w; for (let px = x0; px < x1; px++) s.pix[b + px] = _cryoBlendARGB(s.pix[b + px], c); }",
                "}",
                "function _cryo_surf_line(h, x0, y0, x1, y1, col) {",
                "  const s = _cryoSurfs.get(BigInt(h)); if (!s) return;",
                "  let ax = Number(x0), ay = Number(y0), bx = Number(x1), by = Number(y1);",
                "  const dx = Math.abs(bx - ax), dy = Math.abs(by - ay), sx = ax < bx ? 1 : -1, sy = ay < by ? 1 : -1;",
                "  let err = dx - dy; const c = Number(BigInt(col) & 0xFFFFFFFFn) >>> 0;",
                "  while (true) { if (ax >= 0 && ay >= 0 && ax < s.w && ay < s.h) { const i = ay * s.w + ax; s.pix[i] = _cryoBlendARGB(s.pix[i], c); } if (ax === bx && ay === by) break; const e2 = err * 2; if (e2 > -dy) { err -= dy; ax += sx; } if (e2 < dx) { err += dx; ay += sy; } }",
                "}",
                "function _cryo_surf_circle(h, cx, cy, r, col) {",
                "  const s = _cryoSurfs.get(BigInt(h)); if (!s) return; const cxn = Number(cx), cyn = Number(cy), rn = Number(r); if (rn < 0) return;",
                "  const c = Number(BigInt(col) & 0xFFFFFFFFn) >>> 0;",
                "  for (let py = Math.max(0, cyn - rn); py <= Math.min(s.h - 1, cyn + rn); py++) { const dy = py - cyn, rem = rn * rn - dy * dy; if (rem < 0) continue; const sp = Math.floor(Math.sqrt(rem)); const b = py * s.w; for (let px = Math.max(0, cxn - sp); px <= Math.min(s.w - 1, cxn + sp); px++) s.pix[b + px] = _cryoBlendARGB(s.pix[b + px], c); }",
                "}",
                "function _cryo_surf_tri(h, coords, col) {",
                "  const s = _cryoSurfs.get(BigInt(h)); if (!s || !coords || coords.length < 6) return;",
                "  const c = Number(BigInt(col) & 0xFFFFFFFFn) >>> 0; if (((c >>> 24) & 255) === 0) return;",
                "  const useZ = coords.length >= 9;",
                "  let x0 = Number(coords[0]), y0 = Number(coords[1]), z0 = useZ ? Number(coords[2]) : 0;",
                "  let x1 = Number(coords[useZ ? 3 : 2]), y1 = Number(coords[useZ ? 4 : 3]), z1 = useZ ? Number(coords[5]) : 0;",
                "  let x2 = Number(coords[useZ ? 6 : 4]), y2 = Number(coords[useZ ? 7 : 5]), z2 = useZ ? Number(coords[8]) : 0;",
                "  let area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0); if (area === 0) return;",
                "  if (area < 0) { [x1, x2] = [x2, x1]; [y1, y2] = [y2, y1]; [z1, z2] = [z2, z1]; area = -area; }",
                "  const invA = 1.0 / area;",
                "  const minX = Math.max(0, Math.floor(Math.min(x0, x1, x2))), maxX = Math.min(s.w - 1, Math.ceil(Math.max(x0, x1, x2)));",
                "  const minY = Math.max(0, Math.floor(Math.min(y0, y1, y2))), maxY = Math.min(s.h - 1, Math.ceil(Math.max(y0, y1, y2)));",
                "  for (let py = minY; py <= maxY; py++) { const fy = py + 0.5, b = py * s.w; for (let px = minX; px <= maxX; px++) { const fx = px + 0.5; const w0 = (x2 - x1) * (fy - y1) - (y2 - y1) * (fx - x1); const w1 = (x0 - x2) * (fy - y2) - (y0 - y2) * (fx - x2); const w2 = (x1 - x0) * (fy - y0) - (y1 - y0) * (fx - x0); if (w0 >= 0 && w1 >= 0 && w2 >= 0) { const i = b + px; if (useZ) { const z = (w0 * z0 + w1 * z1 + w2 * z2) * invA; if (z >= s.zbuf[i]) continue; s.zbuf[i] = z; } s.pix[i] = _cryoBlendARGB(s.pix[i], c); } } }",
                "}",
                "function _cryo_surf_blit(dstH, srcH, dx, dy) {",
                "  const dst = _cryoSurfs.get(BigInt(dstH)), src = _cryoSurfs.get(BigInt(srcH)); if (!dst || !src) return;",
                "  const dx0 = Number(dx), dy0 = Number(dy);",
                "  for (let r = 0; r < src.h; r++) { const ty = dy0 + r; if (ty < 0 || ty >= dst.h) continue; for (let c = 0; c < src.w; c++) { const tx = dx0 + c; if (tx < 0 || tx >= dst.w) continue; const px = src.pix[r * src.w + c]; if ((px >>> 24) & 255) dst.pix[ty * dst.w + tx] = _cryoBlendARGB(dst.pix[ty * dst.w + tx], px); } }",
                "}",
                "function _cryo_surf_save_bmp(h, path) {",
                "  cryoSandboxGuard('surf_save_bmp()');",
                "  const s = _cryoSurfs.get(BigInt(h)); if (!s) return false;",
                "  const w = s.w, hh = s.h, stride = (w * 3 + 3) & ~3, imgSz = stride * hh, fSz = 54 + imgSz;",
                "  const buf = Buffer.alloc(fSz);",
                "  buf[0] = 66; buf[1] = 77; buf.writeUInt32LE(fSz, 2); buf.writeUInt32LE(54, 10); buf.writeUInt32LE(40, 14);",
                "  buf.writeUInt32LE(w, 18); buf.writeUInt32LE(hh, 22); buf.writeUInt16LE(1, 26); buf.writeUInt16LE(24, 28); buf.writeUInt32LE(imgSz, 34);",
                "  for (let y = 0; y < hh; y++) { const sr = (hh - 1 - y) * w, dof = 54 + y * stride; for (let x = 0; x < w; x++) { const c = s.pix[sr + x]; buf[dof + x * 3] = c & 255; buf[dof + x * 3 + 1] = (c >>> 8) & 255; buf[dof + x * 3 + 2] = (c >>> 16) & 255; } }",
                "  try { fs.writeFileSync(String(path), buf); return true; } catch (_) { return false; }",
                "}",
                "function _cryo_surf_free(h) { _cryoSurfs.delete(BigInt(h)); }",
            ]
        if 'arith' in self._helpers:
            safe_flag = 'true' if self.safe else 'false'
            H += [
                "const _I64_MIN = -(1n << 63n), _I64_MAX = (1n << 63n) - 1n;",
                f"const _CRYO_SAFE = {safe_flag};",
                "function _chkI64(r, op) {",
                "  if (_CRYO_SAFE && (r < _I64_MIN || r > _I64_MAX)) throw '[Cryo Security] Overflow: integer ' + op;",
                "  return _CRYO_SAFE ? r : BigInt.asIntN(64, r);",
                "}",
                "function cryoAdd(a, b) {",
                "  if (typeof a === 'string' || typeof b === 'string') return cryoStr(a) + cryoStr(b);",
                "  if (typeof a === 'bigint' && typeof b === 'bigint') return _chkI64(a + b, 'addition');",
                "  return Number(a) + Number(b);",
                "}",
                "function cryoSub(a, b) {",
                "  if (typeof a === 'bigint' && typeof b === 'bigint') return _chkI64(a - b, 'subtraction');",
                "  return Number(a) - Number(b);",
                "}",
                "function cryoMul(a, b) {",
                "  if (typeof a === 'bigint' && typeof b === 'bigint') return _chkI64(a * b, 'multiplication');",
                "  return Number(a) * Number(b);",
                "}",
                "function cryoNeg(a) {",
                "  if (typeof a === 'bigint') return _chkI64(-a, 'negation');",
                "  return -Number(a);",
                "}",
                "function cryoInc(a, d) {",
                "  if (typeof a === 'bigint') return _chkI64(a + BigInt(d), d > 0 ? 'addition' : 'subtraction');",
                "  return Number(a) + d;",
                "}",
                "function cryoEq(a, b) {",
                "  if (a === b) return true;",
                "  if ((typeof a === 'bigint' && typeof b === 'number') || (typeof a === 'number' && typeof b === 'bigint')) return a == b;",
                "  return false;",
                "}",
                "function cryoBit(a, b, op) {",
                "  const x = BigInt(a), y = BigInt(b);",
                "  if (op === '&') return BigInt.asIntN(64, x & y);",
                "  if (op === '|') return BigInt.asIntN(64, x | y);",
                "  if (op === '^') return BigInt.asIntN(64, x ^ y);",
                "  if (op === '<<') return BigInt.asIntN(64, x << (y & 63n));",
                "  if (op === '>>') return BigInt.asIntN(64, x >> (y & 63n));",
                "  return 0n;",
                "}",
                "function cryoBNot(a) { return BigInt.asIntN(64, ~BigInt(a)); }",
                "function cryoDiv(a, b) {",
                "  if (typeof a === 'bigint' && typeof b === 'bigint') {",
                "    if (b === 0n) throw '[Cryo Security] DivByZero: integer division';",
                "    if (_CRYO_SAFE && a === _I64_MIN && b === -1n) throw '[Cryo Security] Overflow: INT64_MIN / -1';",
                "    return a / b;",
                "  }",
                "  return Number(a) / Number(b);",
                "}",
                "function cryoMod(a, b) {",
                "  if (typeof a === 'bigint' && typeof b === 'bigint') {",
                "    if (b === 0n) throw '[Cryo Security] DivByZero: modulo';",
                "    if (a === _I64_MIN && b === -1n) return 0n;",
                "    return a % b;",
                "  }",
                "  return Number(a) % Number(b);",
                "}",
                "function cryoToInt(v) {",
                "  if (typeof v === 'bigint') return v;",
                "  if (typeof v === 'boolean') return v ? 1n : 0n;",
                "  if (typeof v === 'number') return BigInt(Math.trunc(v));",
                "  if (typeof v === 'string') {",
                "    const s = v.trim();",
                "    if (/^[+-]?\\d+$/.test(s)) {",
                "      const bi = BigInt(s);",
                "      if (bi < _I64_MIN || bi > _I64_MAX) throw '[Cryo Security] to_int: integer out of int64 range';",
                "      return bi;",
                "    }",
                "    const f = Number(s);",
                "    if (s !== '' && Number.isFinite(f)) return BigInt(Math.trunc(f));",
                "    throw '[Cryo Security] to_int: invalid integer';",
                "  }",
                "  return BigInt(Math.trunc(Number(v)));",
                "}",
                "function cryoAbs(x) { return typeof x === 'bigint' ? (x < 0n ? _chkI64(-x, 'negation') : x) : Math.abs(Number(x)); }",
                "function cryoMin(a, b) { if (typeof a === 'bigint' && typeof b === 'bigint') return a < b ? a : b; return Math.min(Number(a), Number(b)); }",
                "function cryoMax(a, b) { if (typeof a === 'bigint' && typeof b === 'bigint') return a > b ? a : b; return Math.max(Number(a), Number(b)); }",
                "function cryoClamp(x, lo, hi) { return cryoMax(lo, cryoMin(x, hi)); }",
                "function cryoSign(x) { return x > 0 ? 1n : (x < 0 ? -1n : 0n); }",
                "function cryoGcd(a, b) {",
                "  let x = BigInt(a); if (x < 0n) x = -x;",
                "  let y = BigInt(b); if (y < 0n) y = -y;",
                "  while (y !== 0n) { const t = x % y; x = y; y = t; }",
                "  return x;",
                "}",
                "function cryoSum(arr) {",
                "  let allInt = true;",
                "  for (const v of arr) { if (typeof v !== 'bigint') { allInt = false; break; } }",
                "  if (allInt) { let s = 0n; for (const v of arr) s = cryoAdd(s, v); return s; }",
                "  let s = 0; for (const v of arr) s += Number(v); return s;",
                "}",
                "function cryoSort(arr) {",
                "  return [...arr].sort((x, y) => {",
                "    const nx = typeof x === 'number' || typeof x === 'bigint';",
                "    const ny = typeof y === 'number' || typeof y === 'bigint';",
                "    if (nx && ny) return x < y ? -1 : x > y ? 1 : 0;",
                "    const sx = String(x), sy = String(y);",
                "    return sx < sy ? -1 : sx > sy ? 1 : 0;",
                "  });",
                "}",
                "",
            ]
        if 'str' in self._helpers:
            # value_to_string (PYRO_RUNTIME.md §3.1). JS has three different
            # native renderings for a container and none of them is the
            # canonical one: String([0,1,2]) is "0,1,2", console.log's is
            # "[ 0, 1, 2 ]", and String({}) is "[object Object]". That made
            # print, to_string and concatenation disagree with each other AND
            # with the other backends (invariant 1).
            H += ["function cryoStr(v) {",
                  '  if (v === null || v === undefined) return "null";',
                  '  if (typeof v === "string") return v;',
                  '  if (typeof v === "boolean") return v ? "true" : "false";',
                  '  if (typeof v === "bigint") return v.toString();',
                  '  if (typeof v === "number") {',
                  "    // the VM spells the non-finite values this way",
                  '    if (v === Infinity) return "+Inf";',
                  '    if (v === -Infinity) return "-Inf";',
                  '    if (Number.isNaN(v)) return "NaN";',
                  '    if (Object.is(v, -0)) return "-0";',
                  "    return String(v);",
                  "  }",
                  '  if (Array.isArray(v)) return "[" + v.map(cryoStr).join(", ") + "]";',
                  '  if (typeof v === "object") {',
                  "    // maps and structs alike: pairs ordered by the key's own text",
                  "    const ks = Object.keys(v).sort();",
                  '    return "{" + ks.map(k => k + ": " + cryoStr(v[k])).join(", ") + "}";',
                  "  }",
                  "  return String(v);",
                  "}", ""]
        if 'jsonparse' in self._helpers or 'jsonval' in self._helpers:
            H += [
                "function cryoJSONParse(s) {",
                "  return JSON.parse(s, (k, v, ctx) => {",
                "    if (typeof v === 'number' && ctx && ctx.source && /^-?\\d+$/.test(ctx.source)) {",
                "      try { const bi = BigInt(ctx.source); if (bi >= -(1n << 63n) && bi <= (1n << 63n) - 1n) return bi; } catch (_) {}",
                "    }",
                "    return v;",
                "  });",
                "}",
                "",
            ]
        if 'jsonval' in self._helpers:
            H += [
                "function cryoTypeOf(v) {",
                '  if (v === null || v === undefined) return "null";',
                '  if (typeof v === "boolean") return "bool";',
                '  if (typeof v === "bigint") return "int";',
                '  if (typeof v === "number") return "number";',
                '  if (typeof v === "string") return "string";',
                '  if (Array.isArray(v)) return "array";',
                '  if (typeof v === "function") return "fn";',
                '  if (typeof v === "object") return "map";',
                '  return "unknown";',
                "}",
                "function cryoJSONCheck(val, spec, typeName, structs, fctx) {",
                '  const isOpt = spec.endsWith("?");',
                '  const base = isOpt ? spec.slice(0, -1) : spec;',
                '  const fail = () => { if (fctx) throw "[Cryo JSON] invalid field \'" + fctx[0] + "\' for type \'" + fctx[1] + "\': expected " + spec; throw "[Cryo JSON] invalid value for type \'" + typeName + "\'"; };',
                '  if (val === null || val === undefined) { if (isOpt) return null; fail(); }',
                '  if (base === "any") return val;',
                '  if (base === "int") { if (typeof val !== "bigint") fail(); return val; }',
                '  if (base === "number") { if (typeof val !== "number" && typeof val !== "bigint") fail(); return Number(val); }',
                '  if (base === "string") { if (typeof val !== "string") fail(); return val; }',
                '  if (base === "bool") { if (typeof val !== "boolean") fail(); return val; }',
                '  if (base.endsWith("[]")) { if (!Array.isArray(val)) fail(); const et = base.slice(0, -2); for (let i = 0; i < val.length; i++) val[i] = cryoJSONCheck(val[i], et, et, structs, null); return val; }',
                '  if (base.startsWith("map<") && base.endsWith(">")) { if (typeof val !== "object" || Array.isArray(val)) fail(); const vt = base.slice(base.indexOf(",") + 1, -1).trim(); const vb = vt.replace("?", ""); for (const k of Object.keys(val)) { if (vb === "number") { if (typeof val[k] === "bigint") val[k] = Number(val[k]); } else if (vb !== "int" && vb !== "string" && vb !== "bool") val[k] = cryoJSONCheck(val[k], vt, vt, structs, null); } return val; }',
                '  if (Object.prototype.hasOwnProperty.call(structs, base)) {',
                '    if (typeof val !== "object" || Array.isArray(val)) fail();',
                '    for (const [fn, ft] of structs[base]) {',
                '      if (!Object.prototype.hasOwnProperty.call(val, fn)) {',
                '        if (ft.endsWith("?")) { val[fn] = null; } else { throw "[Cryo JSON] missing required field \'" + fn + "\' for type \'" + base + "\'"; }',
                '      } else {',
                '        val[fn] = cryoJSONCheck(val[fn], ft, ft, structs, [fn, base]);',
                '      }',
                '    }',
                '    return val;',
                '  }',
                '  return val;',
                "}",
                "function cryoJSONDecodeValidated(s, targetType, structs) {",
                '  let val;',
                '  try { val = cryoJSONParse(s); } catch (e) { throw "[Cryo JSON] invalid JSON"; }',
                '  return cryoJSONCheck(val, targetType, targetType, structs, null);',
                "}",
                "",
            ]
        if 'jsonenc' in self._helpers:
            H += ["function cryoJSONEncode(v) {",
                  '  if (v === null || v === undefined) return "null";',
                  '  if (typeof v === "boolean") return v ? "true" : "false";',
                  '  if (typeof v === "bigint") return v.toString();',
                  '  if (typeof v === "number") return Number.isFinite(v) ? (Object.is(v, -0) ? "-0" : String(v)) : "null";',
                  '  if (typeof v === "string") return JSON.stringify(v);',
                  '  if (Array.isArray(v)) return "[" + v.map(cryoJSONEncode).join(",") + "]";',
                  '  if (typeof v === "object") {',
                  '    return "{" + Object.keys(v).sort().map(k => JSON.stringify(k) + ":" + cryoJSONEncode(v[k])).join(",") + "}";',
                  '  }',
                  '  return "null";',
                  "}", ""]
        if 'sandbox' in self._helpers:
            # Mirrors cryoSandboxGuard() in the go backend, including the
            # PYRO_SANDBOX=1 override: the environment can only TIGHTEN the
            # baked-in value, never loosen it.
            baked = 'true' if self._sandbox else 'false'
            H += [f"const cryoSandbox = {baked} || process.env.PYRO_SANDBOX === \"1\";",
                  "function cryoSandboxGuard(op) {",
                  "  if (cryoSandbox) {",
                  '    console.error("[Cryo Security] Sandbox: " + op +'
                  ' " blocked by sandbox policy");',
                  "    process.exit(1);",
                  "  }",
                  "}", ""]
        if 'len' in self._helpers:
            H += ["function cryoLen(x) {",
                  "  if (x == null) return 0n;",
                  "  if (Array.isArray(x)) return BigInt(x.length);",
                  "  if (typeof x === 'string') return BigInt(!/[\\uD800-\\uDFFF]/.test(x) ? x.length : Array.from(x).length);",
                  "  return BigInt(Object.keys(x).length);",
                  "}", ""]
        if 'round' in self._helpers:
            H += ["function cryoRound(x) {",
                  "  const n = Number(x);",
                  "  return n < 0 ? -Math.round(-n) : Math.round(n);",
                  "}", ""]
        if 'index' in self._helpers:
            # 12.13 — the VM's text, verbatim. This used to be in Portuguese
            # ("índice N fora dos limites"), so one program aborted with two
            # different messages depending on the backend. The VM is canonical
            # here as it is for every other runtime message.
            #
            # A STRING index has its own wording in the VM — no index number and
            # no length — so it gets its own helper rather than reusing the
            # array one, which is what made node report an array-shaped message
            # for `"ab"[5]`.
            H += ["function cryoIndex(a, i) {",
                  "  const bi = typeof i === 'bigint' ? i : BigInt(Math.trunc(i));",
                  "  if (bi < 0n || bi >= BigInt(a.length))",
                  "    throw '[Cryo Security] IndexError: index ' + bi + ' out of bounds (len=' + a.length + ')';",
                  "  return a[Number(bi)];",
                  "}", ""]
        if 'strindex' in self._helpers:
            H += ["function cryoStrIndex(s, i) {",
                  "  const bi = typeof i === 'bigint' ? i : BigInt(Math.trunc(i));",
                  "  if (bi < 0n) throw '[Cryo Security] IndexError: string index out of bounds';",
                  "  if (!/[\\uD800-\\uDFFF]/.test(s)) {",
                  "    if (bi >= BigInt(s.length)) throw '[Cryo Security] IndexError: string index out of bounds';",
                  "    return s[Number(bi)];",
                  "  }",
                  "  const cs = Array.from(s);",
                  "  if (bi >= BigInt(cs.length)) throw '[Cryo Security] IndexError: string index out of bounds';",
                  "  return cs[Number(bi)];",
                  "}", ""]
        if 'setindex' in self._helpers:
            H += ["function cryoSetIndex(a, i, v) {",
                  "  const bi = typeof i === 'bigint' ? i : BigInt(Math.trunc(i));",
                  "  if (bi < 0n || bi >= BigInt(a.length))",
                  "    throw '[Cryo Security] IndexError: index ' + bi + ' out of bounds';",
                  "  a[Number(bi)] = v;",
                  "}", ""]
        if 'rawidx' in self._helpers:
            H += ["function cryoIdxKey(o, k) { return Array.isArray(o) ? Number(k) : k; }", ""]
        if 'substr' in self._helpers:
            H += ["function cryoSubstr(s, i, n) {",
                  "  s = String(s);",
                  "  let bi = typeof i === 'bigint' ? i : BigInt(Math.trunc(i));",
                  "  let bn = typeof n === 'bigint' ? n : BigInt(Math.trunc(n));",
                  "  if (bi < 0n) bi = 0n;",
                  "  if (bn === 0n) return '';",
                  "  if (!/[\\uD800-\\uDFFF]/.test(s)) {",
                  "    const bl = BigInt(s.length);",
                  "    if (bi >= bl) return '';",
                  "    const st = Number(bi);",
                  "    const en = bn < 0n ? s.length : (bn < bl - bi ? st + Number(bn) : s.length);",
                  "    return s.slice(st, en);",
                  "  }",
                  "  const cs = Array.from(s);",
                  "  const bl = BigInt(cs.length);",
                  "  if (bi >= bl) return '';",
                  "  const st = Number(bi);",
                  "  const en = bn < 0n ? cs.length : (bn < bl - bi ? st + Number(bn) : cs.length);",
                  "  return cs.slice(st, en).join('');",
                  "}", ""]
        if 'strfind' in self._helpers:
            H += ["function cryoStrFind(s, sub) {",
                  "  s = String(s); sub = String(sub);",
                  "  const idx = s.indexOf(sub);",
                  "  if (idx < 0) return -1n;",
                  "  return BigInt(!/[\\uD800-\\uDFFF]/.test(s) ? idx : Array.from(s.slice(0, idx)).length);",
                  "}", ""]
        if 'pad' in self._helpers:
            H += ["function cryoPad(s, w, pad, atStart) {",
                  "  s = String(s); pad = String(pad); const wn = Number(w);",
                  "  const cs = !/[\\uD800-\\uDFFF]/.test(s) ? s.length : Array.from(s).length;",
                  "  const cp = !/[\\uD800-\\uDFFF]/.test(pad) ? null : Array.from(pad);",
                  "  const pl = cp ? cp.length : pad.length;",
                  "  if (cs >= wn || pl === 0) return s;",
                  "  const need = wn - cs;",
                  "  const full = Math.floor(need / pl), rem = need % pl;",
                  "  const filler = pad.repeat(full) + (rem > 0 ? (cp ? cp.slice(0, rem).join('') : pad.slice(0, rem)) : '');",
                  "  return atStart ? filler + s : s + filler;",
                  "}", ""]
        if 'slice' in self._helpers:
            H += ["function cryoSlice(a, s, e) {",
                  "  let bs = typeof s === 'bigint' ? s : BigInt(Math.trunc(s));",
                  "  let be = typeof e === 'bigint' ? e : BigInt(Math.trunc(e));",
                  "  if (bs < 0n) bs = 0n;",
                  "  if (typeof a === 'string') {",
                  "    if (be <= bs) return '';",
                  "    if (!/[\\uD800-\\uDFFF]/.test(a)) {",
                  "      const bl = BigInt(a.length); if (be > bl) be = bl;",
                  "      return bs >= be ? '' : a.slice(Number(bs), Number(be));",
                  "    }",
                  "    const cs = Array.from(a); const bl = BigInt(cs.length); if (be > bl) be = bl;",
                  "    return bs >= be ? '' : cs.slice(Number(bs), Number(be)).join('');",
                  "  }",
                  "  const bl = BigInt(a.length); if (be > bl) be = bl; if (bs > be) bs = be;",
                  "  return a.slice(Number(bs), Number(be));",
                  "}", ""]
        if 'urlcodec' in self._helpers:
            # url_decode/url_encode work on UTF-8 BYTES on the VMs (natives
            # 65/66), and a JS string is UTF-16, so both go through a Buffer.
            # decodeURIComponent is not a substitute: it throws on a
            # malformed escape, which the VMs pass through untouched.
            H += ["function cryoUnhex(c) {",
                  "  if (c >= 48 && c <= 57) return c - 48;",
                  "  if (c >= 97 && c <= 102) return c - 87;",
                  "  if (c >= 65 && c <= 70) return c - 55;",
                  "  return -1;",
                  "}",
                  "function cryoUrlDecode(s) {",
                  "  const b = Buffer.from(String(s), 'utf8'), out = [];",
                  "  for (let i = 0; i < b.length; i++) {",
                  "    if (b[i] === 43) { out.push(32); continue; }",
                  "    if (b[i] === 37 && i + 2 < b.length) {",
                  "      const hi = cryoUnhex(b[i + 1]), lo = cryoUnhex(b[i + 2]);",
                  "      if (hi >= 0 && lo >= 0) { out.push(hi * 16 + lo); i += 2; continue; }",
                  "    }",
                  "    out.push(b[i]);",
                  "  }",
                  "  return Buffer.from(out).toString('utf8');",
                  "}",
                  "function cryoUrlEncode(s) {",
                  "  const b = Buffer.from(String(s), 'utf8'), H = '0123456789ABCDEF';",
                  "  let out = '';",
                  "  for (const ch of b) {",
                  "    if ((ch >= 97 && ch <= 122) || (ch >= 65 && ch <= 90) || (ch >= 48 && ch <= 57) ||",
                  "        ch === 45 || ch === 95 || ch === 46 || ch === 126) out += String.fromCharCode(ch);",
                  "    else out += '%' + H[ch >> 4] + H[ch & 15];",
                  "  }",
                  "  return out;",
                  "}", ""]
        if 'replace' in self._helpers:
            H += ["function cryoReplace(s, old, rep) {",
                  "  s = String(s); old = String(old); rep = String(rep);",
                  "  if (old === '') {",
                  "    let out = '';",
                  "    for (const ch of s) out += rep + ch;",
                  "    return out + rep;",
                  "  }",
                  "  return s.split(old).join(rep);",
                  "}", ""]

        if 'unwrap' in self._helpers:
            H += ["function cryoUnwrap(x) {",
                  "  if (x == null) throw '[Cryo Security] unwrap of null value';",
                  "  return x;",
                  "}", ""]
        if 'prng' in self._helpers:
            H += ["let _cryoPrngState = 0x853c49e6748fea9bn;",
                  "function cryoSplitMix64Next() {",
                  "  _cryoPrngState = (_cryoPrngState + 0x9e3779b97f4a7c15n) & 0xffffffffffffffffn;",
                  "  let z = _cryoPrngState;",
                  "  z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & 0xffffffffffffffffn;",
                  "  z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & 0xffffffffffffffffn;",
                  "  return (z ^ (z >> 31n)) & 0xffffffffffffffffn;",
                  "}",
                  "function cryoRandom() { return Number(cryoSplitMix64Next() >> 11n) / 9007199254740992.0; }",
                  "function cryoRandomInt(lo, hi) {",
                  "  let a = BigInt(lo), b = BigInt(hi);",
                  "  if (b < a) { const t = a; a = b; b = t; }",
                  "  const span = b - a + 1n;",
                  "  return a + (cryoSplitMix64Next() % span);",
                  "}",
                  "function cryoSeed(n) { _cryoPrngState = BigInt.asUintN(64, BigInt(n)); }", ""]
        return H

    # ── functions ─────────────────────────────────────────────
    def _function(self, n: FunctionDecl):
        # Remembered only so the int-literal refusal below can name the
        # function a literal came from. A front-end helper such as
        # checked_add carries 9223372036854775807 in its own body, and
        # telling the user about a literal they never wrote sends them
        # looking through their own source for it.
        prev_fn = getattr(self, "_in_fn", None)
        self._in_fn = n.name
        params = ', '.join(jsid(p[1]) for p in n.params)
        self._emit(f"function {jsid(n.name)}({params}) {{")
        self._t.push()
        for p in n.params:
            self._t.set(p[1], p[0])   # p = (type, name)
        self._indent += 1
        self._block(n.body)
        self._indent -= 1
        self._t.pop()
        self._in_fn = prev_fn
        self._emit("}")
        self._emit("")

    def _block(self, body: List[Node]):
        for s in body:
            self._stmt(s)

    # ── statements ──────────────────────────────────────────
    def _node_try(self, inner: Node) -> str:
        """Error propagation '?': emits the temporary + guard and returns the
        of the Ok value expression (or the value itself, if optional). In the
        error/null, returns early the Err/null."""
        t = self._t.infer(inner)
        self._ntmp += 1
        tmp = f"__try{self._ntmp}"
        self._emit(f"const {tmp} = {self._expr(inner)};")
        if t.endswith('?') or t == 'null':
            self._emit(f"if ({tmp} === null || {tmp} === undefined) return null;")
            return tmp
        self._emit(f'if ({tmp}.tag !== "Ok") return {tmp};')
        return f"{tmp}.val0"

    def _stmt(self, n: Node):
        if isinstance(n, LEVELS):
            self._level(n, self._stmt_one)
        else:
            self._stmt_one(n)

    def _stmt_one(self, n: Node):
        if isinstance(n, VarDecl):
            if isinstance(n.value, TryExpr):
                okv = self._node_try(n.value.operand)
                self._emit(f"let {jsid(n.name)} = {okv};")
            elif n.value is None:
                self._emit(f"let {jsid(n.name)};")
            else:
                self._emit(f"let {jsid(n.name)} = {self._expr(n.value)};")
            self._t.set(n.name, n.var_type)
        elif isinstance(n, ConstDecl):
            self._emit(f"const {jsid(n.name)} = {self._expr(n.value)};")
            self._t.set(n.name, n.var_type)
        elif isinstance(n, Assignment):
            if isinstance(n.value, TryExpr):
                okv = self._node_try(n.value.operand)
                self._emit(f"{jsid(n.name)} = {okv};")
            else:
                self._emit(f"{jsid(n.name)} = {self._expr(n.value)};")
        elif isinstance(n, IndexAssignment):
            if self.safe and self._t.is_array(n.obj):
                self._helpers.add('setindex')
                self._emit(f"cryoSetIndex({self._expr(n.obj)}, {self._expr(n.index)}, "
                           f"{self._expr(n.value)});")
            else:
                self._helpers.add('rawidx')
                o = self._expr(n.obj)
                self._emit(f"{o}[cryoIdxKey({o}, {self._expr(n.index)})] = {self._expr(n.value)};")
        elif isinstance(n, FieldAssignment):
            self._emit(f"{self._expr(n.obj)}.{n.field} = {self._expr(n.value)};")
        elif isinstance(n, CompoundAssignment):
            self._emit(self._compound_str(n) + ";")
        elif isinstance(n, Increment):
            self._emit(self._inc_str(n) + ";")
        elif isinstance(n, Return):
            if isinstance(n.value, TryExpr):
                okv = self._node_try(n.value.operand)
                self._emit(f"return {okv};")
            else:
                self._emit("return;" if n.value is None else f"return {self._expr(n.value)};")
        elif isinstance(n, If):
            self._if(n)
        elif isinstance(n, While):
            self._emit(f"while ({self._expr(n.condition)}) {{")
            self._indent += 1; self._block(n.body); self._indent -= 1
            self._emit("}")
        elif isinstance(n, DoWhile):
            self._emit("do {")
            self._indent += 1; self._block(n.body); self._indent -= 1
            self._emit(f"}} while ({self._expr(n.condition)});")
        elif isinstance(n, For):
            if isinstance(n.init, VarDecl):
                self._t.set(n.init.name, n.init.var_type)
            init = self._inline(n.init) if n.init else ''
            cond = self._expr(n.condition) if n.condition else ''
            upd  = self._inline(n.update) if n.update else ''
            self._emit(f"for ({init}; {cond}; {upd}) {{")
            self._indent += 1; self._block(n.body); self._indent -= 1
            self._emit("}")
        elif isinstance(n, ForEach):
            self._t.set(n.var_name, n.var_type)
            self._emit(f"for (const {jsid(n.var_name)} of {self._expr(n.iterable)}) {{")
            self._indent += 1; self._block(n.body); self._indent -= 1
            self._emit("}")
        elif isinstance(n, Switch):
            self._switch(n)
        elif isinstance(n, MatchStatement):
            self._match(n)
        elif isinstance(n, Break):
            self._emit((self._break_text() or "break") + ";")
        elif isinstance(n, Continue):
            self._emit("continue;")
        elif isinstance(n, TryCatch):
            self._try(n)
        elif isinstance(n, Assert):
            # 12.12 — node was already lazy, and wrong in three other ways.
            #   * the default message had no line number, so a bare `assert(x)`
            #     said "assert failed" where every other backend said
            #     "assert failed (line N)";
            #   * the "[Cryo Assert] " prefix was missing entirely;
            #   * it threw an Error OBJECT, while `throw` elsewhere in this
            #     backend throws the raw value. So `catch (string e)` bound an
            #     Error, and printing it gave "{}" — a caught assert was
            #     unusable here and said nothing about why.
            # cryoStr matches the VM, which stringifies whatever it pops.
            self._helpers.add('str')
            msg = (self._expr(n.message) if n.message
                   else f'"assert failed (line {n.line})"')
            self._emit(f'if (!({self._expr(n.condition)})) '
                       f'throw "[Cryo Assert] " + cryoStr({msg});')
        elif isinstance(n, (SafetyBlock, Block)):   # JS has no 'unsafe'
            self._emit('{')
            self._indent += 1
            self._block(n.body)
            self._indent -= 1
            self._emit('}')
        elif isinstance(n, ForeignBlock):
            self._foreign(n)
        elif isinstance(n, CallExpr) and n.callee == 'throw':
            arg = self._expr(n.args[0]) if n.args else 'null'
            self._emit(f"throw {arg};")
        elif isinstance(n, TryExpr):
            self._node_try(n.operand)   # discarded value (statement)
        else:
            # statement-expression (e.g.: function call, m.push(...))
            self._emit(f"{self._expr(n)};")

    def _if(self, n: If):
        self._emit(f"if ({self._expr(n.condition)}) {{")
        self._indent += 1; self._block(n.then_body); self._indent -= 1
        if n.else_body:
            # else-if flattened when the else is a single If
            if len(n.else_body) == 1 and isinstance(n.else_body[0], If):
                self._emit("} else")
                # reassembles as 'else if' pasting on the next line
                tail = []
                save = self._cur; self._cur = tail
                self._if(n.else_body[0])
                self._cur = save
                self._cur[-1] = self._cur[-1] + " " + tail[0].lstrip()
                self._cur.extend(tail[1:])
            else:
                self._emit("} else {")
                self._indent += 1; self._block(n.else_body); self._indent -= 1
                self._emit("}")
        else:
            self._emit("}")

    def _switch(self, n: Switch):
        self._emit(f"switch ({self._expr(n.subject)}) {{")
        self._indent += 1
        for c in n.cases:
            for v in c.values:
                self._emit(f"case {self._expr(v)}:")
            # `let r` in two cases is one block to JS, and a syntax error
            own = any(isinstance(x, (VarDecl, ConstDecl)) for x in c.body)
            if own:
                self._emit('{')
            self._indent += 1
            self._block(c.body)
            if not self._terminates(c.body):
                self._emit("break;")
            self._indent -= 1
            if own:
                self._emit('}')
        if n.default_body is not None:
            self._emit("default:")
            self._indent += 1
            self._block(n.default_body)
            self._indent -= 1
        self._indent -= 1
        self._emit("}")

    def _match(self, n: MatchStatement):
        # A line may hold two matches; a second `const` of the same name in the
        # same block is a syntax error.
        self._ntmp += 1
        subj_var = f"__match_subj_{n.line}_{self._ntmp}"
        self._emit(f"const {subj_var} = {self._expr(n.subject)};")
        self._emit(f"switch ({subj_var} && {subj_var}.tag) {{")
        self._indent += 1
        for case in n.cases:
            if case.pattern_name == '_':
                self._emit("default: {")
                self._indent += 1
                self._block(case.body)
                self._indent -= 1
                self._emit("}")
                continue
            short_name = variant_tag(case.pattern_name, self._member_enum.get(case.pattern_name))
            self._emit(f"case \"{short_name}\": {{")
            self._indent += 1
            for idx, var_name in enumerate(case.pattern_vars):
                self._emit(f"const {jsid(var_name)} = {subj_var}.val{idx};")
                self._t.set(var_name, "any")
            self._block(case.body)
            self._emit("break;")
            self._indent -= 1
            self._emit("}")
        self._indent -= 1
        self._emit("}")

    @staticmethod
    def _terminates(body: List[Node]) -> bool:
        return bool(body) and isinstance(body[-1], (Return, Break, Continue))

    def _try(self, n: TryCatch):
        self._emit("try {")
        self._indent += 1; self._block(n.try_body); self._indent -= 1
        name = jsid(n.catch_name) if n.catch_name else '_e'
        self._emit(f"}} catch ({name}) {{")
        self._indent += 1
        if n.catch_body:
            self._block(n.catch_body)
        self._indent -= 1
        if n.finally_body:
            self._emit("} finally {")
            self._indent += 1; self._block(n.finally_body); self._indent -= 1
        self._emit("}")

    def _foreign(self, n: ForeignBlock):
        lang = n.lang.lower()
        if lang in _JS_LANGS:
            self._emit(f"// -- [bloco {n.lang}] --")
            for line in n.code.strip().split('\n'):
                self._emit(line.strip())
            self._emit(f"// -- [/bloco {n.lang}] --")
        elif lang in ('html', 'css', 'llm', 'prompt', 'ai'):
            clean_code = n.code.strip().replace('`', '\\`').replace('${', '\\${')
            self._emit(f"return `{clean_code}`;")
        else:
            self._emit(f"// [Cryo] >{n.lang}< block omitted in Node backend "
                       f"(use >Node( ... ))")

    def _inline(self, n: Node) -> str:
        """Form without ';' for for init/update."""
        if isinstance(n, VarDecl):
            return f"let {jsid(n.name)} = {self._expr(n.value)}" if n.value is not None \
                else f"let {jsid(n.name)}"
        if isinstance(n, Assignment):
            return f"{jsid(n.name)} = {self._expr(n.value)}"
        if isinstance(n, CompoundAssignment):
            return self._compound_str(n)
        if isinstance(n, Increment):
            return self._inc_str(n)
        if isinstance(n, FieldAssignment):
            return f"{self._expr(n.obj)}.{n.field} = {self._expr(n.value)}"
        return self._expr(n)

    def _compound_str(self, n: CompoundAssignment) -> str:
        self._helpers.add('arith')
        self._helpers.add('str')
        nm = jsid(n.name)
        val = self._expr(n.value)
        op = n.op[:-1]
        if op == '+': return f"{nm} = cryoAdd({nm}, {val})"
        if op == '-': return f"{nm} = cryoSub({nm}, {val})"
        if op == '*': return f"{nm} = cryoMul({nm}, {val})"
        if op == '/': return f"{nm} = cryoDiv({nm}, {val})"
        if op == '%': return f"{nm} = cryoMod({nm}, {val})"
        if op in ('&', '|', '^', '<<', '>>'): return f"{nm} = cryoBit({nm}, {val}, '{op}')"
        return f"{nm} {n.op} {val}"

    def _inc_str(self, n: Increment) -> str:
        self._helpers.add('arith')
        self._helpers.add('str')
        nm = jsid(n.name)
        delta = 1 if n.op == '++' else -1
        return f"{nm} = cryoInc({nm}, {delta})"

    # ── expressions ──────────────────────────────────────────
    def _expr(self, n: Node) -> str:
        if isinstance(n, TryExpr):
            raise CodeGenNodeError(
                "propagation '?' is only supported at the assignment level, "
                "declaration, return or expression-statement — not nested.")
        if isinstance(n, Literal):
            return self._literal(n)
        if isinstance(n, Identifier):
            if n.name in self._zero_arg_enums:
                return f"{jsid(n.name)}()"
            return jsid(n.name)
        if isinstance(n, BinaryExpr):
            return self._binary(n)
        if isinstance(n, UnaryExpr):
            if n.op == '-':
                self._helpers.add('arith')
                self._helpers.add('str')
                return f"cryoNeg({self._expr(n.operand)})"
            if n.op == '~':
                self._helpers.add('arith')
                self._helpers.add('str')
                return f"cryoBNot({self._expr(n.operand)})"
            return f"({n.op}{self._expr(n.operand)})"
        if isinstance(n, TernaryExpr):
            return (f"({self._expr(n.condition)} ? {self._expr(n.then_value)}"
                    f" : {self._expr(n.else_value)})")
        if isinstance(n, CallExpr):
            return self._call(n)
        if isinstance(n, CallValueExpr):
            # calling the result of an expression: `f(a)(b)`
            args = ', '.join(self._expr(a) for a in n.args)
            return f"{self._expr(n.callee)}({args})"
        if isinstance(n, MethodCallExpr):
            args = ', '.join(self._expr(a) for a in n.args)
            if n.method == 'push':
                return f"BigInt({self._expr(n.obj)}.push({args}))"
            return f"{self._expr(n.obj)}.{n.method}({args})"
        if isinstance(n, FieldAccess):
            if n.field == 'length':
                return f"BigInt({self._expr(n.obj)}.length)"
            # 12.9 — `Status.ATIVO` is a qualified ENUM MEMBER, not a field
            # read. Resolved here at compile time to the constant the enum
            # declared, rather than emitting a runtime object for the enum:
            # an object would need a name at run time and could collide with a
            # variable, and there is nothing to look up — the value is known.
            if (isinstance(n.obj, Identifier) and n.obj.name in self._t.enums):
                return f"{n.obj.name}_{n.field}"
            return f"{self._expr(n.obj)}.{n.field}"
        if isinstance(n, IndexAccess):
            ot = self._t.infer(n.obj)
            # bounds-check on arrays AND strings (both have .length and [i]);
            # maps are left out (missing key -> undefined is expected)
            #
            # 12.13 — a string gets its own helper: the VM words a string index
            # differently (no index number, no length), and reusing the array
            # helper made `"ab"[5]` report an array-shaped message here.
            if self.safe and ot == 'string':
                self._helpers.add('strindex')
                return f"cryoStrIndex({self._expr(n.obj)}, {self._expr(n.index)})"
            if self.safe and ot.endswith('[]'):
                self._helpers.add('index')
                return f"cryoIndex({self._expr(n.obj)}, {self._expr(n.index)})"
            self._helpers.add('rawidx')
            o = self._expr(n.obj)
            return f"{o}[cryoIdxKey({o}, {self._expr(n.index)})]"
        if isinstance(n, ArrayLiteral):
            return "[" + ", ".join(self._expr(e) for e in n.elements) + "]"
        if isinstance(n, MapLiteral):
            pairs = ", ".join(f"[{self._expr(k)}]: {self._expr(v)}" for k, v in n.pairs)
            return "{" + pairs + "}"
        if isinstance(n, StructInit):
            fields = ", ".join(f"{k}: {self._expr(v)}" for k, v in n.fields)
            return "{" + fields + "}"
        if isinstance(n, CastExpr):
            if isinstance(n.expr, CallExpr) and n.expr.callee == 'json_decode':
                self._helpers.add('jsonval')
                src_e = self._expr(n.expr.args[0]) if n.expr.args else '""'
                sjson = json.dumps(self._struct_field_types)
                return f"cryoJSONDecodeValidated({src_e}, {json.dumps(n.target_type)}, {sjson})"
            return self._expr(n.expr)   # types are dynamic in JS
        if isinstance(n, UnwrapExpr):
            if self.safe:
                self._helpers.add('unwrap')
                return f"cryoUnwrap({self._expr(n.operand)})"
            return self._expr(n.operand)
        if isinstance(n, (SpawnExpr, AwaitExpr)):
            self._err("concurrency (spawn/await) is not supported in the node backend; "
                      "use --backend go or pyro.")
        if isinstance(n, CallValueExpr):
            callee = self._expr(n.callee)
            args = ", ".join(self._expr(a) for a in n.args)
            return f"({callee})({args})"
        if isinstance(n, Lambda):
            return self._lambda(n)
        self._err(f"expression not supported in node backend: {type(n).__name__}")

    def _lambda(self, n: Lambda) -> str:
        params = ', '.join(jsid(pn) for _pt, pn in n.params)
        prev_cur, prev_levels = self._cur, self._levels
        buf: List[str] = []
        self._cur, self._levels = buf, ()
        self._t.push()
        for pt, pn in n.params:
            self._t.set(pn, pt)
        self._indent += 1
        self._block(n.body)
        self._indent -= 1
        self._t.pop()
        self._cur, self._levels = prev_cur, prev_levels
        body = '\n'.join(buf)
        ind = '  ' * self._indent
        return f"(({params}) => {{\n{body}\n{ind}}})"

    # A JavaScript number is an IEEE-754 double, exact only to 2^53, so an
    # `int` literal past that becomes a DIFFERENT NUMBER with nothing to say
    # so: 9007199254740993 emits as 9007199254740992 and
    # 9223372036854775807 as 9223372036854776000. No arithmetic is involved —
    # a literal assigned and printed is already wrong.
    #
    # The limit was documented (test_cli's "conversions" case excludes node
    # and says why) but not ENFORCED, which is the gap: a comment in a test
    # does not help someone who writes `int id = 9007199254740993;` and
    # compiles for node.
    #
    # Refused rather than rounded, which is the same call c and cpp already
    # make for what they cannot represent. A program valid on four backends
    # and refused here is a worse look than a wrong number only until you
    # have had to find the wrong number. ISSUES/28 holds the decision about
    # whether node should instead carry BigInt; this does not pre-empt it,
    # it removes the silent case meanwhile.
    def _literal(self, n: Literal) -> str:
        if n.kind == 'string':
            return json.dumps(n.value, ensure_ascii=False)
        if n.kind == 'bool':
            return 'true' if n.value else 'false'
        if n.kind == 'null':
            return 'null'
        if n.kind == 'int':
            return f"{n.value}n"
        return str(n.value)   # float

    def _binary(self, n: BinaryExpr) -> str:
        l = self._expr(n.left)
        r = self._expr(n.right)
        op = n.op
        if op == '==':
            self._helpers.update(('arith', 'str'))
            return f"cryoEq({l}, {r})"
        if op == '!=':
            self._helpers.update(('arith', 'str'))
            return f"(!cryoEq({l}, {r}))"
        if op == '+':
            self._helpers.update(('arith', 'str'))
            return f"cryoAdd({l}, {r})"
        if op == '-':
            self._helpers.update(('arith', 'str'))
            return f"cryoSub({l}, {r})"
        if op == '*':
            self._helpers.update(('arith', 'str'))
            return f"cryoMul({l}, {r})"
        if op == '/':
            self._helpers.update(('arith', 'str'))
            return f"cryoDiv({l}, {r})"
        if op == '%':
            self._helpers.update(('arith', 'str'))
            return f"cryoMod({l}, {r})"
        if op in ('&', '|', '^', '<<', '>>'):
            self._helpers.update(('arith', 'str'))
            return f"cryoBit({l}, {r}, '{op}')"
        return f"({l} {op} {r})"

    def _call(self, n: CallExpr) -> str:
        c = n.callee
        a = n.args
        if c in _UNSUPPORTED:
            self._err(f"'{c}' is not supported in the node backend; use --backend go.")

        def A(i):
            return self._expr(a[i])

        args = ', '.join(self._expr(x) for x in a)

        # user-defined functions shadow stdlib builtins (print/len/has/keys reserved)
        if c in self._t.fns and c not in ('print', 'len', 'has', 'keys'):
            return f"{jsid(c)}({args})"

        if c == 'print':
            # via cryoStr, not console.log's own formatting: console.log renders
            # an array as "[ 0, 1, 2 ]" and an object with quoted string values,
            # neither of which is canonical (PYRO_RUNTIME.md §3.1).
            self._helpers.add('str')
            return "console.log(" + ', '.join(f"cryoStr({self._expr(x)})"
                                              for x in a) + ")"
        if c == 'len':
            self._helpers.add('len')
            return f"cryoLen({A(0)})"
        if c == 'byte_len':
            return f"BigInt(Buffer.byteLength(String({A(0)}), 'utf8'))"
        if c == 'to_string':
            self._helpers.add('str')
            return f"cryoStr({A(0)})"
        if c == 'to_int':
            self._helpers.update(('arith', 'str'))
            return f"cryoToInt({A(0)})"
        if c == 'to_number':
            return f"Number({A(0)})"
        if c == 'round':
            self._helpers.add('round')     # not Math.round; see cryoRound
            return f"cryoRound({args})"
        if c == 'abs':
            self._helpers.update(('arith', 'str'))
            return f"cryoAbs({A(0)})"
        if c == 'min':
            self._helpers.update(('arith', 'str'))
            return f"cryoMin({A(0)}, {A(1)})"
        if c == 'max':
            self._helpers.update(('arith', 'str'))
            return f"cryoMax({A(0)}, {A(1)})"
        if c in ('sqrt', 'pow', 'floor', 'ceil'):
            num_args = ', '.join(f"Number({self._expr(x)})" for x in a)
            return f"Math.{c}({num_args})"
        if c == 'clamp':
            self._helpers.update(('arith', 'str'))
            return f"cryoClamp({A(0)}, {A(1)}, {A(2)})"
        if c == 'sign':
            self._helpers.update(('arith', 'str'))
            return f"cryoSign({A(0)})"
        if c == 'gcd':
            self._helpers.update(('arith', 'str'))
            return f"cryoGcd({A(0)}, {A(1)})"
        if c == 'hypot':
            return f"Math.hypot(Number({A(0)}), Number({A(1)}))"
        if c == 'upper':
            return f"String({A(0)}).toUpperCase()"
        if c == 'lower':
            return f"String({A(0)}).toLowerCase()"
        if c == 'trim':
            return f"String({A(0)}).trim()"
        if c == 'contains':
            return f"String({A(0)}).includes({A(1)})"
        if c == 'find':
            self._helpers.add('strfind')
            return f"cryoStrFind({A(0)}, {A(1)})"
        if c == 'now_ms':
            return "BigInt(Date.now())"
        if c == 'monotonic_ms':
            return "BigInt(Math.floor(performance.now()))"
        if c == 'monotonic_us':
            return "(process.hrtime.bigint() / 1000n)"
        if c in ('sin', 'cos', 'tan', 'exp', 'log') and len(a) == 1:
            return f"Math.{c}(Number({A(0)}))"
        if c == 'atan2' and len(a) == 2:
            return f"Math.atan2(Number({A(0)}), Number({A(1)}))"
        if c == 'random':
            self._helpers.add('prng'); return "cryoRandom()"
        if c == 'random_int' and len(a) == 2:
            self._helpers.add('prng'); return f"cryoRandomInt({A(0)}, {A(1)})"
        if c == 'seed' and len(a) == 1:
            self._helpers.add('prng'); return f"cryoSeed({A(0)})"
        if c == 'replace':
            self._helpers.add('replace')
            return f"cryoReplace({A(0)}, {A(1)}, {A(2)})"
        if c == 'substr':
            self._helpers.add('substr')
            return f"cryoSubstr({A(0)}, {A(1)}, {A(2)})"
        if c == 'split':
            return f"((s,sep)=>sep===''?Array.from(s):s.split(sep))(String({A(0)}), String({A(1)}))"
        if c == 'join':
            return f"({A(0)}).join({A(1)})"
        if c == 'starts_with':
            return f"String({A(0)}).startsWith({A(1)})"
        if c == 'ends_with':
            return f"String({A(0)}).endsWith({A(1)})"
        if c == 'repeat':
            return f"String({A(0)}).repeat(Math.max(0, Number({A(1)})))"
        if c == 'has':
            return f"Object.prototype.hasOwnProperty.call({A(0)}, {A(1)})"
        if c == 'keys':
            # sorted by textual form, as PYRO_RUNTIME.md §4 requires — bare
            # Object.keys is INSERTION order, so keys({"b":2,"a":1}) gave
            # [b, a] here and [a, b] on pyro/go. Same determinism rule the map
            # rendering in cryoStr follows.
            return f"Object.keys({A(0)}).sort()"
        # ── stateless collection ops (Phase 10.2) ──
        if c == 'sort':
            self._helpers.update(('arith', 'str'))
            return f"cryoSort({A(0)})"
        if c == 'reverse':
            return f"[...{A(0)}].reverse()"
        if c == 'slice':
            self._helpers.add('slice')
            return f"cryoSlice({A(0)}, {A(1)}, {A(2)})"
        if c == 'index_of':
            self._helpers.update(('arith', 'str'))
            return f"BigInt(({A(0)}).findIndex(e => cryoEq(e, {A(1)})))"
        if c == 'pad_start':
            self._helpers.add('pad')
            return f"cryoPad({A(0)}, {A(1)}, {A(2)}, true)"
        if c == 'pad_end':
            self._helpers.add('pad')
            return f"cryoPad({A(0)}, {A(1)}, {A(2)}, false)"
        if c == 'concat':
            return f"[...{A(0)}, ...{A(1)}]"
        if c in ('url_decode', 'url_encode') and len(a) == 1:
            self._helpers.add('urlcodec')
            fn = 'cryoUrlDecode' if c == 'url_decode' else 'cryoUrlEncode'
            return f"{fn}({A(0)})"
        if c == 'count':
            self._helpers.update(('arith', 'str'))
            return f"BigInt(({A(0)}).filter(e => cryoEq(e, {A(1)})).length)"
        if c == 'sum':
            self._helpers.update(('arith', 'str'))
            return f"cryoSum({A(0)})"
        if c == 'remove':
            return f"(delete {A(0)}[{A(1)}])"
        if c == 'json_encode':
            self._helpers.add('jsonenc')
            return f"cryoJSONEncode({A(0)})"
        if c == 'json_decode':
            self._helpers.add('jsonparse')
            return f"cryoJSONParse({A(0)})"
        # ── Filesystem & process natives (Roadmap 11.7) ──
        if c == 'file_exists' and len(a) == 1:
            self._require('fs')
            return f"fs.existsSync({A(0)})"
        if c == 'is_dir' and len(a) == 1:
            self._require('fs')
            return f"(fs.existsSync({A(0)}) && fs.statSync({A(0)}).isDirectory())"
        if c == 'list_dir' and len(a) == 1:
            self._require('fs')
            return f"(fs.existsSync({A(0)}) ? fs.readdirSync({A(0)}).sort() : [])"
        if c == 'make_dir' and len(a) == 1:
            self._require('fs')
            self._helpers.add('sandbox')
            # (guard(), expr) — the comma operator, PARENTHESISED. Without the
            # parens `let x = guard(), expr` parses as two declarations.
            return f"(cryoSandboxGuard('make_dir()'), " + f"((function(){{ try {{ fs.mkdirSync({A(0)}, {{ recursive: true }}); return true; }} catch(e) {{ return false; }} }})()))"
        if c == 'delete_file' and len(a) == 1:
            self._require('fs')
            self._helpers.add('sandbox')
            # (guard(), expr) — the comma operator, PARENTHESISED. Without the
            # parens `let x = guard(), expr` parses as two declarations.
            return f"(cryoSandboxGuard('delete_file()'), " + f"((function(){{ try {{ if (fs.statSync({A(0)}).isDirectory()) return false; fs.unlinkSync({A(0)}); return true; }} catch(e) {{ return false; }} }})()))"
        if c == 'file_size' and len(a) == 1:
            self._require('fs')
            return f"((function(){{ try {{ return BigInt(fs.statSync({A(0)}).size); }} catch(e) {{ return -1n; }} }})())"
        if c == 'write_file' and len(a) == 2:
            self._require('fs')
            self._helpers.add('sandbox')
            # (guard(), expr) — the comma operator, PARENTHESISED. Without the
            # parens `let x = guard(), expr` parses as two declarations.
            return f"(cryoSandboxGuard('write_file()'), " + f"((function(){{ try {{ fs.writeFileSync({A(0)}, {A(1)}); return true; }} catch(e) {{ return false; }} }})()))"
        if c == 'append_file' and len(a) == 2:
            self._require('fs')
            self._helpers.add('sandbox')
            return f"(cryoSandboxGuard('append_file()'), " + f"((function(){{ try {{ fs.appendFileSync({A(0)}, {A(1)}, 'utf8'); return true; }} catch(e) {{ return false; }} }})()))"
        if c == 'sha256' and len(a) == 1:
            self._require('crypto')
            return f"crypto.createHash('sha256').update(String({A(0)}), 'utf8').digest('hex')"
        if c == 'hmac_sha256' and len(a) == 2:
            self._require('crypto')
            return f"crypto.createHmac('sha256', String({A(0)})).update(String({A(1)}), 'utf8').digest('hex')"
        if c == 'random_token' and len(a) == 1:
            self._require('crypto')
            return f"(Number({A(0)}) <= 0 ? '' : crypto.randomBytes(Math.trunc(Number({A(0)}))).toString('hex'))"
        if c == 'sha512' and len(a) == 1:
            self._require('crypto')
            return f"crypto.createHash('sha512').update(String({A(0)}), 'utf8').digest('hex')"
        if c == 'pbkdf2_sha256' and len(a) == 4:
            self._require('crypto'); self._helpers.add('crypto_adv')
            return f"_cryoPbkdf2Sha256({A(0)}, {A(1)}, {A(2)}, {A(3)})"
        if c == 'aes_gcm_encrypt' and len(a) == 3:
            self._require('crypto'); self._helpers.add('crypto_adv')
            return f"_cryoAesGcmEncrypt({A(0)}, {A(1)}, {A(2)})"
        if c == 'aes_gcm_decrypt' and len(a) == 3:
            self._require('crypto'); self._helpers.add('crypto_adv')
            return f"_cryoAesGcmDecrypt({A(0)}, {A(1)}, {A(2)})"
        if c == 'base64url_encode' and len(a) == 1:
            self._helpers.add('crypto_adv')
            return f"_cryoBase64UrlEncode({A(0)})"
        if c == 'base64url_decode' and len(a) == 1:
            self._helpers.add('crypto_adv')
            return f"_cryoBase64UrlDecode({A(0)})"
        if c == 'typeof' and len(a) == 1:
            self._helpers.add('jsonval')
            return f"cryoTypeOf({A(0)})"
        if c == 'read_file' and len(a) == 1:
            self._require('fs')
            self._helpers.add('sandbox')
            # (guard(), expr) — the comma operator, PARENTHESISED. Without the
            # parens `let x = guard(), expr` parses as two declarations.
            return f"(cryoSandboxGuard('read_file()'), " + f"((function(){{ try {{ return fs.readFileSync({A(0)}, 'utf8'); }} catch(e) {{ return \"\"; }} }})()))"
        if c == 'read_bytes' and len(a) == 1:
            self._require('fs')
            self._helpers.add('sandbox')
            return f"(cryoSandboxGuard('read_bytes()'), " + f"((function(){{ try {{ return Array.from(fs.readFileSync({A(0)}), b => BigInt(b)); }} catch(e) {{ return []; }} }})()))"
        if c == 'self_exe' and len(a) == 0:
            return "process.execPath"
        if c == 'run_pyro':
            raise CodeGenNodeError("run_pyro() requires the Pyro VM; use --backend pyro.")
        if c == 'pyro_run_capture':
            raise CodeGenNodeError("pyro_run_capture() requires the Pyro VM; use --backend pyro.")
        if c == 'pyro_call':
            raise CodeGenNodeError("pyro_call() requires the Pyro VM; use --backend pyro.")
        if c == 'cpu_count' and len(a) == 0:
            self._require('os')
            return "BigInt(Math.max(1, os.cpus().length))"
        if c in ('thread_spawn', 'thread_join', 'chan_new', 'chan_send', 'chan_recv',
                 'chan_try_recv', 'chan_close', 'mutex_new', 'mutex_lock', 'mutex_unlock',
                 'atomic_new', 'atomic_load', 'atomic_store', 'atomic_add', 'atomic_cas'):
            raise CodeGenNodeError(f"multi-threading '{c}()' is not supported in the node backend; use --backend pyro or go.")
        if c in ('fbuf_new', 'fbuf_get', 'fbuf_set', 'fbuf_len', 'fbuf_free',
                 'surf_new', 'surf_clear', 'surf_set', 'surf_get', 'surf_rect',
                 'surf_line', 'surf_circle', 'surf_tri', 'surf_blit', 'surf_save_bmp', 'surf_free'):
            self._helpers.add('gfx')
            if c == 'surf_save_bmp':
                self._require('fs')
                self._helpers.add('sandbox')
            return f"_cryo_{c}({', '.join(A(i) for i in range(len(a)))})"
        if c == 'polyglot_exec' and len(a) == 3:
            self._helpers.add('sandbox')
            return (
                f"(cryoSandboxGuard('polyglot_exec()'), ((function(_l,_c,_in){{"
                f"const _t0=Date.now(),_fs=require('fs'),_os=require('os'),_p=require('path'),_cp=require('child_process');"
                f"const _ll=String(_l).trim().toLowerCase();"
                f"const _win=process.platform==='win32';"
                f"const _ext=(_ll==='python'||_ll==='py')?'.py':(_ll==='node'||_ll==='js'||_ll==='javascript')?'.js':_ll==='go'?'.go':(_ll==='shell'||_ll==='sh'||_ll==='powershell'||_ll==='bash')?(_win?'.ps1':'.sh'):'';"
                f"if(!_ext)return {{ok:false,exit_code:1n,stdout:'',stderr:'unsupported polyglot language: '+_l,duration_ms:BigInt(Date.now()-_t0)}};"
                f"const _f=_p.join(_os.tmpdir(),'cryo_pg_'+process.pid+'_'+Math.random().toString(36).slice(2)+_ext);"
                f"_fs.writeFileSync(_f,String(_c),'utf8');"
                f"try{{"
                f"let _bin,_args;"
                f"if(_ext==='.py'){{_bin=_win?'python':'python3';_args=[_f];}}"
                f"else if(_ext==='.js'){{_bin=process.execPath;_args=[_f];}}"
                f"else if(_ext==='.go'){{_bin='go';_args=['run',_f];}}"
                f"else{{_bin=_win?'powershell':'sh';_args=_win?['-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',_f]:[_f];}}"
                f"const _r=_cp.spawnSync(_bin,_args,{{input:String(_in),encoding:'utf8',env:Object.assign({{}},process.env,{{CRYO_INPUT:String(_in),PYTHONIOENCODING:'utf-8'}})}});"
                f"const _ec=BigInt(_r.status==null?1:_r.status);"
                f"return {{ok:_ec===0n,exit_code:_ec,stdout:_r.stdout||'',stderr:_r.stderr||(_r.error?_r.error.message:''),duration_ms:BigInt(Date.now()-_t0)}};"
                f"}}finally{{try{{_fs.unlinkSync(_f);}}catch(_e){{}}}}"
                f"}})({A(0)},{A(1)},{A(2)})))"
            )
        if c == 'env' and len(a) == 1:
            self._helpers.add('sandbox')
            # (guard(), expr) — the comma operator, PARENTHESISED. Without the
            # parens `let x = guard(), expr` parses as two declarations.
            return f"(cryoSandboxGuard('env()'), " + f"(process.env[{A(0)}] || \"\"))"
        if c == 'exec' and len(a) == 1:
            self._helpers.add('sandbox')
            # (guard(), expr) — the comma operator, PARENTHESISED. Without the
            # parens `let x = guard(), expr` parses as two declarations.
            return f"(cryoSandboxGuard('exec()'), " + f"((function(){{ try {{ return require('child_process').execSync({A(0)}, {{ encoding: 'utf8' }}); }} catch(e) {{ return e.stdout || \"\"; }} }})()))"
        if c == 'args' and len(a) == 0:
            return "process.argv.slice(2)"
        # user function call
        return f"{jsid(c)}({args})"
