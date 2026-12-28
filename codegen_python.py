# ============================================================
#  Cryo Compiler — Python Code Generator  (Phase 16 / A6)
#  .cryo  ->  .py  (standalone Python 3.10+, zero external deps)
#
#  Contract:
#    * Matches Pyro VM semantics (int64 overflow fail-fast,
#      trunc-toward-zero int division/modulo, ties-away-from-zero
#      round(), `-0` formatting, UTF-8 byte len/substr, character
#      split(s, ""), reference semantics for structs/arrays/maps,
#      canonical PYRO_RUNTIME §3.1 container rendering).
#    * Unsupported constructs are REFUSED BY CLASS with
#      CodeGenPythonError naming the Cryo feature and a backend
#      that supports it — never leaked as a Python NameError or
#      SyntaxError.
# ============================================================
import json
import math
from typing import Dict, List, Optional, Set, Tuple

from control import LOOPS
from scopes import separate
from ast_nodes import (
    variant_tag,
    Program, Node, FunctionDecl, StructDecl, ImplDecl, EnumDecl, ConstDecl,
    SkillDecl, VarDecl, Assignment, CompoundAssignment, IndexAssignment,
    FieldAssignment, Increment, Return, If, While, For, DoWhile, ForEach,
    Block, TryCatch, Switch, MatchStatement, Break, Continue, Assert,
    SafetyBlock, ForeignBlock, Import, ModuleImport, Library, PermissionsDecl,
    BinaryExpr, TernaryExpr, CastExpr, UnwrapExpr, TryExpr, SpawnExpr,
    AwaitExpr, MapLiteral, UnaryExpr, CallExpr, CallValueExpr, MethodCallExpr,
    FieldAccess, IndexAccess, ArrayLiteral, StructInit, Identifier, Literal,
    Lambda,
)


class CodeGenPythonError(Exception):
    pass


PY_KEYWORDS = {
    'False', 'None', 'True', 'and', 'as', 'assert', 'async', 'await', 'break',
    'class', 'continue', 'def', 'del', 'elif', 'else', 'except', 'finally',
    'for', 'from', 'global', 'if', 'import', 'in', 'is', 'lambda', 'nonlocal',
    'not', 'or', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield',
    'match', 'case', 'type', 'list', 'dict', 'set', 'str', 'int', 'float',
    'bool', 'len', 'min', 'max', 'sum', 'abs', 'round', 'print', 'input',
    'open', 'range', 'map', 'filter', 'all', 'any', 'id', 'object', 'sorted',
}


def pyid(name: str) -> str:
    return name + '_' if name in PY_KEYWORDS else name


# Unsupported builtins grouped by CLASS for clear refusals
_REFUSED_CLASSES: Dict[str, Tuple[str, str]] = {
    # LLM / Agent class
    'llm': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'llm_call': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'llm_try': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'llm_stream': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'llm_next': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'llm_token': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'llm_close': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'agent': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'agent_call': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'agent_try': ('LLM/agent builtins', '--backend go or --backend pyro'),
    'schema_of': ('LLM/agent builtins', '--backend go'),
    'tools': ('LLM/agent builtins', '--backend go'),
    'tools_json': ('LLM/agent builtins', '--backend go'),
    'tool_get': ('LLM/agent builtins', '--backend go'),
    'skills': ('LLM/agent builtins', '--backend go'),
    'skill_get': ('LLM/agent builtins', '--backend go'),
    'skill_has': ('LLM/agent builtins', '--backend go'),
    'skills_json': ('LLM/agent builtins', '--backend go'),
    # HTTP Server / VM-embedded assets class
    'http_serve': ('HTTP server builtins', '--backend pyro'),
    'http_listen': ('HTTP server builtins', '--backend pyro'),
    'http_accept': ('HTTP server builtins', '--backend pyro'),
    'http_respond': ('HTTP server builtins', '--backend pyro'),
    'asset': ('embedded .pyro asset builtins', '--backend pyro'),
    'asset_names': ('embedded .pyro asset builtins', '--backend pyro'),
    'pyro_open': ('Pyro desktop shell builtin', '--backend go or --backend pyro'),
}

_RUNTIME_PRELUDE = r'''# ============================================================
# [PYRO] Compiled from Cryo -> Python 3 (Phase 16 / A6)
# ============================================================
import hashlib as _hashlib
import hmac as _hmac
import json as _json
import math as _math
import os as _os
import secrets as _secrets
import subprocess as _subprocess
import sys as _sys
import tempfile as _tempfile
import time as _time
import urllib.parse as _uparse
import urllib.request as _ureq

for _st in (_sys.stdout, _sys.stderr):
    if hasattr(_st, 'reconfigure'):
        try:
            _st.reconfigure(encoding='utf-8')
        except Exception:
            pass

_I64_MIN = -(1 << 63)
_I64_MAX = (1 << 63) - 1
_CRYO_SANDBOX = __SANDBOX__ or (_os.environ.get("PYRO_SANDBOX") == "1")


class _CryoThrow(Exception):
    def __init__(self, value):
        super().__init__(_cryo_str(value))
        self.value = value


def _cryo_fatal(msg):
    _sys.stderr.write(msg + "\n")
    _sys.stderr.flush()
    _sys.exit(1)


def _cryo_sandbox_guard(op):
    if _CRYO_SANDBOX:
        _cryo_fatal(f"[Cryo Security] Sandbox: {op} blocked by sandbox policy")


def _cryo_is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _cryo_chk_i64(v, op):
    if v < _I64_MIN or v > _I64_MAX:
        raise _CryoThrow(f"[Cryo Security] Overflow: integer {op}")
    return v


def _cryo_add(a, b, safe=True):
    if isinstance(a, str) or isinstance(b, str):
        return _cryo_str(a) + _cryo_str(b)
    if _cryo_is_int(a) and _cryo_is_int(b):
        r = a + b
        return _cryo_chk_i64(r, "addition") if safe else ((r + (1 << 63)) & ((1 << 64) - 1)) - (1 << 63)
    return float(a) + float(b)


def _cryo_sub(a, b, safe=True):
    if _cryo_is_int(a) and _cryo_is_int(b):
        r = a - b
        return _cryo_chk_i64(r, "subtraction") if safe else ((r + (1 << 63)) & ((1 << 64) - 1)) - (1 << 63)
    return float(a) - float(b)


def _cryo_mul(a, b, safe=True):
    if _cryo_is_int(a) and _cryo_is_int(b):
        r = a * b
        return _cryo_chk_i64(r, "multiplication") if safe else ((r + (1 << 63)) & ((1 << 64) - 1)) - (1 << 63)
    return float(a) * float(b)


def _cryo_div(a, b, safe=True):
    if _cryo_is_int(a) and _cryo_is_int(b):
        if b == 0:
            raise _CryoThrow("[Cryo Security] DivByZero: integer division")
        if safe and a == _I64_MIN and b == -1:
            raise _CryoThrow("[Cryo Security] Overflow: INT64_MIN / -1")
        q = abs(a) // abs(b)
        return -q if (a < 0) ^ (b < 0) else q
    fa, fb = float(a), float(b)
    if fb == 0.0:
        if fa == 0.0:
            return float('nan')
        return float('inf') if ((fa > 0.0) == (_math.copysign(1.0, fb) > 0.0)) else float('-inf')
    return fa / fb


def _cryo_mod(a, b, safe=True):
    if _cryo_is_int(a) and _cryo_is_int(b):
        if b == 0:
            raise _CryoThrow("[Cryo Security] DivByZero: modulo")
        if a == _I64_MIN and b == -1:
            return 0
        q = abs(a) // abs(b)
        if (a < 0) ^ (b < 0):
            q = -q
        return a - q * b
    fb = float(b)
    if fb == 0.0:
        return float('nan')
    return _math.fmod(float(a), fb)


def _cryo_neg(a, safe=True):
    if _cryo_is_int(a):
        r = -a
        return _cryo_chk_i64(r, "negation") if safe else r
    return -float(a)


def _cryo_eq(a, b):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, (list, dict)) or isinstance(b, (list, dict)):
        return a is b
    return a == b


def _cryo_fmt_float(x):
    if x == 0.0:
        return "-0" if _math.copysign(1.0, x) < 0 else "0"
    if _math.isnan(x):
        return "NaN"
    if _math.isinf(x):
        return "-Inf" if x < 0 else "+Inf"
    return f"{x:.15g}"


def _cryo_str(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return _cryo_fmt_float(v)
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "[" + ", ".join(_cryo_str(x) for x in v) + "]"
    if isinstance(v, dict):
        pairs = sorted(((_cryo_str(k), _cryo_str(val)) for k, val in v.items()), key=lambda p: p[0])
        return "{" + ", ".join(f"{k}: {val}" for k, val in pairs) + "}"
    return str(v)


def _cryo_print(v=None, has_arg=True):
    if not has_arg:
        print(flush=True)
    else:
        print(_cryo_str(v), flush=True)


def _cryo_len(x):
    return len(x)


def _cryo_byte_len(s):
    return len(str(s).encode('utf-8'))


def _cryo_index_get(obj, idx, safe=True):
    if isinstance(obj, dict):
        return obj.get(idx, None)
    if isinstance(obj, str):
        if safe and (idx < 0 or idx >= len(obj)):
            raise _CryoThrow("[Cryo Security] IndexError: string index out of bounds")
        return obj[idx]
    if isinstance(obj, list):
        if safe and (idx < 0 or idx >= len(obj)):
            raise _CryoThrow(f"[Cryo Security] IndexError: index {idx} out of bounds (len={len(obj)})")
        return obj[idx]
    return obj[idx]


def _cryo_index_set(obj, idx, val, safe=True):
    if isinstance(obj, dict):
        obj[idx] = val
        return
    if isinstance(obj, list):
        if safe and (idx < 0 or idx >= len(obj)):
            raise _CryoThrow(f"[Cryo Security] IndexError: index {idx} out of bounds")
        obj[idx] = val
        return
    obj[idx] = val


def _cryo_unwrap(v):
    if v is None:
        raise _CryoThrow("[Cryo Security] unwrap of null value")
    return v


def _cryo_assert_fail(msg):
    raise _CryoThrow(f"[Cryo Assert] {_cryo_str(msg)}")


def _cryo_round(x):
    fx = float(x)
    if fx >= 0.0:
        r = _math.floor(fx + 0.5)
    else:
        r = _math.ceil(fx - 0.5)
    return float(r)


def _cryo_to_int(v):
    if isinstance(v, bool):
        return 1 if v else 0
    if _cryo_is_int(v):
        return v
    if isinstance(v, float):
        return int(v)
    if isinstance(v, str):
        s = v.strip()
        try:
            r = int(s, 10)
        except ValueError:
            _cryo_fatal(f"[Cryo Error] to_int: invalid integer '{v}'")
        if r < _I64_MIN or r > _I64_MAX:
            _cryo_fatal(f"[Cryo Error] to_int: integer out of int64 range '{v}'")
        return r
    _cryo_fatal(f"[Cryo Error] to_int: cannot convert {type(v).__name__}")


def _cryo_to_number(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        try:
            r = float(s)
        except ValueError:
            _cryo_fatal(f"[Cryo Error] to_number: invalid number '{v}'")
        if _math.isinf(r) or _math.isnan(r):
            _cryo_fatal(f"[Cryo Error] to_number: number out of range '{v}'")
        return r
    _cryo_fatal(f"[Cryo Error] to_number: cannot convert {type(v).__name__}")


def _cryo_substr(s, start, n):
    if start < 0:
        start = 0
    if start >= len(s) or n == 0:
        return ""
    if n < 0:
        return s[start:]
    return s[start:start + n]


def _cryo_split(s, sep):
    if sep == "":
        return list(s)
    return s.split(sep)


def _cryo_find(s, sub):
    if sub == "":
        return 0
    return s.find(sub)


def _cryo_replace(s, old, new):
    if old == "":
        return new + new.join(list(s)) + new
    return s.replace(old, new)


def _cryo_pad_start(s, width, fill):
    if not fill:
        return s
    cur = len(s)
    if cur >= width:
        return s
    need = width - cur
    fl = len(fill)
    rep = (need // fl) + 1
    pad = (fill * rep)[:need]
    return pad + s


def _cryo_pad_end(s, width, fill):
    if not fill:
        return s
    cur = len(s)
    if cur >= width:
        return s
    need = width - cur
    fl = len(fill)
    rep = (need // fl) + 1
    pad = (fill * rep)[:need]
    return s + pad


def _cryo_sort(arr):
    return sorted(arr)


def _cryo_slice(x, a, b):
    if a < 0: a = 0
    if b < a: b = a
    if isinstance(x, str):
        return x[a:b]
    return list(x[a:b])


def _cryo_index_of(arr, val):
    for i, item in enumerate(arr):
        if _cryo_eq(item, val):
            return i
    return -1


def _cryo_clamp(x, lo, hi):
    if x < lo: return lo
    if x > hi: return hi
    return x


def _cryo_sign(x):
    if x < 0: return -1
    if x > 0: return 1
    return 0


def _cryo_gcd(a, b):
    return _math.gcd(int(a), int(b))


def _cryo_count(arr, val):
    return sum(1 for item in arr if _cryo_eq(item, val))


def _cryo_sum(arr):
    if not arr:
        return 0
    acc = 0
    is_f = any(isinstance(x, float) for x in arr)
    if is_f:
        return float(sum(float(x) for x in arr))
    for x in arr:
        acc = _cryo_add(acc, x, True)
    return acc


def _cryo_iter(x):
    if isinstance(x, str):
        return list(x)
    return x


# SplitMix64 PRNG matching Pyro VM / Go / Node
_rng_state = 0x9E3779B97F4A7C15


def _cryo_seed(n):
    global _rng_state
    _rng_state = int(n) & 0xFFFFFFFFFFFFFFFF


def _cryo_splitmix64():
    global _rng_state
    _rng_state = (_rng_state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = _rng_state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return z ^ (z >> 31)


def _cryo_random():
    return (_cryo_splitmix64() >> 11) * (1.0 / float(1 << 53))


def _cryo_random_int(lo, hi):
    if hi <= lo:
        return lo
    span = hi - lo + 1
    return lo + (_cryo_splitmix64() % span)


def _cryo_json_norm(v):
    if isinstance(v, dict):
        return {str(k): _cryo_json_norm(v[k]) for k in sorted(v.keys(), key=lambda x: str(x))}
    if isinstance(v, list):
        return [_cryo_json_norm(x) for x in v]
    return v


def _cryo_json_encode(v):
    return _json.dumps(_cryo_json_norm(v), ensure_ascii=False, separators=(',', ':'))


def _cryo_typeof(v):
    if v is None: return "null"
    if isinstance(v, bool): return "bool"
    if isinstance(v, int): return "int"
    if isinstance(v, float): return "number"
    if isinstance(v, str): return "string"
    if isinstance(v, list): return "array"
    if isinstance(v, dict): return "map"
    if callable(v): return "fn"
    return "unknown"

_CRYO_GFX_ID = 0
_CRYO_FBUFS = {}
_CRYO_SURFS = {}

def _cryo_fbuf_new(n):
    global _CRYO_GFX_ID
    sz = max(0, int(n))
    if sz > 16777216:
        raise RuntimeError("[Cryo Security] ResourceLimit: fbuf_new exceeds max elements (16777216)")
    _CRYO_GFX_ID += 1
    _CRYO_FBUFS[_CRYO_GFX_ID] = [0.0] * sz
    return _CRYO_GFX_ID

def _cryo_fbuf_get(h, i):
    b = _CRYO_FBUFS.get(int(h))
    ix = int(i)
    return b[ix] if (b is not None and 0 <= ix < len(b)) else 0.0

def _cryo_fbuf_set(h, i, v):
    b = _CRYO_FBUFS.get(int(h))
    ix = int(i)
    if b is not None and 0 <= ix < len(b): b[ix] = float(v)

def _cryo_fbuf_len(h):
    b = _CRYO_FBUFS.get(int(h))
    return len(b) if b is not None else 0

def _cryo_fbuf_free(h):
    _CRYO_FBUFS.pop(int(h), None)

def _cryo_blend_argb(dst, src):
    src &= 0xFFFFFFFF
    sa = (src >> 24) & 0xFF
    if sa == 255: return src
    if sa == 0: return dst
    inv = 255 - sa
    sr, sg, sb = (src >> 16) & 0xFF, (src >> 8) & 0xFF, src & 0xFF
    dr, dg, db, da = (dst >> 16) & 0xFF, (dst >> 8) & 0xFF, dst & 0xFF, (dst >> 24) & 0xFF
    orr = (sr * sa + dr * inv + 127) // 255
    og = (sg * sa + dg * inv + 127) // 255
    ob = (sb * sa + db * inv + 127) // 255
    oa = min(255, sa + (da * inv + 127) // 255)
    return (oa << 24) | (orr << 16) | (og << 8) | ob

def _cryo_surf_new(w, h):
    global _CRYO_GFX_ID
    w, h = max(1, int(w)), max(1, int(h))
    if w > 8192 or h > 8192 or w * h > 16777216:
        raise RuntimeError("[Cryo Security] ResourceLimit: surf_new exceeds safe limit (8192x8192 / 16777216 px)")
    _CRYO_GFX_ID += 1
    _CRYO_SURFS[_CRYO_GFX_ID] = [w, h, [0] * (w * h), [float('inf')] * (w * h)]
    return _CRYO_GFX_ID

def _cryo_surf_clear(h, col):
    s = _CRYO_SURFS.get(int(h))
    if not s: return
    n = s[0] * s[1]
    s[2] = [int(col) & 0xFFFFFFFF] * n
    s[3] = [float('inf')] * n

def _cryo_surf_set(h, x, y, col):
    s = _CRYO_SURFS.get(int(h))
    if not s: return
    xi, yi = int(x), int(y)
    if 0 <= xi < s[0] and 0 <= yi < s[1]:
        idx = yi * s[0] + xi
        s[2][idx] = _cryo_blend_argb(s[2][idx], int(col))

def _cryo_surf_get(h, x, y):
    s = _CRYO_SURFS.get(int(h))
    if not s: return 0
    xi, yi = int(x), int(y)
    return s[2][yi * s[0] + xi] if (0 <= xi < s[0] and 0 <= yi < s[1]) else 0

def _cryo_surf_rect(h, x, y, rw, rh, col):
    s = _CRYO_SURFS.get(int(h))
    if not s or rw <= 0 or rh <= 0: return
    w, hh, pix = s[0], s[1], s[2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(w, int(x) + int(rw)), min(hh, int(y) + int(rh))
    c = int(col) & 0xFFFFFFFF
    for py in range(y0, y1):
        b = py * w
        for px in range(x0, x1):
            pix[b + px] = _cryo_blend_argb(pix[b + px], c)

def _cryo_surf_line(h, x0, y0, x1, y1, col):
    s = _CRYO_SURFS.get(int(h))
    if not s: return
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx - dy
    c = int(col) & 0xFFFFFFFF
    while True:
        if 0 <= x0 < s[0] and 0 <= y0 < s[1]:
            idx = y0 * s[0] + x0
            s[2][idx] = _cryo_blend_argb(s[2][idx], c)
        if x0 == x1 and y0 == y1: break
        e2 = err * 2
        if e2 > -dy: err -= dy; x0 += sx
        if e2 < dx: err += dx; y0 += sy

def _cryo_surf_circle(h, cx, cy, r, col):
    s = _CRYO_SURFS.get(int(h))
    if not s or r < 0: return
    cx, cy, r = int(cx), int(cy), int(r)
    c = int(col) & 0xFFFFFFFF
    for py in range(max(0, cy - r), min(s[1], cy + r + 1)):
        dy = py - cy
        rem = r * r - dy * dy
        if rem < 0: continue
        sp = int(_math.sqrt(rem))
        b = py * s[0]
        for px in range(max(0, cx - sp), min(s[0], cx + sp + 1)):
            s[2][b + px] = _cryo_blend_argb(s[2][b + px], c)

def _cryo_surf_tri(h, coords, col):
    s = _CRYO_SURFS.get(int(h))
    if not s or not coords or len(coords) < 6: return
    c = int(col) & 0xFFFFFFFF
    if (c >> 24) & 0xFF == 0: return
    use_z = len(coords) >= 9
    if use_z:
        x0, y0, z0, x1, y1, z1, x2, y2, z2 = [float(coords[i]) for i in range(9)]
    else:
        x0, y0, x1, y1, x2, y2 = [float(coords[i]) for i in range(6)]
        z0 = z1 = z2 = 0.0
    area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
    if area == 0: return
    if area < 0:
        x1, x2 = x2, x1; y1, y2 = y2, y1; z1, z2 = z2, z1; area = -area
    inv_a = 1.0 / area
    w, hh, pix, zbuf = s[0], s[1], s[2], s[3]
    min_x = max(0, int(_math.floor(min(x0, x1, x2))))
    max_x = min(w - 1, int(_math.ceil(max(x0, x1, x2))))
    min_y = max(0, int(_math.floor(min(y0, y1, y2))))
    max_y = min(hh - 1, int(_math.ceil(max(y0, y1, y2))))
    for py in range(min_y, max_y + 1):
        fy = py + 0.5; b = py * w
        for px in range(min_x, max_x + 1):
            fx = px + 0.5
            w0 = (x2 - x1) * (fy - y1) - (y2 - y1) * (fx - x1)
            w1 = (x0 - x2) * (fy - y2) - (y0 - y2) * (fx - x2)
            w2 = (x1 - x0) * (fy - y0) - (y1 - y0) * (fx - x0)
            if w0 >= 0 and w1 >= 0 and w2 >= 0:
                idx = b + px
                if use_z:
                    z = (w0 * z0 + w1 * z1 + w2 * z2) * inv_a
                    if z >= zbuf[idx]: continue
                    zbuf[idx] = z
                pix[idx] = _cryo_blend_argb(pix[idx], c)

def _cryo_surf_blit(dst_h, src_h, dx, dy):
    dst, src = _CRYO_SURFS.get(int(dst_h)), _CRYO_SURFS.get(int(src_h))
    if not dst or not src: return
    dw, dh, dpix = dst[0], dst[1], dst[2]
    sw, sh, spix = src[0], src[1], src[2]
    dx0, dy0 = int(dx), int(dy)
    for r in range(sh):
        ty = dy0 + r
        if ty < 0 or ty >= dh: continue
        for c in range(sw):
            tx = dx0 + c
            if tx < 0 or tx >= dw: continue
            px = spix[r * sw + c]
            if (px >> 24) & 0xFF:
                dpix[ty * dw + tx] = _cryo_blend_argb(dpix[ty * dw + tx], px)

def _cryo_surf_save_bmp(h, path):
    _cryo_sandbox_guard("surf_save_bmp()")
    s = _CRYO_SURFS.get(int(h))
    if not s: return False
    import struct as _st
    w, hh, pix = s[0], s[1], s[2]
    stride = (w * 3 + 3) & ~3
    img_sz = stride * hh
    buf = bytearray(54 + img_sz)
    buf[0:2] = b'BM'
    _st.pack_into('<IHHI', buf, 2, 54 + img_sz, 0, 0, 54)
    _st.pack_into('<IIIHHII', buf, 14, 40, w, hh, 1, 24, 0, img_sz)
    for y in range(hh):
        sr = (hh - 1 - y) * w
        dof = 54 + y * stride
        for x in range(w):
            c = pix[sr + x]
            buf[dof + x * 3] = c & 0xFF
            buf[dof + x * 3 + 1] = (c >> 8) & 0xFF
            buf[dof + x * 3 + 2] = (c >> 16) & 0xFF
    try:
        with open(str(path), 'wb') as _f:
            _f.write(buf)
        return True
    except OSError:
        return False

def _cryo_surf_free(h):
    _CRYO_SURFS.pop(int(h), None)


def _cryo_json_check(val, spec, type_name, structs, field_ctx=None):
    is_opt = spec.endswith('?')
    base = spec[:-1] if is_opt else spec
    if val is None:
        if is_opt:
            return None
        if field_ctx:
            raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
        raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
    if base == 'any':
        return val
    if base == 'int':
        if not _cryo_is_int(val):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        return val
    if base == 'number':
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        return float(val)
    if base == 'string':
        if not isinstance(val, str):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        return val
    if base == 'bool':
        if not isinstance(val, bool):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        return val
    if base.endswith('[]'):
        if not isinstance(val, list):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        et = base[:-2]
        for i, x in enumerate(val):
            val[i] = _cryo_json_check(x, et, et, structs)
        return val
    if base.startswith('map<') and base.endswith('>'):
        if not isinstance(val, dict):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        vt = base[4:-1].split(',', 1)[-1].strip()
        # `as map<string,string>` is how a mixed object is read (a request
        # body), so a scalar of another type stays what it is. Only a number
        # written without a fraction is made one.
        for k, x in val.items():
            if vt.rstrip('?') == 'number':
                if isinstance(x, int) and not isinstance(x, bool):
                    val[k] = float(x)
            elif vt.rstrip('?') not in ('int', 'string', 'bool'):
                val[k] = _cryo_json_check(x, vt, vt, structs)
        return val
    if base in structs:
        if not isinstance(val, dict):
            if field_ctx:
                raise _CryoThrow(f"[Cryo JSON] invalid field '{field_ctx[0]}' for type '{field_ctx[1]}': expected {spec}")
            raise _CryoThrow(f"[Cryo JSON] invalid value for type '{type_name}'")
        for fname, ftype in structs[base]:
            if fname not in val:
                if ftype.endswith('?'):
                    val[fname] = None
                else:
                    raise _CryoThrow(f"[Cryo JSON] missing required field '{fname}' for type '{base}'")
            else:
                val[fname] = _cryo_json_check(val[fname], ftype, ftype, structs, field_ctx=(fname, base))
        return val
    return val


def _cryo_json_decode_validated(s, target_type, structs):
    try:
        val = _json.loads(s)
    except Exception:
        raise _CryoThrow("[Cryo JSON] invalid JSON")
    return _cryo_json_check(val, target_type, target_type, structs)


def _cryo_json_decode(s):
    try:
        return _json.loads(s)
    except Exception as e:
        _cryo_fatal(f"[Cryo Error] json_decode: {e}")


def _cryo_read_file(p):
    _cryo_sandbox_guard("read_file()")
    try:
        with open(p, 'r', encoding='utf-8') as f:
            return f.read()
    except OSError:
        return ""


def _cryo_write_file(p, text):
    _cryo_sandbox_guard("write_file()")
    try:
        with open(p, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        return True
    except OSError:
        return False


def _cryo_append_file(p, text):
    _cryo_sandbox_guard("append_file()")
    try:
        with open(p, 'a', encoding='utf-8', newline='') as f:
            f.write(text)
        return True
    except OSError:
        return False


def _cryo_write_file_atomic(p, text):
    _cryo_sandbox_guard("write_file()")
    try:
        d = _os.path.dirname(_os.path.abspath(p)) or '.'
        fd, tmp = _tempfile.mkstemp(dir=d, prefix='.cryo_tmp_')
        try:
            with _os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
                f.write(text)
            _os.replace(tmp, p)
        except Exception:
            try:
                _os.unlink(tmp)
            except OSError:
                pass
            raise
        return True
    except OSError:
        return False


def _cryo_write_bytes(p, arr):
    _cryo_sandbox_guard("write_file()")
    try:
        with open(p, 'wb') as f:
            f.write(bytes(int(b) & 0xFF for b in arr))
        return True
    except OSError:
        return False


def _cryo_read_bytes(p):
    _cryo_sandbox_guard("read_bytes()")
    try:
        with open(p, 'rb') as f:
            return list(f.read())
    except OSError:
        return []


def _cryo_polyglot_exec(lang, code, input_json):
    _cryo_sandbox_guard("polyglot_exec()")
    import shutil as _shutil
    t0 = _time.monotonic()
    ll = str(lang).strip().lower()
    is_win = (_os.name == 'nt')
    ext_map = {
        'python': '.py', 'py': '.py',
        'node': '.js', 'js': '.js', 'javascript': '.js',
        'go': '.go',
        'shell': '.ps1' if is_win else '.sh',
        'sh': '.ps1' if is_win else '.sh',
        'powershell': '.ps1', 'bash': '.sh',
    }
    ext = ext_map.get(ll)
    if not ext:
        return {'ok': False, 'exit_code': 1, 'stdout': '', 'stderr': f'unsupported polyglot language: {lang}', 'duration_ms': int((_time.monotonic() - t0) * 1000)}
    fd, tmp = _tempfile.mkstemp(prefix='cryo_pg_', suffix=ext)
    try:
        with _os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(str(code))
        if ext == '.py':
            cmd = [_sys.executable, tmp]
        elif ext == '.js':
            cmd = ['node', tmp]
        elif ext == '.go':
            cmd = ['go', 'run', tmp]
        else:
            cmd = ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', tmp] if is_win else ['sh', tmp]
        env = dict(_os.environ)
        env['CRYO_INPUT'] = str(input_json)
        env['PYTHONIOENCODING'] = 'utf-8'
        r = _subprocess.run(cmd, input=str(input_json), capture_output=True, text=True, errors='replace', env=env)
        return {'ok': r.returncode == 0, 'exit_code': int(r.returncode), 'stdout': r.stdout or '', 'stderr': r.stderr or '', 'duration_ms': int((_time.monotonic() - t0) * 1000)}
    except Exception as e:
        return {'ok': False, 'exit_code': 1, 'stdout': '', 'stderr': str(e), 'duration_ms': int((_time.monotonic() - t0) * 1000)}
    finally:
        try:
            _os.unlink(tmp)
        except OSError:
            pass


def _cryo_list_dir(p):
    _cryo_sandbox_guard("list_dir()")
    try:
        return sorted(_os.listdir(p), key=lambda s: s.encode('utf-8'))
    except OSError:
        return []


def _cryo_make_dir(p):
    _cryo_sandbox_guard("make_dir()")
    try:
        _os.makedirs(p, exist_ok=True)
        return True
    except OSError:
        return False


def _cryo_delete_file(p):
    _cryo_sandbox_guard("delete_file()")
    try:
        _os.remove(p)
        return True
    except OSError:
        return False


def _cryo_file_size(p):
    try:
        return _os.path.getsize(p)
    except OSError:
        return -1


def _cryo_env(name):
    _cryo_sandbox_guard("env()")
    return _os.environ.get(name, "")


def _cryo_exec(cmd, op="exec()"):
    _cryo_sandbox_guard(op)
    try:
        r = _subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding='utf-8', errors='replace')
        return r.stdout
    except Exception:
        return ""


def _cryo_http_get(url):
    _cryo_sandbox_guard("http_get()")
    try:
        with _ureq.urlopen(url, timeout=15) as resp:
            return resp.read().decode('utf-8', errors='replace')
    except Exception:
        return ""


def _cryo_http_post(url, body):
    _cryo_sandbox_guard("http_post()")
    try:
        req = _ureq.Request(url, data=body.encode('utf-8'), method='POST')
        with _ureq.urlopen(req, timeout=15) as resp:
            return resp.read().decode('utf-8', errors='replace')
    except Exception:
        return ""


def _cryo_url_decode(s):
    res = bytearray()
    b = s.encode('utf-8')
    i = 0
    while i < len(b):
        ch = b[i]
        if ch == 43:  # '+'
            res.append(32)
            i += 1
        elif ch == 37 and i + 2 < len(b):
            hx = b[i + 1:i + 3]
            try:
                res.append(int(hx, 16))
                i += 3
                continue
            except ValueError:
                pass
            res.append(ch)
            i += 1
        else:
            res.append(ch)
            i += 1
    return res.decode('utf-8', errors='replace')


def _cryo_url_encode(s):
    return _uparse.quote(s, safe='-_.~')


def _cryo_sha256(s):
    return _hashlib.sha256(s.encode('utf-8')).hexdigest()


def _cryo_hmac_sha256(key, msg):
    return _hmac.new(key.encode('utf-8'), msg.encode('utf-8'), _hashlib.sha256).hexdigest()


def _cryo_random_token(n):
    n = int(n)
    if n <= 0:
        return ""
    return _secrets.token_hex(n)


import base64 as _base64


def _cryo_sha512(s):
    return _hashlib.sha512(s.encode('utf-8')).hexdigest()


def _cryo_pbkdf2_sha256(pw, salt, iters, dk_len):
    it, dk = int(iters), int(dk_len)
    if it < 1 or it > 1000000 or dk < 1 or dk > 64:
        raise _CryoThrow("[Cryo Crypto] pbkdf2_sha256: invalid parameters (iterations 1..1000000, dk_len 1..64)")
    return _hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt.encode('utf-8'), it, dk).hex()


# Pure-Python stdlib FIPS 197 AES-256 + NIST SP 800-38D GCM (zero pip dependencies)
_AES_SBOX = (
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
)
_AES_RCON = (0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80)


def _aes256_expand_key(key):
    w = [list(key[i:i+4]) for i in range(0, 32, 4)]
    for i in range(8, 60):
        t = list(w[i - 1])
        if i % 8 == 0:
            t = [_AES_SBOX[t[1]] ^ _AES_RCON[i // 8 - 1], _AES_SBOX[t[2]], _AES_SBOX[t[3]], _AES_SBOX[t[0]]]
        elif i % 8 == 4:
            t = [_AES_SBOX[b] for b in t]
        w.append([w[i - 8][j] ^ t[j] for j in range(4)])
    return [bytes(sum(w[r*4:(r+1)*4], [])) for r in range(15)]


def _aes256_enc_block(blk, rks):
    s = [blk[i] ^ rks[0][i] for i in range(16)]
    for rnd in range(1, 15):
        s = [_AES_SBOX[b] for b in s]
        s = [s[0],s[5],s[10],s[15], s[4],s[9],s[14],s[3], s[8],s[13],s[2],s[7], s[12],s[1],s[6],s[11]]
        if rnd < 14:
            ns = [0] * 16
            for c in range(4):
                a0, a1, a2, a3 = s[4*c], s[4*c+1], s[4*c+2], s[4*c+3]
                x0 = ((a0 << 1) ^ (0x1b if a0 & 0x80 else 0)) & 0xff
                x1 = ((a1 << 1) ^ (0x1b if a1 & 0x80 else 0)) & 0xff
                x2 = ((a2 << 1) ^ (0x1b if a2 & 0x80 else 0)) & 0xff
                x3 = ((a3 << 1) ^ (0x1b if a3 & 0x80 else 0)) & 0xff
                ns[4*c]   = x0 ^ (x1 ^ a1) ^ a2 ^ a3
                ns[4*c+1] = a0 ^ x1 ^ (x2 ^ a2) ^ a3
                ns[4*c+2] = a0 ^ a1 ^ x2 ^ (x3 ^ a3)
                ns[4*c+3] = (x0 ^ a0) ^ a1 ^ a2 ^ x3
            s = ns
        rk = rks[rnd]
        s = [s[i] ^ rk[i] for i in range(16)]
    return bytes(s)


def _gcm_mul(x, y):
    z = 0
    v = y
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= v
        lsb = v & 1
        v >>= 1
        if lsb:
            v ^= 0xE1000000000000000000000000000000
    return z


def _gcm_ghash(h_int, aad, ct):
    y = 0
    for data in (aad, ct):
        for i in range(0, len(data), 16):
            blk = data[i:i+16]
            if len(blk) < 16:
                blk = blk + b'\x00' * (16 - len(blk))
            y = _gcm_mul(y ^ int.from_bytes(blk, 'big'), h_int)
    lens = ((len(aad) * 8) << 64) | (len(ct) * 8)
    y = _gcm_mul(y ^ lens, h_int)
    return y.to_bytes(16, 'big')


def _gcm_ctr(rks, j0, data):
    out = bytearray()
    ctr = int.from_bytes(j0[12:], 'big')
    prefix = j0[:12]
    for i in range(0, len(data), 16):
        ctr = (ctr + 1) & 0xffffffff
        ks = _aes256_enc_block(prefix + ctr.to_bytes(4, 'big'), rks)
        chunk = data[i:i+16]
        out.extend(chunk[j] ^ ks[j] for j in range(len(chunk)))
    return bytes(out)


def _cryo_aes_gcm_encrypt(key_hex, pt, aad):
    try:
        key = bytes.fromhex(key_hex.strip())
    except Exception:
        raise _CryoThrow("[Cryo Crypto] aes_gcm: key must be 64 hex chars (32 bytes)")
    if len(key) != 32:
        raise _CryoThrow("[Cryo Crypto] aes_gcm: key must be 64 hex chars (32 bytes)")
    ptb = pt.encode('utf-8')
    if len(ptb) > 33554432:
        raise _CryoThrow("[Cryo Security] ResourceLimit: aes_gcm_encrypt exceeds max plaintext (32MB)")
    aadb = aad.encode('utf-8')
    nonce = _secrets.token_bytes(12)
    rks = _aes256_expand_key(key)
    h_int = int.from_bytes(_aes256_enc_block(b'\x00' * 16, rks), 'big')
    j0 = nonce + b'\x00\x00\x00\x01'
    ct = _gcm_ctr(rks, j0, ptb)
    s_blk = _gcm_ghash(h_int, aadb, ct)
    e_j0 = _aes256_enc_block(j0, rks)
    tag = bytes(s_blk[i] ^ e_j0[i] for i in range(16))
    return f"v1:{nonce.hex()}:{ct.hex()}:{tag.hex()}"


def _cryo_aes_gcm_decrypt(key_hex, ct_str, aad):
    try:
        key = bytes.fromhex(key_hex.strip())
    except Exception:
        raise _CryoThrow("[Cryo Crypto] aes_gcm: key must be 64 hex chars (32 bytes)")
    if len(key) != 32:
        raise _CryoThrow("[Cryo Crypto] aes_gcm: key must be 64 hex chars (32 bytes)")
    parts = ct_str.strip().split(':')
    if len(parts) != 4 or parts[0] != 'v1':
        raise _CryoThrow("[Cryo Crypto] aes_gcm_decrypt: authentication failed")
    try:
        nonce = bytes.fromhex(parts[1])
        ct = bytes.fromhex(parts[2])
        tag = bytes.fromhex(parts[3])
    except Exception:
        raise _CryoThrow("[Cryo Crypto] aes_gcm_decrypt: authentication failed")
    if len(nonce) != 12 or len(tag) != 16:
        raise _CryoThrow("[Cryo Crypto] aes_gcm_decrypt: authentication failed")
    aadb = aad.encode('utf-8')
    rks = _aes256_expand_key(key)
    h_int = int.from_bytes(_aes256_enc_block(b'\x00' * 16, rks), 'big')
    j0 = nonce + b'\x00\x00\x00\x01'
    s_blk = _gcm_ghash(h_int, aadb, ct)
    e_j0 = _aes256_enc_block(j0, rks)
    exp_tag = bytes(s_blk[i] ^ e_j0[i] for i in range(16))
    if not _hmac.compare_digest(tag, exp_tag):
        raise _CryoThrow("[Cryo Crypto] aes_gcm_decrypt: authentication failed")
    pt = _gcm_ctr(rks, j0, ct)
    return pt.decode('utf-8')


def _cryo_base64url_encode(s):
    return _base64.urlsafe_b64encode(s.encode('utf-8')).rstrip(b'=').decode('ascii')


def _cryo_base64url_decode(s):
    raw = s.strip().rstrip('=')
    if len(raw) % 4 == 1 or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_' for c in raw):
        raise _CryoThrow("[Cryo Crypto] base64url_decode: invalid base64url")
    pad = '=' * ((4 - len(raw) % 4) % 4)
    try:
        return _base64.urlsafe_b64decode((raw + pad).encode('ascii')).decode('utf-8')
    except Exception:
        raise _CryoThrow("[Cryo Crypto] base64url_decode: invalid base64url")
'''


def _breaks_out(n: Switch) -> bool:
    """Whether a `break` in `n` leaves `n` itself, not a loop or switch inside."""
    todo = [s for c in n.cases for s in c.body] + list(n.default_body or [])
    while todo:
        s = todo.pop()
        if isinstance(s, Break):
            return True
        if isinstance(s, (*LOOPS, Switch, Lambda)):
            continue
        for f in ('then_body', 'else_body', 'body', 'try_body', 'catch_body', 'finally_body'):
            todo += getattr(s, f, None) or []
        if isinstance(s, MatchStatement):
            todo += [x for c in s.cases for x in c.body]
    return False


class CodeGenPython:
    _sw_flags: List[str] = []     # `continue` flags of the switches being run as loops
    _loops = 0                    # loops open in the current function
    def __init__(self, safe: bool = True, sandbox: bool = False):
        self.safe = safe
        self.sandbox = sandbox
        self._safe_stack: List[bool] = [safe]
        self._indent = 0
        self._out: List[str] = []
        self._lifted: List[str] = []
        self._tmp = 0
        self._plain_enums: Dict[str, Dict[str, int]] = {}
        self._plain_members: Dict[str, int] = {}
        self._data_enums: Set[str] = set()
        self._zero_arg_enums: Set[str] = set()
        self._member_enum: Dict[str, str] = {}      # member, both spellings -> enum
        self._user_fns: Set[str] = set()
        self._module_vars: Set[str] = set()
        self._in_fn = False
        self._fn_locals: Set[str] = set()
        self._in_try_fn = False
        self._cur_fn_ret: Optional[str] = None
        self._var_types: Dict[str, str] = {}
        self._struct_field_types: Dict[str, List[Tuple[str, str]]] = {}

    @property
    def _safe_mode(self) -> bool:
        return self._safe_stack[-1]

    def _fresh(self, prefix: str = '_ct') -> str:
        self._tmp += 1
        return f"{prefix}_{self._tmp}"

    def _emit(self, line: str = ''):
        if line:
            self._out.append('    ' * self._indent + line)
        else:
            self._out.append('')

    def _err(self, msg: str):
        raise CodeGenPythonError(msg)

    def _zero(self, t: Optional[str]) -> str:
        if not t or t.endswith('?'):
            return 'None'
        if t == 'int': return '0'
        if t == 'number': return '0.0'
        if t == 'string': return '""'
        if t == 'bool': return 'False'
        if t.endswith('[]'): return '[]'
        if t.startswith('map<'): return '{}'
        return 'None'

    def generate(self, program: Program) -> str:
        separate(program)       # Python has no block scope
        prelude = _RUNTIME_PRELUDE.replace('__SANDBOX__', 'True' if self.sandbox else 'False')

        # Pass 1: collect functions, enums, module-level vars
        for st in program.statements:
            if isinstance(st, FunctionDecl):
                self._user_fns.add(st.name)
            elif isinstance(st, StructDecl):
                self._struct_field_types[st.name] = [(f.name, f.field_type) for f in st.fields]
            elif isinstance(st, EnumDecl):
                has_data = any(m.fields for m in st.members)
                for m in st.members:
                    self._member_enum[m.name] = self._member_enum[f"{st.name}_{m.name}"] = st.name
                if has_data:
                    self._data_enums.add(st.name)
                    for m in st.members:
                        if not m.fields:
                            self._zero_arg_enums.add(m.name)
                            self._zero_arg_enums.add(f"{st.name}_{m.name}")
                else:
                    self._plain_enums[st.name] = {m.name: i for i, m in enumerate(st.members)}
                    for i, m in enumerate(st.members):
                        self._plain_members[m.name] = i
                        self._plain_members[f"{st.name}_{m.name}"] = i
            elif isinstance(st, (VarDecl, ConstDecl)):
                self._module_vars.add(st.name)
                self._var_types[st.name] = st.var_type
            elif isinstance(st, SkillDecl):
                self._err("`skill` declarations are not supported in the Python backend; use --backend go.")
            elif isinstance(st, PermissionsDecl):
                pass  # declarative policy metadata

        # Emit enum constants & variant constructors
        for st in program.statements:
            if isinstance(st, EnumDecl):
                if any(m.fields for m in st.members):
                    for m in st.members:
                        pnames = [f"_v{i}" for i in range(len(m.fields))]
                        body = '{' + ', '.join([f'"tag": "{m.name}"'] + [f'"val{i}": _v{i}' for i in range(len(m.fields))]) + '}'
                        self._emit(f"def {pyid(st.name + '_' + m.name)}({', '.join(pnames)}):")
                        self._emit(f"    return {body}")
                        self._emit(f"{pyid(m.name)} = {pyid(st.name + '_' + m.name)}")
                    self._emit()
                else:
                    for i, m in enumerate(st.members):
                        self._emit(f"{pyid(st.name + '_' + m.name)} = {i}")
                        self._emit(f"{pyid(m.name)} = {i}")
                    self._emit()

        # Pre-declare module variables at module scope so functions can mutate them
        for st in program.statements:
            if isinstance(st, (VarDecl, ConstDecl)):
                self._emit(f"{pyid(st.name)} = {self._zero(st.var_type)}")

        # Emit user functions
        for st in program.statements:
            if isinstance(st, FunctionDecl):
                self._gen_fn(st)

        # Emit top-level statements inside _cryo_main()
        top_stmts = [st for st in program.statements
                     if not isinstance(st, (FunctionDecl, StructDecl, EnumDecl,
                                            Import, ModuleImport, Library,
                                            PermissionsDecl))]
        self._emit("def _cryo_main():")
        self._indent += 1
        if self._module_vars:
            gnames = ', '.join(sorted(pyid(v) for v in self._module_vars))
            self._emit(f"global {gnames}")
        if not top_stmts:
            self._emit("pass")
        else:
            for st in top_stmts:
                self._gen_stmt(st)
        self._indent -= 1
        self._emit()
        self._emit("if __name__ == '__main__':")
        self._emit("    try:")
        self._emit("        _cryo_main()")
        self._emit("    except _CryoThrow as _e:")
        self._emit("        _cryo_fatal(f'[Cryo Uncaught] {_e.value if isinstance(_e.value, str) else _cryo_str(_e.value)}')")

        lifted_src = '\n'.join(self._lifted) + ('\n\n' if self._lifted else '')
        return prelude + '\n' + lifted_src + '\n'.join(self._out) + '\n'

    def _gen_fn(self, fn: FunctionDecl):
        if fn.is_tool:
            self._err("`tool fn` declarations are part of the LLM class and are not supported in the Python backend; use --backend go.")
        params = ', '.join(pyid(pn) for _pt, pn in fn.params)
        self._emit(f"def {pyid(fn.name)}({params}):")
        self._indent += 1
        prev_in_fn = self._in_fn
        prev_locals = self._fn_locals
        prev_ret = self._cur_fn_ret
        self._in_fn = True
        self._fn_locals = {pn for _pt, pn in fn.params}
        self._cur_fn_ret = fn.return_type
        # Collect locals declared inside fn so we don't `global` shadowed names
        local_decls = self._collect_local_decls(fn.body)
        self._fn_locals |= local_decls
        globals_needed = sorted(pyid(v) for v in (self._module_vars - self._fn_locals))
        if globals_needed:
            self._emit(f"global {', '.join(globals_needed)}")
        if not fn.body:
            self._emit("pass")
        else:
            for s in fn.body:
                self._gen_stmt(s)
        self._in_fn = prev_in_fn
        self._fn_locals = prev_locals
        self._cur_fn_ret = prev_ret
        self._indent -= 1
        self._emit()

    def _collect_local_decls(self, stmts: List[Node]) -> Set[str]:
        out: Set[str] = set()
        for s in stmts:
            if isinstance(s, (VarDecl, ConstDecl)):
                out.add(s.name)
            elif isinstance(s, ForEach):
                out.add(s.var_name)
                out |= self._collect_local_decls(s.body)
            elif isinstance(s, If):
                out |= self._collect_local_decls(s.then_body)
                if s.else_body:
                    out |= self._collect_local_decls(s.else_body)
            elif isinstance(s, (While, DoWhile, Block, SafetyBlock)):
                out |= self._collect_local_decls(s.body)
            elif isinstance(s, For):
                if isinstance(s.init, VarDecl):
                    out.add(s.init.name)
                out |= self._collect_local_decls(s.body)
            elif isinstance(s, TryCatch):
                out |= self._collect_local_decls(s.try_body)
                if s.catch_name:
                    out.add(s.catch_name)
                if s.catch_body:
                    out |= self._collect_local_decls(s.catch_body)
                if s.finally_body:
                    out |= self._collect_local_decls(s.finally_body)
            elif isinstance(s, Switch):
                for c in s.cases:
                    out |= self._collect_local_decls(c.body)
                if s.default_body:
                    out |= self._collect_local_decls(s.default_body)
            elif isinstance(s, MatchStatement):
                for c in s.cases:
                    out.update(c.pattern_vars)
                    out |= self._collect_local_decls(c.body)
        return out

    def _emit_try_unwrap(self, expr: TryExpr) -> str:
        """Lower `expr?` (Result or Optional) with early return on Err/null."""
        t = self._fresh('_try')
        self._emit(f"{t} = {self._expr(expr.operand)}")
        ret_t = self._cur_fn_ret or ''
        if ret_t.endswith('?'):
            self._emit(f"if {t} is None:")
            self._emit("    return None")
            return t
        self._emit(f"if {t} is None:")
        self._emit("    return None")
        self._emit(f"if isinstance({t}, dict) and 'tag' in {t}:")
        self._emit(f"    if {t}['tag'] == 'Err':")
        self._emit(f"        return {t}")
        self._emit(f"    {t} = {t}.get('val0')")
        return t

    def _gen_stmt(self, n: Node):
        if isinstance(n, LOOPS):
            flags, self._sw_flags = self._sw_flags, []
            self._loops += 1
            self._gen_stmt_one(n)
            self._loops -= 1
            self._sw_flags = flags
        else:
            self._gen_stmt_one(n)

    def _gen_stmt_one(self, n: Node, wrapped: bool = False):
        if isinstance(n, (StructDecl, EnumDecl, Import, ModuleImport, Library, PermissionsDecl)):
            return
        if isinstance(n, VarDecl):
            self._var_types[n.name] = n.var_type
            if isinstance(n.value, TryExpr):
                v = self._emit_try_unwrap(n.value)
            elif n.value is None:
                v = self._zero(n.var_type)
            else:
                v = self._expr(n.value)
            self._emit(f"{pyid(n.name)} = {v}")
            return
        if isinstance(n, ConstDecl):
            self._var_types[n.name] = n.var_type
            self._emit(f"{pyid(n.name)} = {self._expr(n.value)}")
            return
        if isinstance(n, Assignment):
            if isinstance(n.value, TryExpr):
                v = self._emit_try_unwrap(n.value)
            else:
                v = self._expr(n.value)
            self._emit(f"{pyid(n.name)} = {v}")
            return
        if isinstance(n, CompoundAssignment):
            op_key = n.op[:-1] if n.op.endswith('=') else n.op
            fn = {'+': '_cryo_add', '-': '_cryo_sub', '*': '_cryo_mul',
                  '/': '_cryo_div', '%': '_cryo_mod'}[op_key]
            sflag = 'True' if self._safe_mode else 'False'
            self._emit(f"{pyid(n.name)} = {fn}({pyid(n.name)}, {self._expr(n.value)}, {sflag})")
            return
        if isinstance(n, Increment):
            fn = '_cryo_add' if n.op == '++' else '_cryo_sub'
            sflag = 'True' if self._safe_mode else 'False'
            self._emit(f"{pyid(n.name)} = {fn}({pyid(n.name)}, 1, {sflag})")
            return
        if isinstance(n, IndexAssignment):
            sflag = 'True' if self._safe_mode else 'False'
            self._emit(f"_cryo_index_set({self._expr(n.obj)}, {self._expr(n.index)}, {self._expr(n.value)}, {sflag})")
            return
        if isinstance(n, FieldAssignment):
            sflag = 'True' if self._safe_mode else 'False'
            self._emit(f"_cryo_index_set({self._expr(n.obj)}, {json.dumps(n.field)}, {self._expr(n.value)}, {sflag})")
            return
        if isinstance(n, Return):
            if n.value is None:
                self._emit("return None")
            elif isinstance(n.value, TryExpr):
                v = self._emit_try_unwrap(n.value)
                self._emit(f"return {v}")
            else:
                self._emit(f"return {self._expr(n.value)}")
            return
        if isinstance(n, If):
            self._emit(f"if {self._expr(n.condition)}:")
            self._indent += 1
            if not n.then_body:
                self._emit("pass")
            else:
                for s in n.then_body:
                    self._gen_stmt(s)
            self._indent -= 1
            if n.else_body:
                self._emit("else:")
                self._indent += 1
                for s in n.else_body:
                    self._gen_stmt(s)
                self._indent -= 1
            return
        if isinstance(n, While):
            self._emit(f"while {self._expr(n.condition)}:")
            self._indent += 1
            if not n.body:
                self._emit("pass")
            else:
                for s in n.body:
                    self._gen_stmt(s)
            self._indent -= 1
            return
        if isinstance(n, DoWhile):
            self._emit("while True:")
            self._indent += 1
            for s in n.body:
                self._gen_stmt(s)
            self._emit(f"if not ({self._expr(n.condition)}):")
            self._emit("    break")
            self._indent -= 1
            return
        if isinstance(n, For):
            if n.init is not None:
                self._gen_stmt(n.init)
            cond = self._expr(n.condition) if n.condition is not None else "True"
            if n.update is not None:
                # Preserve `continue` running the update expression!
                first = self._fresh('_for_first')
                self._emit(f"{first} = True")
                self._emit("while True:")
                self._indent += 1
                self._emit(f"if {first}:")
                self._emit(f"    {first} = False")
                self._emit("else:")
                self._indent += 1
                self._gen_stmt(n.update)
                self._indent -= 1
                self._emit(f"if not ({cond}):")
                self._emit("    break")
                for s in n.body:
                    self._gen_stmt(s)
                self._indent -= 1
            else:
                self._emit(f"while {cond}:")
                self._indent += 1
                if not n.body:
                    self._emit("pass")
                else:
                    for s in n.body:
                        self._gen_stmt(s)
                self._indent -= 1
            return
        if isinstance(n, ForEach):
            self._emit(f"for {pyid(n.var_name)} in _cryo_iter({self._expr(n.iterable)}):")
            self._indent += 1
            if not n.body:
                self._emit("pass")
            else:
                for s in n.body:
                    self._gen_stmt(s)
            self._indent -= 1
            return
        if isinstance(n, Block):
            for s in n.body:
                self._gen_stmt(s)
            return
        if isinstance(n, SafetyBlock):
            self._safe_stack.append(n.safe)
            for s in n.body:
                self._gen_stmt(s)
            self._safe_stack.pop()
            return
        if isinstance(n, Break):
            self._emit("break")
            return
        if isinstance(n, Continue):
            if self._sw_flags:
                self._emit(f"{self._sw_flags[-1]} = True")
                self._emit("break")
            else:
                self._emit("continue")
            return
        if isinstance(n, Assert):
            cond = self._expr(n.condition)
            msg = self._expr(n.message) if n.message is not None else json.dumps(f"assert failed (line {n.line})")
            self._emit(f"if not ({cond}):")
            self._emit(f"    _cryo_assert_fail({msg})")
            return
        if isinstance(n, TryCatch):
            self._emit("try:")
            self._indent += 1
            if not n.try_body:
                self._emit("pass")
            else:
                for s in n.try_body:
                    self._gen_stmt(s)
            self._indent -= 1
            if n.catch_body is not None:
                ce = self._fresh('_ce')
                self._emit(f"except _CryoThrow as {ce}:")
                self._indent += 1
                if n.catch_name:
                    self._emit(f"{pyid(n.catch_name)} = _cryo_str({ce}.value)")
                if not n.catch_body:
                    self._emit("pass")
                else:
                    for s in n.catch_body:
                        self._gen_stmt(s)
                self._indent -= 1
            if n.finally_body:
                self._emit("finally:")
                self._indent += 1
                for s in n.finally_body:
                    self._gen_stmt(s)
                self._indent -= 1
            return
        if isinstance(n, Switch) and _breaks_out(n) and not wrapped:
            # `break` leaves the switch, and Python has no statement for that:
            # run the chain once inside a loop. A `continue` then belongs to
            # the loop OUTSIDE, so it leaves this one and is repeated there.
            flag = self._fresh('_swc')
            self._emit(f"{flag} = False")
            self._emit("while True:")
            self._indent += 1
            self._sw_flags.append(flag)
            self._gen_stmt_one(n, wrapped=True)
            self._sw_flags.pop()
            self._emit("break")
            self._indent -= 1
            if self._loops:
                self._emit(f"if {flag}:")
                self._indent += 1
                self._gen_stmt(Continue())
                self._indent -= 1
            return
        if isinstance(n, Switch):
            subj = self._fresh('_sw')
            self._emit(f"{subj} = {self._expr(n.subject)}")
            first = True
            for c in n.cases:
                conds = ' or '.join(f"_cryo_eq({subj}, {self._expr(v)})" for v in c.values)
                kw = 'if' if first else 'elif'
                first = False
                self._emit(f"{kw} {conds}:")
                self._indent += 1
                if not c.body:
                    self._emit("pass")
                else:
                    for s in c.body:
                        self._gen_stmt(s)
                self._indent -= 1
            if n.default_body is not None:
                if first:
                    for s in n.default_body:
                        self._gen_stmt(s)
                else:
                    self._emit("else:")
                    self._indent += 1
                    if not n.default_body:
                        self._emit("pass")
                    else:
                        for s in n.default_body:
                            self._gen_stmt(s)
                    self._indent -= 1
            return
        if isinstance(n, MatchStatement):
            subj = self._fresh('_m')
            matched = self._fresh('_mm')
            self._emit(f"{subj} = {self._expr(n.subject)}")
            self._emit(f"{matched} = False")
            for c in n.cases:
                if c.pattern_name == '_':
                    self._emit(f"if not {matched}:")
                    self._indent += 1
                    if c.guard is not None:
                        self._emit(f"if {self._expr(c.guard)}:")
                        self._indent += 1
                        self._emit(f"{matched} = True")
                        for s in c.body:
                            self._gen_stmt(s)
                        self._indent -= 1
                    else:
                        self._emit(f"{matched} = True")
                        for s in c.body:
                            self._gen_stmt(s)
                    self._indent -= 1
                else:
                    tag = variant_tag(c.pattern_name, self._member_enum.get(c.pattern_name))
                    self._emit(f"if not {matched} and isinstance({subj}, dict) and {subj}.get('tag') == {json.dumps(tag)}:")
                    self._indent += 1
                    for i, vname in enumerate(c.pattern_vars):
                        self._emit(f"{pyid(vname)} = {subj}.get('val{i}')")
                    if c.guard is not None:
                        self._emit(f"if {self._expr(c.guard)}:")
                        self._indent += 1
                        self._emit(f"{matched} = True")
                        for s in c.body:
                            self._gen_stmt(s)
                        self._indent -= 1
                    else:
                        self._emit(f"{matched} = True")
                        for s in c.body:
                            self._gen_stmt(s)
                    self._indent -= 1
            return
        if isinstance(n, ForeignBlock):
            lang = n.lang.strip().lower()
            if lang in ('python', 'py'):
                for line in n.code.strip().splitlines():
                    self._emit(line)
                return
            self._err(
                f"foreign block `>{n.lang}(...)` is not supported in the Python backend; "
                f"use --backend {lang if lang in ('go', 'c', 'node', 'cpp', 'csharp') else 'auto'}."
            )
        if isinstance(n, TryExpr):
            self._emit_try_unwrap(n)
            return
        # Expression statement
        self._emit(self._expr(n))

    def _expr(self, node: Node) -> str:
        if isinstance(node, TryExpr):
            self._err(
                "propagation '?' is only supported at statement/declaration/return level "
                "in the Python backend."
            )
        if isinstance(node, (SpawnExpr, AwaitExpr)):
            self._err(
                "`spawn`/`await` concurrency is not supported in the Python backend; "
                "use --backend pyro or --backend go."
            )
        if isinstance(node, Literal):
            if node.kind == 'null': return 'None'
            if node.kind == 'bool': return 'True' if node.value else 'False'
            if node.kind == 'string': return json.dumps(node.value, ensure_ascii=False)
            if node.kind == 'int': return str(int(node.value))
            if node.kind == 'float':
                fv = float(node.value)
                if fv == 0.0 and math.copysign(1.0, fv) < 0:
                    return '-0.0'
                return repr(fv)
            return repr(node.value)

        if isinstance(node, Identifier):
            if (node.name not in self._fn_locals and node.name not in self._module_vars
                    and node.name not in self._user_fns):
                if node.name in self._zero_arg_enums:
                    return f"{pyid(node.name)}()"
                if node.name in self._plain_members:
                    return str(self._plain_members[node.name])
            return pyid(node.name)

        if isinstance(node, UnaryExpr):
            if node.op == '!':
                return f"(not ({self._expr(node.operand)}))"
            if node.op == '~':
                return f"(~({self._expr(node.operand)}))"
            if node.op == '-':
                if isinstance(node.operand, Literal) and node.operand.kind == 'float' and float(node.operand.value) == 0.0:
                    return '-0.0'
                sflag = 'True' if self._safe_mode else 'False'
                return f"_cryo_neg({self._expr(node.operand)}, {sflag})"
            return f"({node.op}{self._expr(node.operand)})"

        if isinstance(node, BinaryExpr):
            l = self._expr(node.left)
            r = self._expr(node.right)
            sflag = 'True' if self._safe_mode else 'False'
            if node.op == '+': return f"_cryo_add({l}, {r}, {sflag})"
            if node.op == '-': return f"_cryo_sub({l}, {r}, {sflag})"
            if node.op == '*': return f"_cryo_mul({l}, {r}, {sflag})"
            if node.op == '/': return f"_cryo_div({l}, {r}, {sflag})"
            if node.op == '%': return f"_cryo_mod({l}, {r}, {sflag})"
            if node.op == '&&': return f"(bool({l}) and bool({r}))"
            if node.op == '||': return f"(bool({l}) or bool({r}))"
            if node.op == '==': return f"_cryo_eq({l}, {r})"
            if node.op == '!=': return f"(not _cryo_eq({l}, {r}))"
            if node.op == '??':
                # Evaluate left once via lambda
                return f"(lambda _c: {r} if _c is None else _c)({l})"
            if node.op in ('<', '>', '<=', '>=', '&', '|', '^', '<<', '>>'):
                return f"({l} {node.op} {r})"
            self._err(f"unsupported binary operator '{node.op}' in Python backend")

        if isinstance(node, TernaryExpr):
            return f"({self._expr(node.then_value)} if {self._expr(node.condition)} else {self._expr(node.else_value)})"

        if isinstance(node, ArrayLiteral):
            return "[" + ", ".join(self._expr(e) for e in node.elements) + "]"

        if isinstance(node, MapLiteral):
            pairs = ", ".join(f"{self._expr(k)}: {self._expr(v)}" for k, v in node.pairs)
            return "{" + pairs + "}"

        if isinstance(node, StructInit):
            pairs = ", ".join(f"{json.dumps(k)}: {self._expr(v)}" for k, v in node.fields)
            return "{" + pairs + "}"

        if isinstance(node, FieldAccess):
            if (isinstance(node.obj, Identifier)
                    and node.obj.name in self._plain_enums
                    and node.obj.name not in self._fn_locals
                    and node.obj.name not in self._module_vars):
                return str(self._plain_enums[node.obj.name][node.field])
            if node.field == 'length':
                return f"_cryo_len({self._expr(node.obj)})"
            return f"{self._expr(node.obj)}[{json.dumps(node.field)}]"

        if isinstance(node, IndexAccess):
            sflag = 'True' if self._safe_mode else 'False'
            return f"_cryo_index_get({self._expr(node.obj)}, {self._expr(node.index)}, {sflag})"

        if isinstance(node, UnwrapExpr):
            return f"_cryo_unwrap({self._expr(node.operand)})"

        if isinstance(node, CastExpr):
            if isinstance(node.expr, CallExpr) and node.expr.callee == 'json_decode':
                src_e = self._expr(node.expr.args[0]) if node.expr.args else '""'
                sdict = repr(self._struct_field_types)
                return f"_cryo_json_decode_validated({src_e}, {json.dumps(node.target_type)}, {sdict})"
            e = self._expr(node.expr)
            t = node.target_type
            if t == 'int': return f"_cryo_to_int({e})"
            if t == 'number': return f"_cryo_to_number({e})"
            if t == 'string': return f"_cryo_str({e})"
            if t == 'bool': return f"bool({e})"
            return e

        if isinstance(node, Lambda):
            return self._gen_lambda(node)

        if isinstance(node, CallValueExpr):
            args = ", ".join(self._expr(a) for a in node.args)
            return f"({self._expr(node.callee)})({args})"

        if isinstance(node, MethodCallExpr):
            obj = self._expr(node.obj)
            args = [self._expr(a) for a in node.args]
            if node.method == 'push':
                return f"{obj}.append({args[0]})"
            if node.method == 'pop':
                return f"{obj}.pop()"
            if node.method == 'length':
                return f"_cryo_len({obj})"
            return f"{obj}.{pyid(node.method)}({', '.join(args)})"

        if isinstance(node, CallExpr):
            return self._call(node)

        self._err(f"unsupported expression `{type(node).__name__}` in Python backend; use --backend go or --backend pyro.")

    def _gen_lambda(self, node: Lambda) -> str:
        # Single-return expression -> inline lambda; multi-statement -> hoisted def
        if len(node.body) == 1 and isinstance(node.body[0], Return) and node.body[0].value is not None:
            params = ', '.join(pyid(pn) for _pt, pn in node.params)
            prev_locals = self._fn_locals
            self._fn_locals = prev_locals | {pn for _pt, pn in node.params}
            expr_src = self._expr(node.body[0].value)
            self._fn_locals = prev_locals
            return f"(lambda {params}: {expr_src})"
        lname = self._fresh('_cryo_lam')
        params = ', '.join(pyid(pn) for _pt, pn in node.params)
        saved_out, saved_indent = self._out, self._indent
        saved_sw, self._sw_flags, saved_loops, self._loops = self._sw_flags, [], self._loops, 0
        saved_locals = self._fn_locals
        buf: List[str] = []
        self._out = buf
        self._indent = 0
        self._fn_locals = saved_locals | {pn for _pt, pn in node.params} | self._collect_local_decls(node.body)
        self._emit(f"def {lname}({params}):")
        self._indent = 1
        if not node.body:
            self._emit("pass")
        else:
            for s in node.body:
                self._gen_stmt(s)
        self._out, self._indent, self._fn_locals = saved_out, saved_indent, saved_locals
        self._sw_flags, self._loops = saved_sw, saved_loops
        # Emit nested inside current function scope so closures capture enclosing locals!
        for ln in buf:
            self._emit(ln)
        return lname

    def _call(self, node: CallExpr) -> str:
        name = node.callee
        a = node.args
        A = lambda i: self._expr(a[i])

        # User-defined function or variable always wins over builtins
        if name in self._user_fns or name in self._fn_locals or name in self._module_vars:
            return f"{pyid(name)}({', '.join(self._expr(x) for x in a)})"

        # Class-level refusal for unsupported builtins
        if name in _REFUSED_CLASSES:
            cls_name, suggest = _REFUSED_CLASSES[name]
            self._err(f"{cls_name} (`{name}()`) are not supported in the Python backend; use {suggest}.")

        if name == 'print':
            return "_cryo_print(has_arg=False)" if not a else f"_cryo_print({A(0)})"
        if name == 'throw':
            return f"(lambda _v: (_ for _ in ()).throw(_CryoThrow(_v)))({A(0)})"
        if name == 'len': return f"_cryo_len({A(0)})"
        if name == 'byte_len': return f"_cryo_byte_len({A(0)})"
        if name == 'to_string': return f"_cryo_str({A(0)})"
        if name == 'to_int': return f"_cryo_to_int({A(0)})"
        if name == 'to_number': return f"_cryo_to_number({A(0)})"
        if name == 'input': return f"input({A(0) if a else ''})"
        if name == 'input_int': return f"_cryo_to_int(input({A(0) if a else ''}))"
        if name == 'input_num': return f"_cryo_to_number(input({A(0) if a else ''}))"
        if name == 'sqrt': return f"_math.sqrt(float({A(0)}))"
        if name == 'pow': return f"_math.pow(float({A(0)}), float({A(1)}))"
        if name == 'abs': return f"abs({A(0)})"
        if name == 'min': return f"min({A(0)}, {A(1)})"
        if name == 'max': return f"max({A(0)}, {A(1)})"
        if name == 'floor': return f"float(_math.floor(float({A(0)})))"
        if name == 'ceil': return f"float(_math.ceil(float({A(0)})))"
        if name == 'round': return f"_cryo_round({A(0)})"
        if name == 'clamp': return f"_cryo_clamp({A(0)}, {A(1)}, {A(2)})"
        if name == 'sign': return f"_cryo_sign({A(0)})"
        if name == 'gcd': return f"_cryo_gcd({A(0)}, {A(1)})"
        if name == 'hypot': return f"_math.hypot(float({A(0)}), float({A(1)}))"
        if name == 'has': return f"({A(1)} in {A(0)})"
        # Sorted by text, as every other engine answers; insertion order is
        # Python's own habit and made the same program print differently.
        if name == 'keys': return f"sorted({A(0)}.keys(), key=_cryo_str)"
        if name == 'remove': return f"{A(0)}.pop({A(1)}, None)"
        if name == 'sort': return f"_cryo_sort({A(0)})"
        if name == 'reverse': return f"list(reversed({A(0)}))"
        if name == 'slice': return f"_cryo_slice({A(0)}, {A(1)}, {A(2)})"
        if name == 'index_of': return f"_cryo_index_of({A(0)}, {A(1)})"
        if name == 'concat': return f"(list({A(0)}) + list({A(1)}))"
        if name == 'count': return f"_cryo_count({A(0)}, {A(1)})"
        if name == 'sum': return f"_cryo_sum({A(0)})"
        if name == 'upper': return f"{A(0)}.upper()"
        if name == 'lower': return f"{A(0)}.lower()"
        if name == 'trim': return f"{A(0)}.strip()"
        if name == 'contains': return f"({A(1)} in {A(0)})"
        if name == 'find': return f"_cryo_find({A(0)}, {A(1)})"
        if name == 'replace': return f"_cryo_replace({A(0)}, {A(1)}, {A(2)})"
        if name == 'substr': return f"_cryo_substr({A(0)}, {A(1)}, {A(2)})"
        if name == 'split': return f"_cryo_split({A(0)}, {A(1)})"
        if name == 'join': return f"{A(1)}.join(_cryo_str(_x) for _x in {A(0)})"
        if name == 'starts_with': return f"{A(0)}.startswith({A(1)})"
        if name == 'ends_with': return f"{A(0)}.endswith({A(1)})"
        if name == 'repeat': return f"({A(0)} * max(0, int({A(1)})))"
        if name == 'pad_start': return f"_cryo_pad_start({A(0)}, {A(1)}, {A(2)})"
        if name == 'pad_end': return f"_cryo_pad_end({A(0)}, {A(1)}, {A(2)})"
        if name == 'now_ms': return "int(_time.time() * 1000)"
        if name == 'monotonic_ms': return "int(_time.monotonic() * 1000)"
        if name == 'monotonic_us': return "(_time.monotonic_ns() // 1000)"
        if name in ('sin', 'cos', 'tan', 'exp', 'log'):
            return f"_math.{name}(float({A(0)}))"
        if name == 'atan2':
            return f"_math.atan2(float({A(0)}), float({A(1)}))"
        if name in ('fbuf_new', 'fbuf_get', 'fbuf_set', 'fbuf_len', 'fbuf_free',
                    'surf_new', 'surf_clear', 'surf_set', 'surf_get', 'surf_rect',
                    'surf_line', 'surf_circle', 'surf_tri', 'surf_blit', 'surf_save_bmp', 'surf_free'):
            return f"_cryo_{name}({', '.join(A(i) for i in range(len(a)))})"
        if name == 'random': return "_cryo_random()"
        if name == 'random_int': return f"_cryo_random_int({A(0)}, {A(1)})"
        if name == 'seed': return f"_cryo_seed({A(0)})"
        if name == 'sleep': return f"_time.sleep(max(0, {A(0)}) / 1000.0)"
        if name == 'json_encode': return f"_cryo_json_encode({A(0)})"
        if name == 'json_decode': return f"_cryo_json_decode({A(0)})"
        if name == 'url_decode': return f"_cryo_url_decode({A(0)})"
        if name == 'url_encode': return f"_cryo_url_encode({A(0)})"
        if name == 'read_file' or name == 'pyro_read': return f"_cryo_read_file({A(0)})"
        if name == 'write_file' or name == 'pyro_write_file': return f"_cryo_write_file({A(0)}, {A(1)})"
        if name == 'append_file': return f"_cryo_append_file({A(0)}, {A(1)})"
        if name == 'write_file_atomic': return f"_cryo_write_file_atomic({A(0)}, {A(1)})"
        if name == 'write_bytes': return f"_cryo_write_bytes({A(0)}, {A(1)})"
        if name == 'read_bytes': return f"_cryo_read_bytes({A(0)})"
        if name == 'self_exe': return "_sys.executable"
        if name == 'run_pyro':
            raise CodeGenPythonError("run_pyro() requires the Pyro VM; use --backend pyro.")
        if name == 'pyro_run_capture':
            raise CodeGenPythonError("pyro_run_capture() requires the Pyro VM; use --backend pyro.")
        if name == 'pyro_call':
            raise CodeGenPythonError("pyro_call() requires the Pyro VM; use --backend pyro.")
        if name == 'polyglot_exec':
            return f"_cryo_polyglot_exec({A(0)}, {A(1)}, {A(2)})"
        if name == 'cpu_count':
            return "(_os.cpu_count() or 1)"
        if name in ('thread_spawn', 'thread_join', 'chan_new', 'chan_send', 'chan_recv',
                    'chan_try_recv', 'chan_close', 'mutex_new', 'mutex_lock', 'mutex_unlock',
                    'atomic_new', 'atomic_load', 'atomic_store', 'atomic_add', 'atomic_cas'):
            raise CodeGenPythonError(f"multi-threading '{name}()' is not supported in the Python backend; use --backend pyro or go.")
        if name == 'file_exists': return f"_os.path.exists({A(0)})"
        if name == 'is_dir': return f"_os.path.isdir({A(0)})"
        if name == 'list_dir': return f"_cryo_list_dir({A(0)})"
        if name == 'make_dir': return f"_cryo_make_dir({A(0)})"
        if name == 'delete_file': return f"_cryo_delete_file({A(0)})"
        if name == 'file_size': return f"_cryo_file_size({A(0)})"
        if name == 'env' or name == 'pyro_env': return f"_cryo_env({A(0)})"
        if name == 'exec': return f"_cryo_exec({A(0)}, 'exec()')"
        if name == 'pyro_exec': return f"_cryo_exec({A(0)}, 'pyro_exec()')"
        if name == 'args' or name == 'pyro_args': return "list(_sys.argv[1:])"
        if name == 'pyro_exit': return f"_sys.exit(int({A(0)}))"
        if name == 'pyro_time': return "int(_time.time())"
        if name == 'http_get': return f"_cryo_http_get({A(0)})"
        if name == 'http_post': return f"_cryo_http_post({A(0)}, {A(1)})"
        if name == 'sha256': return f"_cryo_sha256({A(0)})"
        if name == 'hmac_sha256': return f"_cryo_hmac_sha256({A(0)}, {A(1)})"
        if name == 'random_token': return f"_cryo_random_token({A(0)})"
        if name == 'sha512': return f"_cryo_sha512({A(0)})"
        if name == 'pbkdf2_sha256': return f"_cryo_pbkdf2_sha256({A(0)}, {A(1)}, {A(2)}, {A(3)})"
        if name == 'aes_gcm_encrypt': return f"_cryo_aes_gcm_encrypt({A(0)}, {A(1)}, {A(2)})"
        if name == 'aes_gcm_decrypt': return f"_cryo_aes_gcm_decrypt({A(0)}, {A(1)}, {A(2)})"
        if name == 'base64url_encode': return f"_cryo_base64url_encode({A(0)})"
        if name == 'base64url_decode': return f"_cryo_base64url_decode({A(0)})"
        if name == 'typeof': return f"_cryo_typeof({A(0)})"

        # Enum variant constructor or unknown callable
        return f"{pyid(name)}({', '.join(self._expr(x) for x in a)})"
