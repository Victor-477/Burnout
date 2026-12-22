# ============================================================
#  Cryo Compiler — IEC 61131-3 Structured Text (ST) &
#  Siemens TIA Portal SCL Code Generator (Phase 16 / A7)
#
#  Target: Industrial PLCs (CODESYS ST & Siemens TIA Portal SCL)
#  Supported deterministic subset:
#    int (DINT), bool (BOOL), number (LREAL), structs (UDT),
#    payload-less enums, functions (FUNCTION / FUNCTION_BLOCK),
#    if/else, while, for, switch, match (over enums), module
#    state (mapped to FUNCTION_BLOCK VAR state).
#
#  Refused BY CLASS (never leaked as invalid ST/SCL):
#    dynamic strings, maps, closures/first-class functions,
#    HTTP, files/OS, concurrency (spawn/await), LLM/agent.
#
#  Honest note: output is deterministic, shape-tested IEC 61131-3
#  ST / TIA Portal SCL source — not compiled by a physical PLC
#  vendor compiler on this host.
# ============================================================
from typing import Dict, List, Optional, Set, Tuple

from ast_nodes import (
    Program, Node, FunctionDecl, StructDecl, EnumDecl, ConstDecl, SkillDecl,
    VarDecl, Assignment, CompoundAssignment, IndexAssignment, FieldAssignment,
    Increment, Return, If, While, For, DoWhile, ForEach, Block, TryCatch,
    Switch, MatchStatement, Break, Continue, Assert, SafetyBlock, ForeignBlock,
    Import, ModuleImport, Library, PermissionsDecl, BinaryExpr, TernaryExpr,
    CastExpr, UnwrapExpr, TryExpr, SpawnExpr, AwaitExpr, MapLiteral, UnaryExpr,
    CallExpr, CallValueExpr, MethodCallExpr, FieldAccess, IndexAccess,
    ArrayLiteral, StructInit, Identifier, Literal, Lambda,
)


class CodeGenSTError(Exception):
    pass


_ST_TYPES = {
    'int': 'DINT',
    'number': 'LREAL',
    'bool': 'BOOL',
    'void': 'VOID',
}

_ST_KEYWORDS = {
    'AND', 'ARRAY', 'AT', 'BEGIN', 'BOOL', 'BY', 'CASE', 'CONSTANT', 'DINT',
    'DO', 'ELSE', 'ELSIF', 'END_CASE', 'END_FOR', 'END_FUNCTION',
    'END_FUNCTION_BLOCK', 'END_IF', 'END_REPEAT', 'END_STRUCT', 'END_TYPE',
    'END_VAR', 'END_WHILE', 'EXIT', 'FALSE', 'FOR', 'FUNCTION',
    'FUNCTION_BLOCK', 'IF', 'INT', 'LINT', 'LREAL', 'MOD', 'NOT', 'OF', 'OR',
    'PROGRAM', 'REAL', 'REPEAT', 'RETURN', 'STRING', 'STRUCT', 'THEN', 'TO',
    'TRUE', 'TYPE', 'UNTIL', 'VAR', 'VAR_INPUT', 'VAR_OUTPUT', 'VAR_IN_OUT',
    'VAR_TEMP', 'WHILE', 'XOR',
}

_REFUSED_BUILTIN_CLASSES: Dict[str, str] = {
    # Dynamic strings
    'to_string': 'dynamic strings', 'upper': 'dynamic strings',
    'lower': 'dynamic strings', 'trim': 'dynamic strings',
    'contains': 'dynamic strings', 'find': 'dynamic strings',
    'replace': 'dynamic strings', 'substr': 'dynamic strings',
    'split': 'dynamic strings', 'join': 'dynamic strings',
    'starts_with': 'dynamic strings', 'ends_with': 'dynamic strings',
    'repeat': 'dynamic strings', 'pad_start': 'dynamic strings',
    'pad_end': 'dynamic strings', 'url_encode': 'dynamic strings',
    'url_decode': 'dynamic strings', 'json_encode': 'dynamic strings',
    'json_decode': 'dynamic strings',
    # Maps / dynamic containers
    'has': 'maps', 'keys': 'maps', 'remove': 'maps',
    # HTTP
    'http_get': 'HTTP', 'http_post': 'HTTP', 'http_serve': 'HTTP',
    'http_listen': 'HTTP', 'http_accept': 'HTTP', 'http_respond': 'HTTP',
    # Files / OS
    'read_file': 'file I/O', 'write_file': 'file I/O',
    'append_file': 'file I/O', 'write_file_atomic': 'file I/O',
    'write_bytes': 'file I/O', 'file_exists': 'file I/O',
    'is_dir': 'file I/O', 'list_dir': 'file I/O', 'make_dir': 'file I/O',
    'delete_file': 'file I/O', 'file_size': 'file I/O',
    'env': 'OS/file I/O', 'exec': 'OS/file I/O', 'args': 'OS/file I/O',
    'pyro_read': 'file I/O', 'pyro_write_file': 'file I/O',
    'pyro_exec': 'OS/file I/O', 'pyro_env': 'OS/file I/O',
    'pyro_args': 'OS/file I/O', 'pyro_open': 'OS/file I/O',
    # LLM / Agent
    'llm': 'LLM/agent', 'llm_call': 'LLM/agent', 'llm_try': 'LLM/agent',
    'llm_stream': 'LLM/agent', 'llm_next': 'LLM/agent', 'llm_token': 'LLM/agent',
    'llm_close': 'LLM/agent', 'agent': 'LLM/agent', 'agent_call': 'LLM/agent',
    'agent_try': 'LLM/agent', 'schema_of': 'LLM/agent', 'tools': 'LLM/agent',
    'tools_json': 'LLM/agent', 'tool_get': 'LLM/agent', 'skills': 'LLM/agent',
    'skill_get': 'LLM/agent', 'skill_has': 'LLM/agent', 'skills_json': 'LLM/agent',
}


def stid(name: str) -> str:
    return name + '_v' if name.upper() in _ST_KEYWORDS else name


class CodeGenST:
    """Generates IEC 61131-3 Structured Text (`codesys`) or TIA Portal SCL (`scl`)."""

    def __init__(self, dialect: str = 'codesys', safe: bool = True):
        self.dialect = dialect.lower() if dialect else 'codesys'
        if self.dialect not in ('codesys', 'scl'):
            raise CodeGenSTError(f"unknown ST dialect '{dialect}' (use 'codesys' or 'scl')")
        self.safe = safe
        self._out: List[str] = []
        self._indent = 0
        self._structs: Dict[str, StructDecl] = {}
        self._enums: Dict[str, Dict[str, int]] = {}
        self._enum_members: Dict[str, int] = {}
        self._module_vars: Dict[str, VarDecl] = {}
        self._consts: Dict[str, ConstDecl] = {}
        self._cur_fn_name: Optional[str] = None
        self._cur_fn_is_fb: bool = False
        self._cur_fn_ret: Optional[str] = None

    def _err(self, cls_name: str, detail: str = ''):
        extra = f" ({detail})" if detail else ""
        raise CodeGenSTError(
            f"IEC 61131-3 ST/SCL backend refuses {cls_name}{extra} — PLCs require a "
            f"bounded, deterministic subset; use --backend pyro, --backend go, or --backend c."
        )

    def _emit(self, line: str = ''):
        if line:
            self._out.append('    ' * self._indent + line)
        else:
            self._out.append('')

    def _st_type(self, t: Optional[str], where: str = '') -> str:
        if not t or t == 'void':
            return 'VOID'
        if t == 'string':
            self._err('dynamic strings', where or 'type string')
        if t.startswith('map<'):
            self._err('maps', where or t)
        if t.startswith('fn('):
            self._err('closures / function values', where or t)
        if t.startswith('future<'):
            self._err('concurrency (spawn/await)', where or t)
        if t.endswith('?'):
            self._err('optionals (T?)', where or t)
        if t.endswith('[]'):
            self._err('dynamic arrays (T[])', where or t)
        if t in _ST_TYPES:
            return _ST_TYPES[t]
        if t in self._structs:
            return stid(t)
        if t in self._enums:
            return stid(t) if self.dialect == 'codesys' else 'DINT'
        self._err(f"unsupported type `{t}`", where)

    def _var_ref(self, name: str) -> str:
        # In TIA Portal SCL, local/param/FB variables may be prefixed with `#`
        ident = stid(name)
        return f"#{ident}" if self.dialect == 'scl' else ident

    def generate(self, program: Program) -> str:
        # Pass 1: validate & collect declarations
        for st in program.statements:
            if isinstance(st, StructDecl):
                self._structs[st.name] = st
            elif isinstance(st, EnumDecl):
                if any(m.fields for m in st.members):
                    self._err('enums with payload data (ADTs)', st.name)
                self._enums[st.name] = {m.name: i for i, m in enumerate(st.members)}
                for i, m in enumerate(st.members):
                    self._enum_members[m.name] = i
                    self._enum_members[f"{st.name}_{m.name}"] = i
            elif isinstance(st, SkillDecl):
                self._err('LLM/agent', f'skill {st.name}')
            elif isinstance(st, VarDecl):
                self._st_type(st.var_type, f'module var {st.name}')
                self._module_vars[st.name] = st
            elif isinstance(st, ConstDecl):
                self._st_type(st.var_type, f'const {st.name}')
                self._consts[st.name] = st
            elif isinstance(st, FunctionDecl):
                if st.is_tool:
                    self._err('LLM/agent', f'tool fn {st.name}')

        header = (
            "// ============================================================\n"
            "//  Compiled from Cryo -> Siemens TIA Portal SCL (IEC 61131-3)\n"
            "// ============================================================\n"
            if self.dialect == 'scl' else
            "(* ============================================================\n"
            "   Compiled from Cryo -> CODESYS Structured Text (IEC 61131-3)\n"
            "   ============================================================ *)\n"
        )
        self._out.append(header.rstrip('\n'))
        self._emit()

        # Emit TYPE blocks for enums and structs
        for ename, members in self._enums.items():
            if self.dialect == 'codesys':
                self._emit(f"TYPE {stid(ename)} :")
                self._emit("(")
                items = list(members.items())
                for i, (mname, idx) in enumerate(items):
                    sep = "," if i < len(items) - 1 else ""
                    self._emit(f"    {stid(ename + '_' + mname)} := {idx}{sep}")
                self._emit(") DINT;")
                self._emit("END_TYPE")
                self._emit()
            else:
                self._emit(f"// Enum {ename} constants (DINT)")
                for mname, idx in members.items():
                    self._emit(f"//   {ename}_{mname} = {idx}")
                self._emit()

        for sname, sdecl in self._structs.items():
            self._emit(f"TYPE \"{stid(sname)}\"" if self.dialect == 'scl' else f"TYPE {stid(sname)} :")
            if self.dialect == 'scl':
                self._emit("VERSION : 0.1")
            self._emit("STRUCT")
            for fld in sdecl.fields:
                ft = self._st_type(fld.field_type, f"struct {sname}.{fld.name}")
                self._emit(f"    {stid(fld.name)} : {ft};")
            self._emit("END_STRUCT;")
            self._emit("END_TYPE")
            self._emit()

        # Emit functions (FUNCTION if stateless; FUNCTION_BLOCK if uses module state or void)
        fns = [st for st in program.statements if isinstance(st, FunctionDecl)]
        top_stmts = [st for st in program.statements
                     if not isinstance(st, (FunctionDecl, StructDecl, EnumDecl,
                                            ConstDecl, VarDecl, Import,
                                            ModuleImport, Library, PermissionsDecl))]

        for fn in fns:
            self._emit_fn(fn)

        # If there are module-level variables or top-level executable statements,
        # emit a PLC FUNCTION_BLOCK FB_CryoMain holding persistent VAR state!
        if self._module_vars or top_stmts or self._consts:
            self._emit_main_fb(top_stmts)

        return '\n'.join(self._out) + '\n'

    def _collect_locals(self, stmts: List[Node]) -> List[Tuple[str, str, Optional[Node]]]:
        """Collect all VarDecl inside a function/FB body for VAR_TEMP / VAR declaration."""
        found: List[Tuple[str, str, Optional[Node]]] = []
        seen: Set[str] = set()

        def walk(body):
            for s in body:
                if isinstance(s, VarDecl):
                    if s.name not in seen:
                        seen.add(s.name)
                        found.append((s.name, self._st_type(s.var_type, f'var {s.name}'), s.value))
                elif isinstance(s, If):
                    walk(s.then_body)
                    if s.else_body:
                        walk(s.else_body)
                elif isinstance(s, (While, DoWhile, Block, SafetyBlock)):
                    walk(s.body)
                elif isinstance(s, For):
                    if isinstance(s.init, VarDecl) and s.init.name not in seen:
                        seen.add(s.init.name)
                        found.append((s.init.name, self._st_type(s.init.var_type, f'for var {s.init.name}'), s.init.value))
                    walk(s.body)
                elif isinstance(s, Switch):
                    for c in s.cases:
                        walk(c.body)
                    if s.default_body:
                        walk(s.default_body)
                elif isinstance(s, MatchStatement):
                    for c in s.cases:
                        walk(c.body)
        walk(stmts)
        return found

    def _emit_fn(self, fn: FunctionDecl):
        ret_t = self._st_type(fn.return_type, f'return of {fn.name}')
        is_fb = (ret_t == 'VOID')
        self._cur_fn_name = stid(fn.name)
        self._cur_fn_is_fb = is_fb
        self._cur_fn_ret = fn.return_type

        if is_fb:
            if self.dialect == 'scl':
                self._emit(f'FUNCTION_BLOCK "{self._cur_fn_name}"')
                self._emit("{ S7_Optimized_Access := 'TRUE' }")
                self._emit("VERSION : 0.1")
            else:
                self._emit(f"FUNCTION_BLOCK {self._cur_fn_name}")
        else:
            if self.dialect == 'scl':
                self._emit(f'FUNCTION "{self._cur_fn_name}" : {ret_t}')
                self._emit("{ S7_Optimized_Access := 'TRUE' }")
                self._emit("VERSION : 0.1")
            else:
                self._emit(f"FUNCTION {self._cur_fn_name} : {ret_t}")

        if fn.params:
            self._emit("VAR_INPUT")
            for pt, pn in fn.params:
                self._emit(f"    {stid(pn)} : {self._st_type(pt, f'param {pn}')};")
            self._emit("END_VAR")

        locals_list = self._collect_locals(fn.body)
        if locals_list:
            self._emit("VAR_TEMP" if self.dialect == 'scl' else "VAR")
            for lname, ltype, _val in locals_list:
                self._emit(f"    {stid(lname)} : {ltype};")
            self._emit("END_VAR")

        if self.dialect == 'scl':
            self._emit("BEGIN")
        self._indent = 1
        for s in fn.body:
            self._gen_stmt(s)
        self._indent = 0
        self._emit("END_FUNCTION_BLOCK" if is_fb else "END_FUNCTION")
        self._emit()
        self._cur_fn_name = None

    def _emit_main_fb(self, top_stmts: List[Node]):
        self._cur_fn_name = 'FB_CryoMain'
        self._cur_fn_is_fb = True
        self._cur_fn_ret = 'void'

        if self.dialect == 'scl':
            self._emit('FUNCTION_BLOCK "FB_CryoMain"')
            self._emit("{ S7_Optimized_Access := 'TRUE' }")
            self._emit("VERSION : 0.1")
        else:
            self._emit("FUNCTION_BLOCK FB_CryoMain")

        if self._consts:
            self._emit("VAR CONSTANT")
            for cname, cdecl in self._consts.items():
                ct = self._st_type(cdecl.var_type, f'const {cname}')
                self._emit(f"    {stid(cname)} : {ct} := {self._expr(cdecl.value)};")
            self._emit("END_VAR")

        locals_top = self._collect_locals(top_stmts)
        if self._module_vars or locals_top:
            self._emit("VAR")
            for vname, vdecl in self._module_vars.items():
                vt = self._st_type(vdecl.var_type, f'module var {vname}')
                init = f" := {self._expr(vdecl.value)}" if vdecl.value is not None else ""
                self._emit(f"    {stid(vname)} : {vt}{init};")
            for lname, ltype, _ in locals_top:
                if lname not in self._module_vars:
                    self._emit(f"    {stid(lname)} : {ltype};")
            self._emit("END_VAR")

        if self.dialect == 'scl':
            self._emit("BEGIN")
        self._indent = 1
        for s in top_stmts:
            self._gen_stmt(s)
        self._indent = 0
        self._emit("END_FUNCTION_BLOCK")
        self._emit()
        self._cur_fn_name = None

    def _gen_stmt(self, n: Node):
        if isinstance(n, VarDecl):
            self._st_type(n.var_type, f'var {n.name}')
            if n.value is not None:
                if isinstance(n.value, StructInit):
                    for k, v in n.value.fields:
                        self._emit(f"{self._var_ref(n.name)}.{stid(k)} := {self._expr(v)};")
                else:
                    self._emit(f"{self._var_ref(n.name)} := {self._expr(n.value)};")
            return
        if isinstance(n, Assignment):
            if isinstance(n.value, StructInit):
                for k, v in n.value.fields:
                    self._emit(f"{self._var_ref(n.name)}.{stid(k)} := {self._expr(v)};")
            else:
                self._emit(f"{self._var_ref(n.name)} := {self._expr(n.value)};")
            return
        if isinstance(n, CompoundAssignment):
            op_key = n.op[:-1] if n.op.endswith('=') else n.op
            st_op = 'MOD' if op_key == '%' else op_key
            v = self._var_ref(n.name)
            self._emit(f"{v} := {v} {st_op} ({self._expr(n.value)});")
            return
        if isinstance(n, Increment):
            v = self._var_ref(n.name)
            op = '+' if n.op == '++' else '-'
            self._emit(f"{v} := {v} {op} 1;")
            return
        if isinstance(n, FieldAssignment):
            self._emit(f"{self._expr(n.obj)}.{stid(n.field)} := {self._expr(n.value)};")
            return
        if isinstance(n, IndexAssignment):
            self._err('dynamic array/map indexing assignment', 'a[i] = v')
        if isinstance(n, Return):
            if n.value is not None and self._cur_fn_name and not self._cur_fn_is_fb:
                target = f"#{self._cur_fn_name}" if self.dialect == 'scl' else self._cur_fn_name
                self._emit(f"{target} := {self._expr(n.value)};")
            self._emit("RETURN;")
            return
        if isinstance(n, If):
            self._emit(f"IF {self._expr(n.condition)} THEN")
            self._indent += 1
            for s in n.then_body:
                self._gen_stmt(s)
            self._indent -= 1
            cur_else = n.else_body
            while cur_else and len(cur_else) == 1 and isinstance(cur_else[0], If):
                sub = cur_else[0]
                self._emit(f"ELSIF {self._expr(sub.condition)} THEN")
                self._indent += 1
                for s in sub.then_body:
                    self._gen_stmt(s)
                self._indent -= 1
                cur_else = sub.else_body
            if cur_else:
                self._emit("ELSE")
                self._indent += 1
                for s in cur_else:
                    self._gen_stmt(s)
                self._indent -= 1
            self._emit("END_IF;")
            return
        if isinstance(n, While):
            self._emit(f"WHILE {self._expr(n.condition)} DO")
            self._indent += 1
            for s in n.body:
                self._gen_stmt(s)
            self._indent -= 1
            self._emit("END_WHILE;")
            return
        if isinstance(n, DoWhile):
            self._emit("REPEAT")
            self._indent += 1
            for s in n.body:
                self._gen_stmt(s)
            self._indent -= 1
            self._emit(f"UNTIL NOT ({self._expr(n.condition)})")
            self._emit("END_REPEAT;")
            return
        if isinstance(n, For):
            # Lower counted `for (int i = a; i < b; i++)` to native IEC FOR..TO..DO
            if (isinstance(n.init, VarDecl) and n.init.value is not None
                    and isinstance(n.condition, BinaryExpr)
                    and n.condition.op in ('<', '<=')
                    and isinstance(n.condition.left, Identifier)
                    and n.condition.left.name == n.init.name
                    and isinstance(n.update, Increment) and n.update.op == '++'
                    and n.update.name == n.init.name):
                iv = self._var_ref(n.init.name)
                start = self._expr(n.init.value)
                end_raw = self._expr(n.condition.right)
                end_e = f"({end_raw}) - 1" if n.condition.op == '<' else end_raw
                self._emit(f"FOR {iv} := {start} TO {end_e} BY 1 DO")
                self._indent += 1
                for s in n.body:
                    self._gen_stmt(s)
                self._indent -= 1
                self._emit("END_FOR;")
                return
            # General fallback: init + WHILE
            if n.init is not None:
                self._gen_stmt(n.init)
            cond = self._expr(n.condition) if n.condition is not None else "TRUE"
            self._emit(f"WHILE {cond} DO")
            self._indent += 1
            for s in n.body:
                self._gen_stmt(s)
            if n.update is not None:
                self._gen_stmt(n.update)
            self._indent -= 1
            self._emit("END_WHILE;")
            return
        if isinstance(n, ForEach):
            self._err('for-each over dynamic collections', f'for ({n.var_name} in ...)')
        if isinstance(n, Block):
            for s in n.body:
                self._gen_stmt(s)
            return
        if isinstance(n, SafetyBlock):
            for s in n.body:
                self._gen_stmt(s)
            return
        if isinstance(n, Break):
            self._emit("EXIT;")
            return
        if isinstance(n, Continue):
            self._emit("CONTINUE;")
            return
        if isinstance(n, Switch):
            self._emit(f"CASE {self._expr(n.subject)} OF")
            self._indent += 1
            for c in n.cases:
                vals = ', '.join(self._expr(v) for v in c.values)
                self._emit(f"{vals}:")
                self._indent += 1
                for s in c.body:
                    self._gen_stmt(s)
                self._indent -= 1
            if n.default_body is not None:
                self._emit("ELSE")
                self._indent += 1
                for s in n.default_body:
                    self._gen_stmt(s)
                self._indent -= 1
            self._indent -= 1
            self._emit("END_CASE;")
            return
        if isinstance(n, MatchStatement):
            self._emit(f"CASE {self._expr(n.subject)} OF")
            self._indent += 1
            for c in n.cases:
                if c.guard is not None:
                    self._err('match guards', 'if guard on match arm')
                if c.pattern_vars:
                    self._err('destructuring match on ADT enums', c.pattern_name)
                if c.pattern_name == '_':
                    self._emit("ELSE")
                else:
                    val = self._enum_members.get(c.pattern_name)
                    if val is None and '_' in c.pattern_name:
                        val = self._enum_members.get(c.pattern_name.split('_')[-1])
                    if val is None:
                        self._err('unknown enum match pattern', c.pattern_name)
                    self._emit(f"{val}:")
                self._indent += 1
                for s in c.body:
                    self._gen_stmt(s)
                self._indent -= 1
            self._indent -= 1
            self._emit("END_CASE;")
            return
        if isinstance(n, TryCatch):
            self._err('exceptions (try/catch)', 'try/catch block')
        if isinstance(n, Assert):
            self._err('runtime exceptions (assert)', 'assert(...)')
        if isinstance(n, ForeignBlock):
            lang = n.lang.strip().lower()
            if lang in ('st', 'scl', 'iec61131'):
                for line in n.code.strip().splitlines():
                    self._emit(line)
                return
            self._err('non-ST foreign blocks', f'>{n.lang}(...)')
        # Expression statement (e.g. function call)
        self._emit(self._expr(n) + ";")

    def _expr(self, node: Node) -> str:
        if isinstance(node, Literal):
            if node.kind == 'string':
                self._err('dynamic strings', repr(node.value))
            if node.kind == 'null':
                self._err('null / optionals', 'null')
            if node.kind == 'bool':
                return 'TRUE' if node.value else 'FALSE'
            if node.kind == 'int':
                return str(int(node.value))
            if node.kind == 'float':
                return repr(float(node.value))
            return str(node.value)

        if isinstance(node, Identifier):
            if node.name in self._enum_members and node.name not in self._module_vars:
                return str(self._enum_members[node.name])
            return self._var_ref(node.name)

        if isinstance(node, FieldAccess):
            if isinstance(node.obj, Identifier) and node.obj.name in self._enums:
                return str(self._enums[node.obj.name][node.field])
            return f"{self._expr(node.obj)}.{stid(node.field)}"

        if isinstance(node, UnaryExpr):
            if node.op == '!': return f"(NOT ({self._expr(node.operand)}))"
            if node.op == '-': return f"(-({self._expr(node.operand)}))"
            if node.op == '~': return f"(NOT ({self._expr(node.operand)}))"
            self._err(f"unary operator `{node.op}`")

        if isinstance(node, BinaryExpr):
            if node.op == '??':
                self._err('optionals (??)', 'null coalescing')
            l = self._expr(node.left)
            r = self._expr(node.right)
            op_map = {
                '+': '+', '-': '-', '*': '*', '/': '/', '%': 'MOD',
                '==': '=', '!=': '<>', '<': '<', '>': '>', '<=': '<=', '>=': '>=',
                '&&': 'AND', '||': 'OR', '&': 'AND', '|': 'OR', '^': 'XOR',
            }
            if node.op in op_map:
                return f"({l} {op_map[node.op]} {r})"
            self._err(f"operator `{node.op}`")

        if isinstance(node, TernaryExpr):
            return f"SEL(G := {self._expr(node.condition)}, IN0 := {self._expr(node.else_value)}, IN1 := {self._expr(node.then_value)})"

        if isinstance(node, MapLiteral):
            self._err('maps', 'map literal {...}')
        if isinstance(node, ArrayLiteral):
            self._err('dynamic arrays', 'array literal [...]')
        if isinstance(node, Lambda):
            self._err('closures / lambdas', 'lambda expression')
        if isinstance(node, CallValueExpr):
            self._err('closures / function values', 'indirect call f(a)(b)')
        if isinstance(node, (SpawnExpr, AwaitExpr)):
            self._err('concurrency (spawn/await)', type(node).__name__)
        if isinstance(node, (UnwrapExpr, TryExpr)):
            self._err('optionals / error propagation', type(node).__name__)
        if isinstance(node, IndexAccess):
            self._err('dynamic indexing', 'a[i]')
        if isinstance(node, CastExpr):
            t = self._st_type(node.target_type, f'cast as {node.target_type}')
            conv = {'DINT': 'LREAL_TO_DINT', 'LREAL': 'DINT_TO_LREAL', 'BOOL': 'DINT_TO_BOOL'}.get(t)
            if conv:
                return f"{conv}({self._expr(node.expr)})"
            return self._expr(node.expr)
        if isinstance(node, CallExpr):
            name = node.callee
            if name in _REFUSED_BUILTIN_CLASSES:
                self._err(_REFUSED_BUILTIN_CLASSES[name], f"{name}()")
            if name == 'print':
                self._err('console I/O / dynamic strings', 'print()')
            if name == 'abs': return f"ABS({self._expr(node.args[0])})"
            if name == 'sqrt': return f"SQRT({self._expr(node.args[0])})"
            if name == 'min': return f"MIN({self._expr(node.args[0])}, {self._expr(node.args[1])})"
            if name == 'max': return f"MAX({self._expr(node.args[0])}, {self._expr(node.args[1])})"
            if name == 'clamp':
                return f"LIMIT(MN := {self._expr(node.args[1])}, IN := {self._expr(node.args[0])}, MX := {self._expr(node.args[2])})"
            args = ', '.join(self._expr(a) for a in node.args)
            callee = f'"{stid(name)}"' if self.dialect == 'scl' else stid(name)
            return f"{callee}({args})"
        if isinstance(node, MethodCallExpr):
            self._err('dynamic method calls', f'.{node.method}()')

        self._err(f"unsupported expression `{type(node).__name__}`")
