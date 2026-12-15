"""AST node definitions for the supported MATLAB front end.

Nodes are plain dataclasses. Semantic analysis attaches type information in the
`ty` and `const` attributes of expressions (see m2c.analysis.semantic).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(eq=False)
class Node:
    line: int = field(default=0, kw_only=True)
    col: int = field(default=0, kw_only=True)


# ---------------------------------------------------------------- expressions
@dataclass(eq=False)
class Expr(Node):
    ty: Any = field(default=None, init=False, repr=False, compare=False)
    const: Any = field(default=None, init=False, repr=False, compare=False)


@dataclass(eq=False)
class Num(Expr):
    value: float
    text: str
    imaginary: bool = False


@dataclass(eq=False)
class Str(Expr):
    value: str
    double_quoted: bool = False


@dataclass(eq=False)
class Id(Expr):
    name: str


@dataclass(eq=False)
class EndKw(Expr):
    """`end` used inside an index expression."""


@dataclass(eq=False)
class ColonAll(Expr):
    """A bare `:` inside an index expression."""


@dataclass(eq=False)
class Range(Expr):
    start: Expr
    step: Optional[Expr]
    stop: Expr


@dataclass(eq=False)
class Bin(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass(eq=False)
class Un(Expr):
    op: str  # '-', '+', '~'
    operand: Expr


@dataclass(eq=False)
class Postfix(Expr):
    op: str  # "'" or ".'"
    operand: Expr


@dataclass(eq=False)
class Index(Expr):
    """`base(args)` or `base{args}`. Whether it is a call or an array index is
    resolved during semantic analysis (`kind`)."""
    base: Expr
    args: list
    brace: bool = False
    kind: str = field(default="", init=False, compare=False)  # 'array' | 'builtin' | 'user'


@dataclass(eq=False)
class Field(Expr):
    base: Expr
    name: str


@dataclass(eq=False)
class Matrix(Expr):
    rows: list  # list[list[Expr]]
    brace: bool = False  # cell array literal {..}


@dataclass(eq=False)
class AnonFunc(Expr):
    params: list
    body: Expr


@dataclass(eq=False)
class FuncHandle(Expr):
    name: str


# ----------------------------------------------------------------- statements
@dataclass(eq=False)
class Stmt(Node):
    pass


@dataclass(eq=False)
class Assign(Stmt):
    targets: list  # list[Expr]  (Id or Index); '~' placeholders are Id('~')
    value: Expr
    printed: bool = False


@dataclass(eq=False)
class ExprStmt(Stmt):
    expr: Expr
    printed: bool = False


@dataclass(eq=False)
class If(Stmt):
    clauses: list  # list[(cond, body)]
    orelse: Optional[list] = None


@dataclass(eq=False)
class For(Stmt):
    var: str
    iter: Expr
    body: list
    parfor: bool = False


@dataclass(eq=False)
class While(Stmt):
    cond: Expr
    body: list


@dataclass(eq=False)
class Switch(Stmt):
    subject: Expr
    cases: list  # list[(Expr, body)]
    otherwise: Optional[list] = None


@dataclass(eq=False)
class Break(Stmt):
    pass


@dataclass(eq=False)
class Continue(Stmt):
    pass


@dataclass(eq=False)
class Return(Stmt):
    pass


@dataclass(eq=False)
class Unsupported(Stmt):
    """A statement form that is parsed only so that it can be reported."""
    kind: str  # 'global', 'persistent', 'try', 'command', 'shell'
    detail: str = ""
    body: list = field(default_factory=list)


# ------------------------------------------------------------------ functions
@dataclass(eq=False)
class ArgSpec(Node):
    name: str
    dims: Optional[list]  # list of int or ':' ; None if unspecified
    cls: Optional[str]
    validators: list = field(default_factory=list)  # list[(name, [Expr])]
    default: Optional[Expr] = None


@dataclass(eq=False)
class Function(Node):
    name: str
    params: list
    outputs: list
    body: list
    arguments: list = field(default_factory=list)  # list[ArgSpec]
    end_line: int = 0
    file: str = ""
    is_primary: bool = False
    has_end: bool = True
    doc: str = ""


@dataclass(eq=False)
class SourceFile:
    name: str
    text: str
    functions: list
    script_body: Optional[list] = None
    is_script: bool = False
    codegen_pragma: bool = False


def walk(node):
    """Yield every node in a subtree (depth-first, pre-order)."""
    stack = [node]
    while stack:
        n = stack.pop()
        if n is None:
            continue
        if isinstance(n, list):
            stack.extend(reversed(n))
            continue
        if isinstance(n, tuple):
            stack.extend(reversed(n))
            continue
        if not isinstance(n, Node):
            continue
        yield n
        for k, v in n.__dict__.items():
            if k in ("ty", "const", "line", "col", "kind"):
                continue
            if isinstance(v, (Node, list, tuple)):
                stack.append(v)
