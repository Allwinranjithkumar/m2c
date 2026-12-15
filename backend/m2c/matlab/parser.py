"""Recursive-descent parser for MATLAB function files.

Operator precedence (lowest to highest), as documented by MathWorks:
  ||  &&  |  &  comparisons  :  + -  * / \\ .* ./ .\\  unary(+ - ~)  ^ .^ (left-assoc)  postfix ' .'
"""
from __future__ import annotations

from . import ast as A
from .lexer import Token, tokenize, LexError


class ParseError(Exception):
    def __init__(self, msg, line, col):
        super().__init__(f"{msg} (line {line}, col {col})")
        self.msg, self.line, self.col = msg, line, col


COMPARISON = {"==", "~=", "<", "<=", ">", ">="}
MULOPS = {"*", "/", "\\", ".*", "./", ".\\"}
BLOCK_END = {"end", "else", "elseif", "case", "otherwise", "catch", "function"}


class Parser:
    def __init__(self, tokens: list[Token], filename: str):
        self.toks = tokens
        self.pos = 0
        self.filename = filename

    # ------------------------------------------------------------ helpers
    @property
    def tok(self) -> Token:
        return self.toks[self.pos]

    def peek(self, k=1) -> Token:
        return self.toks[min(self.pos + k, len(self.toks) - 1)]

    def next(self) -> Token:
        t = self.toks[self.pos]
        self.pos += 1
        return t

    def at(self, kind, value=None) -> bool:
        t = self.tok
        return t.kind == kind and (value is None or t.value == value)

    def at_op(self, *values) -> bool:
        return self.tok.kind == "OP" and self.tok.value in values

    def at_kw(self, *values) -> bool:
        return self.tok.kind == "KW" and self.tok.value in values

    def expect_op(self, value) -> Token:
        if not self.at_op(value):
            self.error(f"expected '{value}' but found {self.describe(self.tok)}")
        return self.next()

    def expect_kw(self, value) -> Token:
        if not self.at_kw(value):
            self.error(f"expected '{value}' but found {self.describe(self.tok)}")
        return self.next()

    def describe(self, t: Token) -> str:
        if t.kind == "EOF":
            return "end of file"
        if t.kind == "NL":
            return "end of line"
        return f"'{t.value}'"

    def error(self, msg, tok: Token | None = None):
        t = tok or self.tok
        raise ParseError(msg, t.line, t.col)

    def skip_newlines(self):
        while self.tok.kind == "NL" or self.at_op(";", ","):
            self.next()

    def end_of_statement(self) -> bool:
        """Consume a statement terminator; return True if output is printed (no semicolon)."""
        if self.at_op(";"):
            self.next()
            if self.tok.kind == "NL":
                self.next()
            return False
        if self.at_op(","):
            self.next()
            return True
        if self.tok.kind == "NL":
            self.next()
            return True
        if self.tok.kind == "EOF" or self.at_kw(*BLOCK_END):
            return True
        self.error(f"unexpected {self.describe(self.tok)} after statement")

    # ------------------------------------------------------------ file
    def parse_file(self, text: str) -> A.SourceFile:
        sf = A.SourceFile(name=self.filename, text=text, functions=[])
        sf.codegen_pragma = "%#codegen" in text
        self.skip_newlines()
        if not self.at_kw("function"):
            if self.at_kw("classdef"):
                self.error("classdef files are not supported")
            sf.is_script = True
            sf.script_body = self.parse_block(stop={"function"})
        first = True
        while self.at_kw("function"):
            fn = self.parse_function()
            fn.file = self.filename
            fn.is_primary = first and not sf.is_script
            first = False
            sf.functions.append(fn)
            self.skip_newlines()
        if self.tok.kind != "EOF":
            self.error(f"unexpected {self.describe(self.tok)} at top level")
        return sf

    def parse_function(self) -> A.Function:
        kw = self.expect_kw("function")
        outputs: list[str] = []
        # forms: function name(...) | function y = name(...) | function [a,b] = name(...)
        if self.at_op("["):
            self.next()
            while not self.at_op("]"):
                if self.at_op(","):
                    self.next()
                    continue
                t = self.next()
                if t.kind != "ID":
                    self.error("expected output name", t)
                outputs.append(t.value)
            self.next()
            self.expect_op("=")
            name_tok = self.next()
        else:
            name_tok = self.next()
            if name_tok.kind != "ID":
                self.error("expected function name", name_tok)
            if self.at_op("="):
                self.next()
                outputs = [name_tok.value]
                name_tok = self.next()
        if name_tok.kind != "ID":
            self.error("expected function name", name_tok)
        name = name_tok.value
        while self.at_op("."):  # set.Prop / get.Prop methods
            self.next()
            name += "." + self.next().value
        params: list[str] = []
        if self.at_op("("):
            self.next()
            while not self.at_op(")"):
                if self.at_op(","):
                    self.next()
                    continue
                t = self.next()
                if t.kind == "ID" or (t.kind == "OP" and t.value == "~"):
                    params.append(t.value)
                else:
                    self.error("expected parameter name", t)
            self.next()
        doc = self._collect_doc(kw.line)
        self.end_of_statement()
        self.skip_newlines()
        arguments: list[A.ArgSpec] = []
        while self.tok.kind == "ID" and self.tok.value == "arguments" and self.peek().kind in ("NL", "OP"):
            if self.peek().kind == "OP" and self.peek().value not in ("(",):
                break
            arguments.extend(self.parse_arguments_block())
            self.skip_newlines()
        body = self.parse_block(stop={"end", "function"})
        has_end = False
        end_line = self.tok.line
        if self.at_kw("end"):
            end_line = self.tok.line
            self.next()
            has_end = True
        fn = A.Function(name=name, params=params, outputs=outputs, body=body, arguments=arguments,
                        line=kw.line, col=kw.col, has_end=has_end, doc=doc)
        fn.end_line = end_line if has_end else max(self.toks[self.pos - 1].line, kw.line)
        return fn

    def _collect_doc(self, line: int) -> str:
        return ""  # filled by analyzer from raw text (comments are dropped by the lexer)

    def parse_arguments_block(self) -> list[A.ArgSpec]:
        self.next()  # 'arguments'
        if self.at_op("("):  # arguments (Input) / (Output)
            self.next()
            attr = self.next().value
            self.expect_op(")")
            if attr.lower() == "output":
                self.error("arguments (Output) blocks are not supported")
        self.skip_newlines()
        specs = []
        while not self.at_kw("end"):
            if self.tok.kind == "EOF":
                self.error("unterminated arguments block")
            t = self.next()
            if t.kind != "ID":
                self.error("expected argument name in arguments block", t)
            name = t.value
            if self.at_op("."):
                self.error("name-value argument declarations (opts.Name) are not supported")
            dims = None
            cls = None
            validators = []
            default = None
            if self.at_op("("):
                self.next()
                dims = []
                while not self.at_op(")"):
                    if self.at_op(","):
                        self.next()
                        continue
                    if self.at_op(":"):
                        self.next()
                        dims.append(":")
                        continue
                    d = self.next()
                    if d.kind != "NUM":
                        self.error("argument dimensions must be numeric literals or ':'", d)
                    dims.append(int(float(d.value)))
                self.next()
            if self.tok.kind == "ID":
                cls = self.next().value
                while self.at_op("."):  # e.g. matlab.lang.OnOffSwitchState
                    self.next()
                    cls += "." + self.next().value
            if self.at_op("{"):
                self.next()
                while not self.at_op("}"):
                    if self.at_op(","):
                        self.next()
                        continue
                    vt = self.next()
                    if vt.kind != "ID":
                        self.error("expected validation function", vt)
                    vargs = []
                    if self.at_op("("):
                        self.next()
                        while not self.at_op(")"):
                            if self.at_op(","):
                                self.next()
                                continue
                            vargs.append(self.parse_expr())
                        self.next()
                    validators.append((vt.value, vargs))
                self.next()
            if self.at_op("="):
                self.next()
                default = self.parse_expr()
            specs.append(A.ArgSpec(name=name, dims=dims, cls=cls, validators=validators,
                                   default=default, line=t.line, col=t.col))
            self.end_of_statement()
            self.skip_newlines()
        self.next()  # end
        return specs

    # ------------------------------------------------------------ statements
    def parse_block(self, stop: set[str]) -> list[A.Stmt]:
        body = []
        while True:
            self.skip_newlines()
            if self.tok.kind == "EOF":
                return body
            if self.tok.kind == "KW" and self.tok.value in stop | BLOCK_END:
                return body
            body.append(self.parse_statement())

    def parse_statement(self) -> A.Stmt:
        t = self.tok
        if t.kind == "SHELL":
            self.next()
            self.end_of_statement()
            return A.Unsupported(kind="shell", detail=t.value, line=t.line, col=t.col)
        if t.kind == "KW":
            v = t.value
            if v == "if":
                return self.parse_if()
            if v in ("for", "parfor"):
                return self.parse_for()
            if v == "while":
                return self.parse_while()
            if v == "switch":
                return self.parse_switch()
            if v == "break":
                self.next(); self.end_of_statement()
                return A.Break(line=t.line, col=t.col)
            if v == "continue":
                self.next(); self.end_of_statement()
                return A.Continue(line=t.line, col=t.col)
            if v == "return":
                self.next(); self.end_of_statement()
                return A.Return(line=t.line, col=t.col)
            if v in ("global", "persistent"):
                self.next()
                names = []
                while self.tok.kind == "ID":
                    names.append(self.next().value)
                self.end_of_statement()
                return A.Unsupported(kind=v, detail=" ".join(names), line=t.line, col=t.col)
            if v == "try":
                self.next()
                body = self.parse_block(stop={"catch", "end"})
                if self.at_kw("catch"):
                    self.next()
                    if self.tok.kind == "ID" and self.peek().kind == "NL":
                        self.next()
                    body += self.parse_block(stop={"end"})
                self.expect_kw("end")
                self.end_of_statement()
                return A.Unsupported(kind="try", detail="try/catch", body=body, line=t.line, col=t.col)
            if v in ("do", "unwind_protect", "spmd", "classdef"):
                self.error(f"'{v}' blocks are not supported")
            self.error(f"unexpected keyword '{v}'")
        if t.kind == "ID" and self.peek().kind == "CMDARG":
            self.next()
            arg = self.next().value
            self.end_of_statement()
            return A.Unsupported(kind="command", detail=f"{t.value} {arg}", line=t.line, col=t.col)
        # multi-assignment [a, b] = f(...)
        if self.at_op("[") and self._looks_like_multi_assign():
            return self.parse_multi_assign()
        expr = self.parse_expr()
        if self.at_op("="):
            self.next()
            if not isinstance(expr, (A.Id, A.Index, A.Field)):
                self.error("invalid assignment target", t)
            value = self.parse_expr()
            printed = self.end_of_statement()
            return A.Assign(targets=[expr], value=value, printed=printed, line=t.line, col=t.col)
        printed = self.end_of_statement()
        return A.ExprStmt(expr=expr, printed=printed, line=t.line, col=t.col)

    def _looks_like_multi_assign(self) -> bool:
        depth = 0
        k = self.pos
        while k < len(self.toks):
            tk = self.toks[k]
            if tk.kind == "OP" and tk.value in "([{":
                depth += 1
            elif tk.kind == "OP" and tk.value in ")]}":
                depth -= 1
                if depth == 0:
                    nxt = self.toks[k + 1]
                    return nxt.kind == "OP" and nxt.value == "="
            elif tk.kind in ("NL", "EOF"):
                return False
            k += 1
        return False

    def parse_multi_assign(self) -> A.Assign:
        t = self.expect_op("[")
        targets = []
        while not self.at_op("]"):
            if self.at_op(","):
                self.next()
                continue
            if self.at_op("~"):
                tt = self.next()
                targets.append(A.Id(name="~", line=tt.line, col=tt.col))
                continue
            targets.append(self.parse_postfix())
        self.next()
        self.expect_op("=")
        value = self.parse_expr()
        printed = self.end_of_statement()
        return A.Assign(targets=targets, value=value, printed=printed, line=t.line, col=t.col)

    def parse_if(self) -> A.If:
        t = self.expect_kw("if")
        clauses = []
        cond = self.parse_expr()
        body = self.parse_block(stop={"elseif", "else", "end"})
        clauses.append((cond, body))
        orelse = None
        while True:
            if self.at_kw("elseif"):
                self.next()
                c = self.parse_expr()
                b = self.parse_block(stop={"elseif", "else", "end"})
                clauses.append((c, b))
            elif self.at_kw("else"):
                self.next()
                orelse = self.parse_block(stop={"end"})
            else:
                break
        self.expect_kw("end")
        self.end_of_statement()
        return A.If(clauses=clauses, orelse=orelse, line=t.line, col=t.col)

    def parse_for(self) -> A.For:
        t = self.next()
        paren = False
        if self.at_op("("):
            paren = True
            self.next()
        vt = self.next()
        if vt.kind != "ID":
            self.error("expected loop variable", vt)
        self.expect_op("=")
        it = self.parse_expr()
        if paren:
            if self.at_op(","):  # parfor (i = 1:n, M)
                self.next()
                self.parse_expr()
            self.expect_op(")")
        body = self.parse_block(stop={"end"})
        self.expect_kw("end")
        self.end_of_statement()
        return A.For(var=vt.value, iter=it, body=body, parfor=t.value == "parfor", line=t.line, col=t.col)

    def parse_while(self) -> A.While:
        t = self.expect_kw("while")
        cond = self.parse_expr()
        body = self.parse_block(stop={"end"})
        self.expect_kw("end")
        self.end_of_statement()
        return A.While(cond=cond, body=body, line=t.line, col=t.col)

    def parse_switch(self) -> A.Switch:
        t = self.expect_kw("switch")
        subject = self.parse_expr()
        self.skip_newlines()
        cases = []
        otherwise = None
        while self.at_kw("case"):
            self.next()
            v = self.parse_expr()
            body = self.parse_block(stop={"case", "otherwise", "end"})
            cases.append((v, body))
        if self.at_kw("otherwise"):
            self.next()
            otherwise = self.parse_block(stop={"end"})
        self.expect_kw("end")
        self.end_of_statement()
        return A.Switch(subject=subject, cases=cases, otherwise=otherwise, line=t.line, col=t.col)

    # ------------------------------------------------------------ expressions
    def parse_expr(self) -> A.Expr:
        return self.parse_oror()

    def _binary(self, sub, ops):
        left = sub()
        while self.at_op(*ops):
            t = self.next()
            right = sub()
            left = A.Bin(op=t.value, left=left, right=right, line=t.line, col=t.col)
        return left

    def parse_oror(self):
        return self._binary(self.parse_andand, ("||",))

    def parse_andand(self):
        return self._binary(self.parse_or, ("&&",))

    def parse_or(self):
        return self._binary(self.parse_and, ("|",))

    def parse_and(self):
        return self._binary(self.parse_cmp, ("&",))

    def parse_cmp(self):
        return self._binary(self.parse_range, tuple(COMPARISON))

    def parse_range(self):
        # inside an index, a lone ':' is "all"
        if self.at_op(":") and self.peek().kind == "OP" and self.peek().value in (",", ")", "}"):
            t = self.next()
            return A.ColonAll(line=t.line, col=t.col)
        start = self.parse_additive()
        if not self.at_op(":"):
            return start
        t = self.next()
        second = self.parse_additive()
        if self.at_op(":"):
            self.next()
            third = self.parse_additive()
            return A.Range(start=start, step=second, stop=third, line=t.line, col=t.col)
        return A.Range(start=start, step=None, stop=second, line=t.line, col=t.col)

    def parse_additive(self):
        return self._binary(self.parse_mul, ("+", "-"))

    def parse_mul(self):
        return self._binary(self.parse_unary, tuple(MULOPS))

    def parse_unary(self):
        if self.at_op("-", "+", "~"):
            t = self.next()
            operand = self.parse_unary()
            if t.value == "+":
                return operand
            if t.value == "-" and isinstance(operand, A.Num) and not operand.imaginary:
                # fold negative literals; keeps -2^2 correct because ^ binds tighter (parsed below)
                pass
            return A.Un(op=t.value, operand=operand, line=t.line, col=t.col)
        return self.parse_power()

    def parse_power(self):
        base = self.parse_postfix()
        while self.at_op("^", ".^"):
            t = self.next()
            # exponent may carry unary operators: 2^-1
            if self.at_op("-", "+", "~"):
                u = self.next()
                exp = self.parse_postfix()
                exp = exp if u.value == "+" else A.Un(op=u.value, operand=exp, line=u.line, col=u.col)
            else:
                exp = self.parse_postfix()
            base = A.Bin(op=t.value, left=base, right=exp, line=t.line, col=t.col)
        return base

    def parse_postfix(self):
        e = self.parse_primary()
        while True:
            # inside [...] the lexer has already turned `a (1)` into `a, (1)`
            if self.at_op("("):
                t = self.next()
                args = self.parse_args(")")
                e = A.Index(base=e, args=args, brace=False, line=t.line, col=t.col)
            elif self.at_op("{") and not self.tok.space_before:
                t = self.next()
                args = self.parse_args("}")
                e = A.Index(base=e, args=args, brace=True, line=t.line, col=t.col)
            elif self.at_op(".") and self.peek().kind == "ID":
                t = self.next()
                name = self.next().value
                e = A.Field(base=e, name=name, line=t.line, col=t.col)
            elif self.at_op(".") and self.peek().kind == "OP" and self.peek().value == "(":
                self.error("dynamic field names are not supported")
            elif self.at_op("'", ".'"):
                t = self.next()
                e = A.Postfix(op=t.value, operand=e, line=t.line, col=t.col)
            else:
                return e

    _matrix_depth = 0

    def _in_matrix_context(self) -> bool:
        return self._matrix_depth > 0

    def parse_args(self, close: str) -> list:
        args = []
        saved = self._matrix_depth
        self._matrix_depth = 0
        while not self.at_op(close):
            if self.at_op(","):
                self.next()
                continue
            args.append(self.parse_expr())
            if not self.at_op(",", close):
                self.error(f"expected ',' or '{close}' in argument list, found {self.describe(self.tok)}")
        self.next()
        self._matrix_depth = saved
        return args

    def parse_primary(self):
        t = self.tok
        if t.kind == "NUM":
            self.next()
            text = t.value
            imag = text[-1] in "ij"
            core = text[:-1] if imag else text
            core = core.replace("d", "e").replace("D", "e")
            return A.Num(value=float(core), text=text, imaginary=imag, line=t.line, col=t.col)
        if t.kind == "STR":
            self.next()
            return A.Str(value=t.value, line=t.line, col=t.col)
        if t.kind == "DQSTR":
            self.next()
            return A.Str(value=t.value, double_quoted=True, line=t.line, col=t.col)
        if t.kind == "ID":
            self.next()
            return A.Id(name=t.value, line=t.line, col=t.col)
        if t.kind == "KW" and t.value == "end":
            self.next()
            return A.EndKw(line=t.line, col=t.col)
        if t.kind == "OP":
            if t.value == "(":
                self.next()
                saved = self._matrix_depth
                self._matrix_depth = 0
                e = self.parse_expr()
                self._matrix_depth = saved
                self.expect_op(")")
                # parentheses stop a following "'" from being parsed as part of the inner expression
                return e
            if t.value in ("[", "{"):
                return self.parse_matrix()
            if t.value == "@":
                self.next()
                if self.at_op("("):
                    self.next()
                    params = []
                    while not self.at_op(")"):
                        if self.at_op(","):
                            self.next()
                            continue
                        params.append(self.next().value)
                    self.next()
                    body = self.parse_expr()
                    return A.AnonFunc(params=params, body=body, line=t.line, col=t.col)
                name = self.next().value
                return A.FuncHandle(name=name, line=t.line, col=t.col)
            if t.value == ":":
                self.next()
                return A.ColonAll(line=t.line, col=t.col)
        self.error(f"unexpected {self.describe(t)} in expression")

    def parse_matrix(self):
        t = self.next()
        brace = t.value == "{"
        close = "}" if brace else "]"
        rows: list[list] = [[]]
        self._matrix_depth += 1
        while not self.at_op(close):
            if self.at_op(";"):
                self.next()
                if rows[-1]:
                    rows.append([])
                continue
            if self.at_op(","):
                self.next()
                continue
            rows[-1].append(self.parse_expr())
        self.next()
        self._matrix_depth -= 1
        if rows and not rows[-1]:
            rows.pop()
        return A.Matrix(rows=rows, brace=brace, line=t.line, col=t.col)


def parse_source(text: str, filename: str) -> A.SourceFile:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    toks = tokenize(text)
    p = Parser(toks, filename)
    return p.parse_file(text)


__all__ = ["parse_source", "ParseError", "LexError"]
