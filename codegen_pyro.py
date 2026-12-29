# ============================================================
#  Burnout — Pyro bytecode generator  (.cryo -> .pyro)
#
#  .pyro is the system's OWN TARGET LANGUAGE: a bytecode
#  binary with an instruction set (ISA) invented here —
#  it is not x86, nor Go, nor C. It is executed by the Pyro VM (in Go).
#
#  Format of the .pyro file (little-endian):
#    magic    4  "PYRO"
#    version  1  0x03  (v2 still readable)
#    flags    1  bit0 = code section encoded (XOR rolling)
#                bit1 = debugging section present (pc->line)
#                bit2 = sandbox (VM rejects network/machine natives)
#    nconsts  u16   after: [ tag(1) + payload ] * nconsts
#       tag 1 int64  (8)   | tag 2 float64 (8)
#       tag 3 string (u32 len + bytes utf8; u16 in v2) | tag 4 bool (1)
#    nfuncs   u16   after: [ nameidx u16, entry u32, nparams u8, nlocals u16 ] * nfuncs
#    entryfn  u16   (index of the 'main' function)
#    codelen  u32   after: code bytes (possibly encoded)
# ============================================================
import hashlib
import hmac
import re
import struct
from ast_nodes import *
from scopes import separate
from typing import Dict, List, Optional, Set


class CodeGenPyroError(Exception):
    pass


# ── Pyro ISA Opcodes ─────────────────────────────────────
OP_HALT  = 0x00
OP_CONST = 0x01   # u16 idx  -> pushes consts[idx]
OP_TRUE  = 0x02
OP_FALSE = 0x03
OP_NULL  = 0x04
OP_POP   = 0x05
OP_LOAD  = 0x06   # u16 slot -> pushes local[slot]
OP_STORE = 0x07   # u16 slot -> local[slot] = pop (keeps on top? no: consumes)
OP_ADD   = 0x10
OP_SUB   = 0x11
OP_MUL   = 0x12
OP_DIV   = 0x13
OP_MOD   = 0x14
OP_NEG   = 0x15
OP_BAND  = 0x16
OP_BOR   = 0x17
OP_BXOR  = 0x18
OP_SHL   = 0x19
OP_SHR   = 0x1A
OP_BNOT  = 0x1B
OP_EQ    = 0x20
OP_NE    = 0x21
OP_LT    = 0x22
OP_GT    = 0x23
OP_LE    = 0x24
OP_GE    = 0x25
OP_NOT   = 0x26
OP_JMP   = 0x30   # i16 rel
OP_JMPF  = 0x31   # i16 rel (pop; jumps if false)
OP_JMPT  = 0x32   # i16 rel (pop; jumps if true)
OP_CALL  = 0x40   # u16 funcidx, u8 argc
OP_RET   = 0x41
OP_PUSHFN     = 0x42   # u16 funcidx -> pushes a function value (first-class fn)
OP_CALL_VALUE = 0x43   # u8 argc -> pops argc args + the fn value beneath, calls it
OP_CLOSURE    = 0x44   # u16 funcidx, u8 ncap -> pops ncap values, pushes a closure
OP_PRINT = 0x50   # pops and prints (with \n) according to the type at runtime
OP_PRINTLN = 0x52 # prints \n
OP_ASSERT = 0x51  # pop cond, pop msg; if cond is false aborts
# ── containers: arrays, maps and structs (struct = map of string keys) ──
OP_NEWARR = 0x60  # u16 count -> array from the top 'count' values
OP_NEWMAP = 0x61  # u16 count -> map from 'count' pairs (key,value)
OP_INDEX  = 0x62  # pop key, pop cont -> pushes cont[key]
OP_SETIDX = 0x63  # pop val, pop key, pop cont -> cont[key] = val
OP_LEN    = 0x64  # pop cont -> pushes size (string/array/map)
OP_APPEND = 0x65  # pop val, pop arr -> arr.push(val); pushes new size
OP_HAS    = 0x66  # pop key, pop map -> pushes bool (exists)
OP_KEYS   = 0x67  # pop map -> pushes array of keys
OP_NATIVE = 0x70  # u8 id, u8 argc -> calls VM native builtin (NATIVES table)
OP_TRYPUSH = 0x71 # i16 rel (catch), u16 slot (catch var; 0xFFFF = none)
OP_TRYPOP  = 0x72 # removes the exception handler from top (try completed)
OP_THROW   = 0x73 # pop value -> unwinds to the nearest handler
OP_GETGLOBAL = 0x76
OP_SETGLOBAL = 0x77
OP_COALESCE = 0x74 # pop b, a -> a if a != null, else b  (operator ??)
OP_UNWRAP  = 0x75 # pop a -> a if a != null, else aborts  (unwrap x!)
OP_SPAWN   = 0x78 # pop a function value -> starts a task, pushes a future (12.5)
OP_AWAIT   = 0x79 # pop a future -> its result, yielding until the task is done

# operand size per opcode (bytes after the opcode)
#  v2: jumps use i32 (formerly i16) -> no limit of ±32KB per function.
_OPERAND = {
    OP_CONST: 2, OP_LOAD: 2, OP_STORE: 2,
    OP_JMP: 4, OP_JMPF: 4, OP_JMPT: 4,
    OP_CALL: 3, OP_NEWARR: 2, OP_NEWMAP: 2,
    OP_NATIVE: 2, OP_TRYPUSH: 6,   # i32 rel + u16 slot
    OP_PUSHFN: 2, OP_CALL_VALUE: 1, OP_CLOSURE: 3,
    OP_GETGLOBAL: 2, OP_SETGLOBAL: 2,   # u16 global index (11.1)
}

_NO_SLOT = 0xFFFF   # TRYPUSH without catch variable

# The key the synthetic top-level function is registered under in _fnindex.
# Deliberately unspellable as a Cryo identifier: it used to be registered as
# 'main', so a user's own `fn main()` was overwritten in the table and
# `main();` called the top level — which called itself, forever.
_ENTRY_KEY = '<entry>'

# VM native builtins: name -> (id, argc). The VM mirrors this table.
NATIVES = {
    'sqrt':      (0, 1),  'pow':      (1, 2),  'abs':    (2, 1),
    'min':       (3, 2),  'max':      (4, 2),  'floor':  (5, 1),
    'ceil':      (6, 1),  'round':    (7, 1),
    'to_string': (8, 1),  'to_int':   (9, 1),  'to_number': (10, 1),
    'remove':    (11, 2),
    # ── strings ──
    'upper':     (12, 1), 'lower':    (13, 1), 'trim':   (14, 1),
    'contains':  (15, 2), 'find':     (16, 2), 'replace': (17, 3),
    'substr':    (18, 3), 'split':    (19, 2), 'join':   (20, 2),
    # ── I/O and JSON (Phase 5) ──
    'input':     (21, 1),
    'json_encode': (22, 1), 'json_decode': (23, 1),
    # ── network / time (Phase 5) ──
    'http_get':  (24, 1), 'http_post': (25, 2), 'sleep': (26, 1),
    # ── Binary I/O (Phase 9.3): writes int[] as bytes to a file ──
    'write_bytes': (27, 2),
    # ── File I/O + argv (Phase 9.6): self-hosted front-end needs these ──
    'read_file': (28, 1), 'args': (29, 0),
    # ── static HTTP server (Phase 9.6 full-stack backend) ──
    'http_serve': (30, 2),
    # ── extended standard library (Phase 10.4) ──
    'clamp':       (31, 3), 'sign':      (32, 1),
    'gcd':         (33, 2), 'hypot':     (34, 2),
    'starts_with': (35, 2), 'ends_with': (36, 2), 'repeat': (37, 2),
    # ── stateless collection ops (Phase 10.2) ──
    'sort':        (38, 1), 'reverse':   (39, 1),
    'slice':       (40, 3), 'index_of':  (41, 2),
    # ── stdlib slice 2 (Phase 10.4): padding + collection reducers ──
    'pad_start':   (42, 3), 'pad_end':   (43, 3),
    'concat':      (44, 2), 'count':     (45, 2), 'sum': (46, 1),
    # ── time and random natives (Phase 10.4) ──
    'now_ms':       (47, 0), 'monotonic_ms': (48, 0),
    'random':       (49, 0), 'random_int':   (50, 2), 'seed': (51, 1),
    # ── HTTP server, roadmap 11.6 ──
    # An accept LOOP rather than a callback: the Cryo program owns the loop,
    # so no engine needs a re-entrant call back into the interpreter.
    'http_listen':  (52, 1), 'http_accept':  (53, 0), 'http_respond': (54, 3),
    # ── filesystem & process, roadmap 11.7 ──
    # All sandbox-gated except the pure queries. `delete_file` is NOT called
    # `remove`: that name is already the map builtin (id 11).
    'file_exists':  (55, 1), 'is_dir':       (56, 1), 'list_dir':  (57, 1),
    'make_dir':     (58, 1), 'delete_file':  (59, 1), 'file_size': (60, 1),
    'write_file':   (61, 2), 'env':          (62, 1), 'exec':      (63, 1),
    # ── persistence, roadmap 11.8 ──
    'write_file_atomic': (64, 2),
    'url_decode':   (65, 1), 'url_encode':   (66, 1),
    # ── embedded assets, roadmap 11.9 ──
    'asset':        (67, 1), 'asset_names':  (68, 0),
    # ── Phase 16 / B2 (L-04) & B3 (L-03): crypto + append_file ──
    'sha256':       (69, 1), 'hmac_sha256':  (70, 2),
    'random_token': (71, 1), 'append_file':  (72, 2),
    'typeof':       (73, 1),
    'byte_len':     (74, 1),
    # ── Phase 17: native self-hosted compiler & bundler ──
    'read_bytes':   (75, 1),
    'self_exe':     (76, 0),
    'run_pyro':     (77, 2),
    # ── Phase 18: AI .pyro introspection/call + polyglot runtime bridge ──
    'pyro_run_capture': (78, 3),
    'pyro_call':        (79, 4),
    'polyglot_exec':    (80, 3),
    # ── Phase 19: true OS multi-threading, channels, mutexes & atomics ──
    'cpu_count':        (81, 0),
    'thread_spawn':     (82, 1),
    'thread_join':      (83, 1),
    'chan_new':         (84, 1),
    'chan_send':        (85, 2),
    'chan_recv':        (86, 1),
    'chan_try_recv':    (87, 1),
    'chan_close':       (88, 1),
    'mutex_new':        (89, 0),
    'mutex_lock':       (90, 1),
    'mutex_unlock':     (91, 1),
    'atomic_new':       (92, 1),
    'atomic_load':      (93, 1),
    'atomic_store':     (94, 2),
    'atomic_add':       (95, 2),
    'atomic_cas':       (96, 3),
    # ── Phase 21: game-engine math, shared typed buffers & native accelerated graphics ──
    'sin':              (97, 1),
    'cos':              (98, 1),
    'tan':              (99, 1),
    'atan2':            (100, 2),
    'exp':              (101, 1),
    'log':              (102, 1),
    'monotonic_us':     (103, 0),
    'fbuf_new':         (104, 1),
    'fbuf_get':         (105, 2),
    'fbuf_set':         (106, 3),
    'fbuf_len':         (107, 1),
    'fbuf_free':        (108, 1),
    'surf_new':         (109, 2),
    'surf_clear':       (110, 2),
    'surf_set':         (111, 4),
    'surf_get':         (112, 3),
    'surf_rect':        (113, 6),
    'surf_line':        (114, 6),
    'surf_circle':      (115, 5),
    'surf_tri':         (116, 3),
    'surf_blit':        (117, 4),
    'surf_save_bmp':    (118, 2),
    'surf_free':        (119, 1),
    # ── Phase 26: production cryptography (SHA-512, PBKDF2, AES-256-GCM AEAD, Base64URL) ──
    'sha512':           (120, 1),
    'pbkdf2_sha256':    (121, 4),
    'aes_gcm_encrypt':  (122, 3),
    'aes_gcm_decrypt':  (123, 3),
    'base64url_encode': (124, 1),
    'base64url_decode': (125, 1),
    # ── SQLite, client certificates and HTTPS with options (Go VM only) ──
    'db_open':          (126, 1),
    'db_exec':          (127, 3),
    'db_query':         (128, 3),
    'db_close':         (129, 1),
    'digest_b64':       (130, 2),
    'pfx_info':         (131, 2),
    'pfx_sign':         (132, 4),
    'http_request':     (133, 5),
    'http_start':       (134, 5),
    'http_poll':        (135, 1),
}

_BRIDGED_FOREIGN_LANGS = {
    'python', 'py', 'node', 'js', 'javascript', 'shell', 'sh', 'powershell', 'bash',
}

def _isize(op: int) -> int:
    return 1 + _OPERAND.get(op, 0)

# constant tags
TAG_INT = 1
TAG_FLT = 2
TAG_STR = 3
TAG_BOOL = 4

_MAGIC = b"PYRO"
_VERSION = 3         # v3: string constants use a u32 length (v2 was u16)
#   v2: jumps i32 + optional debugging section (pc->line)
#   v3: TAG_STR length widened u16 -> u32, lifting the 64 KB literal cap.
#       Readers accept BOTH: the width is chosen by the version byte.
_FLAG_ENCODED = 0x01
_FLAG_DEBUG   = 0x02
_FLAG_SANDBOX = 0x04
_FLAG_ASSETS  = 0x08   # 11.9: embedded asset section follows the debug one
_FLAG_PERMS   = 0x10   # 11.12: declared permissions follow the assets
_FLAG_SIGNED  = 0x20   # 11.14: HMAC-SHA256 of everything before it, LAST

# 11.12 — the source spelling (short, for the programmer) mapped to the
# runtime capability name (explicit, for the operator reading a policy).
_PERM_CAP = {'read': 'fs.read', 'write': 'fs.write',
             'net': 'net', 'exec': 'exec', 'env': 'env'}


class _Label:
    __slots__ = ('id',)
    def __init__(self, i): self.id = i


class _Func:
    def __init__(self, name, nparams):
        self.name = name
        self.nparams = nparams
        self.code: List = []          # [(op, arg)] ; op == -1 => LABEL(arg)
        self.locals: Dict[str, int] = {}
        self.entry = 0
        self.index = 0


_FOLD_BIN = frozenset({
    OP_ADD, OP_SUB, OP_MUL, OP_DIV, OP_BAND, OP_BOR, OP_BXOR, OP_SHL, OP_SHR,
    OP_EQ, OP_NE, OP_LT, OP_GT, OP_LE, OP_GE,
})
_PUSH_PURE = frozenset({OP_CONST, OP_TRUE, OP_FALSE, OP_NULL, OP_LOAD})
_I64_MIN, _I64_MAX = -(1 << 63), (1 << 63) - 1


class CodeGenPyro:
    def __init__(self, safe: bool = True, encode: bool = True,
                 optimize: bool = True, sandbox: bool = False,
                 extra_natives: Optional[Set[str]] = None,
                 assets: Optional[Dict[str, bytes]] = None,
                 sign_key: Optional[bytes] = None):
        self.safe = safe
        # 11.14 — when set, the container is signed (see _sign)
        self.sign_key = sign_key
        self.encode = encode
        self.optimize = optimize
        self.sandbox = sandbox
        # 11.9 — name -> bytes, embedded in the container
        self.assets: Dict[str, bytes] = dict(assets or {})
        self.extra_natives = set(extra_natives) if extra_natives else set()
        self._consts: List = []            # [(tag, value)]
        self._const_idx: Dict = {}
        self._funcs: List[_Func] = []
        self._fnindex: Dict[str, int] = {}
        self._pending_lambdas: List = []   # (name, Lambda) queued for compilation
        self._cur: Optional[_Func] = None
        self._nlabels = 0
        self._loop_stack: List = []        # (break_label, continue_label)
        self._tries = []                # active OP_TRYPUSH nesting inside current fn
        self._structs: Dict[str, List[str]] = {}
        self._struct_field_types: Dict[str, List[Tuple[str, str]]] = {}
        self._json_validators: Dict[str, int] = {}
        # Names of struct fields declared with a function type (`fn(T)->R h;`).
        # `obj.h(x)` on one of these is a call of the stored function value,
        # not a method (ESCOPO L-16 of the EMP project).
        self._fn_fields: set = set()
        self._enum_consts: Dict[str, int] = {}   # 'Level_HIGH' -> 2
        self._enum_maps: Dict[str, str] = {}
        self._member_to_enum: Dict[str, str] = {}
        self._global_consts: Dict[str, Literal] = {}  # global const -> inlined literal
        # Roadmap 11.1 — module state. A top-level `var` gets a slot in the
        # VM's globals array rather than becoming a local of `main`, which is
        # what makes it visible inside functions. Locals shadow it.
        self._globals: Dict[str, int] = {}      # name -> global index
        self._toplevel_vars: Set[int] = set()   # id() of the top-level VarDecl nodes
        # 11.12 — declared permissions, serialised into the artifact
        self._perms: Dict[str, list] = {}
        self._foreign_libs: Dict[str, List[str]] = {}
        self._ntmp = 0
        self._cur_line = 0            # last marked line (avoids repeated markers)
        self._ret_types: Dict[str, Optional[str]] = {}
        self._cur_ret: Optional[str] = None

    # ── constants ──────────────────────────────────────────

    def _const(self, tag: int, value) -> int:
        if tag == TAG_FLT:
            key = (tag, struct.pack('>d', float(value)))
        else:
            key = (tag, value)
        if key in self._const_idx:
            return self._const_idx[key]
        idx = len(self._consts)
        self._consts.append((tag, value))
        self._const_idx[key] = idx
        return idx

    # ── emission ─────────────────────────────────────────────

    def _emit(self, op: int, arg=None):
        self._cur.code.append((op, arg))

    def _label(self) -> _Label:
        self._nlabels += 1
        return _Label(self._nlabels)

    def _place(self, lbl: _Label):
        self._cur.code.append((-1, lbl))

    def _slot(self, name: str) -> int:
        f = self._cur
        if name not in f.locals:
            f.locals[name] = len(f.locals)
        return f.locals[name]

    def _store_name(self, name: str):
        """Emit the store for `name` — module slot or local, whichever applies.

        Every write path goes through here. Declaration, assignment, compound
        assignment and increment each used to call _get_slot directly, and the
        two that were missed threw "variable not declared" for module state.
        """
        if self._is_global(name):
            self._emit(OP_SETGLOBAL, self._globals[name])
        else:
            self._emit(OP_STORE, self._get_slot(name))

    def _is_global(self, name: str) -> bool:
        """A module variable is in play only when nothing local shadows it."""
        return name in self._globals and name not in self._cur.locals

    def _get_slot(self, name: str) -> int:
        if name not in self._cur.locals:
            raise CodeGenPyroError(f"variable '{name}' not declared")
        return self._cur.locals[name]

    # ── main entry ───────────────────────────────────

    def generate(self, program: Program) -> bytes:
        separate(program)       # a function has one slot per name
        # collects functions (indices) — includes synthetic 'main'
        top = []
        user_fns = []
        for n in program.statements:
            if isinstance(n, FunctionDecl):
                user_fns.append(n)
            elif isinstance(n, StructDecl):
                # struct = map of string keys; we register the fields
                self._structs[n.name] = [f.name for f in n.fields]
                self._struct_field_types[n.name] = [(f.name, f.field_type) for f in n.fields]
                for f in n.fields:
                    ft = (f.field_type or '').replace(' ', '')
                    if ft.startswith('fn(') or ft.startswith('(fn('):
                        self._fn_fields.add(f.name)
            elif isinstance(n, EnumDecl):
                has_data = any(len(m.fields) > 0 for m in n.members)
                if not has_data:
                    for i, m in enumerate(n.members):
                        self._enum_consts[f"{n.name}_{m.name}"] = i
                        self._enum_consts[m.name] = i
                else:
                    for m in n.members:
                        self._member_to_enum[m.name] = n.name
                        self._member_to_enum[f"{n.name}_{m.name}"] = n.name
                        if len(m.fields) == 0:
                            self._enum_maps[f"{n.name}_{m.name}"] = m.name
                            self._enum_maps[m.name] = m.name
                        params = [("any", f"val{idx}") for idx in range(len(m.fields))]
                        pairs = [(Literal("string", "tag"), Literal("string", m.name))]
                        for idx in range(len(m.fields)):
                            pairs.append((Literal("string", f"val{idx}"), Identifier(f"val{idx}")))
                        body = [Return(MapLiteral(pairs))]
                        fn_short = FunctionDecl(m.name, params, "any", body)
                        fn_prefixed = FunctionDecl(f"{n.name}_{m.name}", params, "any", body)
                        user_fns.append(fn_short)
                        user_fns.append(fn_prefixed)
            elif isinstance(n, ConstDecl) and isinstance(n.value, Literal):
                # global const with literal value: inlined in all uses
                # (visible inside functions, without needing globals in the VM)
                self._global_consts[n.name] = n.value
            elif isinstance(n, PermissionsDecl):
                # 11.12 — collected here, written as a section below. The
                # compiler has already refused any undeclared capability.
                for k, vals in n.grants.items():
                    self._perms.setdefault(k, []).extend(vals)
            elif isinstance(n, Library):
                lg = (n.lang or '').strip().lower()
                if lg in ('node', 'js', 'javascript'):
                    self._foreign_libs.setdefault('node', []).append(n.name.strip())
                elif lg in ('python', 'py'):
                    self._foreign_libs.setdefault('python', []).append(n.name.strip())
            elif isinstance(n, Import):
                pass
            elif isinstance(n, ForeignBlock):
                if n.lang.strip().lower() in _BRIDGED_FOREIGN_LANGS:
                    top.append(n)
                else:
                    raise CodeGenPyroError(
                        f"foreign block '>{n.lang}(...)' is not supported in the pyro backend "
                        f"(use --backend {n.lang.strip().lower()} or bridged languages: python, node, shell).")
            elif isinstance(n, SkillDecl):
                raise CodeGenPyroError(
                    f"'{type(n).__name__}' is not yet supported in the pyro backend "
                    f"(bytecode: scalars, arrays, maps, structs, enums, functions and flow).")
            else:
                top.append(n)

        # 11.1 — every top-level `var` becomes module state. Registered before
        # any body is compiled, so a function defined ABOVE the declaration can
        # still refer to it (declaration order constrains initialisation, not
        # visibility — same rule the rest of the top level already follows).
        for st in top:
            if isinstance(st, VarDecl) and st.name not in self._globals:
                self._globals[st.name] = len(self._globals)
                self._toplevel_vars.add(id(st))

        # The synthetic top level is registered under a key no Cryo identifier
        # can spell. It used to be registered as 'main', which a user function
        # of that name then collided with: `fn main() ... main();` resolved the
        # call to the TOP LEVEL rather than the function, so the program called
        # itself and spun forever (it ran correctly on node — an invariant-1
        # break, on the single likeliest name for a user to pick).
        #
        # Only the dictionary KEY changes. The function keeps the name 'main'
        # in the table, so stack traces read the same, and the index order is
        # untouched, so a program without a user `main` compiles to identical
        # bytes and the bootstrap fixed point is unaffected.
        names = [f.name for f in user_fns] + [_ENTRY_KEY]
        for i, nm in enumerate(names):
            self._fnindex[nm] = i

        # Declared return types, for `expr?`: on a `T?` it propagates null, on
        # a Result enum it propagates the Err (see _try_prop).
        self._ret_types = {fn.name: fn.return_type for fn in user_fns}
        for fn in user_fns:
            self._cur_ret = fn.return_type
            self._compile_fn(fn.name, fn.params, fn.body)
        self._cur_ret = None
        self._compile_fn('main', [], top, synthetic=True, index_key=_ENTRY_KEY)

        # lambdas discovered while compiling bodies are queued (with their index
        # reserved) and compiled here in index order, so each lands at the
        # function-table position equal to its index. A lambda body may enqueue
        # more lambdas — FIFO keeps positions monotonic.
        while self._pending_lambdas:
            name, params, body = self._pending_lambdas.pop(0)
            self._compile_fn(name, params, body, synthetic=True)

        return self._assemble()

    def _compile_fn(self, name, params, body, synthetic=False, index_key=None):
        f = _Func(name, len(params))
        # index_key separates the table lookup from the emitted NAME, so the
        # synthetic top level can be called 'main' without owning that key.
        f.index = self._fnindex[index_key or name]
        self._cur = f
        self._loop_stack = []
        self._cur_line = 0
        # names written anywhere in this function — used to enforce that a
        # captured variable is effectively final (see _captures_of)
        self._assigned_names = set()
        self._collect_assigned(body, self._assigned_names)
        for _pt, pn in params:
            self._slot(pn)
        for s in body:
            self._stmt(s)
        # implicit return (0 for main; null otherwise)
        self._emit(OP_NULL)
        self._emit(OP_RET)
        self._funcs.append(f)
        self._cur = None

    def _json_validator(self, target_type: str) -> Optional[int]:
        """Phase 16 / B5 (L-05): build synthetic Cryo validator for `json_decode(s) as T`."""
        t = (target_type or '').strip()
        if not t or t == 'any':
            return None
        if t in self._json_validators:
            return self._json_validators[t]

        # Only build validators for known types: scalars, arrays, maps, optionals, declared structs
        base = t[:-1] if t.endswith('?') else t
        if not (base in ('int', 'number', 'string', 'bool')
                or base.endswith('[]')
                or base.startswith('map<')
                or base in self._struct_field_types):
            return None

        idx = len(self._fnindex)
        fname = f"__jval_{idx}"
        self._fnindex[fname] = idx
        self._json_validators[t] = idx
        pending_slot = len(self._pending_lambdas)
        self._pending_lambdas.append(None)

        # Each validator RETURNS the value: where the type says `number` and the
        # text said `3`, it hands back 3.0. It used to only look, so the field
        # stayed an int and `v / 2` was 1 here and 1.5 on go and node.
        lines = [f"fn {fname}(any _v) -> any ={{"]
        if t.endswith('?'):
            lines.append("    if (_v == null) { return null; }")
        if base == 'int':
            lines.append(f'    if (typeof(_v) != "int") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
        elif base == 'number':
            lines.append(f'    string _tk = typeof(_v); if (_tk != "int" && _tk != "number") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
            lines.append('    return to_number(_v);')
        elif base == 'string':
            lines.append(f'    if (typeof(_v) != "string") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
        elif base == 'bool':
            lines.append(f'    if (typeof(_v) != "bool") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
        elif base.endswith('[]'):
            elem_t = base[:-2]
            lines.append(f'    if (typeof(_v) != "array") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
            elem_idx = self._json_validator(elem_t)
            if elem_idx is not None:
                elem_fn = f"__jval_{elem_idx}"
                lines.append("    int _i = 0;")
                lines.append("    int _n = len(_v);")
                lines.append("    while (_i < _n) {")
                lines.append(f"        _v[_i] = {elem_fn}(_v[_i]);")
                lines.append("        _i = _i + 1;")
                lines.append("    }")
        elif base.startswith('map<') and base.endswith('>'):
            lines.append(f'    if (typeof(_v) != "map") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
            # `as map<string,string>` is how a mixed object is read (a request
            # body), so a scalar of another type stays what it is. Only a
            # number written without a fraction is made one.
            vt = base[4:-1].split(',', 1)[-1].strip()
            vb = vt.rstrip('?')
            val_idx = None if vb in ('int', 'number', 'string', 'bool') else self._json_validator(vt)
            if vb == 'number':
                lines.append('    for (string _k in keys(_v)) { if (typeof(_v[_k]) == "int") { _v[_k] = to_number(_v[_k]); } }')
            if val_idx is not None:
                lines.append(f'    for (string _k in keys(_v)) {{ _v[_k] = __jval_{val_idx}(_v[_k]); }}')
        elif base in self._struct_field_types:
            lines.append(f'    if (typeof(_v) != "map") {{ throw("[Cryo JSON] invalid value for type \'{t}\'"); }}')
            for fld_name, fld_type in self._struct_field_types[base]:
                is_opt = fld_type.endswith('?')
                fbase = fld_type[:-1] if is_opt else fld_type
                lines.append(f'    if (!has(_v, "{fld_name}")) {{')
                if is_opt:
                    lines.append(f'        _v["{fld_name}"] = null;')
                else:
                    lines.append(f'        throw("[Cryo JSON] missing required field \'{fld_name}\' for type \'{base}\'");')
                lines.append('    } else {')
                lines.append(f'        any _fv_{fld_name} = _v["{fld_name}"];')
                if is_opt:
                    lines.append(f'        if (_fv_{fld_name} != null) {{')
                else:
                    lines.append(f'        if (_fv_{fld_name} == null) {{ throw("[Cryo JSON] invalid field \'{fld_name}\' for type \'{base}\': expected {fld_type}"); }}')
                if fbase == 'int':
                    lines.append(f'            if (typeof(_fv_{fld_name}) != "int") {{ throw("[Cryo JSON] invalid field \'{fld_name}\' for type \'{base}\': expected {fld_type}"); }}')
                elif fbase == 'number':
                    lines.append(f'            string _ft_{fld_name} = typeof(_fv_{fld_name}); if (_ft_{fld_name} != "int" && _ft_{fld_name} != "number") {{ throw("[Cryo JSON] invalid field \'{fld_name}\' for type \'{base}\': expected {fld_type}"); }}')
                    lines.append(f'            _v["{fld_name}"] = to_number(_fv_{fld_name});')
                elif fbase == 'string':
                    lines.append(f'            if (typeof(_fv_{fld_name}) != "string") {{ throw("[Cryo JSON] invalid field \'{fld_name}\' for type \'{base}\': expected {fld_type}"); }}')
                elif fbase == 'bool':
                    lines.append(f'            if (typeof(_fv_{fld_name}) != "bool") {{ throw("[Cryo JSON] invalid field \'{fld_name}\' for type \'{base}\': expected {fld_type}"); }}')
                elif fbase.endswith('[]') or fbase.startswith('map<') or fbase in self._struct_field_types:
                    sub_idx = self._json_validator(fbase)
                    if sub_idx is not None:
                        lines.append(f'            _v["{fld_name}"] = __jval_{sub_idx}(_fv_{fld_name});')
                if is_opt:
                    lines.append('        }')
                lines.append('    }')
        lines.append("    return _v;")
        lines.append("}")

        from lexer import Lexer as _Lexer
        from parser import Parser as _Parser
        prog = _Parser(_Lexer('\n'.join(lines)).tokenize()).parse()
        fn_decl = prog.statements[0]
        self._pending_lambdas[pending_slot] = (fname, fn_decl.params, fn_decl.body)
        return idx

    def _compile_lambda(self, lam: Lambda):
        """Reserve a function index for a lambda and queue its body, so its
        position in the function table equals its index. Returns
        (index, captured_names).

        Captured variables become LEADING parameters of the synthetic function;
        at the creation site the enclosing frame pushes their current values and
        OP_CLOSURE bundles them into the function value."""
        captured = self._captures_of(lam)
        idx = len(self._fnindex)
        name = f"__lambda_{idx}"
        self._fnindex[name] = idx
        # the synthetic function's params are: captured..., then declared
        params = [("any", c) for c in captured] + list(lam.params)
        self._pending_lambdas.append((name, params, lam.body))
        return idx, captured

    def _captures_of(self, lam: Lambda):
        """Free variables of `lam` that must be captured from the enclosing frame.

        Capture is BY VALUE. To guarantee this can never disagree with the
        go/node backends (which capture by reference), a captured variable must
        be "effectively final" — never reassigned in the enclosing function.
        Otherwise the two would observe different values and Pyro parity breaks."""
        bound = {pn for _pt, pn in lam.params}
        used, declared = set(), set()
        self._walk_names(lam.body, used, declared)
        free = used - bound - declared
        # names resolvable without a closure: globals, enum members, functions, builtins
        free -= (set(self._global_consts) | set(self._enum_consts)
                 | set(self._enum_maps) | set(self._globals))   # 11.1
        free -= set(self._fnindex) | set(NATIVES)
        free -= {'print', 'len', 'has', 'keys', 'assert', 'throw'}
        # only enclosing LOCALS can be captured; anything else is an unknown name
        captured = sorted(n for n in free if n in self._cur.locals)
        unknown = sorted(free - set(captured))
        if unknown:
            raise CodeGenPyroError(
                f"lambda references unknown name(s) {unknown}")
        reassigned = sorted(c for c in captured if c in self._assigned_names)
        if reassigned:
            raise CodeGenPyroError(
                f"lambda captures {reassigned}, which is reassigned in the enclosing "
                f"function. Captured variables must be effectively final in the pyro "
                f"backend (capture is by value, so a later write would be invisible "
                f"here but visible with --backend go/node). Copy it into a new "
                f"variable and capture that instead.")
        return captured

    def _collect_assigned(self, node, out: set):
        """Names written to anywhere in a subtree (assignment/compound/increment)."""
        if isinstance(node, list):
            for x in node:
                self._collect_assigned(x, out)
            return
        if not isinstance(node, Node):
            return
        if isinstance(node, (Assignment, CompoundAssignment, Increment)):
            out.add(node.name)
        for fld in getattr(node, '__dataclass_fields__', {}):
            self._collect_assigned(getattr(node, fld), out)

    def _walk_names(self, node, used: set, declared: set):
        """Collect Identifier names (used) and VarDecl names (declared) in a subtree."""
        if isinstance(node, list):
            for x in node:
                self._walk_names(x, used, declared)
            return
        if not isinstance(node, Node):
            return
        if isinstance(node, Identifier):
            used.add(node.name)
        elif isinstance(node, CallExpr):
            used.add(node.callee)          # a called name is a use too
        elif isinstance(node, (VarDecl, ConstDecl)):
            declared.add(node.name)
        elif isinstance(node, Lambda):
            declared.update(pn for _pt, pn in node.params)   # nested lambda's own params
        for fld in getattr(node, '__dataclass_fields__', {}):
            self._walk_names(getattr(node, fld), used, declared)

    # ── statements ──────────────────────────────────────────

    def _mark_line(self, line):
        # line marker (pseudo-instruction of size zero, like a label).
        # Assembly transforms into pc->line entries of the debugging section.
        if line and line != self._cur_line:
            self._cur_line = line
            self._cur.code.append((-2, line))

    def _stmt(self, n: Node):
        self._mark_line(getattr(n, 'line', 0))
        if   isinstance(n, ConstDecl):
            # non-literal const (or local): treated as immutable variable
            slot = self._slot(n.name)
            self._expr(n.value)
            self._emit(OP_STORE, slot)
        elif isinstance(n, VarDecl):            self._var(n)
        elif isinstance(n, Assignment):         self._assign(n)
        elif isinstance(n, IndexAssignment):    self._index_assign(n)
        elif isinstance(n, FieldAssignment):    self._field_assign(n)
        elif isinstance(n, CompoundAssignment): self._compound(n)
        elif isinstance(n, Increment):          self._incr(n)
        elif isinstance(n, Return):             self._return(n)
        elif isinstance(n, If):                 self._if(n)
        elif isinstance(n, While):              self._while(n)
        elif isinstance(n, DoWhile):            self._do_while(n)
        elif isinstance(n, For):                self._for(n)
        elif isinstance(n, ForEach):            self._foreach(n)
        elif isinstance(n, Switch):             self._switch(n)
        elif isinstance(n, MatchStatement):     self._match(n)
        elif isinstance(n, Break):              self._break()
        elif isinstance(n, Continue):           self._continue()
        elif isinstance(n, Assert):             self._assert(n)
        elif isinstance(n, TryCatch):           self._try(n)
        elif isinstance(n, (SafetyBlock, Block)):
            for s in n.body: self._stmt(s)
        elif isinstance(n, ForeignBlock):
            self._foreign_block(n)
        elif isinstance(n, CallExpr) and n.callee == 'throw':
            arg = n.args[0] if n.args else Literal('null', None)
            self._expr(arg); self._emit(OP_THROW)
        elif isinstance(n, TryExpr):
            self._try_prop(n); self._emit(OP_POP)   # discards the Ok value
        elif isinstance(n, (CallExpr, MethodCallExpr)):
            self._expr(n); self._emit(OP_POP)   # discards result
        else:
            raise CodeGenPyroError(
                f"'{type(n).__name__}' not supported in the pyro backend (use --backend go).")

    def _foreign_block(self, n: ForeignBlock):
        """Phase 18 — Execute bridged foreign blocks (>Python, >Node, >Shell)
        directly on the Pyro VM via native 80 (`polyglot_exec`), passing any
        `<k = v>` structure parameters as JSON in `CRYO_INPUT` / stdin."""
        lang = n.lang.strip().lower()
        if lang not in _BRIDGED_FOREIGN_LANGS:
            raise CodeGenPyroError(
                f"foreign block '>{n.lang}(...)' is not supported in the pyro backend "
                f"(use --backend {lang} or bridged languages: python, node, shell).")
        # Build preamble for declared foreign `library >node/python pkg<`
        # and auto-marshal in-scope Cryo variables referenced directly when
        # no explicit `<k = v>` bindings are provided.
        preamble = []
        lib_names = set()
        if lang in ('node', 'js', 'javascript'):
            for lib in self._foreign_libs.get('node', []):
                ident = re.sub(r'[^A-Za-z0-9_$]', '_', lib.split('/')[-1])
                lib_names.add(ident)
                preamble.append(f'const {ident} = require("{lib}");')
        elif lang in ('python', 'py'):
            for lib in self._foreign_libs.get('python', []):
                ident = lib.split('.')[0]
                lib_names.add(ident)
                preamble.append(f'import {lib}')

        # Build input JSON from optional <k = v> bindings (or auto-captured vars)
        if n.params:
            pairs = [(Literal('string', k), Identifier(v)) for k, v in n.params]
            in_expr = CallExpr('json_encode', [MapLiteral(pairs)], line=getattr(n, 'line', 0))
        else:
            auto_vars = []
            if lang in ('node', 'js', 'javascript', 'python', 'py'):
                stripped = re.sub(
                    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`',
                    ' ', n.code)
                seen = set()
                for vname in list(self._cur.locals.keys()) + list(self._globals.keys()):
                    if vname in seen or vname.startswith('__') or vname in lib_names:
                        continue
                    seen.add(vname)
                    if not re.search(rf'(?<![.\w$]){re.escape(vname)}(?![\w$])', stripped):
                        continue
                    if lang in ('node', 'js', 'javascript') and re.search(
                            rf'\b(?:const|let|var|function)\s+{re.escape(vname)}\b', stripped):
                        continue
                    auto_vars.append(vname)
            if auto_vars:
                pairs = [(Literal('string', v), Identifier(v)) for v in auto_vars]
                in_expr = CallExpr('json_encode', [MapLiteral(pairs)], line=getattr(n, 'line', 0))
                if lang in ('node', 'js', 'javascript'):
                    preamble.append('const __cryo_in = JSON.parse(process.env.CRYO_INPUT || "{}");')
                    for v in auto_vars:
                        preamble.append(f'const {v} = __cryo_in["{v}"];')
                else:
                    preamble.append('import json as _cj, os as _co')
                    preamble.append('_cryo_in = _cj.loads(_co.environ.get("CRYO_INPUT", "{}"))')
                    for v in auto_vars:
                        preamble.append(f'{v} = _cryo_in["{v}"]')
            else:
                in_expr = Literal('string', '{}')
        code_str = ('\n'.join(preamble) + '\n' + n.code) if preamble else n.code
        # Call polyglot_exec(lang, code, input_json), store into temp local,
        # print stdout (if any) and throw on non-zero exit.
        tmp = f"__pg_{len(self._cur.locals)}"
        slot = self._slot(tmp)
        self._expr(CallExpr('polyglot_exec', [
            Literal('string', lang),
            Literal('string', code_str),
            in_expr,
        ], line=getattr(n, 'line', 0)))
        self._emit(OP_STORE, slot)
        # if (!res["ok"]) { throw("[Polyglot Error] " + res["stderr"]); }
        l_ok = self._label()
        self._emit(OP_LOAD, slot)
        self._emit(OP_CONST, self._const(TAG_STR, 'ok'))
        self._emit(OP_INDEX)
        self._emit(OP_JMPT, l_ok)
        self._emit(OP_CONST, self._const(TAG_STR, f"[Polyglot {lang}] "))
        self._emit(OP_LOAD, slot)
        self._emit(OP_CONST, self._const(TAG_STR, 'stderr'))
        self._emit(OP_INDEX)
        self._emit(OP_ADD)
        self._emit(OP_THROW)
        self._place(l_ok)
        # if (len(res["stdout"]) > 0) { print(trim_trailing_nl); }
        out_name = f"__pg_out_{len(self._cur.locals)}"
        out_slot = self._slot(out_name)
        self._emit(OP_LOAD, slot)
        self._emit(OP_CONST, self._const(TAG_STR, 'stdout'))
        self._emit(OP_INDEX)
        self._emit(OP_STORE, out_slot)
        l_done = self._label()
        self._emit(OP_LOAD, out_slot)
        self._emit(OP_LEN)
        self._emit(OP_CONST, self._const(TAG_INT, 0))
        self._emit(OP_GT)
        self._emit(OP_JMPF, l_done)
        # strip a single trailing '\n' (or '\r\n') before OP_PRINT adds '\n'
        self._expr(CallExpr('replace', [Identifier(out_name), Literal('string', '\r\n'), Literal('string', '\n')]))
        self._emit(OP_STORE, out_slot)
        l_nstrip = self._label()
        self._emit(OP_LOAD, out_slot)
        self._emit(OP_CONST, self._const(TAG_STR, '\n'))
        self._emit(OP_NATIVE, (36, 2))  # ends_with
        self._emit(OP_JMPF, l_nstrip)
        self._emit(OP_LOAD, out_slot)
        self._emit(OP_CONST, self._const(TAG_INT, 0))
        self._emit(OP_LOAD, out_slot)
        self._emit(OP_LEN)
        self._emit(OP_CONST, self._const(TAG_INT, 1))
        self._emit(OP_SUB)
        self._emit(OP_NATIVE, (18, 3))  # substr
        self._emit(OP_STORE, out_slot)
        self._place(l_nstrip)
        self._emit(OP_LOAD, out_slot)
        self._emit(OP_PRINT)
        self._place(l_done)

    def _try_is_optional(self, operand) -> bool:
        """Whether `operand?` works on an optional `T?` rather than a Result.

        The operand's declared type when it is a call to a user function, else
        the enclosing function's return type: `?` returns whatever it failed on,
        so a function returning `T?` can only be propagating a null."""
        if isinstance(operand, CallExpr) and operand.callee in self._ret_types:
            t = self._ret_types[operand.callee] or ''
        else:
            t = self._cur_ret or ''
        return t.endswith('?')

    def _try_prop(self, n):
        """Error propagation 'expr?' (Phase 8.3): evaluates the operand, and if the
        variant is Ok leaves the val0 payload on top; otherwise, the function
        returns early with the value (Err). On an optional `T?` a null returns
        null early and any other value is left as is (node does the same).
        Leaves the Ok value on top of the stack."""
        self._ntmp += 1
        tmp = self._slot(f"__try{self._ntmp}")
        self._expr(n.operand)
        self._emit(OP_STORE, tmp)
        l_ok = self._label()
        if self._try_is_optional(n.operand):
            # Indexing "tag" here used to abort the VM with "indexing a
            # non-indexable value" for every `maybe()?` on a T?.
            self._emit(OP_LOAD, tmp)
            self._emit(OP_NULL)
            self._emit(OP_NE)
            self._emit(OP_JMPT, l_ok)
            self._emit(OP_NULL); self._leave_and_ret()
            self._place(l_ok)
            self._emit(OP_LOAD, tmp)
            return
        self._emit(OP_LOAD, tmp)
        self._emit(OP_CONST, self._const(TAG_STR, "tag"))
        self._emit(OP_INDEX)
        self._emit(OP_CONST, self._const(TAG_STR, "Ok"))
        self._emit(OP_EQ)
        self._emit(OP_JMPT, l_ok)                 # tag == "Ok" -> unpacks
        self._emit(OP_LOAD, tmp); self._leave_and_ret()   # else: propagates the Err
        self._place(l_ok)
        self._emit(OP_LOAD, tmp)
        self._emit(OP_CONST, self._const(TAG_STR, "val0"))
        self._emit(OP_INDEX)                      # top = tmp["val0"]

    def _var(self, n: VarDecl):
        # 11.1 — a top-level declaration initialises module state; the same
        # syntax inside a function declares an ordinary local, which shadows.
        is_module = id(n) in self._toplevel_vars
        slot = self._globals[n.name] if is_module else self._slot(n.name)
        if isinstance(n.value, TryExpr):
            self._try_prop(n.value)
        elif n.value is not None:
            self._expr(n.value)
        else:
            self._emit(OP_NULL)
        self._emit(OP_SETGLOBAL if is_module else OP_STORE, slot)

    def _assign(self, n: Assignment):
        if isinstance(n.value, TryExpr):
            self._try_prop(n.value)
        else:
            self._expr(n.value)
        self._store_name(n.name)

    def _index_assign(self, n: IndexAssignment):
        # cont[key] = val
        self._expr(n.obj)
        self._expr(n.index)
        self._expr(n.value)
        self._emit(OP_SETIDX)

    def _field_assign(self, n: FieldAssignment):
        # obj.field = val (struct is a map at runtime)
        self._expr(n.obj)
        self._emit(OP_CONST, self._const(TAG_STR, n.field))
        self._expr(n.value)
        self._emit(OP_SETIDX)

    def _foreach(self, n: ForEach):
        # for (T x in iter): iterates by index (arrays; maps via keys(m))
        #   __it = iter; __i = 0
        #   while (__i < len(__it)) { x = __it[__i]; <body>; __i++ }
        self._ntmp += 1
        it = self._slot(f"__it{self._ntmp}")
        ix = self._slot(f"__i{self._ntmp}")
        xs = self._slot(n.var_name)
        self._expr(n.iterable); self._emit(OP_STORE, it)
        self._emit(OP_CONST, self._const(TAG_INT, 0)); self._emit(OP_STORE, ix)
        l_cond = self._label(); l_cont = self._label(); l_end = self._label()
        self._place(l_cond)
        self._emit(OP_LOAD, ix)
        self._emit(OP_LOAD, it); self._emit(OP_LEN)
        self._emit(OP_LT)
        self._emit(OP_JMPF, l_end)
        # x = __it[__i]
        self._emit(OP_LOAD, it); self._emit(OP_LOAD, ix); self._emit(OP_INDEX)
        self._emit(OP_STORE, xs)
        self._loop_stack.append((l_end, l_cont, len(self._tries)))
        for s in n.body: self._stmt(s)
        self._loop_stack.pop()
        self._place(l_cont)
        # __i++
        self._emit(OP_LOAD, ix)
        self._emit(OP_CONST, self._const(TAG_INT, 1)); self._emit(OP_ADD)
        self._emit(OP_STORE, ix)
        self._emit(OP_JMP, l_cond)
        self._place(l_end)

    def _compound(self, n: CompoundAssignment):
        base = n.op[:-1]                       # '+=' -> '+'
        self._expr(BinaryExpr(base, Identifier(n.name), n.value))
        self._store_name(n.name)

    def _incr(self, n: Increment):
        op = '+' if n.op == '++' else '-'
        self._expr(BinaryExpr(op, Identifier(n.name), Literal('int', 1)))
        self._store_name(n.name)

    def _return(self, n: Return):
        if isinstance(n.value, TryExpr):
            self._try_prop(n.value)
        elif n.value is not None:
            self._expr(n.value)
        else:
            self._emit(OP_NULL)
        self._leave_and_ret()

    def _leave_and_ret(self):
        """RET with the value on top of the stack, out of any open `try`."""
        if any(final for _h, final in self._tries):
            self._ntmp += 1
            tmp = self._slot(f"__ret{self._ntmp}")
            self._emit(OP_STORE, tmp)
            self._leave_tries(0)
            self._emit(OP_LOAD, tmp)
        else:
            self._leave_tries(0)
        self._emit(OP_RET)

    def _if(self, n: If):
        l_else = self._label()
        l_end = self._label()
        self._expr(n.condition)
        self._emit(OP_JMPF, l_else)
        for s in n.then_body: self._stmt(s)
        self._emit(OP_JMP, l_end)
        self._place(l_else)
        if n.else_body:
            for s in n.else_body: self._stmt(s)
        self._place(l_end)

    def _while(self, n: While):
        l_cond = self._label()
        l_end = self._label()
        self._place(l_cond)
        self._expr(n.condition)
        self._emit(OP_JMPF, l_end)
        self._loop_stack.append((l_end, l_cond, len(self._tries)))
        for s in n.body: self._stmt(s)
        self._loop_stack.pop()
        self._emit(OP_JMP, l_cond)
        self._place(l_end)

    def _do_while(self, n: DoWhile):
        l_top = self._label()
        l_cond = self._label()
        l_end = self._label()
        self._place(l_top)
        self._loop_stack.append((l_end, l_cond, len(self._tries)))
        for s in n.body: self._stmt(s)
        self._loop_stack.pop()
        self._place(l_cond)
        self._expr(n.condition)
        self._emit(OP_JMPT, l_top)
        self._place(l_end)

    def _for(self, n: For):
        l_cond = self._label()
        l_cont = self._label()
        l_end = self._label()
        if n.init: self._stmt(n.init)
        self._place(l_cond)
        if n.condition:
            self._expr(n.condition)
            self._emit(OP_JMPF, l_end)
        self._loop_stack.append((l_end, l_cont, len(self._tries)))
        for s in n.body: self._stmt(s)
        self._loop_stack.pop()
        self._place(l_cont)
        if n.update: self._stmt(n.update)
        self._emit(OP_JMP, l_cond)
        self._place(l_end)

    def _switch(self, n: Switch):
        l_end = self._label()
        self._loop_stack.append((l_end, None, len(self._tries)))
        subj_slot = self._slot(f"__sw{self._nlabels}")
        self._expr(n.subject)
        self._emit(OP_STORE, subj_slot)
        case_labels = [self._label() for _ in n.cases]
        l_default = self._label()
        for lbl, case in zip(case_labels, n.cases):
            for v in case.values:
                self._emit(OP_LOAD, subj_slot)
                self._expr(v)
                self._emit(OP_EQ)
                self._emit(OP_JMPT, lbl)
        self._emit(OP_JMP, l_default)
        for lbl, case in zip(case_labels, n.cases):
            self._place(lbl)
            for s in case.body: self._stmt(s)
            self._emit(OP_JMP, l_end)
        self._place(l_default)
        if n.default_body:
            for s in n.default_body: self._stmt(s)
        self._place(l_end)
        self._loop_stack.pop()

    def _match(self, n: MatchStatement):
        l_end = self._label()
        subj_slot = self._slot(f"__match{self._nlabels}")
        self._expr(n.subject)
        self._emit(OP_STORE, subj_slot)
        next_case_label = self._label()
        for idx, case in enumerate(n.cases):
            if idx > 0:
                self._place(next_case_label)
                next_case_label = self._label()
            if case.pattern_name == '_':
                for s in case.body: self._stmt(s)
                self._emit(OP_JMP, l_end)
                continue
            self._emit(OP_LOAD, subj_slot)
            self._emit(OP_CONST, self._const(TAG_STR, "tag"))
            self._emit(OP_INDEX)
            short_name = variant_tag(case.pattern_name,
                                     self._member_to_enum.get(case.pattern_name))
            self._emit(OP_CONST, self._const(TAG_STR, short_name))
            self._emit(OP_EQ)
            self._emit(OP_JMPF, next_case_label)
            for vidx, var_name in enumerate(case.pattern_vars):
                self._emit(OP_LOAD, subj_slot)
                self._emit(OP_CONST, self._const(TAG_STR, f"val{vidx}"))
                self._emit(OP_INDEX)
                vslot = self._slot(var_name)
                self._emit(OP_STORE, vslot)
            for s in case.body: self._stmt(s)
            self._emit(OP_JMP, l_end)
        self._place(next_case_label)
        self._place(l_end)

    def _break(self):
        if not self._loop_stack:
            raise CodeGenPyroError("'break' out of loop/switch")
        l_end, _cont, tries = self._loop_stack[-1]
        self._leave_tries(tries)
        self._emit(OP_JMP, l_end)

    def _continue(self):
        # A `switch` is a level for `break` and not for `continue`, which goes
        # to the loop around it. It used to stop at the switch, so the rest of
        # the loop body ran for an element the program had asked to skip.
        for _end, l_cont, tries in reversed(self._loop_stack):
            if l_cont is not None:
                self._leave_tries(tries)
                self._emit(OP_JMP, l_cont)
                return
        raise CodeGenPyroError("'continue' out of loop")

    def _leave_tries(self, down_to: int):
        """Emit what leaving the open `try` blocks takes, innermost first, for a
        jump that ends up outside all but the first `down_to` of them: drop each
        handler still installed, and run each `finally`.

        Without it the handler stayed behind after a `break`, and the next
        `throw` of the program landed in a `catch` it had already left."""
        saved = self._tries
        for i in range(len(saved) - 1, down_to - 1, -1):
            handlers, final = saved[i]
            for _ in range(handlers):
                self._emit(OP_TRYPOP)
            self._tries = saved[:i]          # the `finally` runs outside its try
            for s in final or []:
                self._stmt(s)
        self._tries = saved

    def _assert(self, n: Assert):
        # 12.8 — the message is an EXPRESSION, not a string literal.
        #
        # It used to be used only when it was a string `Literal`, with a generic
        # "assert failed (line N)" substituted otherwise — so
        # `assert(n == 4, "n was " + to_string(n))` reported nothing about n,
        # while go and node both printed "n was 5". The expression was never
        # even evaluated. A message that looks dynamic and silently is not is
        # worse than not supporting one at all.
        #
        # OP_ASSERT already stringifies whatever Value it pops, so emitting the
        # expression is the whole fix; no opcode or VM change is involved.
        # 12.12 — and the message is evaluated ONLY when the assertion fails.
        #
        # OP_ASSERT pops cond then msg, so the straightforward encoding has to
        # push the message FIRST and therefore always evaluates it. An assertion
        # that holds should cost nothing, and a message that is only valid when
        # the condition is true (an index, say) must not abort the passing run.
        #
        # So: test the condition, jump clear when it holds, and only then build
        # the message and fail with a constant false. The abort text is
        # unchanged, which matters because it is compared against the other
        # engines byte for byte.
        l_end = self._label()
        self._expr(n.condition)
        self._emit(OP_JMPT, l_end)              # holds -> skip everything below
        if n.message is None:
            self._emit(OP_CONST, self._const(TAG_STR, f"assert failed (line {n.line})"))
        else:
            self._expr(n.message)               # msg on top
        self._emit(OP_FALSE)                    # cond above the msg: always fails
        self._emit(OP_ASSERT)
        self._place(l_end)

    def _try(self, n: TryCatch):
        # TRYPUSH -> catch; <try>; TRYPOP; JMP finally; catch:; <catch>; finally:
        #
        # With a `finally` the whole thing sits inside a second handler, which
        # runs the block and throws again: that is the path of a `throw` from
        # the catch. A jump out (return, break, continue) runs it on its way,
        # in _leave_tries.
        final = n.finally_body or None
        if final:
            self._ntmp += 1
            exc = self._slot(f"__exc{self._ntmp}")
            l_rethrow = self._label()
            self._emit(OP_TRYPUSH, (l_rethrow, exc))
            self._tries.append((1, final))
        l_catch = self._label()
        l_finally = self._label()
        slot = self._slot(n.catch_name) if n.catch_name else _NO_SLOT
        self._emit(OP_TRYPUSH, (l_catch, slot))
        self._tries.append((1, None))
        for s in n.try_body:
            self._stmt(s)
        self._tries.pop()
        self._emit(OP_TRYPOP)
        self._emit(OP_JMP, l_finally)
        self._place(l_catch)             # the thrown value has already been saved in the slot
        if n.catch_body:
            for s in n.catch_body:
                self._stmt(s)
        self._place(l_finally)
        if final:
            self._tries.pop()
            self._emit(OP_TRYPOP)
            for s in final:
                self._stmt(s)
            l_done = self._label()
            self._emit(OP_JMP, l_done)
            self._place(l_rethrow)
            for s in final:
                self._stmt(s)
            self._emit(OP_LOAD, exc)
            self._emit(OP_THROW)
            self._place(l_done)

    # ── expressions ──────────────────────────────────────────

    def _expr(self, n: Node):
        if isinstance(n, TryExpr):
            raise CodeGenPyroError(
                "propagation '?' is only supported at the assignment level, "
                "declaration, return or expression-statement — not nested.")
        if isinstance(n, Literal):
            self._literal(n); return
        if isinstance(n, SpawnExpr):
            # 12.5 — `spawn e` is compiled as a zero-argument closure over `e`,
            # then OP_SPAWN. Reusing the lambda path rather than inventing a
            # second capture mechanism is what makes `spawn` work on an
            # arbitrary expression and not just on a call: the free variables of
            # `e` are exactly a lambda's, and _captures_of already refuses the
            # one case where pyro and go would disagree — capturing a variable
            # that is later reassigned, since pyro captures by value and go by
            # reference.
            self._expr(Lambda([], None, [Return(n.expr)], getattr(n, 'line', 0)))
            self._emit(OP_SPAWN)
            return
        if isinstance(n, AwaitExpr):
            self._expr(n.expr)
            self._emit(OP_AWAIT)
            return
        if isinstance(n, Lambda):
            idx, captured = self._compile_lambda(n)
            if not captured:
                self._emit(OP_PUSHFN, idx)
            else:
                # push the captured values from the current frame, then bundle
                # them into a closure (captured BY VALUE — see _captures_of)
                for c in captured:
                    self._emit(OP_LOAD, self._get_slot(c))
                self._emit(OP_CLOSURE, (idx, len(captured)))
            return
        if isinstance(n, CallValueExpr):
            # calling the result of an expression: push the function value,
            # then the args, then CALL_VALUE
            self._expr(n.callee)
            for a in n.args:
                self._expr(a)
            self._emit(OP_CALL_VALUE, len(n.args))
            return
        if isinstance(n, Identifier):
            if n.name in self._enum_maps and n.name not in self._cur.locals:
                self._emit(OP_CONST, self._const(TAG_STR, "tag"))
                self._emit(OP_CONST, self._const(TAG_STR, self._enum_maps[n.name]))
                self._emit(OP_NEWMAP, 1)
                return
            # a top-level function name used as a value -> function value
            if n.name in self._fnindex and n.name not in self._cur.locals:
                self._emit(OP_PUSHFN, self._fnindex[n.name])
                return
            if n.name in self._enum_consts:      # enum member -> const int
                self._emit(OP_CONST, self._const(TAG_INT, self._enum_consts[n.name]))
                return
            # global const inlined (visible in any function), except if
            # there is a local variable with the same name (shadow)
            if n.name in self._global_consts and n.name not in self._cur.locals:
                self._literal(self._global_consts[n.name])
                return
            if self._is_global(n.name):
                self._emit(OP_GETGLOBAL, self._globals[n.name]); return
            self._emit(OP_LOAD, self._get_slot(n.name)); return
        if isinstance(n, UnaryExpr):
            self._expr(n.operand)
            if   n.op == '-': self._emit(OP_NEG)
            elif n.op == '!': self._emit(OP_NOT)
            elif n.op == '~': self._emit(OP_BNOT)
            else: raise CodeGenPyroError(f"unary '{n.op}' not supported")
            return
        if isinstance(n, UnwrapExpr):
            # x! : aborts if null, else returns the value (COALESCE w/ THROW)
            self._expr(n.operand)
            self._emit(OP_UNWRAP); return
        if isinstance(n, CastExpr):
            # Phase 16 / B5 (L-05): validate `json_decode(s) as T` against T's schema.
            if isinstance(n.expr, CallExpr) and n.expr.callee == 'json_decode':
                vidx = self._json_validator(n.target_type)
                self._expr(n.expr)
                if vidx is not None:
                    self._emit(OP_CALL, (vidx, 1))
                return
            self._expr(n.expr); return
        if isinstance(n, BinaryExpr):
            self._binary(n); return
        if isinstance(n, TernaryExpr):
            l_else = self._label(); l_end = self._label()
            self._expr(n.condition); self._emit(OP_JMPF, l_else)
            self._expr(n.then_value); self._emit(OP_JMP, l_end)
            self._place(l_else); self._expr(n.else_value)
            self._place(l_end)
            return
        if isinstance(n, CallExpr):
            self._call(n); return
        if isinstance(n, ArrayLiteral):
            for e in n.elements: self._expr(e)
            self._emit(OP_NEWARR, len(n.elements)); return
        if isinstance(n, MapLiteral):
            for k, v in n.pairs:
                self._expr(k); self._expr(v)
            self._emit(OP_NEWMAP, len(n.pairs)); return
        if isinstance(n, StructInit):
            # struct = map of string keys (field name)
            for fname, val in n.fields:
                self._emit(OP_CONST, self._const(TAG_STR, fname))
                self._expr(val)
            self._emit(OP_NEWMAP, len(n.fields)); return
        if isinstance(n, IndexAccess):
            self._expr(n.obj); self._expr(n.index); self._emit(OP_INDEX); return
        if isinstance(n, FieldAccess):
            if n.field == 'length':
                self._expr(n.obj); self._emit(OP_LEN); return
            # 12.9 — `Status.ATIVO` is a qualified ENUM MEMBER, not a field
            # read. Without this it compiled `Status` as a variable and failed
            # with "variable 'Status' not declared".
            #
            # Resolved from the existing table rather than by registering enum
            # NAMES: the prescan already keys every member under its qualified
            # spelling, so `Status_ATIVO` is the whole lookup. A variable of the
            # same name still wins — a struct value called `Status` with a
            # field `ATIVO` must keep reading its field.
            if isinstance(n.obj, Identifier) and n.obj.name not in self._cur.locals \
                    and not self._is_global(n.obj.name):
                qual = f"{n.obj.name}_{n.field}"
                if qual in self._enum_consts:
                    self._emit(OP_CONST, self._const(TAG_INT, self._enum_consts[qual]))
                    return
            self._expr(n.obj)
            self._emit(OP_CONST, self._const(TAG_STR, n.field))
            self._emit(OP_INDEX); return
        if isinstance(n, MethodCallExpr):
            self._method(n); return
        raise CodeGenPyroError(
            f"expression '{type(n).__name__}' not supported in the pyro backend.")

    def _method(self, n: MethodCallExpr):
        m = n.method
        if m == 'push':
            self._expr(n.obj)
            self._expr(n.args[0] if n.args else Literal('null', None))
            self._emit(OP_APPEND); return       # pushes new size
        if m in ('length', 'size'):
            self._expr(n.obj); self._emit(OP_LEN); return
        if m in self._fn_fields:
            # `obj.campo(args)` with a function-typed field: read the field
            # (structs are maps), push the args, CALL_VALUE — the same
            # sequence as calling any other function value.
            self._expr(n.obj)
            self._emit(OP_CONST, self._const(TAG_STR, m))
            self._emit(OP_INDEX)
            for a in n.args:
                self._expr(a)
            self._emit(OP_CALL_VALUE, len(n.args))
            return
        raise CodeGenPyroError(
            f"method '.{m}()' not supported in pyro backend.")

    def _literal(self, n: Literal):
        if n.kind == 'int':    self._emit(OP_CONST, self._const(TAG_INT, int(n.value)))
        elif n.kind == 'float': self._emit(OP_CONST, self._const(TAG_FLT, float(n.value)))
        elif n.kind == 'string': self._emit(OP_CONST, self._const(TAG_STR, n.value))
        elif n.kind == 'bool':  self._emit(OP_TRUE if n.value else OP_FALSE)
        elif n.kind == 'null':  self._emit(OP_NULL)
        else: raise CodeGenPyroError(f"literal '{n.kind}' not supported")

    _BINOP = {
        '+': OP_ADD, '-': OP_SUB, '*': OP_MUL, '/': OP_DIV, '%': OP_MOD,
        '&': OP_BAND, '|': OP_BOR, '^': OP_BXOR, '<<': OP_SHL, '>>': OP_SHR,
        '==': OP_EQ, '!=': OP_NE, '<': OP_LT, '>': OP_GT, '<=': OP_LE, '>=': OP_GE,
    }

    def _binary(self, n: BinaryExpr):
        if n.op == '&&':
            l_false = self._label(); l_end = self._label()
            self._expr(n.left);  self._emit(OP_JMPF, l_false)
            self._expr(n.right); self._emit(OP_JMPF, l_false)
            self._emit(OP_TRUE); self._emit(OP_JMP, l_end)
            self._place(l_false); self._emit(OP_FALSE)
            self._place(l_end); return
        if n.op == '||':
            l_true = self._label(); l_end = self._label()
            self._expr(n.left);  self._emit(OP_JMPT, l_true)
            self._expr(n.right); self._emit(OP_JMPT, l_true)
            self._emit(OP_FALSE); self._emit(OP_JMP, l_end)
            self._place(l_true); self._emit(OP_TRUE)
            self._place(l_end); return
        if n.op == '??':
            # a ?? b : a if a != null, else b (simple evaluation of both)
            self._expr(n.left)
            self._expr(n.right)
            self._emit(OP_COALESCE); return
        op = self._BINOP.get(n.op)
        if op is None:
            raise CodeGenPyroError(f"operator '{n.op}' not supported in the pyro backend")
        self._expr(n.left)
        self._expr(n.right)
        self._emit(op)

    def _call(self, n: CallExpr):
        if n.callee == 'print':
            if not n.args:
                self._emit(OP_PRINTLN)
                self._emit(OP_NULL)     # expression value (discarded in stmt)
                return
            self._expr(n.args[0])
            self._emit(OP_PRINT)
            self._emit(OP_NULL)
            return
        if n.callee == 'len' and len(n.args) == 1:
            self._expr(n.args[0]); self._emit(OP_LEN); return
        if n.callee == 'has' and len(n.args) == 2:
            self._expr(n.args[0]); self._expr(n.args[1]); self._emit(OP_HAS); return
        if n.callee == 'keys' and len(n.args) == 1:
            self._expr(n.args[0]); self._emit(OP_KEYS); return
        # calling a function-valued local variable: load it, then the args,
        # then CALL_VALUE (a local shadows a top-level function of the same name)
        if n.callee in self._cur.locals:
            self._emit(OP_LOAD, self._get_slot(n.callee))
            for a in n.args:
                self._expr(a)
            self._emit(OP_CALL_VALUE, len(n.args))
            return
        # 11.1 — the same, for a function value held in MODULE state. Only when
        # the name is not also a declared function, which keeps a plain
        # `fn foo()` call resolving to a direct CALL.
        if self._is_global(n.callee) and n.callee not in self._fnindex:
            self._emit(OP_GETGLOBAL, self._globals[n.callee])
            for a in n.args:
                self._expr(a)
            self._emit(OP_CALL_VALUE, len(n.args))
            return
        # user-defined functions shadow the native builtins (so a program may
        # define its own `fn sum(...)` etc. without colliding with the stdlib)
        fi = self._fnindex.get(n.callee)
        if fi is not None:
            for a in n.args:
                self._expr(a)
            self._emit(OP_CALL, (fi, len(n.args)))
            return
        # VM native builtins (math, conversions, strings, collections, …)
        nat = NATIVES.get(n.callee)
        if nat is not None:
            nid, argc = nat
            if len(n.args) != argc:
                raise CodeGenPyroError(
                    f"'{n.callee}' expects {argc} argument(s), got {len(n.args)}")
            for a in n.args:
                self._expr(a)
            self._emit(OP_NATIVE, (nid, argc))
            return
        if n.callee in self.extra_natives:
            for a in n.args:
                self._expr(a)
            if n.callee not in self._fnindex:
                f = _Func(n.callee, len(n.args))
                f.index = len(self._funcs)
                self._funcs.append(f)
                self._fnindex[n.callee] = f.index
            self._emit(OP_CALL, (self._fnindex[n.callee], len(n.args)))
            return
        raise CodeGenPyroError(
            f"function '{n.callee}' unknown in pyro backend "
            f"(builtins: print, len, has, keys, {', '.join(sorted(NATIVES))}).")

    # ── bytecode optimizer ──────────────────────────────
    #  Peephole over the (op, arg) list of each function. Since the
    #  jumps reference LABELS (resolved only in _assemble),
    #  removing/folding instructions is safe — the labels remain
    #  intact and reanchor at the right offsets.

    def _optimize_all(self):
        for f in self._funcs:
            code = f.code
            for _ in range(8):                 # iterates until stable
                code, c1 = self._fold_pass(code)
                code, c2 = self._dce_pass(code)
                code, c3 = self._peephole_pass(code)
                if not (c1 or c2 or c3):
                    break
            f.code = code
        self._prune_consts()

    def _prune_consts(self):
        # removes from the pool the constants that no one references anymore
        # (e.g.: intermediate operands that folding made dead)
        used = set()
        for f in self._funcs:
            for (op, arg) in f.code:
                if op == OP_CONST:
                    used.add(arg)
        remap, new_consts = {}, []
        for old, c in enumerate(self._consts):
            if old in used:
                remap[old] = len(new_consts)
                new_consts.append(c)
        for f in self._funcs:
            f.code = [(op, remap[arg]) if op == OP_CONST else (op, arg)
                      for (op, arg) in f.code]
        self._consts = new_consts
        self._const_idx = {c: i for i, c in enumerate(new_consts)}

    def _fold_pass(self, code):
        out, i, changed = [], 0, False
        n = len(code)
        while i < n:
            # unary: CONST a ; NEG|BNOT
            if (i + 1 < n and code[i][0] == OP_CONST
                    and code[i + 1][0] in (OP_NEG, OP_BNOT)):
                r = self._fold_unary(code[i + 1][0], self._consts[code[i][1]])
                if r is not None:
                    out.append(r); i += 2; changed = True; continue
            # binary: CONST a ; CONST b ; <op>
            if (i + 2 < n and code[i][0] == OP_CONST and code[i + 1][0] == OP_CONST
                    and code[i + 2][0] in _FOLD_BIN):
                r = self._fold_binary(code[i + 2][0],
                                      self._consts[code[i][1]],
                                      self._consts[code[i + 1][1]])
                if r is not None:
                    out.append(r); i += 3; changed = True; continue
            out.append(code[i]); i += 1
        return out, changed

    def _fold_unary(self, opc, ca):
        t, v = ca
        if opc == OP_NEG and t in (TAG_INT, TAG_FLT):
            if t == TAG_INT:
                r = -v
                return (OP_CONST, self._const(TAG_INT, r)) if _I64_MIN <= r <= _I64_MAX else None
            return (OP_CONST, self._const(TAG_FLT, -v))
        if opc == OP_BNOT and t == TAG_INT:
            return (OP_CONST, self._const(TAG_INT, ~v))
        return None

    def _fold_binary(self, opc, ca, cb):
        ta, a = ca
        tb, b = cb
        numeric = ta in (TAG_INT, TAG_FLT) and tb in (TAG_INT, TAG_FLT)
        both_int = ta == TAG_INT and tb == TAG_INT
        both_str = ta == TAG_STR and tb == TAG_STR
        # comparisons -> bool
        if opc in (OP_EQ, OP_NE):
            if not (numeric or both_str):
                return None
            r = (a == b) if opc == OP_EQ else (a != b)
            return (OP_TRUE if r else OP_FALSE, None)
        if opc in (OP_LT, OP_GT, OP_LE, OP_GE):
            if not (numeric or both_str):
                return None
            r = {OP_LT: a < b, OP_GT: a > b, OP_LE: a <= b, OP_GE: a >= b}[opc]
            return (OP_TRUE if r else OP_FALSE, None)
        # string literal concatenation
        if both_str and opc == OP_ADD:
            return (OP_CONST, self._const(TAG_STR, a + b))
        if not numeric:
            return None
        # arithmetic / bitwise
        if opc == OP_ADD:   r = a + b
        elif opc == OP_SUB: r = a - b
        elif opc == OP_MUL: r = a * b
        elif opc == OP_DIV:
            if both_int or b == 0:      # int/int and div-by-zero: leave to runtime
                return None
            r = a / b
        elif opc in (OP_BAND, OP_BOR, OP_BXOR, OP_SHL, OP_SHR):
            if not both_int:
                return None
            if opc in (OP_SHL, OP_SHR) and not (0 <= b <= 63):
                return None
            r = {OP_BAND: a & b, OP_BOR: a | b, OP_BXOR: a ^ b,
                 OP_SHL: a << b, OP_SHR: a >> b}[opc]
        else:
            return None
        if both_int:
            if not (_I64_MIN <= r <= _I64_MAX):   # would overflow int64: runtime resolves
                return None
            return (OP_CONST, self._const(TAG_INT, int(r)))
        return (OP_CONST, self._const(TAG_FLT, float(r)))

    def _dce_pass(self, code):
        out, reachable, changed = [], True, False
        for entry in code:
            op = entry[0]
            if op == -1:                    # LABEL: rewires the flow
                reachable = True
                out.append(entry); continue
            if reachable:
                out.append(entry)
                if op in (OP_JMP, OP_RET, OP_HALT):
                    reachable = False
            else:
                changed = True              # dead instruction, discarded
        return out, changed

    def _peephole_pass(self, code):
        # Phase 25: map label.id -> next real instruction index (skipping labels/line markers)
        # so jump-to-jump chains (JMP -> JMP, JMPF/JMPT -> JMP) collapse in O(n).
        n = len(code)
        lbl_target = {}
        for idx, (op, arg) in enumerate(code):
            if op == -1:
                j = idx + 1
                while j < n and code[j][0] in (-1, -2):
                    j += 1
                if j < n and code[j][0] == OP_JMP:
                    lbl_target[arg.id] = code[j][1]

        def _chase(lbl):
            seen = {lbl.id}
            cur = lbl
            for _ in range(8):
                nxt = lbl_target.get(cur.id)
                if nxt is None or nxt.id in seen:
                    break
                seen.add(nxt.id)
                cur = nxt
            return cur

        out, i, changed = [], 0, False
        while i < n:
            op = code[i][0]
            # pure push followed by POP: eliminates both
            if (i + 1 < n and op in _PUSH_PURE and code[i + 1][0] == OP_POP):
                i += 2; changed = True; continue
            # Self-assignment no-op: LOAD slot ; STORE slot -> eliminated
            if (i + 1 < n and op == OP_LOAD and code[i + 1][0] == OP_STORE
                    and code[i][1] == code[i + 1][1]):
                i += 2; changed = True; continue
            # NOT + JMPF -> JMPT, NOT + JMPT -> JMPF (truthiness-identical)
            if i + 1 < n and op == OP_NOT:
                nxt = code[i + 1][0]
                if nxt == OP_JMPF:
                    out.append((OP_JMPT, _chase(code[i + 1][1])))
                    i += 2; changed = True; continue
                if nxt == OP_JMPT:
                    out.append((OP_JMPF, _chase(code[i + 1][1])))
                    i += 2; changed = True; continue
            # Constant boolean branch folding (e.g. `while (true)` -> bare loop)
            if i + 1 < n and op in (OP_TRUE, OP_FALSE):
                nxt = code[i + 1][0]
                if (op == OP_TRUE and nxt == OP_JMPF) or (op == OP_FALSE and nxt == OP_JMPT):
                    i += 2; changed = True; continue
                if (op == OP_FALSE and nxt == OP_JMPF) or (op == OP_TRUE and nxt == OP_JMPT):
                    out.append((OP_JMP, _chase(code[i + 1][1])))
                    i += 2; changed = True; continue
            # Redundant double-negation of boolean before conditional jump
            if (i + 2 < n and op == OP_NOT and code[i + 1][0] == OP_NOT
                    and code[i + 2][0] in (OP_JMPF, OP_JMPT)):
                out.append((code[i + 2][0], _chase(code[i + 2][1])))
                i += 3; changed = True; continue
            # Jump-to-jump threading on JMP / JMPF / JMPT
            if op in (OP_JMP, OP_JMPF, OP_JMPT):
                orig = code[i][1]
                chased = _chase(orig)
                if chased is not orig:
                    code[i] = (op, chased)
                    changed = True
            # JMP to the label immediately ahead (only labels between them)
            if op == OP_JMP:
                tgt = code[i][1]
                j = i + 1
                hit = False
                while j < n and code[j][0] in (-1, -2):
                    if code[j][0] == -1 and code[j][1] is tgt:
                        hit = True; break
                    j += 1
                if hit:
                    i += 1; changed = True; continue
            out.append(code[i]); i += 1
        return out, changed

    # ── final assembly (.pyro) ──────────────────────────────

    def _assemble(self) -> bytes:
        if self.optimize:
            self._optimize_all()
        # registers function names in the pool BEFORE serializing consts
        for f in self._funcs:
            self._const(TAG_STR, f.name)
        # layout: instruction offsets, labels and line markers
        label_off: Dict[int, int] = {}
        debug = []     # (offset, line) — debugging section
        flat = []      # (op, arg, offset)
        offset = 0
        for f in self._funcs:
            f.entry = offset
            for (op, arg) in f.code:
                if op == -1:                    # LABEL
                    label_off[arg.id] = offset
                elif op == -2:                  # line marker (0 bytes)
                    if not debug or debug[-1][0] != offset:
                        debug.append((offset, arg))
                else:
                    flat.append((op, arg, offset))
                    offset += _isize(op)
        code_len = offset

        code = bytearray()
        for (op, arg, off) in flat:
            code.append(op)
            if op in (OP_CONST, OP_LOAD, OP_STORE, OP_NEWARR, OP_NEWMAP,
                      OP_GETGLOBAL, OP_SETGLOBAL):
                code += struct.pack('<H', arg)
            elif op in (OP_JMP, OP_JMPF, OP_JMPT):
                rel = label_off[arg.id] - (off + 5)   # 1 opcode + 4 (i32)
                code += struct.pack('<i', rel)
            elif op == OP_CALL:
                fi, argc = arg
                code += struct.pack('<H', fi)
                code.append(argc & 0xFF)
            elif op == OP_NATIVE:
                nid, argc = arg
                code.append(nid & 0xFF)
                code.append(argc & 0xFF)
            elif op == OP_TRYPUSH:
                lbl, slot = arg
                rel = label_off[lbl.id] - (off + 7)   # 1 opcode + 6 (i32 + u16)
                code += struct.pack('<i', rel)
                code += struct.pack('<H', slot)
            elif op == OP_PUSHFN:
                code += struct.pack('<H', arg)
            elif op == OP_CALL_VALUE:
                code.append(arg & 0xFF)
            elif op == OP_CLOSURE:
                fi, ncap = arg
                code += struct.pack('<H', fi)
                code.append(ncap & 0xFF)
        assert len(code) == code_len

        flags = 0
        if self.encode:
            flags |= _FLAG_ENCODED
            code = self._xor_encode(code)
        if debug:
            flags |= _FLAG_DEBUG
        if self.sandbox:
            flags |= _FLAG_SANDBOX
        if self.assets:
            flags |= _FLAG_ASSETS
        if self._perms:
            flags |= _FLAG_PERMS
        if self.sign_key:
            flags |= _FLAG_SIGNED

        out = bytearray()
        out += _MAGIC
        out.append(_VERSION)
        out.append(flags)
        # constants
        out += struct.pack('<H', len(self._consts))
        for tag, val in self._consts:
            out.append(tag)
            if tag == TAG_INT:   out += struct.pack('<q', int(val))
            elif tag == TAG_FLT: out += struct.pack('<d', float(val))
            elif tag == TAG_BOOL: out.append(1 if val else 0)
            elif tag == TAG_STR:
                b = val.encode('utf-8')
                # v3 widened this length u16 -> u32, lifting the old 64 KB cap
                # (ISSUES/16). The guard stays: 4 GB is not a real program, and a
                # bare struct.error would name neither the cause nor the constant.
                if len(b) > 0xFFFFFFFF:
                    head = val[:60].replace('\n', '\\n')
                    raise CodeGenPyroError(
                        f"string constant of {len(b)} bytes exceeds the .pyro limit "
                        f"(starts: \"{head}…\"). Split it, or load it at runtime "
                        f"with read_file().")
                out += struct.pack('<I', len(b)); out += b
        # functions
        out += struct.pack('<H', len(self._funcs))
        for f in self._funcs:
            nameidx = self._const_idx[(TAG_STR, f.name)]
            out += struct.pack('<H', nameidx)
            out += struct.pack('<I', f.entry)
            out.append(f.nparams & 0xFF)
            out += struct.pack('<H', len(f.locals))
        # entry
        out += struct.pack('<H', self._fnindex[_ENTRY_KEY])
        # code
        out += struct.pack('<I', code_len)
        out += code
        # debugging section (pc -> line), if any
        if debug:
            out += struct.pack('<I', len(debug))
            for pc, line in debug:
                out += struct.pack('<I', pc)
                out += struct.pack('<I', line)
        # 11.9 — embedded assets, LAST so a reader that does not know the flag
        # never reaches them. Names are sorted: the container must be
        # reproducible, and the bootstrap fixed point depends on it.
        if self.assets:
            out += struct.pack('<I', len(self.assets))
            for name in sorted(self.assets):
                nb = name.encode('utf-8')
                data = self.assets[name]
                out += struct.pack('<I', len(nb)); out += nb
                out += struct.pack('<I', len(data)); out += data
        # 11.12 — declared permissions, in the same syntax PYRO_POLICY uses so
        # there is one format to learn and one parser to trust. Sorted, for a
        # reproducible container.
        if self._perms:
            spec = ';'.join(
                f"{_PERM_CAP[k]}={','.join(sorted(set(v)))}"
                for k, v in sorted(self._perms.items()) if v)
            pb = spec.encode('utf-8')
            out += struct.pack('<I', len(pb)); out += pb
        # 11.14 — the signature is LAST, and covers every byte before it:
        # magic, flags, constants, code, debug, assets and permissions. Placing
        # it anywhere else would leave part of the file outside what is signed,
        # and the permissions section is exactly the part an attacker would
        # want to edit.
        if self.sign_key:
            out += hmac.new(self.sign_key, bytes(out), hashlib.sha256).digest()
        return bytes(out)

    @staticmethod
    def _xor_encode(code: bytes) -> bytes:
        # Light obfuscation layer (NOT strong encryption): XOR rolling
        # with key derived from a fixed seed. The VM applies the inverse.
        out = bytearray(len(code))
        k = 0x5A
        for i, b in enumerate(code):
            out[i] = b ^ k
            k = (k * 31 + 7 + b) & 0xFF
        return bytes(out)
