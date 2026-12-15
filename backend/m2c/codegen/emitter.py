"""Typed MATLAB AST -> portable C99.

Design:
  * every value has a fixed size known at generation time; arrays are flat, column-major;
  * element-wise expressions are emitted per element (`val(e, k)`) so that `y = a.*b + c`
    becomes a single loop without temporaries;
  * operations that are not element-wise (matrix multiply, reductions, concatenation, calls,
    A\\b) are materialised into fixed-size temporaries declared at the top of the function;
  * integer classes use saturating helpers that reproduce MATLAB's rounding and saturation;
  * each emitted C line records the MATLAB line it came from (traceability).
"""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field

from .. import __version__
from ..analysis.semantic import FuncInfo, Program, skey, linear_form
from ..analysis.types import FLOAT_CLASSES, INT_CLASSES, INT_RANGES, MType
from ..matlab import ast as A
from . import runtime as RT
from ..toolchain.compiler import DENIED_IDENTIFIERS
from .config import CodegenConfig

C_RESERVED = set("""auto break case char const continue default do double else enum extern float for goto if
inline int long register restrict return short signed sizeof static struct switch typedef union unsigned void
volatile while bool true false main NAN INFINITY abs fabs floor ceil round trunc sin cos tan asin acos atan atan2
sinh cosh tanh exp log log2 log10 pow sqrt fmod hypot y0 y1 yn j0 j1 jn index isnan isinf isfinite errno
signbit fmin fmax int8_t int16_t int32_t uint8_t uint16_t uint32_t size_t NULL""".split()) | set(DENIED_IDENTIFIERS)

MATH_FUNCS = {"sqrt": "sqrt", "exp": "exp", "log": "log", "log2": "log2", "log10": "log10", "sin": "sin",
              "cos": "cos", "tan": "tan", "asin": "asin", "acos": "acos", "atan": "atan", "sinh": "sinh",
              "cosh": "cosh", "tanh": "tanh", "floor": "floor", "ceil": "ceil", "round": "round",
              "fix": "trunc", "abs": "fabs", "atan2": "atan2", "hypot": "hypot", "power": "pow", "rem": "fmod"}


class CodegenError(Exception):
    def __init__(self, msg, line=0, file="", function=""):
        super().__init__(msg)
        self.msg, self.line, self.file, self.function = msg, line, file, function


@dataclass
class GeneratedCode:
    files: dict  # filename -> text
    trace: list  # {c_file, c_line, m_file, m_line, function}
    functions: list  # mapping entries
    decisions: list  # conversion explanations
    memory: dict
    entry_signature: str
    header_name: str
    entry_c_name: str
    harness_info: dict = field(default_factory=dict)


def c_float_literal(v: float, ctype: str) -> str:
    if math.isnan(v):
        return "NAN" if ctype == "double" else "((float)NAN)"
    if math.isinf(v):
        s = "INFINITY" if ctype == "double" else "((float)INFINITY)"
        return s if v > 0 else f"(-{s})"
    r = repr(float(v))
    if "e" not in r and "." not in r:
        r += ".0"
    if ctype == "float":
        f_from_double = struct.unpack("f", struct.pack("f", v))[0]
        try:
            import numpy as np
            f_direct = float(np.float32(r))
        except Exception:  # pragma: no cover
            f_direct = f_from_double
        if f_direct == f_from_double:
            return r + "f"
        return f"((float){r})"
    return r


class ModuleState:
    def __init__(self, cfg: CodegenConfig):
        self.cfg = cfg
        self.helpers: dict[str, str] = {}


class FuncEmitter:
    def __init__(self, gen: "CEmitter", fi: FuncInfo):
        self.gen = gen
        self.cfg = gen.cfg
        self.fi = fi
        self.prog = gen.prog
        self.lines: list[tuple[str, int]] = []  # (text, matlab_line)
        self.decls: dict[str, tuple] = {}  # c name -> (ctype, length or None, init, comment, kind)
        self.names: dict[str, str] = {}  # matlab var -> c name
        self.used_c_names: set[str] = set()
        self.tmp_n = 0
        self.indent = 1
        self.mline = fi.ast.line
        self.src_lines = gen.sources.get(fi.file, "").split("\n")
        self.last_trace_line = None
        self.params_c: list[str] = []
        self.ret_ctype = "void"
        self.ret_var = None
        self.scalar_out_ptrs: list[tuple[str, str]] = []  # (local c name, pointer param)
        self.loop_vars_int: set[str] = set()
        for nm, v in fi.vars.items():
            if getattr(v, "int_loop", False):
                self.loop_vars_int.add(nm)

    # ------------------------------------------------------------ names and types
    def cname(self, mname: str) -> str:
        if mname in self.names:
            return self.names[mname]
        base = mname if mname not in C_RESERVED and not mname.startswith("mc_") else mname + "_"
        name = base
        n = 2
        while name in self.used_c_names or name in self.gen.function_c_names:
            name = f"{base}_{n}"
            n += 1
        self.names[mname] = name
        self.used_c_names.add(name)
        return name

    def fresh(self, stem: str) -> str:
        while True:
            self.tmp_n += 1
            name = f"{stem}{self.tmp_n}"
            if name not in self.used_c_names and name not in self.fi.vars:
                self.used_c_names.add(name)
                return name

    def ctype(self, cls: str) -> str:
        return self.gen.ctype(cls)

    def declare(self, name, ctype, length=None, init=None, comment="", kind="local"):
        self.decls[name] = (ctype, length, init, comment, kind)

    def tmp_scalar(self, ty: MType, stem="t") -> str:
        n = self.fresh(stem)
        self.declare(n, self.ctype(ty.cls), None, None, "", "temp")
        return n

    def tmp_array(self, ty: MType, stem="t") -> str:
        n = self.fresh(stem)
        self.declare(n, self.ctype(ty.cls), ty.numel, None, f"{ty.shape_str()} temporary", "temp")
        return n

    def loop_idx(self) -> str:
        n = self.fresh("k")
        self.declare(n, self.cfg.index_type, None, None, "", "index")
        return n

    # ------------------------------------------------------------ output
    def emit(self, text: str):
        text = self.strip_stmt_parens(text)
        self.lines.append(("    " * self.indent + text, self.mline))

    @staticmethod
    def outer_parens(e: str) -> bool:
        if not (e.startswith("(") and e.endswith(")")):
            return False
        depth = 0
        for i, ch in enumerate(e):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i != len(e) - 1:
                    return False
        return True

    def strip_stmt_parens(self, text: str) -> str:
        m = re.match(r"^(.*?\b(?:if|while) )\((.*)\)( \{)$", text)
        if m and self.outer_parens(m.group(2)):
            inner = m.group(2)
            while self.outer_parens(inner):
                inner = inner[1:-1]
            return f"{m.group(1)}({inner}){m.group(3)}"
        m = re.match(r"^(\s*[\w\[\]\-\+ \*\*]+ (?:=|\+=|-=|\*=) )(.*);$", text)
        if m and m.group(2).startswith("("):
            inner = m.group(2)
            while self.outer_parens(inner) and not re.match(r"^\((?:double|float|int\w*_t|bool)\)", inner):
                inner = inner[1:-1]
            return f"{m.group(1)}{inner};"
        return text

    def trace_comment(self, line: int):
        if not self.cfg.trace_comments or line == self.last_trace_line or line <= 0:
            return
        self.last_trace_line = line
        src = self.src_lines[line - 1].strip() if 0 < line <= len(self.src_lines) else ""
        src = src.split("%")[0].rstrip() if "'" not in src else src
        src = src.replace("*/", "* /")
        if len(src) > 90:
            src = src[:87] + "..."
        self.emit(f"/* {self.fi.file}:{line}  {src} */")

    # ------------------------------------------------------------ literals and conversions
    def lit(self, v: float, cls: str) -> str:
        if cls == "logical":
            return "true" if v else "false"
        if cls in INT_CLASSES:
            iv = int(v)
            if cls == "int32" and iv == -2147483648:
                return "(-2147483647 - 1)"
            return str(iv) + ("U" if cls.startswith("uint") and iv > 32767 else "")
        return c_float_literal(float(v), self.ctype(cls))

    def conv(self, expr: str, frm: str, to: str) -> str:
        if frm == to:
            return expr
        cf, ct = self.ctype(frm), self.ctype(to)
        if to in INT_CLASSES:
            if frm in INT_CLASSES and INT_RANGES[frm][0] >= INT_RANGES[to][0] and INT_RANGES[frm][1] <= INT_RANGES[to][1]:
                return f"({ct})({expr})"
            if frm == "logical":
                return f"({ct})({expr})"
            return f"{self.sat(to)}((double)({expr}))" if frm in INT_CLASSES else f"{self.sat(to)}({expr})"
        if to == "logical":
            return f"(({expr}) != 0)"
        if cf == ct:
            return expr
        return f"({ct})({expr})"

    def sat(self, cls: str) -> str:
        self.gen.need_helper(f"sat_{cls}", RT.sat_helper(cls))
        return RT.SAT_NAME[cls]

    def mf(self, base: str, cls: str) -> str:
        return base + ("f" if self.ctype(cls) == "float" else "")

    # ------------------------------------------------------------ element values
    def is_cheap(self, e) -> bool:
        if e.const is not None and e.ty.is_scalar:
            return True
        if isinstance(e, A.Id) and (e.name in self.fi.vars and self.fi.vars[e.name].defined):
            return True
        if isinstance(e, (A.Num, A.EndKw)):
            return True
        if isinstance(e, A.Postfix):
            return self.is_cheap(e.operand)
        if isinstance(e, A.Index) and e.kind == "array" and all(
                isinstance(a, A.ColonAll) or a.const is not None or self.is_cheap(a) for a in e.args):
            return True
        return False

    FOLD_BUILTINS = {"pi", "eps", "Inf", "inf", "NaN", "nan", "true", "false", "realmax", "realmin", "intmax",
                     "intmin", "numel", "length", "size", "isempty", "isscalar", "isvector", "isrow", "iscolumn",
                     "zeros", "ones", "eye", "double", "int8", "int16", "int32", "uint8", "uint16", "uint32",
                     "logical", "floor", "ceil", "round", "fix", "abs", "sign", "min", "max", "mod", "rem"}

    def foldable(self, e, ids: bool = False) -> bool:
        """Constants that are folded into literals. Folding is limited to exact operations
        (+ - * /, rounding, size queries) so that the C result is bit-identical to MATLAB's;
        transcendental functions are evaluated at run time by the target libm. Named constant
        variables stay named for readability."""
        if isinstance(e, (A.Num, A.EndKw)):
            return True
        if isinstance(e, A.Id):
            if hasattr(e, "call"):
                return self.foldable(e.call, ids)
            if ids and e.const is not None:
                v = self.fi.vars.get(e.name)
                node = getattr(v, "const_node", None) if v is not None else None
                return node is not None and self.foldable(node, ids)
            return False
        if isinstance(e, A.Un):
            return self.foldable(e.operand, ids)
        if isinstance(e, A.Postfix):
            return self.foldable(e.operand, ids)
        if isinstance(e, A.Bin):
            return e.op in ("+", "-", "*", ".*", "/", "./", "==", "~=", "<", "<=", ">", ">=", "&&", "||", "&", "|") \
                and self.foldable(e.left, ids) and self.foldable(e.right, ids)
        if isinstance(e, A.Index) and e.kind == "builtin":
            return e.base.name in self.FOLD_BUILTINS and all(
                isinstance(a, A.Str) or (a.ty is not None and not a.ty.is_scalar) or self.foldable(a, ids)
                for a in e.args)
        if isinstance(e, A.Range):
            return True
        return False

    def val(self, e, k: str | None = None) -> str:
        """C expression for element k (linear, 0-based) of e, in e's C type. k None => scalar."""
        t: MType = e.ty
        if t.is_scalar:
            k = None
        if e.const is not None and t.is_scalar and self.foldable(e):
            return self.lit(e.const, t.cls)
        ca = getattr(e, "const_array", None)
        if ca is not None and not isinstance(e, A.Id):
            name = self.gen.const_table(self, ca, t)
            return f"{name}[{k}]"
        if isinstance(e, A.Num):
            return self.lit(e.value, "double")
        if isinstance(e, A.Id):
            if hasattr(e, "call"):
                return self.val(e.call, k)
            v = self.fi.vars[e.name]
            name = self.cname(e.name)
            if t.is_scalar:
                if e.name in self.loop_vars_int:
                    return f"(({self.ctype('double')}){name})"
                return name
            return f"{name}[{k}]"
        if isinstance(e, A.EndKw):
            return self.lit(e.const, "double")
        if isinstance(e, A.Range):
            st = self.val(e.start)
            step = self.val(e.step) if e.step is not None else None
            rt = self.ctype("double")
            if k is None:
                return st
            if step is None:
                if st in ("0.0", "0.0f"):
                    return f"({rt}){k}"
                return f"({st} + ({rt}){k})"
            return f"({st} + ({rt}){k} * {step})"
        if isinstance(e, A.Un):
            if e.op == "~":
                return f"(!{self.val(e.operand, k)})"
            inner = self.val(e.operand, k)
            if t.is_int:
                return f"{self.sat(t.cls)}(-(double){inner})"
            if e.operand.ty.cls == "logical":
                return f"(-({self.ctype(t.cls)}){inner})"
            return f"(-{inner})"
        if isinstance(e, A.Postfix):
            o = e.operand
            ot = o.ty
            if ot.is_vector or k is None:
                return self.val(o, k)
            if not self.is_cheap(o):
                name = self.materialize(o)
                return f"{name}[({k}) / {ot.cols} + (({k}) % {ot.cols}) * {ot.rows}]"
            return self.val(o, f"({k}) / {ot.cols} + (({k}) % {ot.cols}) * {ot.rows}")
        if isinstance(e, A.Bin):
            return self.val_bin(e, k)
        if isinstance(e, A.Index):
            if e.kind == "array":
                return self.val_index(e, k)
            if e.kind == "builtin":
                return self.val_builtin(e, k)
            if e.kind == "user":
                return self.val_user_call(e, k)
        if isinstance(e, A.Matrix):
            name = self.materialize(e)
            return f"{name}[{k}]" if k is not None else name
        raise CodegenError(f"cannot generate expression {type(e).__name__}", e.line)

    def operand(self, e, k, cls: str) -> str:
        """Value of operand e at element k (broadcasting scalars), converted to class cls."""
        kk = None if e.ty.is_scalar else k
        return self.conv(self.val(e, kk), e.ty.cls, cls)

    def val_bin(self, e: A.Bin, k):
        t = e.ty
        op = e.op
        if getattr(e, "matmul", False) or getattr(e, "mldivide", False):
            name = self.materialize(e)
            return name if t.is_scalar else f"{name}[{k}]"
        lt, rt = e.left.ty, e.right.ty
        if op in ("&&", "||"):
            return f"({self.val(e.left)} {op} {self.val(e.right)})"
        if op in ("&", "|"):
            a = self.operand(e.left, k, "logical")
            b = self.operand(e.right, k, "logical")
            return f"({a} {'&&' if op == '&' else '||'} {b})"
        if op in ("==", "~=", "<", "<=", ">", ">="):
            cop = "!=" if op == "~=" else op
            if lt.is_scalar and rt.is_scalar:
                # comparisons between integer combinations of loop counters stay in integers
                ia = self.int_linear(*linear_form(e.left)) if e.left.const is None else None
                ib = self.int_linear(*linear_form(e.right)) if e.right.const is None else None
                ca, cb = e.left.const, e.right.const
                if ia is not None and (ib is not None or (cb is not None and float(cb).is_integer())):
                    return f"(({ia}) {cop} {ib if ib is not None else int(cb)})"
                if ib is not None and ca is not None and float(ca).is_integer():
                    return f"({int(ca)} {cop} ({ib}))"
            cls = self.compare_class(lt.cls, rt.cls)
            a = self.operand(e.left, k, cls)
            b = self.operand(e.right, k, cls)
            cop = "!=" if op == "~=" else op
            return f"({a} {cop} {b})"
        cls = t.cls
        if cls in INT_CLASSES:
            a = self.as_double(e.left, k)
            b = self.as_double(e.right, k)
            if op in ("+", "-"):
                inner = f"{a} {op} {b}"
            elif op in ("*", ".*"):
                inner = f"{a} * {b}"
            elif op in ("/", "./"):
                inner = f"{a} / {b}"
            elif op in ("\\", ".\\"):
                inner = f"{b} / {a}"
            elif op in ("^", ".^"):
                inner = f"pow({a}, {b})"
            else:
                raise CodegenError(f"operator {op} on {cls}", e.line)
            return f"{self.sat(cls)}({inner})"
        a = self.operand(e.left, k, cls)
        b = self.operand(e.right, k, cls)
        if op in ("+", "-"):
            return f"({a} {op} {b})"
        if op in ("*", ".*"):
            return f"({a} * {b})"
        if op in ("/", "./"):
            if "recip_div" in self.cfg.optimizations and e.right.const not in (None, 0) and e.right.ty.is_scalar:
                return f"({a} * {self.lit(1.0 / e.right.const, cls)})"
            return f"({a} / {b})"
        if op in ("\\", ".\\"):
            return f"({b} / {a})"
        if op in ("^", ".^"):
            c = e.right.const
            if "strength_reduce" in self.cfg.optimizations and c is not None and e.right.ty.is_scalar \
                    and c in (2.0, 3.0, 0.5, -1.0, 1.0) and (self.is_cheap(e.left) or c in (0.5, -1.0, 1.0)):
                if c == 1.0:
                    return a
                if c == 2.0:
                    return f"({a} * {a})"
                if c == 3.0:
                    return f"({a} * {a} * {a})"
                if c == 0.5:
                    # sqrt(x) and x^0.5 agree for x >= 0 and for NaN; for x < 0 MATLAB's result is complex
                    return f"{self.mf('sqrt', cls)}({a})"
                if c == -1.0:
                    return f"({self.lit(1.0, cls)} / {a})"
            return f"{self.mf('pow', cls)}({a}, {b})"
        raise CodegenError(f"operator {op} is not supported", e.line)

    def as_double(self, x, k) -> str:
        v = self.val(x, None if x.ty.is_scalar else k)
        if x.ty.cls in INT_CLASSES or x.ty.cls == "logical" or self.ctype(x.ty.cls) == "float":
            return f"(double){v}"
        return v

    def compare_class(self, a: str, b: str) -> str:
        if a == b:
            return a
        if "double" in (a, b) and self.ctype("double") == "double":
            return "double"
        if a in FLOAT_CLASSES or b in FLOAT_CLASSES:
            return "double" if "double" in (a, b) else "single"
        return "double"

    # ------------------------------------------------------------ indexing
    def int_linear(self, lt: dict, c: float) -> str | None:
        """C integer expression for sum(coef * loop_counter) + c, or None if a term is not an integer
        loop counter or a coefficient is not an integer."""
        lt = {k: v for k, v in lt.items() if v != 0}
        if not lt or not float(c).is_integer():
            return None
        parts = []
        for name, coef in sorted(lt.items()):
            if not float(coef).is_integer() or name not in self.loop_vars_int or self.fi.vars.get(name) is None:
                return None
            coef, cn = int(coef), self.cname(name)
            term = cn if abs(coef) == 1 else f"{abs(coef)} * {cn}"
            parts.append(("- " if coef < 0 else "+ ") + term)
        ci = int(c)
        if ci:
            parts.append(("- " if ci < 0 else "+ ") + str(abs(ci)))
        out = " ".join(parts)
        return out[2:] if out.startswith("+ ") else "-" + out[2:]

    def cidx(self, a, kexpr: str | None, dim: int, info, array_name: str) -> str:
        """0-based C index for index argument a evaluated at element kexpr of the selection."""
        kind = info[0]
        it = self.cfg.index_type
        if kind == "colon":
            return kexpr
        if kind == "scalar":
            if a.const is not None:
                return str(int(a.const) - 1)
            lt, c = linear_form(a)
            if len(lt) == 1:
                (name, coef), = lt.items()
                if coef == 1 and name in self.loop_vars_int and self.fi.vars.get(name) is not None:
                    safe = self.gen.sem_safe(self, a, dim)
                    off = int(c) - 1 if float(c).is_integer() else None
                    if off is not None and safe:
                        cn = self.cname(name)
                        return cn if off == 0 else (f"{cn} + {off}" if off > 0 else f"{cn} - {-off}")
            iexpr = self.int_linear(lt, c)
            if iexpr is not None:
                # integer combination of loop counters: index arithmetic stays in integers instead of
                # going through the real type (much cheaper, and exact, on targets without an FPU)
                if self.cfg.bounds_checks:
                    self.gen.need_helper("index_check", RT.INDEX_CHECK)
                    return f"MC_IDX({iexpr}, {dim}, \"{array_name}\")"
                return f"({iexpr}) - 1"
            v = self.val(a)
            if self.cfg.bounds_checks:
                self.gen.need_helper("index_check", RT.INDEX_CHECK)
                return f"MC_IDX({v}, {dim}, \"{array_name}\")"
            return f"({it})({v}) - 1"
        if kind == "range":
            st = a.start
            step = a.step.const if a.step is not None else 1.0
            if a.step is not None and a.step.const is None:
                raise CodegenError("range step must be constant in an index", a.line)
            stepi = int(step)
            kpart = kexpr if stepi == 1 else f"({kexpr}) * {stepi}"
            if st.const is not None:
                base = int(st.const) - 1
                if base == 0:
                    return kpart
                return f"{base} + {kpart}"
            base = self.cidx(st, None, dim, ("scalar", 1), array_name)
            return f"{base} + {kpart}"
        if kind == "vector":
            v = self.val(a, kexpr)
            if a.const is not None:
                return str(int(a.const) - 1)
            if self.cfg.bounds_checks:
                self.gen.need_helper("index_check", RT.INDEX_CHECK)
                return f"MC_IDX({v}, {dim}, \"{array_name}\")"
            return f"({it})({v}) - 1"
        raise CodegenError("unsupported index", a.line)

    def linear_target(self, e: A.Index, base_t: MType, k: str | None) -> str:
        """C linear index of element k of the selection e (on a variable of type base_t)."""
        name = e.base.name
        infos = e.index_info
        args = e.args[:2]
        if len(args) == 1:
            return self.cidx(args[0], k, base_t.numel, infos[0], name)
        nr = infos[0][1]
        if k is None:
            r = self.cidx(args[0], None, base_t.rows, infos[0], name)
            c = self.cidx(args[1], None, base_t.cols, infos[1], name)
        else:
            rk = "0" if nr == 1 else (k if infos[1][1] == 1 else f"({k}) % {nr}")
            ck = "0" if infos[1][1] == 1 else (k if nr == 1 else f"({k}) / {nr}")
            r = self.cidx(args[0], rk, base_t.rows, infos[0], name)
            c = self.cidx(args[1], ck, base_t.cols, infos[1], name)
        return self.combine_rc(r, c, base_t.rows)

    @staticmethod
    def combine_rc(r: str, c: str, rows: int) -> str:
        if c == "0":
            return r
        cpart = c if rows == 1 else (f"({c}) * {rows}" if not re.fullmatch(r"\w+", c) else f"{c} * {rows}")
        if r == "0":
            return cpart
        return f"{r} + {cpart}"

    def val_index(self, e: A.Index, k):
        v = self.fi.vars[e.base.name]
        base_t = v.ty
        name = self.cname(e.base.name)
        if not e.args:
            return self.val(e.base, k)
        if v.const_array is not None and all(a.const is not None for a in e.args) and e.ty.is_scalar:
            pass
        idx = self.linear_target(e, base_t, k)
        if base_t.is_scalar:
            return name
        return f"{name}[{idx}]"

    # ------------------------------------------------------------ calls
    def array_ref(self, e) -> str:
        """Name of a C array holding the full value of e (variable or materialised temporary)."""
        if isinstance(e, A.Id) and not hasattr(e, "call") and e.name in self.fi.vars:
            return self.cname(e.name)
        ca = getattr(e, "const_array", None)
        if ca is not None:
            return self.gen.const_table(self, ca, e.ty)
        return self.materialize(e)

    def call_args(self, e: A.Index, callee: FuncInfo) -> list[str]:
        out = []
        for a, pt in zip(e.args, callee.param_types):
            if pt.is_scalar:
                out.append(self.conv(self.val(a), a.ty.cls, pt.cls))
            else:
                if a.ty.cls != pt.cls:
                    tmp = self.tmp_array(pt, "arg")
                    kk = self.loop_idx()
                    self.emit(f"for ({kk} = 0; {kk} < {pt.numel}; {kk}++) {{")
                    self.emit(f"    {tmp}[{kk}] = {self.conv(self.val(a, kk), a.ty.cls, pt.cls)};")
                    self.emit("}")
                    out.append(tmp)
                else:
                    out.append(self.array_ref(a))
        return out

    def val_user_call(self, e: A.Index, k):
        callee = self.prog.functions[e.callee]
        outs = callee.out_types
        cfun = self.gen.func_c_name(callee)
        if self.gen.returns_scalar(callee) and len(outs) == 1:
            args = self.call_args(e, callee)
            return f"{cfun}({', '.join(args)})"
        name = self.materialize(e)
        return name if e.ty.is_scalar else f"{name}[{k}]"

    def emit_user_call(self, e: A.Index, targets: list):
        """Emit a call statement; targets: list of (c lvalue name or None, MType)."""
        callee = self.prog.functions[e.callee]
        args = self.call_args(e, callee)
        cfun = self.gen.func_c_name(callee)
        outs = callee.out_types
        out_args = []
        for i, ot in enumerate(outs):
            tgt = targets[i] if i < len(targets) else None
            if tgt is None:
                d = self.tmp_scalar(ot, "unused") if ot.is_scalar else self.tmp_array(ot, "unused")
                tgt = d
            out_args.append(tgt)
        if self.gen.returns_scalar(callee):
            self.emit(f"{out_args[0]} = {cfun}({', '.join(args)});")
            return
        call_args = list(args)
        for o, ot in zip(out_args, outs):
            call_args.append(f"&{o}" if ot.is_scalar else o)
        self.emit(f"{cfun}({', '.join(call_args)});")

    # ------------------------------------------------------------ builtins (element-wise)
    def val_builtin(self, e: A.Index, k):
        name = e.base.name
        t = e.ty
        args = e.args
        if name in ("zeros", "ones"):
            return self.lit(0.0 if name == "zeros" else 1.0, t.cls)
        if name in ("true", "false"):
            return "true" if name == "true" else "false"
        if name == "eye":
            one, zero = self.lit(1.0, t.cls), self.lit(0.0, t.cls)
            if k is None:
                return one
            return f"((({k}) % {t.rows}) == (({k}) / {t.rows}) ? {one} : {zero})"
        if name in RT.SAT_NAME or name in ("double", "single", "logical"):
            a = args[0]
            return self.conv(self.val(a, None if a.ty.is_scalar else k), a.ty.cls, name)
        if name in ("sqrt", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan",
                    "sinh", "cosh", "tanh"):
            a = args[0]
            return f"{self.mf(MATH_FUNCS[name], t.cls)}({self.operand(a, k, t.cls)})"
        if name in ("floor", "ceil", "round", "fix", "abs"):
            a = args[0]
            if t.is_int:
                inner = self.val(a, None if a.ty.is_scalar else k)
                if name == "abs":
                    return f"{self.sat(t.cls)}(fabs((double){inner}))"
                return inner
            return f"{self.mf(MATH_FUNCS[name], t.cls)}({self.operand(a, k, t.cls)})"
        if name == "sign":
            a = args[0]
            if t.is_int:
                v = self.val(a, None if a.ty.is_scalar else k)
                return f"(({t.cls and self.ctype(t.cls)})(({v} > 0) - ({v} < 0)))"
            ct = self.ctype(t.cls)
            self.gen.need_helper(f"sign_{ct}", RT.sign_helper(ct))
            return f"mc_sign{'_f' if ct == 'float' else '_d'}({self.operand(a, k, t.cls)})"
        if name in ("isnan", "isinf", "isfinite"):
            a = args[0]
            if a.ty.is_int or a.ty.is_logical:
                return "true" if name == "isfinite" else "false"
            return f"({name}({self.val(a, None if a.ty.is_scalar else k)}) != 0)"
        if name in ("atan2", "hypot", "power"):
            a, b = args
            if t.is_int:
                return f"{self.sat(t.cls)}(pow((double){self.val(a, None if a.ty.is_scalar else k)}, " \
                       f"(double){self.val(b, None if b.ty.is_scalar else k)}))"
            return f"{self.mf(MATH_FUNCS[name], t.cls)}({self.operand(a, k, t.cls)}, {self.operand(b, k, t.cls)})"
        if name in ("mod", "rem"):
            a, b = args
            if t.is_int:
                av = f"(double){self.val(a, None if a.ty.is_scalar else k)}"
                bv = f"(double){self.val(b, None if b.ty.is_scalar else k)}"
                self.gen.need_helper("mod_double", RT.mod_helper("double"))
                fn = "mc_mod_d" if name == "mod" else "fmod"
                if name == "rem":
                    # rem(x, 0) for integers is 0 in MATLAB? MATLAB: rem(int, 0) = 0; fmod gives NaN -> saturates to 0
                    pass
                return f"{self.sat(t.cls)}({fn}({av}, {bv}))"
            ct = self.ctype(t.cls)
            if name == "mod":
                self.gen.need_helper(f"mod_{ct}", RT.mod_helper(ct))
                return f"mc_mod{'_f' if ct == 'float' else '_d'}({self.operand(a, k, t.cls)}, {self.operand(b, k, t.cls)})"
            return f"{self.mf('fmod', t.cls)}({self.operand(a, k, t.cls)}, {self.operand(b, k, t.cls)})"
        if name in ("min", "max") and len(args) == 2:
            a, b = args
            if t.is_int:
                av = self.operand(a, k, t.cls)
                bv = self.operand(b, k, t.cls)
                op = "<" if name == "min" else ">"
                return f"(({av}) {op} ({bv}) ? ({av}) : ({bv}))"
            fn = self.mf("fmin" if name == "min" else "fmax", t.cls)
            return f"{fn}({self.operand(a, k, t.cls)}, {self.operand(b, k, t.cls)})"
        if name in ("fliplr", "flipud", "transpose", "reshape", "repmat"):
            a = args[0]
            at = a.ty
            if k is None:
                return self.val(a, "0" if not at.is_scalar else None)
            if name == "reshape":
                return self.val(a, k)
            src = a if self.is_cheap(a) else None
            R, C = at.rows, at.cols
            if name == "transpose":
                idx = k if at.is_vector else f"({k}) / {C} + (({k}) % {C}) * {R}"
            elif name == "fliplr":
                idx = f"(({k}) % {R}) + ({C - 1} - ({k}) / {R}) * {R}" if R > 1 else f"{C - 1} - ({k})"
            elif name == "flipud":
                idx = f"({R - 1} - ({k}) % {R}) + (({k}) / {R}) * {R}" if C > 1 else f"{R - 1} - ({k})"
            else:  # repmat
                TR = t.rows
                idx = f"((({k}) % {TR}) % {R}) + (((({k}) / {TR}) % {C}) * {R})"
                if at.is_scalar:
                    return self.val(a)
            if src is None:
                nm = self.materialize(a)
                return f"{nm}[{idx}]"
            return self.val(a, idx)
        # everything else is materialised
        name_t = self.materialize(e)
        return name_t if t.is_scalar else f"{name_t}[{k}]"

    # ------------------------------------------------------------ materialisation
    def materialize(self, e, dest: str | None = None) -> str:
        """Compute the full value of e into a temporary (or dest) and return its name."""
        t = e.ty
        if dest is None:
            dest = self.tmp_scalar(t) if t.is_scalar else self.tmp_array(t)
        if isinstance(e, A.Matrix):
            self.emit_concat(e, dest)
            return dest
        if isinstance(e, A.Bin) and getattr(e, "matmul", False):
            self.emit_matmul(e, dest)
            return dest
        if isinstance(e, A.Bin) and getattr(e, "mldivide", False):
            self.emit_mldivide(e, dest)
            return dest
        if isinstance(e, A.Index) and e.kind == "user":
            self.emit_user_call(e, [dest])
            return dest
        if isinstance(e, A.Index) and e.kind == "builtin" and self.emit_builtin_into(e, dest):
            return dest
        # generic element-wise evaluation
        if t.is_scalar:
            self.emit(f"{dest} = {self.val(e)};")
        else:
            kk = self.loop_idx()
            body = self.val(e, kk)
            self.emit(f"for ({kk} = 0; {kk} < {t.numel}; {kk}++) {{")
            self.emit(f"    {dest}[{kk}] = {body};")
            self.emit("}")
        return dest

    def store(self, dest: str, t: MType, idx: str | None) -> str:
        return dest if t.is_scalar else f"{dest}[{idx}]"

    def emit_concat(self, e: A.Matrix, dest: str):
        t = e.ty
        ro = 0
        for row in e.rows:
            co = 0
            h = row[0].ty.rows if row else 0
            for x in row:
                xt = x.ty
                if xt.is_scalar:
                    lin = ro + co * t.rows
                    self.emit(f"{self.store(dest, t, str(lin))} = {self.conv(self.val(x), xt.cls, t.cls)};")
                else:
                    kk = self.loop_idx()
                    src = self.val(x, kk)
                    if xt.cols == 1:
                        tgt = f"{ro + co * t.rows} + {kk}"
                    elif xt.rows == 1:
                        tgt = f"{ro + co * t.rows} + {kk} * {t.rows}" if t.rows > 1 else f"{co} + {kk}"
                    else:
                        tgt = f"{ro + co * t.rows} + ({kk}) % {xt.rows} + (({kk}) / {xt.rows}) * {t.rows}"
                    self.emit(f"for ({kk} = 0; {kk} < {xt.numel}; {kk}++) {{")
                    self.emit(f"    {dest}[{tgt}] = {self.conv(src, xt.cls, t.cls)};")
                    self.emit("}")
                co += xt.cols
            ro += h

    def emit_matmul(self, e: A.Bin, dest: str):
        t = e.ty
        a, b = e.left, e.right
        at, bt = a.ty, b.ty
        an = a if self.is_cheap(a) else None
        bn = b if self.is_cheap(b) else None
        aname = None if an is not None else self.materialize(a)
        bname = None if bn is not None else self.materialize(b)
        M, K, N = at.rows, at.cols, bt.cols
        i, j, p = self.loop_idx(), self.loop_idx(), self.loop_idx()
        acc = self.tmp_scalar(t, "acc")

        def A_(r, c):
            lin = self.combine_rc(r, c, M)
            return self.conv(f"{aname}[{lin}]" if aname else self.val(a, lin), at.cls, t.cls)

        def B_(r, c):
            lin = self.combine_rc(r, c, K)
            return self.conv(f"{bname}[{lin}]" if bname else self.val(b, lin), bt.cls, t.cls)

        self.emit(f"for ({j} = 0; {j} < {N}; {j}++) {{")
        self.emit(f"    for ({i} = 0; {i} < {M}; {i}++) {{")
        self.emit(f"        {acc} = {self.lit(0.0, t.cls)};")
        self.emit(f"        for ({p} = 0; {p} < {K}; {p}++) {{")
        self.emit(f"            {acc} += {A_(i, p)} * {B_(p, j)};")
        self.emit("        }")
        self.emit(f"        {self.store(dest, t, self.combine_rc(i, j, M))} = {acc};")
        self.emit("    }")
        self.emit("}")

    def emit_mldivide(self, e: A.Bin, dest: str):
        t = e.ty
        a, b = e.left, e.right
        n = a.ty.rows
        ct = self.ctype(t.cls)
        self.gen.need_helper(f"solve_{ct}", RT.solve_helper(ct))
        amat = self.tmp_array(MType(t.cls, n, n), "lu")
        kk = self.loop_idx()
        self.emit(f"for ({kk} = 0; {kk} < {n * n}; {kk}++) {{")
        self.emit(f"    {amat}[{kk}] = {self.operand(a, kk, t.cls)};")
        self.emit("}")
        bdest = dest if not t.is_scalar else self.tmp_array(MType(t.cls, 1, 1), "rhs")
        self.emit(f"for ({kk} = 0; {kk} < {b.ty.numel}; {kk}++) {{")
        self.emit(f"    {bdest}[{kk}] = {self.operand(b, kk, t.cls)};")
        self.emit("}")
        self.emit(f"mc_solve{'_f' if ct == 'float' else '_d'}({amat}, {bdest}, {n}, {b.ty.cols});")
        if t.is_scalar:
            self.emit(f"{dest} = {bdest}[0];")

    def reduce_loops(self, e, dest, init, step_fn, finish_fn=None, out_cls=None, after=None):
        """Reduction of e.args[0] along e.reduce_dim. step_fn(acc, value, r) -> list of C statements."""
        x = e.args[0]
        xt = x.ty
        t = e.ty
        dim = e.reduce_dim
        sname = None if self.is_cheap(x) else self.materialize(x)

        def elem(lin):
            return f"{sname}[{lin}]" if sname else self.val(x, lin)

        n_out = t.numel
        n_red = (xt.rows if dim == 1 else xt.cols) if dim in (1, 2) else 1
        o = self.loop_idx() if n_out > 1 else None
        r = self.loop_idx()
        oo = o or "0"
        if dim == 1:
            lin = self.combine_rc(r, oo, xt.rows)
        elif dim == 2:
            lin = self.combine_rc(oo, r, xt.rows)
        else:
            lin = oo
        acc = self.tmp_scalar(MType(out_cls or t.cls, 1, 1), "acc")
        if o:
            self.emit(f"for ({o} = 0; {o} < {n_out}; {o}++) {{")
            self.indent += 1
        self.emit(f"{acc} = {init};")
        self.emit(f"for ({r} = 0; {r} < {n_red}; {r}++) {{")
        for st in step_fn(acc, elem(lin), r):
            self.emit("    " + st)
        self.emit("}")
        final = finish_fn(acc, n_red) if finish_fn else acc
        self.emit(f"{self.store(dest, t, oo)} = {final};")
        if after:
            after(oo)
        if o:
            self.indent -= 1
            self.emit("}")

    @staticmethod
    def simplify(expr: str) -> str:
        expr = re.sub(r"\(0\) \* \d+", "0", expr)
        expr = re.sub(r"\b0 \* \d+", "0", expr)
        expr = re.sub(r"^0 \+ ", "", expr)
        expr = re.sub(r" \+ 0$", "", expr)
        return expr

    def emit_builtin_into(self, e: A.Index, dest: str) -> bool:
        name = e.base.name
        t = e.ty
        args = e.args
        ct = self.ctype(t.cls)
        if name in ("sum", "prod", "mean"):
            x = args[0]
            acc_cls = "double" if t.is_int or t.is_logical else t.cls
            if x.ty.is_int and name == "mean":
                acc_cls = "double"
            zero = self.lit(0.0 if name != "prod" else 1.0, acc_cls)
            op = "+=" if name != "prod" else "*="
            xc = x.ty.cls

            def step(acc, v, r):
                return [f"{acc} {op} {self.conv(v, xc, acc_cls)};"]

            def fin(acc, n):
                if name == "mean":
                    val = f"{acc} / {self.lit(float(n), acc_cls)}"
                    return self.conv(val, acc_cls, t.cls)
                return self.conv(acc, acc_cls, t.cls)

            self.reduce_loops(e, dest, zero, step, fin, out_cls=acc_cls)
            return True
        if name in ("any", "all"):
            x = args[0]

            def step(acc, v, r):
                if name == "any":
                    cond = f"({v}) != 0" if not x.ty.is_float else f"({v}) != 0 && !isnan({v})"
                    return [f"if ({cond}) {{", f"    {acc} = true;", "}"]
                return [f"if (({v}) == 0) {{", f"    {acc} = false;", "}"]

            self.reduce_loops(e, dest, "false" if name == "any" else "true", step, out_cls="logical")
            return True
        if name in ("min", "max") and len(args) != 2:
            x = args[0]
            better = "<" if name == "min" else ">"
            is_f = x.ty.is_float
            idx_dest = getattr(e, "index_dest", None)
            xc = x.ty.cls
            cls = t.cls
            pos = None
            if idx_dest:
                pos = self.fresh("pos")
                self.declare(pos, "int32_t", None, "0", "", "temp")

            def step(acc, v, r):
                vv = self.conv(v, xc, cls)
                if is_f:
                    # NaN never wins; the first non-NaN value replaces a leading NaN (MATLAB omitnan default)
                    cond = f"{vv} {better} {acc} || (isnan({acc}) && !isnan({vv}))"
                else:
                    cond = f"{vv} {better} {acc}"
                out = [f"if ({r} == 0 || {cond}) {{", f"    {acc} = {vv};"]
                if pos:
                    out.append(f"    {pos} = {r};")
                out.append("}")
                return out

            def after(oo):
                if pos:
                    it = MType("double", t.rows, t.cols)
                    self.emit(f"{self.store(idx_dest, it, oo)} = ({self.ctype('double')})({pos} + 1);")

            self.reduce_loops(e, dest, self.lit(0.0, cls), step, None, out_cls=cls, after=after)
            return True
        if name in ("cumsum", "cumprod"):
            x = args[0]
            kk = self.loop_idx()
            acc_cls = "double" if t.is_int else t.cls
            acc = self.tmp_scalar(MType(acc_cls, 1, 1), "acc")
            op = "+=" if name == "cumsum" else "*="
            self.emit(f"{acc} = {self.lit(0.0 if name == 'cumsum' else 1.0, acc_cls)};")
            self.emit(f"for ({kk} = 0; {kk} < {t.numel}; {kk}++) {{")
            self.emit(f"    {acc} {op} {self.conv(self.val(x, kk), x.ty.cls, acc_cls)};")
            self.emit(f"    {dest}[{kk}] = {self.conv(acc, acc_cls, t.cls)};")
            self.emit("}")
            return True
        if name == "diff":
            x = args[0]
            kk = self.loop_idx()
            src = x if self.is_cheap(x) else None
            sname = None if src else self.materialize(x)

            def el(i):
                return f"{sname}[{i}]" if sname else self.val(x, i)

            self.emit(f"for ({kk} = 0; {kk} < {t.numel}; {kk}++) {{")
            if t.is_int:
                self.emit(f"    {dest}[{kk}] = {self.sat(t.cls)}((double){el(f'{kk} + 1')} - (double){el(kk)});")
            else:
                self.emit(f"    {dest}[{kk}] = {self.conv(el(f'{kk} + 1'), x.ty.cls, t.cls)} - "
                          f"{self.conv(el(kk), x.ty.cls, t.cls)};")
            self.emit("}")
            return True
        if name == "dot":
            a, b = args
            kk = self.loop_idx()
            self.emit(f"{dest} = {self.lit(0.0, t.cls)};")
            self.emit(f"for ({kk} = 0; {kk} < {a.ty.numel}; {kk}++) {{")
            self.emit(f"    {dest} += {self.operand(a, kk, t.cls)} * {self.operand(b, kk, t.cls)};")
            self.emit("}")
            return True
        if name == "norm":
            x = args[0]
            p = e.norm_p
            kk = self.loop_idx()
            v = self.operand(x, kk, t.cls)
            fabs = self.mf("fabs", t.cls)
            if p in (2.0, "fro"):
                # scaled sum of squares avoids overflow/underflow, like LAPACK's dnrm2
                scale = self.tmp_scalar(t, "scale")
                ssq = self.tmp_scalar(t, "ssq")
                av = self.tmp_scalar(t, "absx")
                self.emit(f"{scale} = {self.lit(0.0, t.cls)};")
                self.emit(f"{ssq} = {self.lit(1.0, t.cls)};")
                self.emit(f"for ({kk} = 0; {kk} < {x.ty.numel}; {kk}++) {{")
                self.emit(f"    {av} = {fabs}({v});")
                self.emit(f"    if ({av} != 0) {{")
                self.emit(f"        if ({scale} < {av}) {{")
                self.emit(f"            {ssq} = {self.lit(1.0, t.cls)} + {ssq} * ({scale} / {av}) * ({scale} / {av});")
                self.emit(f"            {scale} = {av};")
                self.emit("        } else {")
                self.emit(f"            {ssq} += ({av} / {scale}) * ({av} / {scale});")
                self.emit("        }")
                self.emit(f"    }} else if (isnan({av})) {{")
                self.emit(f"        {scale} = {av};")
                self.emit("    }")
                self.emit("}")
                self.emit(f"{dest} = {scale} * {self.mf('sqrt', t.cls)}({ssq});")
            elif p == 1.0:
                self.emit(f"{dest} = {self.lit(0.0, t.cls)};")
                self.emit(f"for ({kk} = 0; {kk} < {x.ty.numel}; {kk}++) {{")
                self.emit(f"    {dest} += {fabs}({v});")
                self.emit("}")
            else:
                self.emit(f"{dest} = {self.lit(0.0, t.cls)};")
                self.emit(f"for ({kk} = 0; {kk} < {x.ty.numel}; {kk}++) {{")
                self.emit(f"    {dest} = {self.mf('fmax', t.cls)}({dest}, {fabs}({v}));")
                self.emit("}")
            return True
        if name == "linspace":
            a, b = args[0], args[1]
            n = t.numel
            kk = self.loop_idx()
            av = self.tmp_scalar(MType(t.cls), "lo")
            bv = self.tmp_scalar(MType(t.cls), "hi")
            self.emit(f"{av} = {self.operand(a, None, t.cls)};")
            self.emit(f"{bv} = {self.operand(b, None, t.cls)};")
            if n == 1:
                self.emit(f"{dest}[0] = {bv};")
                return True
            self.emit(f"for ({kk} = 0; {kk} < {n}; {kk}++) {{")
            self.emit(f"    {dest}[{kk}] = {av} + ({ct}){kk} * ({bv} - {av}) / {self.lit(float(n - 1), t.cls)};")
            self.emit("}")
            self.emit(f"{dest}[{n - 1}] = {bv};")
            return True
        if name == "filter":
            bco, aco, x = args
            nb, na, nx = bco.ty.numel, aco.ty.numel, x.ty.numel
            nz = max(nb, na) - 1
            bname = self.array_ref(bco) if not bco.ty.is_scalar else None
            aname = self.array_ref(aco) if not aco.ty.is_scalar else None
            xname = self.array_ref(x) if not x.ty.is_scalar else None
            cls = t.cls
            bb = (lambda i: self.conv(f"{bname}[{i}]", bco.ty.cls, cls)) if bname else \
                (lambda i: self.operand(bco, None, cls))
            aa = (lambda i: self.conv(f"{aname}[{i}]", aco.ty.cls, cls)) if aname else \
                (lambda i: self.operand(aco, None, cls))
            xx = (lambda i: self.conv(f"{xname}[{i}]", x.ty.cls, cls)) if xname else \
                (lambda i: self.operand(x, None, cls))
            a0 = self.tmp_scalar(MType(cls), "a0")
            xi = self.tmp_scalar(MType(cls), "xn")
            n, j = self.loop_idx(), self.loop_idx()
            self.emit(f"/* filter(): direct form II transposed, zero initial state, normalised by a(1) */")
            self.emit(f"{a0} = {aa('0')};")
            if nz == 0:
                self.emit(f"for ({n} = 0; {n} < {nx}; {n}++) {{")
                self.emit(f"    {dest}[{n}] = ({bb('0')} / {a0}) * {xx(n)};")
                self.emit("}")
                return True
            z = self.tmp_array(MType(cls, 1, nz + 1), "z")
            self.emit(f"for ({j} = 0; {j} <= {nz}; {j}++) {{")
            self.emit(f"    {z}[{j}] = {self.lit(0.0, cls)};")
            self.emit("}")
            self.emit(f"for ({n} = 0; {n} < {nx}; {n}++) {{")
            self.emit(f"    {xi} = {xx(n)};")
            self.emit(f"    {dest}[{n}] = {z}[0] + ({bb('0')} / {a0}) * {xi};")
            self.emit(f"    for ({j} = 1; {j} <= {nz}; {j}++) {{")
            bterm = f"({j} < {nb} ? ({bb(j)} / {a0}) * {xi} : {self.lit(0.0, cls)})"
            aterm = f"({j} < {na} ? ({aa(j)} / {a0}) * {dest}[{n}] : {self.lit(0.0, cls)})"
            self.emit(f"        {z}[{j} - 1] = {z}[{j}] + {bterm} - {aterm};")
            self.emit("    }")
            self.emit("}")
            return True
        if name == "conv":
            u, v = args
            m, nv = u.ty.numel, v.ty.numel
            cls = t.cls
            kk, j = self.loop_idx(), self.loop_idx()
            acc = self.tmp_scalar(MType(cls), "acc")
            un = self.array_ref(u) if not u.ty.is_scalar else None
            vn = self.array_ref(v) if not v.ty.is_scalar else None
            uu = (lambda i: self.conv(f"{un}[{i}]", u.ty.cls, cls)) if un else (lambda i: self.operand(u, None, cls))
            vv = (lambda i: self.conv(f"{vn}[{i}]", v.ty.cls, cls)) if vn else (lambda i: self.operand(v, None, cls))
            self.emit(f"for ({kk} = 0; {kk} < {m + nv - 1}; {kk}++) {{")
            self.emit(f"    {acc} = {self.lit(0.0, cls)};")
            self.emit(f"    for ({j} = ({kk} >= {nv - 1} ? {kk} - {nv - 1} : 0); {j} <= ({kk} < {m - 1} ? {kk} : {m - 1}); {j}++) {{")
            self.emit(f"        {acc} += {uu(j)} * {vv(f'{kk} - {j}')};")
            self.emit("    }")
            self.emit(f"    {dest}[{kk}] = {acc};")
            self.emit("}")
            return True
        return False

    # ------------------------------------------------------------ aliasing
    def reads_nonlocal(self, e, var: str) -> bool:
        """True if evaluating e element-by-element may read element j != k of var."""
        if isinstance(e, A.Id):
            if hasattr(e, "call"):
                return self.reads_nonlocal(e.call, var)
            return False
        if e.ty is not None and e.ty.is_scalar:
            # a scalar read such as y(3) inside "y = y - y(3)" would see a partially updated y
            return self.mentions(e, var)
        if isinstance(e, A.Bin):
            if getattr(e, "matmul", False) or getattr(e, "mldivide", False):
                return self.mentions(e, var)
            return self.reads_nonlocal(e.left, var) or self.reads_nonlocal(e.right, var)
        if isinstance(e, A.Un):
            return self.reads_nonlocal(e.operand, var)
        if isinstance(e, A.Postfix):
            if e.operand.ty.is_vector:
                return self.reads_nonlocal(e.operand, var)
            return self.mentions(e, var)
        if isinstance(e, A.Index):
            if e.kind == "builtin" and e.base.name in ("abs", "sqrt", "exp", "log", "log2", "log10", "sin", "cos",
                                                       "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh",
                                                       "floor", "ceil", "round", "fix", "sign", "isnan", "isinf",
                                                       "isfinite", "double", "single", "logical", "atan2", "hypot",
                                                       "mod", "rem", "power", "reshape") \
                    or (e.kind == "builtin" and e.base.name in RT.SAT_NAME) \
                    or (e.kind == "builtin" and e.base.name in ("min", "max") and len(e.args) == 2):
                return any(self.reads_nonlocal(a, var) for a in e.args)
            return self.mentions(e, var)
        return self.mentions(e, var)

    @staticmethod
    def mentions(e, var):
        return any(isinstance(n, A.Id) and n.name == var for n in A.walk(e))

    # ------------------------------------------------------------ statements
    def block(self, stmts):
        for s in stmts:
            self.stmt(s)

    def stmt(self, s):
        self.mline = s.line
        if getattr(s, "removed", False):
            self.trace_comment(s.line)
            self.emit(f"/* removed: non-deployable call ({s.expr.base.name if isinstance(s.expr, A.Index) else s.expr.name}) */")
            return
        if getattr(s, "discard", False):
            return
        if isinstance(s, A.Assign):
            self.trace_comment(s.line)
            return self.assign(s)
        if isinstance(s, A.ExprStmt):
            self.trace_comment(s.line)
            e = s.expr
            if isinstance(e, A.Index) and e.kind == "user":
                self.emit_user_call(e, [])
            return
        if isinstance(s, A.If):
            return self.if_stmt(s)
        if isinstance(s, A.For):
            return self.for_stmt(s)
        if isinstance(s, A.While):
            self.trace_comment(s.line)
            mark = len(self.lines)
            cond = self.val(s.cond)
            if len(self.lines) == mark:
                self.emit(f"while ({self.truthy(cond, s.cond.ty)}) {{")
                self.indent += 1
            else:
                pre = self.lines[mark:]
                del self.lines[mark:]
                self.emit("for (;;) {")
                self.indent += 1
                for text, ml in pre:
                    self.lines.append(("    " + text, ml))
                self.emit(f"if (!({self.truthy(cond, s.cond.ty)})) {{")
                self.emit("    break;")
                self.emit("}")
            self.block(s.body)
            self.indent -= 1
            self.emit("}")
            return
        if isinstance(s, A.Switch):
            self.trace_comment(s.line)
            subj = s.subject
            sv = self.val(subj) if self.is_cheap(subj) else self.materialize(subj)
            first = True
            for val, body in s.cases:
                vals = [x for row in val.rows for x in row] if isinstance(val, A.Matrix) and val.brace else [val]
                conds = " || ".join(f"{sv} == {self.conv(self.val(x), x.ty.cls, subj.ty.cls)}" for x in vals)
                self.emit(f"{'if' if first else '} else if'} ({conds}) {{")
                first = False
                self.indent += 1
                self.block(body)
                self.indent -= 1
            if s.otherwise:
                if first:
                    self.block(s.otherwise)
                    return
                self.emit("} else {")
                self.indent += 1
                self.block(s.otherwise)
                self.indent -= 1
            if not first:
                self.emit("}")
            return
        if isinstance(s, A.Break):
            self.emit("break;")
            return
        if isinstance(s, A.Continue):
            self.emit("continue;")
            return
        if isinstance(s, A.Return):
            self.trace_comment(s.line)
            self.emit_epilogue()
            return
        raise CodegenError(f"cannot generate statement {type(s).__name__}", s.line)

    def truthy(self, cexpr: str, t: MType) -> str:
        return cexpr

    def if_stmt(self, s: A.If):
        self.trace_comment(s.line)
        closers = 0
        for i, (cond, body) in enumerate(s.clauses):
            self.mline = cond.line
            mark = len(self.lines)
            c = self.val(cond)
            pre = self.lines[mark:]
            del self.lines[mark:]
            if i == 0:
                self.lines.extend(pre)
                self.emit(f"if ({c}) {{")
            elif pre:
                # condition needs statements of its own: they must not run unless earlier branches fail
                self.emit("} else {")
                self.indent += 1
                closers += 1
                for text, ml in pre:
                    self.lines.append(("    " + text, ml))
                self.emit(f"if ({c}) {{")
            else:
                self.emit(f"}} else if ({c}) {{")
            self.indent += 1
            self.block(body)
            self.indent -= 1
        if s.orelse:
            self.emit("} else {")
            self.indent += 1
            self.block(s.orelse)
            self.indent -= 1
        self.emit("}")
        for _ in range(closers):
            self.indent -= 1
            self.emit("}")

    def for_stmt(self, s: A.For):
        self.trace_comment(s.line)
        it = s.iter
        v = self.cname(s.var)
        if isinstance(it, A.Range) and getattr(s, "int_loop", False):
            st = int(it.start.const)
            step = int(it.step.const) if it.step is not None else 1
            stop = it.stop
            if stop.const is not None:
                bound = str(int(math.floor(stop.const)) if step > 0 else int(math.ceil(stop.const))) \
                    if math.isfinite(stop.const) else None
                if bound is None:
                    raise CodegenError("loop bound is not finite", s.line)
            else:
                assigned = {n.name for n in A.walk(s.body) if isinstance(n, A.Id)}
                bv = self.val(stop)
                if self.is_cheap(stop) and not (isinstance(stop, A.Id) and stop.name in assigned):
                    bound = bv
                else:
                    bound = self.tmp_scalar(MType("double"), f"{v}_end")
                    self.emit(f"{bound} = {bv};")
            cmp = "<=" if step > 0 else ">="
            inc = f"{v}++" if step == 1 else (f"{v}--" if step == -1 else f"{v} += {step}")
            self.emit(f"for ({v} = {st}; {v} {cmp} {bound}; {inc}) {{")
            self.gen.decisions_add(self, s.line, "loop",
                                   f"for-loop over '{s.var}' emitted with an integer counter "
                                   f"({self.cfg.index_type}); its value is only used inside the loop.")
        elif isinstance(it, A.Range):
            n = self.tmp_scalar(MType("int32"), f"{v}_n")
            kk = self.loop_idx()
            st = self.tmp_scalar(MType("double"), f"{v}_start")
            self.emit(f"{st} = {self.val(it.start)};")
            if it.step is not None:
                sp = self.tmp_scalar(MType("double"), f"{v}_step")
                self.emit(f"{sp} = {self.val(it.step)};")
            else:
                sp = None
            self.gen.need_helper("colon", RT.COLON_COUNT)
            self.emit(f"{n} = mc_colon_count({st}, {sp or '1.0'}, {self.val(it.stop)});")
            self.emit(f"for ({kk} = 0; {kk} < {n}; {kk}++) {{")
            rt = self.ctype("double")
            self.emit(f"    {v} = {st} + ({rt}){kk}{f' * {sp}' if sp else ''};")
        else:
            arr = self.array_ref(it)
            kk = self.loop_idx()
            self.emit(f"for ({kk} = 0; {kk} < {it.ty.numel}; {kk}++) {{")
            self.emit(f"    {v} = {arr}[{kk}];")
        self.indent += 1
        self.block(s.body)
        self.indent -= 1
        self.emit("}")

    def assign(self, s: A.Assign):
        fi = self.fi
        if len(s.targets) > 1:
            return self.multi_assign(s)
        tgt = s.targets[0]
        rhs = s.value
        if isinstance(tgt, A.Id):
            v = fi.vars[tgt.name]
            if v.const_array is not None:
                return  # emitted as a static const table
            if getattr(v, "const_decl", False):
                return  # emitted as a const declaration
            name = self.cname(tgt.name)
            t = v.ty
            if t.is_scalar:
                if isinstance(rhs, A.Index) and rhs.kind == "user" and not self.gen.returns_scalar(
                        self.prog.functions[rhs.callee]):
                    self.emit_user_call(rhs, [name])
                    return
                self.emit(f"{name} = {self.conv(self.val(rhs), rhs.ty.cls, t.cls)};")
                return
            # array assignment
            if isinstance(rhs, A.Id) and not hasattr(rhs, "call") and rhs.name == tgt.name:
                return
            alias = self.reads_nonlocal(rhs, tgt.name)
            direct = (isinstance(rhs, A.Matrix) or (isinstance(rhs, A.Bin) and (getattr(rhs, "matmul", False) or
                                                                                getattr(rhs, "mldivide", False)))
                      or (isinstance(rhs, A.Index) and rhs.kind in ("user", "builtin") and rhs.ty.cls == t.cls))
            if direct and not alias and not (isinstance(rhs, A.Index) and rhs.kind == "builtin" and
                                             rhs.base.name not in ("sum", "prod", "mean", "any", "all", "min", "max",
                                                                   "cumsum", "cumprod", "diff", "linspace",
                                                                   "filter", "conv")):
                if isinstance(rhs, A.Index) and rhs.kind == "user":
                    self.emit_user_call(rhs, [name])
                else:
                    self.materialize(rhs, dest=name)
                return
            src = rhs
            if alias:
                tmp = self.materialize(rhs)
                kk = self.loop_idx()
                self.emit(f"for ({kk} = 0; {kk} < {t.numel}; {kk}++) {{")
                self.emit(f"    {name}[{kk}] = {self.conv(f'{tmp}[{kk}]', rhs.ty.cls, t.cls)};")
                self.emit("}")
                return
            kk = self.loop_idx()
            body = self.conv(self.val(src, kk), src.ty.cls, t.cls)
            self.emit(f"for ({kk} = 0; {kk} < {t.numel}; {kk}++) {{")
            self.emit(f"    {name}[{kk}] = {body};")
            self.emit("}")
            return
        # indexed assignment
        vname = tgt.base.name
        v = fi.vars[vname]
        name = self.cname(vname)
        sel = tgt.ty
        if v.ty.is_scalar:
            self.emit(f"{name} = {self.conv(self.val(rhs), rhs.ty.cls, v.ty.cls)};")
            return
        if sel.is_scalar:
            idx = self.linear_target(tgt, v.ty, None)
            value = self.conv(self.val(rhs), rhs.ty.cls, v.ty.cls)
            self.emit(f"{name}[{idx}] = {value};")
            return
        alias = self.mentions(rhs, vname) and not rhs.ty.is_scalar
        if rhs.ty.is_scalar:
            rv = self.val(rhs)
            if not self.is_cheap(rhs):
                tmp = self.tmp_scalar(rhs.ty)
                self.emit(f"{tmp} = {rv};")
                rv = tmp
            src_at = lambda kk: rv
        elif alias or not self.elementwise_ok(rhs):
            tmp = self.materialize(rhs)
            src_at = lambda kk: f"{tmp}[{kk}]"
        else:
            src_at = lambda kk: self.val(rhs, kk)
        kk = self.loop_idx()
        idx = self.linear_target(tgt, v.ty, kk)
        body = self.conv(src_at(kk), rhs.ty.cls, v.ty.cls)
        self.emit(f"for ({kk} = 0; {kk} < {sel.numel}; {kk}++) {{")
        self.emit(f"    {name}[{idx}] = {body};")
        self.emit("}")

    def elementwise_ok(self, e) -> bool:
        return True

    def multi_assign(self, s: A.Assign):
        rhs = s.value
        targets = []
        for t in s.targets:
            if isinstance(t, A.Id) and t.name != "~":
                targets.append(self.cname(t.name))
            else:
                targets.append(None)
        if rhs.kind == "user":
            callee = self.prog.functions[rhs.callee]
            arg_names = {n.name for a in rhs.args for n in A.walk(a) if isinstance(n, A.Id)}
            fixed = []
            copies = []
            for tg, mt, ot in zip(targets, s.targets, callee.out_types):
                if tg is not None and not ot.is_scalar and mt.name in arg_names:
                    tmp = self.tmp_array(ot, "out")
                    copies.append((tg, tmp, ot))
                    fixed.append(tmp)
                else:
                    fixed.append(tg)
            self.emit_user_call(rhs, fixed)
            for tg, tmp, ot in copies:
                kk = self.loop_idx()
                self.emit(f"for ({kk} = 0; {kk} < {ot.numel}; {kk}++) {{")
                self.emit(f"    {tg}[{kk}] = {tmp}[{kk}];")
                self.emit("}")
            return
        name = rhs.base.name
        if name == "size":
            for tg, c in zip(targets, rhs.const_outputs):
                if tg:
                    self.emit(f"{tg} = {self.lit(c, 'double')};")
            return
        if name in ("min", "max"):
            outs = rhs.out_types
            dest = targets[0] or (self.tmp_scalar(outs[0]) if outs[0].is_scalar else self.tmp_array(outs[0]))
            rhs.index_dest = targets[1] if len(targets) > 1 and targets[1] else \
                (self.tmp_scalar(outs[1]) if outs[1].is_scalar else self.tmp_array(outs[1]))
            self.emit_builtin_into(rhs, dest)
            return
        raise CodegenError(f"multiple outputs from '{name}' are not supported", s.line)

    # ------------------------------------------------------------ function assembly
    def emit_epilogue(self):
        for local, ptr in self.scalar_out_ptrs:
            self.emit(f"*{ptr} = {local};")
        if self.ret_var:
            self.emit(f"return {self.ret_var};")
        else:
            self.emit("return;")

    def generate(self) -> dict:
        fi = self.fi
        fn = fi.ast
        cfg = self.cfg
        cfun = self.gen.func_c_name(fi)
        params = []
        prologue = []
        returns_scalar = self.gen.returns_scalar(fi)
        out_set = set(fn.outputs)
        # register all names first so temporaries never collide with variables
        for nm in fi.vars:
            self.cname(nm)
        for p, t in zip(fn.params, fi.param_types):
            v = fi.vars[p]
            ct = self.ctype(t.cls)
            name = self.cname(p)
            if t.is_scalar:
                if p in out_set:
                    params.append(f"{ct} {name}")
                else:
                    params.append(f"{ct} {name}")
                continue
            if p in out_set or v.modified:
                pin = f"{name}_in"
                self.used_c_names.add(pin)
                params.append(f"const {ct} {pin}[{t.numel}]")
                if p not in out_set:
                    self.declare(name, ct, t.numel, None, f"{t.shape_str()} local copy (input is modified)",
                                 "local")
                    self.gen.decisions_add(self, fn.line, "copy",
                                           f"input '{p}' is modified inside '{fn.name}'; MATLAB passes by value, so "
                                           f"a local copy of {t.numel * self.gen.sizeof(t.cls)} bytes is made.")
                kk = self.loop_idx()
                prologue.append(f"for ({kk} = 0; {kk} < {t.numel}; {kk}++) {{")
                prologue.append(f"    {name}[{kk}] = {pin}[{kk}];")
                prologue.append("}")
            else:
                params.append(f"const {ct} {name}[{t.numel}]")
        for i, (o, t) in enumerate(zip(fn.outputs, fi.out_types)):
            ct = self.ctype(t.cls)
            name = self.cname(o)
            if returns_scalar and i == 0:
                self.ret_ctype = ct
                self.ret_var = name
                if o not in fn.params:
                    self.declare(name, ct, None, self.lit(0.0, t.cls), "returned output", "local")
                continue
            if t.is_scalar:
                ptr = f"{name}_out"
                self.used_c_names.add(ptr)
                params.append(f"{ct} *{ptr}")
                if o not in fn.params:
                    self.declare(name, ct, None, self.lit(0.0, t.cls), "scalar output", "local")
                self.scalar_out_ptrs.append((name, ptr))
            else:
                params.append(f"{ct} {name}[{t.numel}]")
        if self.gen.returns_scalar(fi) is False and not fi.out_types:
            pass
        # locals
        for nm, v in fi.vars.items():
            if nm in fn.params or nm in out_set or v.ty is None:
                continue
            name = self.cname(nm)
            t = v.ty
            ct = self.ctype(t.cls)
            if v.const_array is not None:
                vals = ", ".join(self.lit(x, t.cls) for x in v.const_array)
                self.declare(name, f"static const {ct}", t.numel, "{" + vals + "}",
                             f"{t.shape_str()} constant table", "const")
                self.gen.decisions_add(self, v.first_line, "rom",
                                       f"'{nm}' is a constant {t.shape_str()} table; emitted as static const so "
                                       "it can be placed in read-only memory.")
                continue
            if nm in self.loop_vars_int:
                self.declare(name, cfg.index_type, None, None, "loop counter", "local")
                continue
            cnode = getattr(v, "const_node", None)
            if v.const is not None and t.is_scalar and cnode is not None and self.foldable(cnode, ids=True):
                v.const_decl = True
                self.declare(name, f"const {ct}", None, self.lit(v.const, t.cls), "constant", "local")
                continue
            if t.is_scalar:
                self.declare(name, ct, None, self.lit(0.0, t.cls), "", "local")
            else:
                self.declare(name, ct, t.numel, None, t.shape_str(), "local")
        self.indent = 1
        self.block(fn.body)
        body_lines = self.lines
        # epilogue
        self.lines = []
        self.mline = fi.ast.end_line or fn.line
        if self.scalar_out_ptrs or self.ret_var:
            self.emit_epilogue() if (self.ret_var or self.scalar_out_ptrs) else None
        epilogue = self.lines
        if epilogue and epilogue[-1][0].strip() == "return;":
            epilogue = epilogue[:-1]
        # declarations (named constants that ended up only in sizes are dropped)
        used_text = "\n".join(t for t, _ in body_lines + epilogue) + "\n".join(prologue)
        for name in [n for n, d in self.decls.items() if d[0].startswith("const ") and d[4] == "local"]:
            if not re.search(rf"\b{re.escape(name)}\b", re.sub(r"/\*.*?\*/", "", used_text)):
                del self.decls[name]
        decl_lines = []
        for name, (ct, length, init, comment, kind) in self.decls.items():
            storage = ""
            if length is not None and kind in ("local", "temp") and cfg.local_arrays == "static":
                storage = "static "
            if length is not None:
                d = f"{storage}{ct} {name}[{length}]"
            else:
                d = f"{ct} {name}"
            if init is not None and (length is None or ct.startswith("static const")):
                d += f" = {init}"
            d += ";"
            if comment:
                d += f"  /* {comment} */"
            decl_lines.append(("    " + d, fn.line))
        ret = self.ret_ctype if self.ret_var else "void"
        storage = "" if (fi.is_entry or fn.is_primary) else "static "
        sig = f"{ret} {cfun}({', '.join(params) if params else 'void'})"
        doc = self.gen.func_doc(fi, params)
        out = []
        for d in doc:
            out.append((d, fn.line))
        out.append((f"{storage}{sig}", fn.line))
        out.append(("{", fn.line))
        out.extend(decl_lines)
        if decl_lines:
            out.append(("", fn.line))
        out.extend(("    " + p, fn.line) for p in prologue)
        out.extend(body_lines)
        out.extend(epilogue)
        out.append(("}", fi.ast.end_line or fn.line))
        mem = {"function": fn.name, "stack_bytes": 0, "static_bytes": 0, "rom_bytes": 0, "temp_bytes": 0,
               "param_array_bytes": 0, "local_arrays": []}
        for name, (ct, length, init, comment, kind) in self.decls.items():
            size = self.gen.sizeof_c(ct.replace("static const ", "")) * (length or 1)
            if kind == "const":
                mem["rom_bytes"] += size
            elif length is not None and cfg.local_arrays == "static" and kind in ("local", "temp"):
                mem["static_bytes"] += size
            else:
                mem["stack_bytes"] += size
            if kind == "temp" and length:
                mem["temp_bytes"] += size
            if length:
                mem["local_arrays"].append({"name": name, "ctype": ct, "elements": length, "bytes": size,
                                            "kind": kind})
        for p, t in list(zip(fn.params, fi.param_types)) + list(zip(fn.outputs, fi.out_types)):
            if not t.is_scalar:
                mem["param_array_bytes"] += t.numel * self.gen.sizeof(t.cls)
        return {"lines": out, "signature": sig, "storage": storage, "memory": mem, "c_name": cfun,
                "prototype": f"{storage}{sig};"}


class CEmitter:
    def __init__(self, prog: Program, cfg: CodegenConfig, sources: dict[str, str]):
        self.prog = prog
        self.cfg = cfg
        self.sources = sources
        self.helpers: dict[str, str] = {}
        self.decisions: list = []
        self.function_c_names = set()
        self._const_tables: dict = {}
        for fi in prog.functions.values():
            self.function_c_names.add(self.func_c_name(fi))

    def ctype(self, cls: str) -> str:
        if cls == "double":
            return self.cfg.real_type
        if cls == "single":
            return "float"
        if cls == "logical":
            return "bool"
        return RT.INT_CTYPE[cls]

    def sizeof(self, cls: str) -> int:
        return self.sizeof_c(self.ctype(cls))

    @staticmethod
    def sizeof_c(ct: str) -> int:
        return {"double": 8, "float": 4, "bool": 1, "int8_t": 1, "uint8_t": 1, "int16_t": 2, "uint16_t": 2,
                "int32_t": 4, "uint32_t": 4, "int": 4}.get(ct.strip(), 8)

    def func_c_name(self, fi: FuncInfo) -> str:
        base = fi.name
        if base in C_RESERVED:
            base += "_"
        if fi.ast.is_primary and self.cfg.function_prefix:
            return self.cfg.function_prefix + base
        return base

    def returns_scalar(self, fi: FuncInfo) -> bool:
        return len(fi.out_types) == 1 and fi.out_types[0] is not None and fi.out_types[0].is_scalar

    def need_helper(self, key: str, text: str):
        self.helpers.setdefault(key, text)

    def sem_safe(self, fe: FuncEmitter, a, dim) -> bool:
        return not any(h["kind"] == "index" and h["line"] == a.line and h["function"] == fe.fi.name
                       for h in fe.fi.hazards)

    def const_table(self, fe: FuncEmitter, values: list, t: MType) -> str:
        key = (fe.fi.name, tuple(values), t.cls)
        if key in self._const_tables:
            return self._const_tables[key]
        name = fe.fresh("c")
        vals = ", ".join(fe.lit(x, t.cls) for x in values)
        fe.declare(name, f"static const {self.ctype(t.cls)}", len(values), "{" + vals + "}",
                   f"{t.shape_str()} constant", "const")
        self._const_tables[key] = name
        return name

    def decisions_add(self, fe: FuncEmitter, line, kind, text):
        self.decisions.append({"function": fe.fi.name, "file": fe.fi.file, "line": line, "kind": kind,
                               "text": text})

    def func_doc(self, fi: FuncInfo, params) -> list[str]:
        fn = fi.ast
        lines = ["/*", f" * {fi.name}  (from {fi.file}, lines {fn.line}-{fn.end_line})"]
        for p, t in zip(fn.params, fi.param_types):
            lines.append(f" *   input  {p}: {t}")
        for o, t in zip(fn.outputs, fi.out_types):
            lines.append(f" *   output {o}: {t}")
        lines.append(" */")
        return lines

    def banner(self) -> str:
        return (f"/*\n * Generated by m2c {__version__} from MATLAB sources. Do not edit by hand:\n"
                f" * regenerate from the MATLAB code instead.\n"
                f" * Settings: C={self.cfg.c_standard}, MATLAB double -> {self.cfg.real_type}, "
                f"arrays: {self.cfg.local_arrays}, index type: {self.cfg.index_type}"
                f"{', optimizations: ' + ', '.join(self.cfg.optimizations) if self.cfg.optimizations else ''}\n */")

    def generate(self) -> GeneratedCode:
        prog = self.prog
        cfg = self.cfg
        if not prog.ok:
            raise CodegenError("the program has analysis errors; conversion is not possible")
        entry = prog.functions[prog.entry]
        # group functions by MATLAB file
        by_file: dict[str, list[FuncInfo]] = {}
        for name in reversed(prog.call_order):
            fi = prog.functions[name]
            by_file.setdefault(fi.file, []).append(fi)
        results = {}
        for fi in prog.functions.values():
            fe = FuncEmitter(self, fi)
            try:
                results[fi.name] = fe.generate()
            except CodegenError as e:
                e.function, e.file = fi.name, fi.file
                raise
        files: dict[str, str] = {}
        trace = []
        mapping = []
        banner = self.banner()
        for mfile, fis in by_file.items():
            stem = re.sub(r"[^A-Za-z0-9_]", "_", mfile.rsplit("/", 1)[-1].rsplit(".", 1)[0])
            cfile, hfile = f"{stem}.c", f"{stem}.h"
            guard = f"{stem.upper()}_H"
            exported = [results[f.name] for f in fis if results[f.name]["storage"] == ""]
            hlines = [banner, f"#ifndef {guard}", f"#define {guard}", "", "#include <stdint.h>",
                      "#include <stdbool.h>", ""]
            if any(f.is_entry for f in fis) and cfg.emit_validate:
                vproto = self.validate_prototype(entry)
                if vproto:
                    hlines.append("/* Returns 0 when all inputs satisfy the MATLAB arguments-block validators,")
                    hlines.append("   otherwise the 1-based position of the first invalid input. */")
                    hlines.append(vproto + ";")
                    hlines.append("")
            for r in exported:
                hlines.append(r["prototype"])
            hlines += ["", f"#endif /* {guard} */", ""]
            files[hfile] = "\n".join(hlines)
            includes = {f'#include "{hfile}"', '#include "m2c_runtime.h"'}
            for fi in fis:
                for c in fi.callees:
                    cf = prog.functions[c].file
                    if cf != mfile:
                        cs = re.sub(r"[^A-Za-z0-9_]", "_", cf.rsplit("/", 1)[-1].rsplit(".", 1)[0])
                        includes.add(f'#include "{cs}.h"')
            clines: list[tuple[str, int, str | None]] = []
            for l in banner.split("\n"):
                clines.append((l, 0, None))
            for inc in sorted(includes):
                clines.append((inc, 0, None))
            clines.append(("", 0, None))
            statics = [results[f.name] for f in fis if results[f.name]["storage"] == "static "]
            for r in statics:
                clines.append((r["prototype"], 0, None))
            if statics:
                clines.append(("", 0, None))
            for fi in fis:
                r = results[fi.name]
                start = len(clines) + 1
                for text, ml in r["lines"]:
                    clines.append((text, ml, fi.name))
                end = len(clines)
                clines.append(("", 0, None))
                mapping.append({"matlab_function": fi.name, "matlab_file": fi.file,
                                "matlab_lines": [fi.ast.line, fi.ast.end_line], "c_function": r["c_name"],
                                "c_file": cfile, "c_lines": [start, end], "signature": r["signature"],
                                "inputs": [{"name": p, **t.to_json()} for p, t in zip(fi.ast.params, fi.param_types)],
                                "outputs": [{"name": o, **t.to_json()} for o, t in zip(fi.ast.outputs, fi.out_types)],
                                "is_entry": fi.is_entry, "linkage": "static" if r["storage"] else "external",
                                "memory": r["memory"]})
            if any(f.is_entry for f in fis) and cfg.emit_validate:
                vlines = self.validate_function(entry)
                if vlines:
                    for l in vlines:
                        clines.append((l, entry.ast.line, entry.name))
            text_lines = []
            for i, (text, ml, fn) in enumerate(clines, start=1):
                text_lines.append(text)
                if ml and fn:
                    trace.append({"c_file": cfile, "c_line": i, "m_file": prog.functions[fn].file, "m_line": ml,
                                  "function": fn})
            files[cfile] = "\n".join(text_lines).rstrip() + "\n"
        files["m2c_runtime.h"] = RT.runtime_header(self.helpers, banner)
        mem = self.memory_summary(mapping)
        entry_map = next(m for m in mapping if m["is_entry"])
        stem = entry_map["c_file"][:-2]
        return GeneratedCode(files=files, trace=trace, functions=mapping, decisions=self.decisions, memory=mem,
                             entry_signature=entry_map["signature"], header_name=f"{stem}.h",
                             entry_c_name=entry_map["c_function"],
                             harness_info={"entry": prog.entry, "returns_scalar": self.returns_scalar(entry),
                                           "params": [(p, t.to_json()) for p, t in
                                                      zip(entry.ast.params, entry.param_types)],
                                           "outputs": [(o, t.to_json()) for o, t in
                                                       zip(entry.ast.outputs, entry.out_types)],
                                           "has_validate": bool(cfg.emit_validate and
                                                                self.validate_prototype(entry)),
                                           "real_type": cfg.real_type,
                                           "c_name": entry_map["c_function"]})

    def memory_summary(self, mapping) -> dict:
        by_fn = {m["matlab_function"]: m["memory"] for m in mapping}
        calls = {fi.name: fi.callees for fi in self.prog.functions.values()}

        def worst(fn, seen=()):
            own = by_fn[fn]["stack_bytes"]
            sub = max([worst(c, seen + (fn,)) for c in calls.get(fn, ()) if c not in seen] or [0])
            return own + sub

        entry = self.prog.entry
        total_stack = worst(entry)
        return {
            "per_function": list(by_fn.values()),
            "worst_case_stack_bytes_estimate": total_stack,
            "static_bytes": sum(m["static_bytes"] for m in by_fn.values()),
            "rom_bytes": sum(m["rom_bytes"] for m in by_fn.values()),
            "dynamic_allocation": False,
            "stack_budget_bytes": self.cfg.stack_budget_bytes,
            "within_budget": total_stack <= self.cfg.stack_budget_bytes,
            "note": "Stack figures count declared locals and temporaries only; compiler-generated spills and "
                    "call frames are measured separately by the optimization engine from compiled code.",
        }

    # ------------------------------------------------------------ input validation
    VALIDATORS = {"mustBePositive", "mustBeNonnegative", "mustBeNegative", "mustBeNonpositive", "mustBeNonzero",
                  "mustBeFinite", "mustBeNonNan", "mustBeInteger", "mustBeInRange", "mustBeGreaterThan",
                  "mustBeLessThan", "mustBeGreaterThanOrEqual", "mustBeLessThanOrEqual", "mustBeReal",
                  "mustBeNumeric", "mustBeNumericOrLogical"}

    def validate_prototype(self, fi: FuncInfo) -> str | None:
        if not any(a.validators for a in fi.ast.arguments):
            return None
        params = []
        for p, t in zip(fi.ast.params, fi.param_types):
            ct = self.ctype(t.cls)
            params.append(f"{ct} {p}" if t.is_scalar else f"const {ct} {p}[{t.numel}]")
        return f"int {self.func_c_name(fi)}_validate_inputs({', '.join(params)})"

    def validate_function(self, fi: FuncInfo) -> list[str] | None:
        proto = self.validate_prototype(fi)
        if proto is None:
            return None
        out = ["/* Input checks generated from the arguments-block validators of "
               f"{fi.name} ({fi.file}). */", proto, "{"]
        tmp_fe = FuncEmitter(self, fi)
        needs_k = False
        body = []
        for pos, (p, t) in enumerate(zip(fi.ast.params, fi.param_types), start=1):
            spec = next((a for a in fi.ast.arguments if a.name == p), None)
            if spec is None:
                continue
            for vname, vargs in spec.validators:
                if vname not in self.VALIDATORS:
                    self.decisions.append({"function": fi.name, "file": fi.file, "line": spec.line, "kind": "validator",
                                           "text": f"validator {vname} on '{p}' has no C equivalent and is not "
                                                   "checked by the generated validate function."})
                    continue
                consts = []
                ok = True
                for a in vargs[1:]:
                    c = self.const_of(a)
                    if c is None:
                        ok = False
                    consts.append(c)
                if not ok:
                    continue
                x = "v"
                is_f = t.is_float
                cond = {
                    "mustBePositive": f"!({x} > 0)",
                    "mustBeNonnegative": f"!({x} >= 0)",
                    "mustBeNegative": f"!({x} < 0)",
                    "mustBeNonpositive": f"!({x} <= 0)",
                    "mustBeNonzero": f"{x} == 0",
                    "mustBeFinite": f"!isfinite({x})" if is_f else None,
                    "mustBeNonNan": f"isnan({x})" if is_f else None,
                    "mustBeInteger": f"(!isfinite({x}) || {x} != floor({x}))" if is_f else None,
                    "mustBeInRange": (f"!({x} >= {c_float_literal(consts[0], 'double')} && {x} <= {c_float_literal(consts[1], 'double')})"
                                      if len(consts) >= 2 else None),
                    "mustBeGreaterThan": f"!({x} > {c_float_literal(consts[0], 'double')})" if consts else None,
                    "mustBeLessThan": f"!({x} < {c_float_literal(consts[0], 'double')})" if consts else None,
                    "mustBeGreaterThanOrEqual": f"!({x} >= {c_float_literal(consts[0], 'double')})" if consts else None,
                    "mustBeLessThanOrEqual": f"!({x} <= {c_float_literal(consts[0], 'double')})" if consts else None,
                }.get(vname)
                if vname == "mustBeInRange" and len(consts) >= 3:
                    cond = None  # boundary-type option: not generated
                if cond is None:
                    continue
                if t.is_scalar:
                    body.append(f"    {{ double v = (double){p}; if ({cond}) {{ return {pos}; }} }}  /* {vname} */")
                else:
                    needs_k = True
                    body.append(f"    for (k = 0; k < {t.numel}; k++) {{  /* {vname} */")
                    body.append(f"        double v = (double){p}[k];")
                    body.append(f"        if ({cond}) {{ return {pos}; }}")
                    body.append("    }")
        if needs_k:
            out.append("    int32_t k;")
        checked = {l.split("(double)")[1].split(")")[0].split("[")[0].strip(";") for l in body if "(double)" in l}
        for p in fi.ast.params:
            if p not in checked:
                out.append(f"    (void){p};  /* no validators */")
        out += body
        out += ["    return 0;", "}"]
        return out

    @staticmethod
    def const_of(e):
        if isinstance(e, A.Num):
            return e.value
        if isinstance(e, A.Un) and e.op == "-" and isinstance(e.operand, A.Num):
            return -e.operand.value
        if isinstance(e, A.Id) and e.name in ("Inf", "inf"):
            return math.inf
        return None


def generate(prog: Program, cfg: CodegenConfig, sources: dict[str, str]) -> GeneratedCode:
    return CEmitter(prog, cfg, sources).generate()
