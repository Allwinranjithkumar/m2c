"""Semantic analysis: name resolution, type and fixed-shape inference, constant folding,
subset checking and hazard detection.

The result (`Program`) is the typed input to the C emitter. Every expression node gets
`node.ty` (MType) and, when known at generation time, `node.const` (a Python float).
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Optional

from ..matlab import ast as A
from . import builtins as B
from .types import (FLOAT_CLASSES, INT_CLASSES, INT_RANGES, NUMERIC_CLASSES, MType, TypeErrorM,
                    arith_class, concat_class, scalar)


@dataclass
class Diag:
    severity: str  # error | warning | info
    code: str
    message: str
    file: str = ""
    function: str = ""
    line: int = 0
    col: int = 0
    suggestion: str = ""

    def to_json(self):
        return dict(self.__dict__)


@dataclass
class VarInfo:
    name: str
    ty: Optional[MType] = None
    kind: str = "local"  # param | output | local | loop
    const: Optional[float] = None
    const_array: Optional[list] = None
    assign_count: int = 0
    top_level_only: bool = True
    indexed_assign: bool = False
    first_line: int = 0
    defined: bool = False
    poisoned: bool = False
    modified: bool = False  # for params: assigned inside the function


@dataclass
class FuncInfo:
    name: str
    ast: A.Function
    file: str
    param_types: list = field(default_factory=list)
    out_types: list = field(default_factory=list)
    vars: dict = field(default_factory=dict)
    callees: set = field(default_factory=set)
    builtins_used: set = field(default_factory=set)
    removed_calls: list = field(default_factory=list)
    hazards: list = field(default_factory=list)
    loops: list = field(default_factory=list)
    arg_specs: dict = field(default_factory=dict)
    is_entry: bool = False
    param_consts: list = field(default_factory=list)
    analyzed: bool = False
    ok: bool = True
    nargout_max: int = 0


@dataclass
class Program:
    files: list
    entry: str
    functions: dict  # name -> FuncInfo (only analysed / reachable)
    all_functions: dict  # (file, name) -> Function
    diags: list
    call_order: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.severity == "error" for d in self.diags)


class _Poison(Exception):
    """Raised when an expression depends on a variable whose definition already failed."""


COMPARE_OPS = {"==", "~=", "<", "<=", ">", ">="}
ELEMWISE_OPS = {"+", "-", ".*", "./", ".\\", ".^"}
CLASS_NAMES = {"double", "single", "int8", "int16", "int32", "uint8", "uint16", "uint32", "logical"}
UNARY_FLOAT_FUNCS = {"sqrt", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan",
                     "sinh", "cosh", "tanh"}
UNARY_ANY_FUNCS = {"abs", "floor", "ceil", "round", "fix", "sign"}
DOMAIN_HAZARD = {"sqrt": "negative", "log": "non-positive", "log2": "non-positive",
                 "log10": "non-positive", "asin": "outside [-1, 1]", "acos": "outside [-1, 1]"}


def skey(e) -> str:
    """Structural key of an expression (used for CSE, LICM and range arithmetic)."""
    if isinstance(e, A.Num):
        return repr(e.value)
    if isinstance(e, A.Id):
        return e.name
    if isinstance(e, A.Bin):
        return f"({skey(e.left)}{e.op}{skey(e.right)})"
    if isinstance(e, A.Un):
        return f"({e.op}{skey(e.operand)})"
    if isinstance(e, A.Postfix):
        return f"({skey(e.operand)}{e.op})"
    if isinstance(e, A.Index):
        return f"{skey(e.base)}({','.join(skey(a) for a in e.args)})"
    if isinstance(e, A.Range):
        return f"[{skey(e.start)}:{skey(e.step) if e.step else '1'}:{skey(e.stop)}]"
    if isinstance(e, A.EndKw):
        return f"end{e.const}"
    if isinstance(e, A.ColonAll):
        return ":"
    if isinstance(e, A.Str):
        return repr(e.value)
    if isinstance(e, A.Matrix):
        return "[" + ";".join(",".join(skey(x) for x in r) for r in e.rows) + "]"
    return f"<{type(e).__name__}@{id(e)}>"


def linear_form(e) -> tuple[dict, float]:
    """Express e as sum(coef * term) + const for range-length computation."""
    if getattr(e, "const", None) is not None:
        return {}, float(e.const)
    if isinstance(e, A.Bin) and e.op in ("+", "-"):
        lt, lc = linear_form(e.left)
        rt, rc = linear_form(e.right)
        s = 1 if e.op == "+" else -1
        out = dict(lt)
        for k, v in rt.items():
            out[k] = out.get(k, 0) + s * v
        return out, lc + s * rc
    if isinstance(e, A.Bin) and e.op in ("*", ".*"):
        if getattr(e.left, "const", None) is not None:
            t, c = linear_form(e.right)
            k = float(e.left.const)
            return {n: v * k for n, v in t.items()}, c * k
        if getattr(e.right, "const", None) is not None:
            t, c = linear_form(e.left)
            k = float(e.right.const)
            return {n: v * k for n, v in t.items()}, c * k
    if isinstance(e, A.Un) and e.op == "-":
        t, c = linear_form(e.operand)
        return {n: -v for n, v in t.items()}, -c
    return {skey(e): 1.0}, 0.0


def colon_count(start: float, step: float, stop: float) -> int:
    if step == 0 or (step > 0 and start > stop) or (step < 0 and start < stop):
        return 0
    return int(math.floor((stop - start) / step + 1e-10)) + 1


class Semantic:
    def __init__(self, files: list[A.SourceFile], entry: str, input_overrides: dict | None = None):
        self.files = files
        self.entry = entry
        self.overrides = input_overrides or {}
        self.diags: list[Diag] = []
        self.all_functions: dict = {}
        self.primary: dict = {}  # name -> Function (primary function of a file)
        self.local: dict = {}  # file -> {name: Function}
        self.infos: dict[str, FuncInfo] = {}
        self.stack: list[str] = []
        self.call_order: list[str] = []
        self.spec_keys: dict = {}
        self.fi: FuncInfo | None = None
        self.end_stack: list[int] = []
        self.loop_stack: list = []
        for sf in files:
            if sf.is_script:
                # A function cannot call a script in the subset, so a script is never part of the converted
                # program; repositories commonly ship driver and data scripts next to their functions.
                self.diag("info", "I_SCRIPT", f"{sf.name} is a script; scripts are not converted and are not part "
                          "of the program reached from the entry function.", file=sf.name,
                          suggestion="To convert its code, wrap the script body in a function with explicit "
                                     "inputs and outputs.")
            self.local[sf.name] = {}
            for fn in sf.functions:
                self.all_functions[(sf.name, fn.name)] = fn
                if fn.is_primary:
                    if fn.name in self.primary:
                        self.diag("error", "E_DUPLICATE", f"function '{fn.name}' is defined in more than one file",
                                  file=sf.name, line=fn.line)
                    self.primary[fn.name] = fn
                    stem = sf.name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                    if stem != fn.name:
                        self.diag("warning", "W_FILENAME", f"primary function '{fn.name}' does not match file "
                                  f"name '{sf.name}'. MATLAB calls it by the file name.", file=sf.name,
                                  line=fn.line)
                else:
                    self.local[sf.name][fn.name] = fn

    # ------------------------------------------------------------ diagnostics
    def diag(self, severity, code, message, file="", function="", line=0, col=0, suggestion=""):
        if self.fi is not None:
            file = file or self.fi.file
            function = function or self.fi.name
        self.diags.append(Diag(severity, code, message, file, function, line, col, suggestion))

    def hazard(self, kind, node, message, depends=()):
        self.fi.hazards.append({"kind": kind, "function": self.fi.name, "file": self.fi.file,
                                "line": node.line, "message": message, "depends_on": sorted(set(depends))})

    # ------------------------------------------------------------ resolution
    def resolve(self, name: str, from_file: str) -> A.Function | None:
        loc = self.local.get(from_file, {})
        if name in loc:
            return loc[name]
        for fn in (f for (fl, n), f in self.all_functions.items() if fl == from_file and n == name):
            return fn
        return self.primary.get(name)

    # ------------------------------------------------------------ entry
    def run(self) -> Program:
        entry_fn = self.primary.get(self.entry)
        if entry_fn is None:
            for (fl, n), f in self.all_functions.items():
                if n == self.entry:
                    entry_fn = f
                    break
        if entry_fn is None:
            self.diag("error", "E_NO_ENTRY", f"entry-point function '{self.entry}' was not found")
            return self._program()
        types = self.entry_types(entry_fn)
        complete = types is not None
        if types is not None:
            try:
                self.specialize(entry_fn, types, None, is_entry=True)
            except _Poison:
                complete = False  # the errors are already recorded as diagnostics
        # Reachability is only known when the walk from the entry finished; after an early stop the
        # functions it never reached are not necessarily unreachable, so nothing is claimed about them.
        reachable = set(self.infos)
        for (fl, n), f in (self.all_functions.items() if complete else ()):
            if n not in reachable:
                self.diags.append(Diag("info", "I_UNREACHABLE", f"function '{n}' is not called from the entry "
                                       "point and is not converted", fl, n, f.line))
        return self._program()

    def _program(self):
        prog = Program(files=self.files, entry=self.entry, functions=self.infos,
                       all_functions=self.all_functions, diags=self.diags, call_order=self.call_order)
        prog.input_overrides = self.overrides or None  # reused when a transformed program is re-analysed
        return prog

    def entry_types(self, fn: A.Function) -> list[MType] | None:
        specs = {a.name: a for a in fn.arguments}
        types = []
        ok = True
        for p in fn.params:
            ov = self.overrides.get(p)
            if ov:
                types.append(MType(ov.get("class", "double"), int(ov.get("rows", 1)), int(ov.get("cols", 1))))
                continue
            spec = specs.get(p)
            if spec is None:
                self.diags.append(Diag("error", "E_ENTRY_TYPES", f"input '{p}' of entry point '{fn.name}' has no "
                                       "size or class", fn.file, fn.name, fn.line, 0,
                                       f"Add an arguments block, e.g.\n  arguments\n    {p} (1,1) double\n  end"))
                ok = False
                continue
            t = self.spec_type(spec, fn)
            if t is None:
                ok = False
            else:
                types.append(t)
        return types if ok else None

    def spec_type(self, spec: A.ArgSpec, fn: A.Function) -> MType | None:
        cls = spec.cls or "double"
        if spec.cls is None:
            self.diags.append(Diag("info", "I_DEFAULT_CLASS", f"input '{spec.name}' has no class; double assumed",
                                   fn.file, fn.name, spec.line))
        if cls not in NUMERIC_CLASSES:
            self.diags.append(Diag("error", "E_INPUT_CLASS", f"input '{spec.name}' has class '{cls}', which is not "
                                   "supported", fn.file, fn.name, spec.line, 0,
                                   "Supported classes: double, single, int8-int32, uint8-uint32, logical."))
            return None
        dims = spec.dims
        if dims is None:
            self.diags.append(Diag("error", "E_INPUT_SIZE", f"input '{spec.name}' has no size", fn.file, fn.name,
                                   spec.line, 0, f"Declare a fixed size, e.g. {spec.name} (1,64) {cls}"))
            return None
        if len(dims) != 2 or any(d == ":" for d in dims):
            self.diags.append(Diag("error", "E_VARIABLE_SIZE", f"input '{spec.name}' must have a fixed 2-D size; "
                                   f"found ({', '.join(str(d) for d in dims)})", fn.file, fn.name, spec.line, 0,
                                   "Variable-size inputs need dynamic memory. Choose the maximum size and pass "
                                   "the used length as a separate input."))
            return None
        if dims[0] < 1 or dims[1] < 1:
            self.diags.append(Diag("error", "E_EMPTY", f"input '{spec.name}' has an empty size", fn.file, fn.name,
                                   spec.line))
            return None
        return MType(cls, dims[0], dims[1])

    # ------------------------------------------------------------ functions
    def specialize(self, fn: A.Function, arg_types: list[MType], call_node, is_entry=False,
                   arg_consts: list | None = None) -> list[MType]:
        """Analyse fn for the given argument types and constant scalar values. Each distinct
        (types, constants) combination becomes its own C function, as with MATLAB Coder."""
        if fn.name in self.stack:
            raise TypeErrorM("E_RECURSION", f"recursive call to '{fn.name}'",
                             "Recursion has unbounded stack use on embedded targets. Rewrite as a loop.")
        if len(arg_types) > len(fn.params):
            raise TypeErrorM("E_ARGS", f"too many arguments in call to '{fn.name}'")
        if len(arg_types) < len(fn.params):
            raise TypeErrorM("E_ARGS", f"'{fn.name}' expects {len(fn.params)} inputs but is called with "
                                       f"{len(arg_types)}", "Optional arguments (nargin) are not supported.")
        consts = tuple(arg_consts or [None] * len(arg_types))
        key = (fn.file, fn.name, tuple(arg_types), consts)
        if key in self.spec_keys:
            fi = self.infos[self.spec_keys[key]]
            if not fi.ok:
                raise _Poison()
            return fi.out_types
        n_existing = sum(1 for k in self.spec_keys if k[0] == fn.file and k[1] == fn.name)
        spec_name = fn.name if n_existing == 0 else f"{fn.name}_s{n_existing + 1}"
        self.spec_keys[key] = spec_name
        fi = FuncInfo(name=spec_name, ast=fn, file=fn.file, is_entry=is_entry)
        fi.arg_specs = {a.name: a for a in fn.arguments}
        fi.param_consts = list(consts)
        params = []
        for p, t in zip(fn.params, arg_types):
            spec = fi.arg_specs.get(p)
            if spec is not None and not is_entry:
                st = self.spec_type(spec, fn)
                if st is not None:
                    if (st.rows, st.cols) != (t.rows, t.cols):
                        raise TypeErrorM("E_ARGS", f"argument '{p}' of '{fn.name}' must be {st.shape_str()} but "
                                                   f"the call passes {t.shape_str()}")
                    t = st
            params.append(t)
        fi.param_types = params
        if n_existing:
            self.diag("info", "I_SPECIALIZED", f"'{fn.name}' is called with different argument types or constant "
                      f"values; generated again as '{spec_name}'", file=fn.file, function=fn.name, line=fn.line)
        self.infos[spec_name] = fi
        self.stack.append(fn.name)
        saved = (self.fi, self.end_stack, self.loop_stack)
        self.fi, self.end_stack, self.loop_stack = fi, [], []
        try:
            self.analyze_function(fi)
        finally:
            self.fi, self.end_stack, self.loop_stack = saved
            self.stack.pop()
        self.call_order.append(spec_name)
        if not fi.ok:
            raise _Poison()
        return fi.out_types

    def analyze_function(self, fi: FuncInfo):
        fn = fi.ast
        n_err = sum(d.severity == "error" for d in self.diags)
        for p in fn.params:
            if p == "~":
                self.diag("error", "E_IGNORED_INPUT", "ignored inputs (~) are not supported", line=fn.line)
        # pre-pass: assignment counts for constant detection
        counts: dict[str, list] = {}

        def visit(stmts, top):
            for s in stmts:
                if isinstance(s, A.Assign):
                    for t in s.targets:
                        nm = t.name if isinstance(t, A.Id) else (t.base.name if isinstance(t, A.Index) and
                                                                isinstance(t.base, A.Id) else None)
                        if nm:
                            c = counts.setdefault(nm, [0, True, False])
                            c[0] += 1
                            c[1] = c[1] and top
                            c[2] = c[2] or isinstance(t, A.Index)
                elif isinstance(s, A.If):
                    for _, b in s.clauses:
                        visit(b, False)
                    visit(s.orelse or [], False)
                elif isinstance(s, A.For):
                    c = counts.setdefault(s.var, [0, True, False])
                    c[0] += 2
                    c[1] = False
                    visit(s.body, False)
                elif isinstance(s, A.While):
                    visit(s.body, False)
                elif isinstance(s, A.Switch):
                    for _, b in s.cases:
                        visit(b, False)
                    visit(s.otherwise or [], False)

        visit(fn.body, True)
        pconsts = getattr(fi, "param_consts", None) or [None] * len(fn.params)
        for p, t, c in zip(fn.params, fi.param_types, pconsts):
            fi.vars[p] = VarInfo(p, t, "param", defined=True, first_line=fn.line)
            if p in counts:
                fi.vars[p].modified = True
            elif c is not None and t.is_scalar:
                fi.vars[p].const = c
        for o in fn.outputs:
            if o in fi.vars:
                fi.vars[o].kind = "inout"
            else:
                fi.vars[o] = VarInfo(o, None, "output")
        for nm, (cnt, top, idx) in counts.items():
            v = fi.vars.setdefault(nm, VarInfo(nm))
            v.assign_count, v.top_level_only, v.indexed_assign = cnt, top, idx
        self.block(fn.body)
        # outputs
        outs = []
        for o in fn.outputs:
            v = fi.vars[o]
            if not v.defined and not v.poisoned:
                self.diag("error", "E_OUTPUT_UNSET", f"output '{o}' is never assigned", line=fn.line)
            outs.append(v.ty)
        fi.out_types = outs
        fi.nargout_max = len(outs)
        self.check_loop_vars(fi)
        fi.ok = sum(d.severity == "error" for d in self.diags) == n_err
        fi.analyzed = True

    def check_loop_vars(self, fi: FuncInfo):
        """Mark for-loops whose variable can be emitted as an integer counter."""
        def reads(stmts, name, out):
            for n in A.walk(stmts):
                if isinstance(n, A.Id) and n.name == name:
                    out.append(n)
            return out

        def visit(stmts, outer: list):
            for s in stmts:
                if isinstance(s, A.For):
                    s.int_loop = False
                    it = s.iter
                    if isinstance(it, A.Range):
                        st = it.start.const
                        sp = it.step.const if it.step is not None else 1.0
                        if st is not None and sp is not None and float(st).is_integer() and float(sp).is_integer() \
                                and sp != 0:
                            assigned = any(isinstance(n, A.Assign) and any(isinstance(t, A.Id) and t.name == s.var
                                                                          for t in n.targets)
                                           for n in A.walk(s.body))
                            inner_loops = [n for n in A.walk(s.body) if isinstance(n, A.For) and n.var == s.var]
                            if not assigned and not inner_loops:
                                s.int_loop = True
                    visit(s.body, outer + [s])
                elif isinstance(s, A.If):
                    for _, b in s.clauses:
                        visit(b, outer)
                    visit(s.orelse or [], outer)
                elif isinstance(s, A.While):
                    visit(s.body, outer)
                elif isinstance(s, A.Switch):
                    for _, b in s.cases:
                        visit(b, outer)
                    visit(s.otherwise or [], outer)

        visit(fi.ast.body, [])
        # the counter form changes the value after the loop (n+1 instead of n): disallow if read outside
        loops = [n for n in A.walk(fi.ast.body) if isinstance(n, A.For)]
        for lp in loops:
            if not getattr(lp, "int_loop", False):
                continue
            inside = {id(n) for n in A.walk(lp.body)} | {id(lp.iter)}
            outside_reads = [n for n in A.walk(fi.ast.body)
                             if isinstance(n, A.Id) and n.name == lp.var and id(n) not in inside]
            other_loops = [o for o in loops if o is not lp and o.var == lp.var]
            other_inside = set()
            for o in other_loops:
                other_inside |= {id(n) for n in A.walk(o.body)} | {id(o.iter)}
            if any(id(n) not in other_inside for n in outside_reads):
                lp.int_loop = False
            if any(not getattr(o, "int_loop", False) for o in other_loops):
                lp.int_loop = False
        if fi.vars:
            for lp in loops:
                v = fi.vars.get(lp.var)
                if v is not None:
                    v.int_loop = all(getattr(o, "int_loop", False) for o in loops if o.var == lp.var)

    # ------------------------------------------------------------ statements
    def block(self, stmts):
        top = stmts is self.fi.ast.body
        i = 0
        while i < len(stmts):
            s = stmts[i]
            i += 1
            if top and not self.loop_stack and self._prealloc_idiom(stmts, i - 1):
                s = stmts[i - 1]  # the inserted zeros(...) statement; the original follows it
            try:
                self.stmt(s)
            except _Poison:
                self._poison_targets(s)
            except TypeErrorM as e:
                node = getattr(e, "node", None) or s
                self.diag("error", e.code, e.message, line=node.line, col=node.col, suggestion=e.suggestion)
                self._poison_targets(s)

    def _prealloc_idiom(self, stmts, k) -> bool:
        """MATLAB idiom `v(n) = 0` (or `v(r, c) = 0`) on a variable that does not exist yet: MATLAB creates a
        zero-filled 1-by-n (r-by-c) double array and then assigns the element. When the indices are compile-time
        constants this is a fixed-size allocation, so a synthetic `v = zeros(1, n)` statement is inserted before
        the assignment. Only at the top level of a function body, outside loops and branches, and only for a
        double scalar right-hand side, where the two forms are exactly equivalent."""
        s = stmts[k]
        if (not isinstance(s, A.Assign) or len(s.targets) != 1 or not isinstance(s.targets[0], A.Index)
                or s.targets[0].brace or not isinstance(s.targets[0].base, A.Id) or getattr(s, "prealloc_done", False)):
            return False
        tgt = s.targets[0]
        name = tgt.base.name
        v = self.fi.vars.get(name)
        if (v is not None and v.defined) or name in self.fi.vars and self.fi.vars[name].kind not in ("local", "output"):
            return False
        if not 1 <= len(tgt.args) <= 2 or any(isinstance(a, (A.ColonAll, A.EndKw)) for a in tgt.args):
            return False
        try:
            for a in tgt.args:
                t = self.tx(a)
                if not t.is_scalar or a.const is None or a.const != int(a.const) or not 1 <= a.const <= 1_000_000:
                    return False
            rt = self.tx(s.value)
        except (TypeErrorM, _Poison):
            return False
        if not rt.is_scalar or rt.cls != "double":
            return False
        dims = [A.Num(value=1.0, text="1", line=s.line, col=s.col)] if len(tgt.args) == 1 else []
        dims += [copy.deepcopy(a) for a in tgt.args]
        call = A.Index(base=A.Id(name="zeros", line=s.line, col=s.col), args=dims, line=s.line, col=s.col)
        pre = A.Assign(targets=[A.Id(name=name, line=s.line, col=s.col)], value=call, line=s.line, col=s.col)
        pre.prealloc_synthetic = True  # plain flags, not node references: ast.walk follows Node attributes
        s.prealloc_done = True
        stmts.insert(k, pre)
        self.diag("info", "I_PREALLOC_IDIOM", f"'{name}' is created by an indexed assignment; generated as a "
                  f"zero-filled fixed-size array (zeros) followed by the assignment, as MATLAB does",
                  line=s.line, col=s.col)
        return True

    def _poison_targets(self, s):
        if isinstance(s, A.Assign):
            for t in s.targets:
                nm = t.name if isinstance(t, A.Id) else getattr(getattr(t, "base", None), "name", None)
                if nm and nm in self.fi.vars and not self.fi.vars[nm].defined:
                    self.fi.vars[nm].poisoned = True

    def err(self, code, msg, node, suggestion=""):
        e = TypeErrorM(code, msg, suggestion)
        e.node = node
        raise e

    def stmt(self, s):
        fi = self.fi
        if s.__dict__.get("printed") and not (isinstance(s, A.ExprStmt) and isinstance(s.expr, A.Index)
                                               and isinstance(s.expr.base, A.Id)
                                               and B.lookup(s.expr.base.name) is not None
                                               and B.lookup(s.expr.base.name).support == "removed"):
            self.diag("info", "I_PRINTED", "statement without semicolon displays its result in MATLAB; display is "
                      "not generated", line=s.line, col=s.col)
        if isinstance(s, A.Assign):
            return self.assign(s)
        if isinstance(s, A.ExprStmt):
            e = s.expr
            call_name = None
            if isinstance(e, A.Index) and isinstance(e.base, A.Id):
                call_name = e.base.name
            elif isinstance(e, A.Id):
                call_name = e.name
            if call_name and call_name not in fi.vars:
                b = B.lookup(call_name)
                if b is not None and b.support == "removed":
                    s.removed = True
                    fi.removed_calls.append({"name": call_name, "line": s.line})
                    self.diag("warning", "W_REMOVED_CALL", f"'{call_name}' has no effect on outputs and is removed "
                              "from the generated C", line=s.line, col=s.col)
                    return
                if b is not None and b.support == "forbidden":
                    self.err("E_FORBIDDEN", f"'{call_name}' accesses the system or evaluates code", e)
                fn = self.resolve(call_name, fi.file)
                if fn is not None:
                    self.user_call(e if isinstance(e, A.Index) else A.Index(base=e, args=[], line=e.line,
                                                                            col=e.col), 0)
                    if isinstance(e, A.Id):
                        s.expr = A.Index(base=e, args=[], line=e.line, col=e.col)
                        s.expr.kind = "user"
                    return
            self.tx(e)
            s.discard = True
            self.diag("info", "I_DISCARDED", "expression result is discarded", line=s.line, col=s.col)
            return
        if isinstance(s, A.If):
            for cond, body in s.clauses:
                self.cond(cond)
                self.block(body)
            if s.orelse:
                self.block(s.orelse)
            return
        if isinstance(s, A.For):
            if s.parfor:
                self.diag("warning", "W_PARFOR", "parfor is generated as a sequential for loop", line=s.line)
            it = s.iter
            v = fi.vars.setdefault(s.var, VarInfo(s.var))
            if isinstance(it, A.Range):
                for part in (it.start, it.step, it.stop):
                    if part is not None:
                        t = self.tx(part)
                        if not t.is_scalar:
                            self.err("E_RANGE", "range bounds must be scalars", part)
                        if t.is_int:
                            self.err("E_INT_RANGE", "integer-class loop ranges are not supported", part,
                                     "Use double(...) for the loop bounds.")
                trip = None
                st, sp, sto = it.start.const, (it.step.const if it.step else 1.0), it.stop.const
                if st is not None and sp is not None and sto is not None:
                    trip = colon_count(st, sp, sto)
                it.ty = MType("double", 1, trip or 1)
                lt = scalar("double")
            else:
                t = self.tx(it)
                if t.rows != 1:
                    self.err("E_FOR_MATRIX", "for loops over matrix columns are not supported", it,
                             "Loop over an index range instead: for k = 1:size(A,2)")
                trip = t.cols
                lt = scalar(t.cls)
            if v.defined and v.ty is not None and v.ty != lt:
                self.err("E_CLASS_CHANGE", f"loop variable '{s.var}' was previously {v.ty}", s)
            v.ty, v.defined, v.kind = lt, True, ("loop" if v.kind == "local" else v.kind)
            v.const = None
            fi.loops.append({"line": s.line, "trip": trip, "depth": len(self.loop_stack) + 1, "var": s.var})
            self.loop_stack.append(s)
            try:
                self.block(s.body)
            finally:
                self.loop_stack.pop()
            return
        if isinstance(s, A.While):
            self.cond(s.cond)
            fi.loops.append({"line": s.line, "trip": None, "depth": len(self.loop_stack) + 1, "var": None})
            self.loop_stack.append(s)
            try:
                self.block(s.body)
            finally:
                self.loop_stack.pop()
            return
        if isinstance(s, A.Switch):
            t = self.tx(s.subject)
            if not t.is_scalar:
                self.err("E_SWITCH", "switch subject must be a numeric scalar", s.subject)
            for val, body in s.cases:
                if isinstance(val, A.Matrix) and val.brace:
                    for row in val.rows:
                        for x in row:
                            if not self.tx(x).is_scalar:
                                self.err("E_SWITCH", "case values must be numeric scalars", x)
                    val.ty = scalar()
                else:
                    if not self.tx(val).is_scalar:
                        self.err("E_SWITCH", "case values must be numeric scalars", val)
                self.block(body)
            if s.otherwise:
                self.block(s.otherwise)
            return
        if isinstance(s, (A.Break, A.Continue)):
            if not self.loop_stack:
                self.err("E_BREAK", f"'{type(s).__name__.lower()}' outside a loop", s)
            return
        if isinstance(s, A.Return):
            return
        if isinstance(s, A.Unsupported):
            sug = {
                "global": "Pass the value as an input and return it as an output.",
                "persistent": "Keep state in an explicit input/output pair (e.g. filter state vector).",
                "try": "Remove try/catch; validate inputs with an arguments block instead.",
                "command": "Remove command-syntax calls such as 'hold on' or 'format long'.",
                "shell": "Shell escapes cannot be generated.",
            }.get(s.kind, "")
            self.diag("error", "E_UNSUPPORTED_STMT", f"'{s.kind}' is not supported ({s.detail})".strip(),
                      line=s.line, col=s.col, suggestion=sug)
            return
        self.err("E_UNSUPPORTED_STMT", f"unsupported statement {type(s).__name__}", s)

    def cond(self, e):
        t = self.tx(e)
        if not t.is_scalar:
            self.err("E_NONSCALAR_COND", "condition must be a scalar", e,
                     "Use all(...) or any(...) to reduce an array condition explicitly.")

    def assign(self, s: A.Assign):
        fi = self.fi
        if len(s.targets) > 1:
            return self.multi_assign(s)
        tgt = s.targets[0]
        if isinstance(tgt, A.Field):
            self.err("E_STRUCT", "struct field assignment is not supported", tgt)
        if isinstance(tgt, A.Index) and tgt.brace:
            self.err("E_CELL", "cell array assignment is not supported", tgt)
        rhs_t = self.tx(s.value)
        if isinstance(tgt, A.Id):
            name = tgt.name
            v = fi.vars.setdefault(name, VarInfo(name))
            if v.kind == "param":
                v.modified = True
            if v.defined and v.ty is not None:
                if (v.ty.rows, v.ty.cols) != (rhs_t.rows, rhs_t.cols):
                    self.err("E_SIZE_CHANGE", f"'{name}' changes size from {v.ty.shape_str()} to "
                                              f"{rhs_t.shape_str()}", s,
                             "Variables must keep a fixed size for static allocation. Use a separate variable.")
                if v.ty.cls != rhs_t.cls:
                    self.err("E_CLASS_CHANGE", f"'{name}' changes class from {v.ty.cls} to {rhs_t.cls}", s,
                             f"Initialise it with the final class, e.g. {name} = {v.ty.cls if v.ty.cls != 'logical' else 'double'}(...)"
                             if False else f"Initialise '{name}' with class {rhs_t.cls}, e.g. {rhs_t.cls}(0), "
                             f"or convert the right-hand side to {v.ty.cls}.")
            else:
                if self.loop_stack and v.kind in ("local", "output") and not v.defined:
                    pass
                v.ty, v.defined = rhs_t, True
                v.first_line = v.first_line or s.line
            # constant tracking
            if v.assign_count == 1 and v.top_level_only and not v.indexed_assign and v.kind in ("local",):
                if s.value.const is not None and rhs_t.is_scalar:
                    v.const = s.value.const
                    v.const_node = s.value
                elif getattr(s.value, "const_array", None) is not None:
                    v.const_array = s.value.const_array
            tgt.ty = v.ty
            return
        if isinstance(tgt, A.Index):
            if not isinstance(tgt.base, A.Id):
                self.err("E_ASSIGN_TARGET", "unsupported assignment target", tgt)
            name = tgt.base.name
            v = fi.vars.get(name)
            if v is None or not v.defined:
                if v is not None and v.poisoned:
                    raise _Poison()
                self.err("E_NOT_PREALLOCATED", f"'{name}' is assigned by index before it is created; MATLAB "
                                                "would grow it dynamically", tgt,
                         f"Preallocate it with a fixed size before the first indexed assignment, e.g. "
                         f"{name} = zeros(1, N);")
            if v.kind == "param":
                v.modified = True
            sel = self.index_expr(tgt, v.ty, lvalue=True)
            if not rhs_t.is_scalar and rhs_t.numel != sel.numel:
                self.err("E_ASSIGN_SIZE", f"cannot assign {rhs_t.shape_str()} into {sel.numel} element(s) of "
                                          f"'{name}'", s)
            if v.ty.is_int and rhs_t.is_float:
                pass  # converted with saturation, as MATLAB does
            if rhs_t.is_int and v.ty.is_int and rhs_t.cls != v.ty.cls:
                self.err("E_CLASS_MIX", f"assigning {rhs_t.cls} into {v.ty.cls} array '{name}'", s)
            if rhs_t.is_int and v.ty.is_float:
                self.err("E_CLASS_CHANGE", f"assigning {rhs_t.cls} values into {v.ty.cls} array '{name}' changes "
                                           "its class in MATLAB", s, f"Convert explicitly: double(...)")
            tgt.ty = sel
            return
        self.err("E_ASSIGN_TARGET", "unsupported assignment target", tgt)

    def multi_assign(self, s: A.Assign):
        fi = self.fi
        rhs = s.value
        nout = len(s.targets)
        if not (isinstance(rhs, A.Index) and isinstance(rhs.base, A.Id)) or rhs.base.name in fi.vars:
            self.err("E_MULTI_ASSIGN", "multiple assignment requires a function call on the right", s)
        name = rhs.base.name
        fn = self.resolve(name, fi.file)
        if fn is not None:
            outs = self.user_call(rhs, nout)
        else:
            outs = self.builtin(rhs, nout)
            rhs.kind = "builtin"
        rhs.ty = outs[0] if outs else None
        rhs.out_types = outs
        for tgt, t in zip(s.targets, outs):
            if isinstance(tgt, A.Id) and tgt.name == "~":
                continue
            if not isinstance(tgt, A.Id):
                self.err("E_MULTI_ASSIGN", "indexed targets in multiple assignment are not supported", tgt,
                         "Assign to a temporary variable first.")
            v = fi.vars.setdefault(tgt.name, VarInfo(tgt.name))
            if v.kind == "param":
                v.modified = True
            if v.defined and v.ty is not None and v.ty != t:
                self.err("E_SIZE_CHANGE", f"'{tgt.name}' changes type from {v.ty} to {t}", s)
            v.ty, v.defined = t, True
            v.const = None
            tgt.ty = t

    # ------------------------------------------------------------ expressions
    def tx(self, e) -> MType:
        t = self._tx(e)
        e.ty = t
        return t

    def _tx(self, e) -> MType:
        fi = self.fi
        if isinstance(e, A.Num):
            if e.imaginary:
                self.err("E_COMPLEX", "complex numbers are not supported", e)
            e.const = e.value
            return scalar()
        if isinstance(e, A.Str):
            if e.double_quoted:
                self.err("E_STRING", "string scalars are not supported", e)
            return MType("char", 1, max(1, len(e.value)))
        if isinstance(e, A.Id):
            v = fi.vars.get(e.name)
            if v is not None and (v.defined or v.poisoned):
                if v.poisoned or v.ty is None:
                    raise _Poison()
                e.const = v.const
                if v.const_array is not None:
                    e.const_array = v.const_array
                return v.ty
            if v is not None and v.kind == "output":
                self.err("E_UNDEFINED", f"output '{e.name}' is used before it is assigned", e)
            if v is not None and v.assign_count:
                self.err("E_USE_BEFORE_DEF", f"'{e.name}' is used before it is assigned", e,
                         "Initialise it before the loop or branch that reads it.")
            # zero-argument call
            idx = A.Index(base=A.Id(name=e.name, line=e.line, col=e.col), args=[], line=e.line, col=e.col)
            t = self._tx_index(idx, 1)
            e.call = idx
            e.const = idx.const
            return t
        if isinstance(e, A.EndKw):
            if not self.end_stack:
                self.err("E_END", "'end' outside an index expression", e)
            e.const = float(self.end_stack[-1])
            return scalar()
        if isinstance(e, A.ColonAll):
            self.err("E_COLON", "':' is only valid inside an index", e)
        if isinstance(e, A.Range):
            parts = [e.start, e.step, e.stop]
            for p in parts:
                if p is not None:
                    t = self.tx(p)
                    if not t.is_scalar:
                        self.err("E_RANGE", "range bounds must be scalars", p)
            n = self.range_count(e)
            if n is None:
                self.err("E_DYNAMIC_SIZE", "the length of this range is not known at generation time", e,
                         "Use constant bounds, or bounds whose difference is constant (k:k+7).")
            if n == 0:
                self.err("E_EMPTY", "this range is empty", e)
            if e.start.const is not None and n == 1:
                e.const = e.start.const
            return MType("double", 1, n)
        if isinstance(e, A.Un):
            t = self.tx(e.operand)
            c = e.operand.const
            if e.op == "-":
                if c is not None:
                    e.const = -c
                cls = "double" if t.cls == "logical" else t.cls
                return t.with_cls(cls)
            if e.op == "~":
                if c is not None:
                    e.const = float(c == 0)
                return t.with_cls("logical")
            return t
        if isinstance(e, A.Postfix):
            t = self.tx(e.operand)
            e.const = e.operand.const
            return MType(t.cls, t.cols, t.rows)
        if isinstance(e, A.Bin):
            return self._tx_bin(e)
        if isinstance(e, A.Index):
            return self._tx_index(e, 1)
        if isinstance(e, A.Matrix):
            return self._tx_matrix(e)
        if isinstance(e, A.Field):
            self.err("E_STRUCT", "struct field access is not supported", e,
                     "Pass the field values as separate numeric inputs.")
        if isinstance(e, (A.AnonFunc, A.FuncHandle)):
            self.err("E_FUNC_HANDLE", "function handles and anonymous functions are not supported", e,
                     "Write the operation as a named local function.")
        self.err("E_UNSUPPORTED_EXPR", f"unsupported expression {type(e).__name__}", e)

    def range_count(self, e: A.Range) -> int | None:
        step = 1.0
        if e.step is not None:
            if e.step.const is None:
                return None
            step = e.step.const
        if e.start.const is not None and e.stop.const is not None:
            return colon_count(e.start.const, step, e.stop.const)
        lt, lc = linear_form(e.start)
        rt, rc = linear_form(e.stop)
        keys = set(lt) | set(rt)
        if all(abs(lt.get(k, 0) - rt.get(k, 0)) < 1e-12 for k in keys):
            return colon_count(0.0, step, rc - lc)
        return None

    def _tx_bin(self, e: A.Bin) -> MType:
        lt = self.tx(e.left)
        rt = self.tx(e.right)
        op = e.op
        for t, side in ((lt, e.left), (rt, e.right)):
            if t.cls == "char":
                self.err("E_TEXT", "character arrays are not supported in expressions", side)
        lc, rc = e.left.const, e.right.const
        if op in ("&&", "||"):
            if not (lt.is_scalar and rt.is_scalar):
                self.err("E_SHORT_CIRCUIT", f"operands of '{op}' must be scalars", e)
            if lc is not None and rc is not None:
                e.const = float(bool(lc) and bool(rc)) if op == "&&" else float(bool(lc) or bool(rc))
            return scalar("logical")
        if op in COMPARE_OPS or op in ("&", "|"):
            shape = self.broadcast(lt, rt, e)
            if lc is not None and rc is not None and shape.is_scalar:
                e.const = float({"==": lc == rc, "~=": lc != rc, "<": lc < rc, "<=": lc <= rc, ">": lc > rc,
                                 ">=": lc >= rc, "&": bool(lc) and bool(rc), "|": bool(lc) or bool(rc)}[op])
            return shape.with_cls("logical")
        cls = arith_class(lt.cls, rt.cls)
        if op in ("*",) and not (lt.is_scalar or rt.is_scalar):
            if lt.cols != rt.rows:
                self.err("E_DIMENSIONS", f"inner matrix dimensions disagree: {lt.shape_str()} * {rt.shape_str()}",
                         e, "Use .* for element-wise multiplication.")
            if cls in INT_CLASSES:
                self.err("E_INT_MATMUL", "matrix multiplication of integer arrays is not supported in MATLAB", e)
            e.matmul = True
            return MType(cls, lt.rows, rt.cols)
        if op == "/" and not rt.is_scalar:
            self.err("E_MRDIVIDE", "matrix right division (A/B) is not supported", e,
                     "Use ./ for element-wise division, or rewrite as a linear system with \\.")
        if op == "\\" and not lt.is_scalar:
            if lt.rows != lt.cols:
                self.err("E_MLDIVIDE", "A\\b is supported only for square A (least squares is not generated)", e)
            if rt.rows != lt.rows:
                self.err("E_DIMENSIONS", f"A\\b needs b with {lt.rows} rows; found {rt.shape_str()}", e)
            if cls not in FLOAT_CLASSES:
                self.err("E_MLDIVIDE", "A\\b requires floating-point operands", e)
            if lt.rows > 64:
                self.diag("warning", "W_LARGE_SOLVE", f"solving a {lt.rows}x{lt.rows} system needs "
                          f"{lt.rows * lt.rows * 8} bytes of stack for the factorisation", line=e.line)
            e.mldivide = True
            self.fi.builtins_used.add("mldivide")
            self.hazard("singular", e, "A\\b: A may be singular or ill-conditioned; MATLAB warns and returns "
                        "Inf/NaN, the generated solver does the same without a warning",
                        self.depends(e.left))
            return MType(cls, lt.rows, rt.cols)
        if op == "^":
            if not (lt.is_scalar and rt.is_scalar):
                self.err("E_MPOWER", "matrix power (A^p) is not supported", e,
                         "Use .^ for element-wise power or write the matrix product explicitly.")
        shape = self.broadcast(lt, rt, e)
        if op in ("/", "./") and (rc is None or rc == 0):
            self.division_hazard(e, e.right)
        if op in (".\\",) or (op == "\\" and lt.is_scalar):
            if lc is None or lc == 0:
                self.division_hazard(e, e.left)
        if op in ("^", ".^") and cls in FLOAT_CLASSES and (rc is None or not float(rc).is_integer()):
            if lc is None or lc < 0:
                self.hazard("domain", e, "power with a non-integer exponent of a possibly negative base: MATLAB "
                            "returns a complex result, C returns NaN", self.depends(e.left))
        if cls in INT_CLASSES:
            self.hazard("saturation", e, f"{cls} arithmetic saturates at the class limits (reproduced in C)",
                        self.depends(e))
        if lc is not None and rc is not None and shape.is_scalar:
            try:
                e.const = {"+": lc + rc, "-": lc - rc, "*": lc * rc, ".*": lc * rc,
                           "/": lc / rc if rc else math.copysign(math.inf, lc) if lc else math.nan,
                           "./": lc / rc if rc else math.copysign(math.inf, lc) if lc else math.nan,
                           "^": lc ** rc, ".^": lc ** rc, "\\": rc / lc if lc else math.nan,
                           ".\\": rc / lc if lc else math.nan}[op]
                if cls in INT_CLASSES:
                    lo, hi = INT_RANGES[cls]
                    e.const = float(min(hi, max(lo, round_half_away(e.const))))
                if isinstance(e.const, complex):
                    e.const = None
            except (OverflowError, ZeroDivisionError, TypeError):
                e.const = None
        return shape.with_cls(cls)

    def division_hazard(self, e, denom):
        deps = self.depends(denom)
        self.hazard("division", e, "division by a value that may be zero (MATLAB and C both give Inf/NaN for "
                    "floating point; integer classes saturate)", deps)

    def depends(self, e) -> list[str]:
        """Parameters an expression depends on (directly)."""
        names = {n.name for n in A.walk(e) if isinstance(n, A.Id)}
        return [n for n in names if n in self.fi.vars and self.fi.vars[n].kind in ("param", "inout")] or \
               [n for n in names if n in self.fi.vars]

    def broadcast(self, a: MType, b: MType, node) -> MType:
        if a.is_scalar:
            return b
        if b.is_scalar:
            return a
        if (a.rows, a.cols) == (b.rows, b.cols):
            return a
        if (a.rows == 1 and b.cols == 1) or (a.cols == 1 and b.rows == 1) or a.rows == b.rows or a.cols == b.cols:
            self.err("E_IMPLICIT_EXPANSION", f"implicit expansion between {a.shape_str()} and {b.shape_str()} is "
                                             "not supported", node,
                     "Expand explicitly with repmat(...) or write the loop.")
        self.err("E_DIMENSIONS", f"array sizes {a.shape_str()} and {b.shape_str()} are incompatible", node)

    def _tx_matrix(self, e: A.Matrix) -> MType:
        if e.brace:
            self.err("E_CELL", "cell arrays are not supported", e, "Use numeric arrays.")
        if not e.rows:
            self.err("E_EMPTY", "empty arrays ([]) are not supported", e,
                     "Fixed-size code cannot represent empty arrays. Preallocate with zeros(r, c).")
        classes = []
        total_rows = 0
        width = None
        for row in e.rows:
            h = None
            w = 0
            for x in row:
                t = self.tx(x)
                if t.cls == "char":
                    self.err("E_TEXT", "character arrays are not supported", x)
                classes.append(t.cls)
                if h is None:
                    h = t.rows
                elif h != t.rows:
                    self.err("E_CONCAT", "horizontal concatenation of arrays with different numbers of rows", x)
                w += t.cols
            if width is None:
                width = w
            elif width != w:
                self.err("E_CONCAT", "vertical concatenation of rows with different widths", e)
            total_rows += h or 0
        cls = concat_class(classes)
        t = MType(cls, total_rows, width)
        if all(x.const is not None and x.ty.is_scalar for row in e.rows for x in row):
            vals = [[x.const for x in row] for row in e.rows]
            e.const_array = [vals[r][c] for c in range(width) for r in range(total_rows)]
            if t.is_scalar:
                e.const = e.const_array[0]
        return t

    # ------------------------------------------------------------ indexing and calls
    def _tx_index(self, e: A.Index, nargout: int) -> MType:
        fi = self.fi
        if e.brace:
            self.err("E_CELL", "cell indexing is not supported", e)
        if not isinstance(e.base, A.Id):
            self.err("E_CHAINED_INDEX", "indexing the result of an expression is not supported", e,
                     "Assign the expression to a variable first.")
        name = e.base.name
        v = fi.vars.get(name)
        if v is not None and (v.defined or v.poisoned):
            if v.poisoned or v.ty is None:
                raise _Poison()
            e.kind = "array"
            return self.index_expr(e, v.ty, lvalue=False)
        if v is not None and v.assign_count:
            self.err("E_USE_BEFORE_DEF", f"'{name}' is used before it is assigned", e)
        fn = self.resolve(name, fi.file)
        if fn is not None:
            outs = self.user_call(e, nargout)
            if not outs:
                self.err("E_NO_OUTPUT", f"'{name}' returns no value", e)
            return outs[0]
        b = B.lookup(name)
        if b is None:
            if name.startswith("coder.") or name == "coder":
                self.err("E_CODER", f"'{name}' (MATLAB Coder directive) is not supported", e)
            self.err("E_UNDEFINED", f"'{name}' is not a variable, a project function or a known built-in", e,
                     "Add the file that defines it to the project.")
        e.kind = "builtin"
        outs = self.builtin(e, nargout)
        return outs[0]

    def index_expr(self, e: A.Index, base_t: MType, lvalue: bool) -> MType:
        args = e.args
        if len(args) == 0:
            return base_t
        if len(args) > 2:
            for a in args[2:]:
                self.end_stack.append(1)
                try:
                    t = self.tx(a)
                finally:
                    self.end_stack.pop()
                if a.const != 1:
                    self.err("E_ND_INDEX", "arrays with more than two dimensions are not supported", e)
            args = args[:2]
        counts = []
        e.index_info = []
        dims = [base_t.numel] if len(args) == 1 else [base_t.rows, base_t.cols]
        for a, dim in zip(args, dims):
            if isinstance(a, A.ColonAll):
                counts.append(dim)
                e.index_info.append(("colon", dim))
                continue
            self.end_stack.append(dim)
            try:
                t = self.tx(a)
            finally:
                self.end_stack.pop()
            if t.is_logical and not t.is_scalar:
                self.err("E_LOGICAL_INDEX", "logical indexing produces a data-dependent size", a,
                         "Use a loop with an if-statement, or multiply by the mask: y = x .* mask.")
            if t.is_scalar:
                if a.const is not None:
                    c = a.const
                    if not float(c).is_integer() or c < 1 or c > dim:
                        self.err("E_INDEX_RANGE", f"index {c:g} is out of range 1..{dim}", a)
                elif not self.loop_index_safe(a, dim):
                    self.hazard("index", a, f"computed index into '{e.base.name}' may fall outside 1..{dim}",
                                self.depends(a))
                counts.append(1)
                e.index_info.append(("scalar", 1))
            elif isinstance(a, A.Range):
                counts.append(t.numel)
                st = a.start.const
                if st is not None and (st < 1 or (a.stop.const is not None and a.stop.const > dim)):
                    self.err("E_INDEX_RANGE", f"range index exceeds 1..{dim}", a)
                e.index_info.append(("range", t.numel))
            else:
                if t.is_int or t.is_float:
                    counts.append(t.numel)
                    e.index_info.append(("vector", t.numel))
                else:
                    self.err("E_INDEX_TYPE", "unsupported index type", a)
        if len(args) == 1:
            n = counts[0]
            a = args[0]
            if n == 1:
                return scalar(base_t.cls)
            if isinstance(a, A.ColonAll):
                return MType(base_t.cls, n, 1)  # x(:) is always a column
            if base_t.is_vector:
                return MType(base_t.cls, 1, n) if base_t.rows == 1 else MType(base_t.cls, n, 1)
            it = a.ty
            return MType(base_t.cls, it.rows, it.cols)
        return MType(base_t.cls, counts[0], counts[1])

    def loop_index_safe(self, a, dim) -> bool:
        """True when a scalar index is a loop variable (optionally +/- constant) whose loop range keeps
        it inside 1..dim."""
        lt, c = linear_form(a)
        if len(lt) != 1:
            return False
        (k, coef), = lt.items()
        if coef != 1:
            return False
        for lp in reversed(self.loop_stack):
            if isinstance(lp, A.For) and lp.var == k and isinstance(lp.iter, A.Range):
                st = lp.iter.start.const
                sto = lp.iter.stop.const
                if st is not None and sto is not None:
                    lo, hi = min(st, sto), max(st, sto)
                    return lo + c >= 1 and hi + c <= dim
                return False
        return False

    def user_call(self, e: A.Index, nargout: int) -> list[MType]:
        fi = self.fi
        name = e.base.name
        fn = self.resolve(name, fi.file)
        arg_types = []
        arg_consts = []
        for a in e.args:
            if isinstance(a, A.ColonAll):
                self.err("E_ARGS", "':' cannot be passed as an argument", a)
            arg_types.append(self.tx(a))
            arg_consts.append(a.const if a.ty.is_scalar and a.const is not None and math.isfinite(a.const)
                              else None)
        if nargout > max(1, len(fn.outputs)) or (nargout > len(fn.outputs) and nargout > 0 and fn.outputs == []):
            self.err("E_NARGOUT", f"'{name}' returns {len(fn.outputs)} output(s); {nargout} requested", e)
        try:
            outs = self.specialize(fn, arg_types, e, arg_consts=arg_consts)
        except TypeErrorM as err:
            if getattr(err, "node", None) is None:
                err.node = e
            raise
        e.kind = "user"
        key = (fn.file, fn.name, tuple(arg_types), tuple(arg_consts))
        e.callee = self.spec_keys[key]
        fi.callees.add(e.callee)
        if outs and outs[0] is not None:
            e.ty = outs[0]
        return outs

    # ------------------------------------------------------------ built-in typing
    def builtin(self, e: A.Index, nargout: int) -> list[MType]:
        fi = self.fi
        name = e.base.name
        b = B.lookup(name)
        if b.support == "forbidden":
            self.err("E_FORBIDDEN", f"'{name}' accesses the operating system, files or network, or evaluates "
                                    "code", e, b.note)
        if b.support == "removed":
            self.err("E_REMOVED_IN_EXPR", f"'{name}' is not deployable and its result cannot be used", e, b.note)
        if b.support == "unsupported":
            self.err("E_UNSUPPORTED_BUILTIN", f"'{name}' is not supported for embedded generation", e, b.note)
        fi.builtins_used.add(name)
        args = e.args
        ts = []
        for a in args:
            if isinstance(a, A.Matrix) and not a.rows and not a.brace:
                a.ty = MType("empty", 0, 0)
                ts.append(a.ty)
            elif isinstance(a, A.ColonAll):
                self.err("E_ARGS", "':' cannot be passed as an argument", a)
            else:
                ts.append(self.tx(a))
        consts = [a.const for a in args]
        n = len(args)

        def need(lo, hi=None):
            hi = lo if hi is None else hi
            if not (lo <= n <= hi):
                self.err("E_ARGS", f"'{name}' called with {n} argument(s); supported: "
                                   f"{lo if lo == hi else f'{lo} to {hi}'}", e)

        def const_int(i, what="size argument"):
            c = consts[i]
            if c is None or not float(c).is_integer():
                self.err("E_DYNAMIC_SIZE", f"{what} of '{name}' must be a compile-time integer constant", args[i],
                         "Use a literal, a constant variable assigned once, or size()/numel() of a fixed-size "
                         "array.")
            if c < 0:
                self.err("E_ARGS", f"{what} of '{name}' must be non-negative", args[i])
            return int(c)

        def class_arg(i):
            a = args[i]
            if not isinstance(a, A.Str) or a.value not in CLASS_NAMES:
                self.err("E_ARGS", f"argument {i + 1} of '{name}' must be a class name such as 'single'", a)
            return a.value

        def fl(t: MType) -> str:
            return t.cls if t.cls in FLOAT_CLASSES else "double"

        # ---- constants
        if name in ("pi", "eps", "Inf", "inf", "NaN", "nan", "realmax", "realmin", "true", "false"):
            cls = "logical" if name in ("true", "false") else "double"
            if name in ("true", "false") and n == 2:
                r, c = const_int(0), const_int(1)
                return [MType("logical", r, c)]
            if n == 1 and isinstance(args[0], A.Str) and name in ("eps", "realmax", "realmin", "Inf", "inf",
                                                                    "NaN", "nan"):
                cls = class_arg(0)
            elif n:
                self.err("E_ARGS", f"'{name}' with size arguments is not supported", e,
                         f"Use {name} * ones(r, c).")
            single = cls == "single"
            e.const = {"pi": math.pi, "eps": 2.0 ** -23 if single else 2.0 ** -52, "Inf": math.inf,
                       "inf": math.inf, "NaN": math.nan, "nan": math.nan,
                       "realmax": 3.4028234663852886e38 if single else 1.7976931348623157e308,
                       "realmin": 1.1754943508222875e-38 if single else 2.2250738585072014e-308,
                       "true": 1.0, "false": 0.0}[name]
            return [scalar(cls)]
        if name in ("intmax", "intmin"):
            need(0, 1)
            cls = class_arg(0) if n else "int32"
            if cls not in INT_CLASSES:
                self.err("E_ARGS", f"{name} needs an integer class", e)
            e.const = float(INT_RANGES[cls][1 if name == "intmax" else 0])
            return [scalar(cls)]
        # ---- construction
        if name in ("zeros", "ones", "eye"):
            cls = "double"
            if n and isinstance(args[-1], A.Str):
                cls = class_arg(n - 1)
                n -= 1
            if n == 0:
                r = c = 1
            elif n == 1:
                if ts[0].is_scalar:
                    r = c = const_int(0)
                elif ts[0].numel == 2 and getattr(args[0], "const_array", None):
                    r, c = (int(x) for x in args[0].const_array)
                else:
                    self.err("E_DYNAMIC_SIZE", f"size argument of '{name}' must be constant", e)
            elif n == 2:
                r, c = const_int(0), const_int(1)
            else:
                self.err("E_ND", "arrays with more than two dimensions are not supported", e)
            if r == 0 or c == 0:
                self.err("E_EMPTY", "empty arrays are not supported", e)
            if r * c == 1:
                e.const = 0.0 if name == "zeros" else 1.0
            return [MType(cls, r, c)]
        if name == "linspace":
            need(2, 3)
            npts = const_int(2, "number of points") if n == 3 else 100
            if not (ts[0].is_scalar and ts[1].is_scalar):
                self.err("E_ARGS", "linspace bounds must be scalars", e)
            return [MType(fl(arith_class(ts[0].cls, ts[1].cls)), 1, npts)]
        # ---- size queries (compile-time constants)
        if name in ("numel", "length", "isempty", "isscalar", "isvector", "isrow", "iscolumn"):
            need(1)
            t = ts[0]
            val = {"numel": t.numel, "length": max(t.rows, t.cols) if t.numel else 0, "isempty": t.numel == 0,
                   "isscalar": t.is_scalar, "isvector": t.is_vector, "isrow": t.rows == 1,
                   "iscolumn": t.cols == 1}[name]
            e.const = float(val)
            return [scalar("double" if name in ("numel", "length") else "logical")]
        if name == "size":
            need(1, 2)
            t = ts[0]
            if n == 2:
                d = const_int(1, "dimension")
                e.const = float(t.rows if d == 1 else t.cols if d == 2 else 1)
                return [scalar()]
            if nargout >= 2:
                e.const_outputs = [float(t.rows), float(t.cols)] + [1.0] * (nargout - 2)
                return [scalar()] * nargout
            e.const_array = [float(t.rows), float(t.cols)]
            return [MType("double", 1, 2)]
        # ---- conversions
        if name in CLASS_NAMES:
            need(1)
            t = ts[0]
            if t.cls == "char":
                self.err("E_TEXT", "conversion of character data is not supported", e)
            if name == "logical" and t.is_float:
                self.hazard("domain", e, "logical() of NaN is an error in MATLAB; C treats NaN as true",
                            self.depends(args[0]))
            if consts[0] is not None and t.is_scalar:
                c = consts[0]
                if name in INT_CLASSES:
                    lo, hi = INT_RANGES[name]
                    e.const = 0.0 if math.isnan(c) else float(min(hi, max(lo, round_half_away(c))))
                elif name == "logical":
                    e.const = float(c != 0)
                elif name == "single":
                    e.const = None  # rounding to float is done by the C compiler
                else:
                    e.const = c
            if name in INT_CLASSES and t.is_float:
                self.hazard("saturation", e, f"conversion to {name} rounds and saturates", self.depends(args[0]))
            return [t.with_cls(name)]
        # ---- element-wise math
        if name in UNARY_FLOAT_FUNCS:
            need(1)
            t = ts[0]
            if t.is_int:
                self.err("E_INT_FUNC", f"'{name}' is not defined for integer class {t.cls} in MATLAB", e)
            if name in DOMAIN_HAZARD and not (consts[0] is not None and self._in_domain(name, consts[0])):
                self.hazard("domain", e, f"{name}() of a value that may be {DOMAIN_HAZARD[name]}: MATLAB returns a "
                            "complex result, the generated C returns NaN", self.depends(args[0]))
            if consts[0] is not None and t.is_scalar:
                try:
                    e.const = {"sqrt": math.sqrt, "exp": math.exp, "log": math.log, "log2": math.log2,
                               "log10": math.log10, "sin": math.sin, "cos": math.cos, "tan": math.tan,
                               "asin": math.asin, "acos": math.acos, "atan": math.atan, "sinh": math.sinh,
                               "cosh": math.cosh, "tanh": math.tanh}[name](consts[0])
                except (ValueError, OverflowError):
                    e.const = None
            return [t.with_cls(fl(t))]
        if name in UNARY_ANY_FUNCS:
            need(1)
            t = ts[0]
            cls = "double" if t.cls == "logical" else t.cls
            c = consts[0]
            if c is not None and t.is_scalar:
                e.const = {"abs": abs(c), "floor": math.floor(c) if math.isfinite(c) else c,
                           "ceil": math.ceil(c) if math.isfinite(c) else c,
                           "round": round_half_away(c), "fix": float(math.trunc(c)) if math.isfinite(c) else c,
                           "sign": float((c > 0) - (c < 0))}[name]
            return [t.with_cls(cls)]
        if name in ("isnan", "isinf", "isfinite"):
            need(1)
            return [ts[0].with_cls("logical")]
        if name in ("atan2", "hypot", "mod", "rem", "power"):
            need(2)
            cls = arith_class(ts[0].cls, ts[1].cls)
            if name in ("atan2", "hypot") and cls in INT_CLASSES:
                self.err("E_INT_FUNC", f"'{name}' is not defined for integer classes", e)
            shape = self.broadcast(ts[0], ts[1], e)
            if name in ("mod", "rem") and consts[1] is None:
                self.hazard("division", e, f"{name}(x, 0): MATLAB defines mod(x,0)=x and rem(x,0)=NaN; "
                            "reproduced in C", self.depends(args[1]))
            if all(c is not None for c in consts) and shape.is_scalar:
                a, bb = consts
                if name == "mod":
                    e.const = a if bb == 0 else a - math.floor(a / bb) * bb
                elif name == "rem":
                    e.const = math.nan if bb == 0 else math.fmod(a, bb)
                elif name == "atan2":
                    e.const = math.atan2(a, bb)
                elif name == "hypot":
                    e.const = math.hypot(a, bb)
                else:
                    try:
                        e.const = a ** bb
                    except (OverflowError, ZeroDivisionError):
                        e.const = None
                    if isinstance(e.const, complex):
                        e.const = None
            return [shape.with_cls(cls)]
        # ---- min / max
        if name in ("min", "max"):
            need(1, 3)
            if n == 2:
                if nargout > 1:
                    self.err("E_NARGOUT", f"two-input {name} has one output", e)
                cls = arith_class(ts[0].cls, ts[1].cls)
                shape = self.broadcast(ts[0], ts[1], e)
                if all(c is not None for c in consts) and shape.is_scalar:
                    e.const = (min if name == "min" else max)(consts[0], consts[1])
                return [shape.with_cls(cls)]
            dim = None
            if n == 3:
                if ts[1].cls != "empty":
                    self.err("E_ARGS", f"second argument of {name}(x, [], dim) must be []", args[1])
                dim = const_int(2, "dimension")
            out = self.reduce_shape(ts[0], dim, e)
            cls = ts[0].cls if ts[0].cls != "logical" else "double"
            e.reduce_dim = self.reduce_dim(ts[0], dim)
            return [out.with_cls(cls), out.with_cls("double")][:max(1, nargout)]
        if name in ("sum", "prod", "mean", "any", "all"):
            need(1, 2)
            dim = const_int(1, "dimension") if n == 2 else None
            if n == 2 and isinstance(args[1], A.Str):
                self.err("E_ARGS", f"option '{args[1].value}' of {name} is not supported", args[1])
            t = ts[0]
            out = self.reduce_shape(t, dim, e)
            e.reduce_dim = self.reduce_dim(t, dim)
            if name in ("any", "all"):
                cls = "logical"
            elif name == "mean":
                cls = "single" if t.cls == "single" else "double"
            elif t.cls == "logical":
                cls = "double"
            else:
                cls = t.cls
            if t.is_int and name in ("sum", "prod"):
                self.hazard("saturation", e, f"{name} of {t.cls} values saturates at the class limits",
                            self.depends(args[0]))
            return [out.with_cls(cls)]
        if name in ("cumsum", "cumprod"):
            need(1)
            t = ts[0]
            if not t.is_vector:
                self.err("E_ARGS", f"{name} is supported for vectors only", e)
            return [t.with_cls("double" if t.cls == "logical" else t.cls)]
        if name == "diff":
            need(1)
            t = ts[0]
            if not t.is_vector or t.numel < 2:
                self.err("E_ARGS", "diff is supported for vectors with at least two elements", e)
            cls = "double" if t.cls == "logical" else t.cls
            return [MType(cls, 1, t.numel - 1) if t.rows == 1 else MType(cls, t.numel - 1, 1)]
        if name == "dot":
            need(2)
            if not (ts[0].is_vector and ts[1].is_vector and ts[0].numel == ts[1].numel):
                self.err("E_ARGS", "dot is supported for two vectors of equal length", e)
            return [scalar(fl(MType(arith_class(ts[0].cls, ts[1].cls))))]
        if name == "norm":
            need(1, 2)
            t = ts[0]
            p = 2.0
            if n == 2:
                if isinstance(args[1], A.Str):
                    if args[1].value != "fro":
                        self.err("E_ARGS", f"norm option '{args[1].value}' is not supported", args[1])
                    p = "fro"
                else:
                    if consts[1] is None:
                        self.err("E_ARGS", "norm type must be constant", args[1])
                    p = consts[1]
            if not t.is_vector and p != "fro":
                self.err("E_UNSUPPORTED_BUILTIN", "matrix 2-norm needs an SVD and is not generated", e,
                         "Use norm(A, 'fro') or compute the required bound explicitly.")
            if t.is_vector and p not in (1.0, 2.0, math.inf, "fro"):
                self.err("E_ARGS", "vector norm supports p = 1, 2, Inf", e)
            e.norm_p = p
            return [scalar(fl(t))]
        if name in ("fliplr", "flipud", "transpose"):
            need(1)
            t = ts[0]
            return [MType(t.cls, t.cols, t.rows)] if name == "transpose" else [t]
        if name == "reshape":
            need(3)
            r, c = const_int(1), const_int(2)
            if r * c != ts[0].numel:
                self.err("E_ARGS", f"reshape to {r}x{c} needs {r * c} elements; input has {ts[0].numel}", e)
            return [MType(ts[0].cls, r, c)]
        if name == "repmat":
            need(3)
            r, c = const_int(1), const_int(2)
            return [MType(ts[0].cls, ts[0].rows * r, ts[0].cols * c)]
        if name == "filter":
            need(3)
            bt, at, xt = ts
            if not (bt.is_vector and at.is_vector and xt.is_vector):
                self.err("E_ARGS", "filter(b, a, x) is supported for vectors", e)
            if any(t.is_int for t in ts):
                self.err("E_INT_FUNC", "filter is not supported for integer classes", e)
            if consts[1] is None and getattr(args[1], "const_array", None) is None:
                self.hazard("division", e, "filter normalises by a(1); a(1) = 0 is an error in MATLAB",
                            self.depends(args[1]))
            cls = "single" if "single" in (bt.cls, at.cls, xt.cls) else "double"
            return [xt.with_cls(cls)]
        if name == "conv":
            need(2)
            u, v = ts
            if not (u.is_vector and v.is_vector):
                self.err("E_ARGS", "conv is supported for vectors", e)
            if (u.rows == 1) != (v.rows == 1) and not (u.is_scalar or v.is_scalar):
                self.err("E_ARGS", "conv with a row and a column vector is not supported", e,
                         "Transpose one argument so both have the same orientation.")
            m = u.numel + v.numel - 1
            cls = "single" if "single" in (u.cls, v.cls) else "double"
            row = (u.rows == 1 and not u.is_scalar) or (u.is_scalar and v.rows == 1)
            return [MType(cls, 1, m) if row else MType(cls, m, 1)]
        self.err("E_UNSUPPORTED_BUILTIN", f"'{name}' is listed as supported but has no typing rule", e)

    def _in_domain(self, name, c) -> bool:
        if name == "sqrt":
            return c >= 0
        if name in ("log", "log2", "log10"):
            return c > 0
        if name in ("asin", "acos"):
            return -1 <= c <= 1
        return True

    def reduce_dim(self, t: MType, dim):
        if dim is not None:
            return dim
        return 2 if t.rows == 1 else 1

    def reduce_shape(self, t: MType, dim, node) -> MType:
        d = self.reduce_dim(t, dim)
        if d == 1:
            return MType(t.cls, 1, t.cols)
        if d == 2:
            return MType(t.cls, t.rows, 1)
        return t


def round_half_away(x: float) -> float:
    if not math.isfinite(x):
        return x
    return float(math.floor(x + 0.5)) if x >= 0 else -float(math.floor(-x + 0.5))


def analyze(files: list[A.SourceFile], entry: str, input_overrides: dict | None = None) -> Program:
    return Semantic(files, entry, input_overrides).run()
