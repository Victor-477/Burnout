# ============================================================
#  selfhost_ast.py — the reference AST as S-expressions
#
#  The oracle for selfhost/parser.cryo: `ser` writes each node of the reference
#  parser in the form the parser written in Cryo prints, and the suites compare
#  the two statement by statement. A new shape is written HERE first.
# ============================================================
from lexer import Lexer
from parser import Parser
from ast_nodes import (
    FunctionDecl, VarDecl, Assignment, Return, If, While,
    BinaryExpr, UnaryExpr, TernaryExpr, CallExpr, Identifier, Literal,
    # 11.28 — the constructs the self-hosted parser gained
    For, ForEach, Break, Continue, CompoundAssignment, Increment,
    ArrayLiteral, IndexAccess, IndexAssignment, FieldAccess, FieldAssignment,
    StructDecl, StructInit, EnumDecl, MatchStatement, Block,
    # 12.6 — the desugarings and remaining shapes
    TryCatch, Switch, SwitchCase, Lambda, MapLiteral, CastExpr,
    ModuleImport, TraitDecl, SpawnExpr, AwaitExpr,
    # 28 — the new syntax
    TypeAliasDecl, NamedArg, MethodCallExpr, CallValueExpr, UnwrapExpr,
    ConstDecl, DoWhile, ImplDecl,
)


def _tparams(n):
    """13.3 — " (tparams T U)", or "" when the declaration is not generic.

    Emitted only when non-empty so every non-generic declaration keeps the
    exact shape 11.28 and 12.6 already assert."""
    tps = getattr(n, 'type_params', None) or []
    if not tps:
        return ""
    bounds = getattr(n, 'type_bounds', None) or {}
    return " (tparams" + "".join(
        " " + (f"{t}:{bounds[t]}" if t in bounds else t) for t in tps) + ")"


def _opt(n):
    return "" if n is None else " " + ser(n)


def ser(n):
    """Serializes the reference AST into the SAME S-expression as the Cryo parser."""
    if isinstance(n, FunctionDecl):
        defs = n.defaults or [None] * len(n.params)
        params = "".join(f" (p {pt} {pn}{_opt(d)})" for (pt, pn), d in zip(n.params, defs))
        ret = n.return_type or "void"
        body = "".join(" " + ser(s) for s in n.body)
        # 13.3 — a bound travels with its parameter (`T:Ord`); the reference
        # keeps type_params and type_bounds in step, so splitting them here
        # would let the two drift without this comparison noticing.
        return f"(fn {n.name}{_tparams(n)} (params{params}) {ret} (body{body}))"
    if isinstance(n, VarDecl):
        init = ser(n.value) if n.value is not None else "nil"
        return f"(var {n.var_type} {n.name} {init})"
    if isinstance(n, Assignment):
        return f"(assign {n.name} {ser(n.value)})"
    if isinstance(n, Return):
        return "(return nil)" if n.value is None else f"(return {ser(n.value)})"
    if isinstance(n, If):
        s = f"(if {ser(n.condition)} (then" + "".join(" " + ser(x) for x in n.then_body) + ")"
        if n.else_body is not None:
            if len(n.else_body) == 1 and isinstance(n.else_body[0], If):
                s += " (else " + ser(n.else_body[0]) + ")"
            else:
                s += " (else" + "".join(" " + ser(x) for x in n.else_body) + ")"
        return s + ")"
    if isinstance(n, While):
        return f"(while {ser(n.condition)} (body" + "".join(" " + ser(x) for x in n.body) + "))"
    if isinstance(n, BinaryExpr):
        return f"(bin {n.op} {ser(n.left)} {ser(n.right)})"
    if isinstance(n, UnaryExpr):
        return f"(un {n.op} {ser(n.operand)})"
    if isinstance(n, TernaryExpr):
        return f"(tern {ser(n.condition)} {ser(n.then_value)} {ser(n.else_value)})"
    if isinstance(n, CallExpr):
        targs = getattr(n, 'type_args', None) or []
        ta = (" (targs" + "".join(" " + t for t in targs) + ")") if targs else ""
        return f"(call {n.callee}{ta}" + "".join(" " + ser(a) for a in n.args) + ")"
    if isinstance(n, Identifier):
        return f"(id {n.name})"
    if isinstance(n, Literal):
        if n.kind == "int":    return f"(int {n.value})"
        if n.kind == "float":  return f"(float {n.value})"
        if n.kind == "string": return f"(str {n.value})"
        if n.kind == "bool":   return f"(bool {'true' if n.value else 'false'})"
        if n.kind == "null":   return "(null)"

    # ── 11.28 ──────────────────────────────────────────────
    # Each shape below is also produced by parser.cryo. They are written here
    # first, deliberately: the reference AST is the ORACLE, so the Cryo parser
    # is made to match it rather than the two being defined together.
    if isinstance(n, For):
        init = ser(n.init) if n.init is not None else "nil"
        cond = ser(n.condition) if n.condition is not None else "nil"
        upd = ser(n.update) if n.update is not None else "nil"
        body = "".join(" " + ser(x) for x in n.body)
        return f"(for {init} {cond} {upd} (body{body}))"
    if isinstance(n, ForEach):
        vt = n.var_type or "-"
        body = "".join(" " + ser(x) for x in n.body)
        return f"(foreach {vt} {n.var_name} {ser(n.iterable)} (body{body}))"
    if isinstance(n, Break):
        return "(break)"
    if isinstance(n, Continue):
        return "(continue)"
    if isinstance(n, CompoundAssignment):
        return f"(cassign {n.op} {n.name} {ser(n.value)})"
    if isinstance(n, Increment):
        return f"(incr {n.op} {n.name})"
    if isinstance(n, IndexAssignment):
        return f"(setidx {ser(n.obj)} {ser(n.index)} {ser(n.value)})"
    if isinstance(n, FieldAssignment):
        return f"(setfield {ser(n.obj)} {n.field} {ser(n.value)})"
    if isinstance(n, ArrayLiteral):
        return "(arr" + "".join(" " + ser(e) for e in n.elements) + ")"
    if isinstance(n, IndexAccess):
        return f"(idx {ser(n.obj)} {ser(n.index)})"
    if isinstance(n, FieldAccess):
        return f"(field {ser(n.obj)} {n.field})"
    if isinstance(n, StructDecl):
        fs = "".join(f" (f {f.field_type} {f.name}{_opt(f.default)})" for f in n.fields)
        return f"(struct {n.name}{_tparams(n)} (fields{fs}))"
    if isinstance(n, StructInit):
        fs = f" (base {ser(n.base)})" if n.base is not None else ""
        fs += "".join(f" (fv {k} {ser(v)})" for k, v in n.fields)
        return f"(new {n.struct_name}{fs})"
    if isinstance(n, EnumDecl):
        ms = "".join(" (m " + m.name
                     + "".join(" " + t for t in (m.fields or [])) + ")"
                     for m in n.members)
        return f"(enum {n.name}{ms})"
    if isinstance(n, MatchStatement):
        cs = ""
        for c in n.cases:
            vs = "".join(" " + v for v in (c.pattern_vars or []))
            body = "".join(" " + ser(x) for x in c.body)
            cs += f" (case {c.pattern_name} (vars{vs}) (body{body}))"
        return f"(match {ser(n.subject)}{cs})"
    if isinstance(n, Block):
        return "(block" + "".join(" " + ser(x) for x in n.body) + ")"

    # ── 12.6 ──────────────────────────────────────────────
    # The constructs 11.28 left out. Same rule as above: the reference AST is
    # the oracle and parser.cryo is made to match it.
    if isinstance(n, TryCatch):
        tb = "".join(" " + ser(x) for x in n.try_body)
        cb = "".join(" " + ser(x) for x in (n.catch_body or []))
        out = (f"(try (body{tb}) (catch {n.catch_type or '-'} "
               f"{n.catch_name or '-'} (body{cb}))")
        if n.finally_body is not None:
            out += "(finally (body" + "".join(" " + ser(x) for x in n.finally_body) + "))"
            out = out.replace(")(finally", ") (finally")
        return out + ")"
    if isinstance(n, Switch):
        cs = ""
        for c in n.cases:
            vs = "".join(" " + ser(v) for v in c.values)
            body = "".join(" " + ser(x) for x in c.body)
            cs += f" (case (vals{vs}) (body{body}))"
        out = f"(switch {ser(n.subject)}{cs}"
        if n.default_body is not None:
            out += " (default (body" + "".join(" " + ser(x) for x in n.default_body) + "))"
        return out + ")"
    if isinstance(n, Lambda):
        ps = "".join(f" (p {pt} {pn})" for (pt, pn) in n.params)
        body = "".join(" " + ser(x) for x in n.body)
        return f"(lam (params{ps}) (body{body}))"
    if isinstance(n, MapLiteral):
        return "(map" + "".join(f" (kv {ser(k)} {ser(v)})" for k, v in n.pairs) + ")"
    if isinstance(n, CastExpr):
        return f"(cast {ser(n.expr)} {n.target_type})"
    if isinstance(n, ModuleImport):
        return f"(import {n.path} {n.alias or '-'})"
    if isinstance(n, SpawnExpr):
        return f"(spawn {ser(n.expr)})"
    if isinstance(n, AwaitExpr):
        return f"(await {ser(n.expr)})"
    if isinstance(n, TraitDecl):
        ms = ""
        for m in n.methods:
            ps = "".join(f" (p {pt} {pn})" for (pt, pn) in m.params)
            ms += f" (m {m.name} (params{ps}) {m.return_type or 'void'})"
        return f"(trait {n.name}{ms})"

    # ── 28 ────────────────────────────────────────────────
    if isinstance(n, TypeAliasDecl):
        return f"(alias {n.name} {n.target_type})"
    if isinstance(n, NamedArg):
        return f"(named {n.name} {ser(n.value)})"
    if isinstance(n, MethodCallExpr):
        return f"(mcall {ser(n.obj)} {n.method}" + "".join(" " + ser(a) for a in n.args) + ")"
    if isinstance(n, CallValueExpr):
        return f"(callv {ser(n.callee)}" + "".join(" " + ser(a) for a in n.args) + ")"
    if isinstance(n, UnwrapExpr):
        return f"(unwrap {ser(n.operand)})"
    if isinstance(n, ConstDecl):
        return f"(const {n.var_type} {n.name} {ser(n.value)})"
    if isinstance(n, DoWhile):
        return "(do (body" + "".join(" " + ser(x) for x in n.body) + f") {ser(n.condition)})"
    if isinstance(n, ImplDecl):
        return f"(impl {n.trait_name or '-'} {n.target_type}" + "".join(" " + ser(m) for m in n.methods) + ")"
    return f"(? {type(n).__name__})"


def reference_ast(src):
    prog = Parser(Lexer(src).tokenize()).parse()
    return [ser(s) for s in prog.statements]
