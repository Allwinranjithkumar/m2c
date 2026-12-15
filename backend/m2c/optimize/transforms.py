"""Source-level optimizations applied to the typed MATLAB AST before C generation.

Both passes preserve the expression trees they move, so results are bit-identical to the
unoptimized program (the operations and their order are unchanged; only where and how
often they are evaluated changes). Validation re-checks this on every run.

  licm  loop-invariant code motion: scalar subexpressions inside a loop whose variables are
        not modified by the loop are computed once before the loop.
  cse   common-subexpression elimination: a scalar subexpression repeated within one
        assignment is computed once into a temporary.

Expressions that index arrays are never moved (a guarded index could otherwise be evaluated
out of range), and nothing is moved out of the right-hand side of && or ||.
"""
from __future__ import annotations

import copy

from ..analysis.semantic import skey
from ..matlab import ast as A

PURE_BUILTINS = {"abs", "sqrt", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan",
                 "sinh", "cosh", "tanh", "floor", "ceil", "round", "fix", "sign", "mod", "rem", "atan2", "hypot",
                 "power", "min", "max", "double", "single", "pi", "eps"}


def cost(e) -> int:
    """Rough operation count (0 for leaves)."""
    if isinstance(e, A.Bin):
        return 1 + cost(e.left) + cost(e.right)
    if isinstance(e, A.Un):
        return (1 if e.op == "-" else 1) + cost(e.operand)
    if isinstance(e, A.Index) and e.kind == "builtin":
        base = 10 if e.base.name in ("sqrt", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos",
                                     "atan", "sinh", "cosh", "tanh", "atan2", "hypot", "power") else 1
        return base + sum(cost(a) for a in e.args)
    return 0


def movable(e, modified: set) -> bool:
    if e.ty is None or not e.ty.is_scalar:
        return False
    for n in A.walk(e):
        if isinstance(n, A.Id):
            if n.name in modified:
                return False
            if hasattr(n, "call") and n.call.base.name not in PURE_BUILTINS:
                return False
        elif isinstance(n, A.Index):
            if n.kind != "builtin" or n.base.name not in PURE_BUILTINS:
                return False
            if any(not a.ty.is_scalar for a in n.args if a.ty is not None):
                return False
        elif isinstance(n, (A.EndKw, A.Range, A.Matrix, A.ColonAll)):
            return False
        elif isinstance(n, A.Bin) and n.op in ("&&", "||"):
            return False
    return True


def assigned_names(stmts) -> set:
    out = set()
    for n in A.walk(stmts):
        if isinstance(n, A.Assign):
            for t in n.targets:
                if isinstance(t, A.Id):
                    out.add(t.name)
                elif isinstance(t, A.Index) and isinstance(t.base, A.Id):
                    out.add(t.base.name)
        elif isinstance(n, A.For):
            out.add(n.var)
    return out


class Rewriter:
    def __init__(self, used_names: set):
        self.used = set(used_names)
        self.n = 0
        self.log: list[dict] = []

    def fresh(self, stem):
        while True:
            self.n += 1
            name = f"{stem}{self.n}"
            if name not in self.used:
                self.used.add(name)
                return name

    # ---------------------------------------------------------------- expression replacement
    def replace(self, e, key: str, name: str):
        """Replace every subexpression with structural key `key` by Id(name), outside && / || RHS."""
        if e is None:
            return e
        if skey(e) == key and not isinstance(e, A.Id):
            new = A.Id(name=name, line=e.line, col=e.col)
            new.ty = e.ty
            return new
        if isinstance(e, A.Bin):
            e.left = self.replace(e.left, key, name)
            if e.op not in ("&&", "||"):
                e.right = self.replace(e.right, key, name)
        elif isinstance(e, A.Un):
            e.operand = self.replace(e.operand, key, name)
        elif isinstance(e, A.Postfix):
            e.operand = self.replace(e.operand, key, name)
        elif isinstance(e, A.Index):
            e.args = [self.replace(a, key, name) for a in e.args]
        elif isinstance(e, A.Range):
            e.start = self.replace(e.start, key, name)
            e.stop = self.replace(e.stop, key, name)
            if e.step is not None:
                e.step = self.replace(e.step, key, name)
        elif isinstance(e, A.Matrix):
            e.rows = [[self.replace(x, key, name) for x in r] for r in e.rows]
        return e

    def replace_in_stmts(self, stmts, key, name):
        for s in stmts:
            if isinstance(s, A.Assign):
                s.value = self.replace(s.value, key, name)
                for i, t in enumerate(s.targets):
                    if isinstance(t, A.Index):
                        t.args = [self.replace(a, key, name) for a in t.args]
            elif isinstance(s, A.ExprStmt):
                s.expr = self.replace(s.expr, key, name)
            elif isinstance(s, A.If):
                s.clauses = [(self.replace(c, key, name), b) for c, b in s.clauses]
                for _, b in s.clauses:
                    self.replace_in_stmts(b, key, name)
                if s.orelse:
                    self.replace_in_stmts(s.orelse, key, name)
            elif isinstance(s, A.For):
                s.iter = self.replace(s.iter, key, name)
                self.replace_in_stmts(s.body, key, name)
            elif isinstance(s, A.While):
                s.cond = self.replace(s.cond, key, name)
                self.replace_in_stmts(s.body, key, name)
            elif isinstance(s, A.Switch):
                s.subject = self.replace(s.subject, key, name)
                s.cases = [(v, b) for v, b in s.cases]
                for _, b in s.cases:
                    self.replace_in_stmts(b, key, name)
                if s.otherwise:
                    self.replace_in_stmts(s.otherwise, key, name)

    # ---------------------------------------------------------------- LICM
    def candidates(self, e, modified, out: dict, in_sc_rhs=False):
        if e is None or in_sc_rhs:
            return
        if isinstance(e, (A.Bin, A.Un)) or (isinstance(e, A.Index) and e.kind == "builtin"):
            if e.const is None and cost(e) >= 2 and movable(e, modified):
                out.setdefault(skey(e), e)
                return
        if isinstance(e, A.Bin):
            self.candidates(e.left, modified, out)
            self.candidates(e.right, modified, out, in_sc_rhs=e.op in ("&&", "||"))
        elif isinstance(e, A.Un):
            self.candidates(e.operand, modified, out)
        elif isinstance(e, A.Postfix):
            self.candidates(e.operand, modified, out)
        elif isinstance(e, A.Index):
            for a in e.args:
                self.candidates(a, modified, out)

    def stmt_exprs(self, stmts):
        for s in stmts:
            if isinstance(s, A.Assign):
                yield s.value
                for t in s.targets:
                    if isinstance(t, A.Index):
                        yield from t.args
            elif isinstance(s, A.ExprStmt):
                yield s.expr
            elif isinstance(s, A.If):
                for c, b in s.clauses:
                    yield c
                    yield from self.stmt_exprs(b)
                if s.orelse:
                    yield from self.stmt_exprs(s.orelse)
            elif isinstance(s, (A.For,)):
                yield s.iter
                yield from self.stmt_exprs(s.body)
            elif isinstance(s, A.While):
                yield s.cond
                yield from self.stmt_exprs(s.body)
            elif isinstance(s, A.Switch):
                yield s.subject
                for _, b in s.cases:
                    yield from self.stmt_exprs(b)
                if s.otherwise:
                    yield from self.stmt_exprs(s.otherwise)

    def licm_block(self, stmts, fn_name) -> list:
        out = []
        for s in stmts:
            if isinstance(s, A.For):
                s.body = self.licm_block(s.body, fn_name)
                modified = assigned_names(s.body) | {s.var}
                cands: dict = {}
                for e in self.stmt_exprs(s.body):
                    self.candidates(e, modified, cands)
                for key, e in cands.items():
                    name = self.fresh("inv")
                    hoisted = A.Assign(targets=[A.Id(name=name, line=s.line, col=s.col)], value=copy.deepcopy(e),
                                       line=s.line, col=s.col)
                    self.replace_in_stmts(s.body, key, name)
                    out.append(hoisted)
                    self.log.append({"pass": "licm", "function": fn_name, "line": e.line, "loop_line": s.line,
                                     "expression": key, "temp": name,
                                     "text": f"moved loop-invariant expression out of the loop at line {s.line} "
                                             f"(evaluated {cost(e)} operation(s) per iteration)"})
                out.append(s)
            elif isinstance(s, A.While):
                s.body = self.licm_block(s.body, fn_name)
                out.append(s)
            elif isinstance(s, A.If):
                s.clauses = [(c, self.licm_block(b, fn_name)) for c, b in s.clauses]
                if s.orelse:
                    s.orelse = self.licm_block(s.orelse, fn_name)
                out.append(s)
            elif isinstance(s, A.Switch):
                s.cases = [(v, self.licm_block(b, fn_name)) for v, b in s.cases]
                if s.otherwise:
                    s.otherwise = self.licm_block(s.otherwise, fn_name)
                out.append(s)
            else:
                out.append(s)
        return out

    # ---------------------------------------------------------------- CSE
    def count_subexprs(self, e, counts: dict, nodes: dict, in_sc=False):
        if e is None or in_sc:
            return
        if isinstance(e, (A.Bin, A.Un)) or (isinstance(e, A.Index) and e.kind == "builtin"):
            if e.const is None and cost(e) >= 2 and movable(e, set()):
                k = skey(e)
                counts[k] = counts.get(k, 0) + 1
                nodes.setdefault(k, e)
        if isinstance(e, A.Bin):
            self.count_subexprs(e.left, counts, nodes)
            self.count_subexprs(e.right, counts, nodes, in_sc=e.op in ("&&", "||"))
        elif isinstance(e, A.Un):
            self.count_subexprs(e.operand, counts, nodes)
        elif isinstance(e, A.Postfix):
            self.count_subexprs(e.operand, counts, nodes)
        elif isinstance(e, A.Index):
            for a in e.args:
                self.count_subexprs(a, counts, nodes)

    def cse_block(self, stmts, fn_name) -> list:
        out = []
        for s in stmts:
            if isinstance(s, A.Assign) and len(s.targets) == 1:
                counts, nodes = {}, {}
                self.count_subexprs(s.value, counts, nodes)
                reps = sorted((k for k, c in counts.items() if c > 1), key=lambda k: -cost(nodes[k]))
                done = set()
                for k in reps:
                    if any(k in d for d in done):
                        continue
                    name = self.fresh("cse")
                    out.append(A.Assign(targets=[A.Id(name=name, line=s.line, col=s.col)],
                                        value=copy.deepcopy(nodes[k]), line=s.line, col=s.col))
                    s.value = self.replace(s.value, k, name)
                    done.add(k)
                    self.log.append({"pass": "cse", "function": fn_name, "line": s.line, "expression": k,
                                     "temp": name, "occurrences": counts[k],
                                     "text": f"expression repeated {counts[k]} times in one statement is computed "
                                             "once"})
                out.append(s)
            elif isinstance(s, A.For):
                s.body = self.cse_block(s.body, fn_name)
                out.append(s)
            elif isinstance(s, A.While):
                s.body = self.cse_block(s.body, fn_name)
                out.append(s)
            elif isinstance(s, A.If):
                s.clauses = [(c, self.cse_block(b, fn_name)) for c, b in s.clauses]
                if s.orelse:
                    s.orelse = self.cse_block(s.orelse, fn_name)
                out.append(s)
            elif isinstance(s, A.Switch):
                s.cases = [(v, self.cse_block(b, fn_name)) for v, b in s.cases]
                if s.otherwise:
                    s.otherwise = self.cse_block(s.otherwise, fn_name)
                out.append(s)
            else:
                out.append(s)
        return out


def apply(parsed_typed: list, passes: list[str]) -> tuple[list, list]:
    """parsed_typed: SourceFiles already annotated by a first semantic pass. Returns transformed
    deep copies and a log of changes."""
    files = copy.deepcopy(parsed_typed)
    log = []
    for sf in files:
        for fn in sf.functions:
            used = {n.name for n in A.walk(fn.body) if isinstance(n, A.Id)} | set(fn.params) | set(fn.outputs)
            rw = Rewriter(used)
            if "cse" in passes:
                fn.body = rw.cse_block(fn.body, fn.name)
            if "licm" in passes:
                fn.body = rw.licm_block(fn.body, fn.name)
            log += rw.log
    return files, log
