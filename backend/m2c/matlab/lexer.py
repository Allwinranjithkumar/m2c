"""MATLAB lexer.

Handles the context-sensitive parts of MATLAB lexing:
  * `'` is a transpose after a value token, otherwise it starts a char literal;
  * inside `[...]` and `{...}` whitespace separates elements and newlines separate rows;
  * `end` inside an index expression is an index keyword, not a block terminator;
  * `...` line continuation, `%` and `%{ ... %}` comments;
  * command syntax (`hold on`) and shell escapes (`!dir`) are recognised so they can be reported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

KEYWORDS = {
    "function", "end", "if", "elseif", "else", "for", "parfor", "while", "switch", "case",
    "otherwise", "break", "continue", "return", "global", "persistent", "try", "catch",
    "do", "until", "unwind_protect", "spmd", "classdef",
}

OPERATORS = [
    "...", ".^", ".*", "./", ".\\", ".'", "==", "~=", "!=", "<=", ">=", "&&", "||",
    "+", "-", "*", "/", "\\", "^", "<", ">", "&", "|", "~", "!", "=", "(", ")", "[", "]",
    "{", "}", ",", ";", ":", ".", "@", "'",
]


class LexError(Exception):
    def __init__(self, msg, line, col):
        super().__init__(f"{msg} (line {line}, col {col})")
        self.msg, self.line, self.col = msg, line, col


@dataclass
class Token:
    kind: str  # NUM, STR, DQSTR, ID, KW, OP, NL, EOF, CMDARG, SHELL
    value: str
    line: int
    col: int
    space_before: bool = False

    def __repr__(self):
        return f"{self.kind}:{self.value!r}@{self.line}:{self.col}"


_num_re = re.compile(r"(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?([ij])?(?![A-Za-z_0-9])")
_id_re = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VALUE_END = {"NUM", "STR", "DQSTR", "ID"}


def _ends_value(tok: Token | None) -> bool:
    if tok is None:
        return False
    if tok.kind in _VALUE_END:
        return True
    if tok.kind == "KW" and tok.value == "end":
        return True  # only produced as an index-end inside brackets (see below)
    return tok.kind == "OP" and tok.value in (")", "]", "}", "'", ".'")


def tokenize(src: str) -> list[Token]:
    toks: list[Token] = []
    i, line, col = 0, 1, 1
    n = len(src)
    stack: list[str] = []  # open brackets: '(', '[', '{'
    at_stmt_start = True

    def push(kind, value, l, c, sp):
        nonlocal at_stmt_start
        toks.append(Token(kind, value, l, c, sp))
        at_stmt_start = kind == "NL" or (kind == "OP" and value in (",", ";") and not stack)

    space = False
    while i < n:
        ch = src[i]
        # ---- block comment %{ ... %} (must be alone on its line)
        if ch == "%" and src.startswith("%{", i):
            line_start = src.rfind("\n", 0, i) + 1
            line_end = src.find("\n", i)
            line_end = n if line_end == -1 else line_end
            if src[line_start:i].strip() == "" and src[i:line_end].strip() == "%{":
                depth = 0
                j = line_start
                while j < n:
                    le = src.find("\n", j)
                    le = n if le == -1 else le
                    s = src[j:le].strip()
                    if s == "%{":
                        depth += 1
                    elif s == "%}":
                        depth -= 1
                        if depth == 0:
                            j = le
                            break
                    j = le + 1
                skipped = src[i:j]
                line += skipped.count("\n")
                i = j
                col = 1
                continue
        if ch == "%" or (ch == "#" and not stack):
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch == "." and src.startswith("...", i):
            # continuation: ignore rest of line including newline
            while i < n and src[i] != "\n":
                i += 1
            i += 1
            line += 1
            col = 1
            space = True
            continue
        if ch in " \t\r":
            i += 1
            col += 1
            space = True
            continue
        if ch == "\n":
            if stack and stack[-1] in "[{":
                # newline inside matrix literal = row separator
                if toks and not (toks[-1].kind == "OP" and toks[-1].value in (";", "[", "{")):
                    push("OP", ";", line, col, space)
            elif not stack:
                push("NL", "\n", line, col, space)
            i += 1
            line += 1
            col = 1
            space = False
            continue

        in_matrix = bool(stack) and stack[-1] in "[{"
        prev = toks[-1] if toks else None

        # ---- implicit element separator inside [] / {}
        if in_matrix and space and _ends_value(prev):
            starts_value = (
                ch.isalnum() or ch in "_([{@\"" or (ch == "." and i + 1 < n and src[i + 1].isdigit())
                or ch == "'"
                or (ch in "+-~!" and i + 1 < n and src[i + 1] not in " \t=" and not src.startswith("~=", i)
                    and not src.startswith("!=", i))
            )
            if starts_value:
                push("OP", ",", line, col, False)
                prev = toks[-1]

        # ---- shell escape
        if ch == "!" and at_stmt_start and not stack:
            j = src.find("\n", i)
            j = n if j == -1 else j
            push("SHELL", src[i + 1:j].strip(), line, col, space)
            col += j - i
            i = j
            space = False
            continue

        # ---- numbers
        m = _num_re.match(src, i)
        if m and (ch.isdigit() or ch == "."):
            text = m.group(0)
            # `1.*x` is `1 .* x`, not `1. * x`
            if text.endswith(".") and i + len(text) < n and src[i + len(text)] in "*/\\^'":
                text = text[:-1]
            push("NUM", text, line, col, space)
            i += len(text)
            col += len(text)
            space = False
            continue

        # ---- identifiers / keywords
        m = _id_re.match(src, i)
        if m:
            word = m.group(0)
            if word in KEYWORDS:
                if word == "end" and any(b in "({" for b in stack):
                    push("KW", "end", line, col, space)  # index end
                elif stack and word != "end":
                    push("ID", word, line, col, space)
                else:
                    push("KW", word, line, col, space)
            else:
                # command syntax: `word arg` at statement start, e.g. `hold on`, `format long`
                if at_stmt_start and not stack:
                    rest = src[i + len(word):src.find("\n", i) if src.find("\n", i) != -1 else n]
                    if (rest[:1] in (" ", "\t")):
                        stripped = rest.lstrip()
                        if stripped and _is_command_syntax(stripped):
                            push("ID", word, line, col, space)
                            push("CMDARG", stripped.split("%")[0].rstrip().rstrip(";"), line,
                                 col + len(word) + 1, True)
                            adv = len(word) + len(rest)
                            i += adv
                            col += adv
                            space = False
                            continue
                push("ID", word, line, col, space)
            i += len(word)
            col += len(word)
            space = False
            continue

        # ---- strings / transpose
        if ch == "'":
            if _ends_value(prev) and not (in_matrix and space):
                push("OP", "'", line, col, space)
                i += 1
                col += 1
                space = False
                continue
            j = i + 1
            buf = []
            while True:
                if j >= n or src[j] == "\n":
                    raise LexError("unterminated character literal", line, col)
                if src[j] == "'":
                    if j + 1 < n and src[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(src[j])
                j += 1
            push("STR", "".join(buf), line, col, space)
            col += j + 1 - i
            i = j + 1
            space = False
            continue
        if ch == '"':
            j = i + 1
            buf = []
            while True:
                if j >= n or src[j] == "\n":
                    raise LexError("unterminated string literal", line, col)
                if src[j] == '"':
                    if j + 1 < n and src[j + 1] == '"':
                        buf.append('"')
                        j += 2
                        continue
                    break
                buf.append(src[j])
                j += 1
            push("DQSTR", "".join(buf), line, col, space)
            col += j + 1 - i
            i = j + 1
            space = False
            continue

        # ---- operators
        for op in OPERATORS:
            if src.startswith(op, i):
                if op == ".'" and not _ends_value(prev):
                    continue
                if op in ("(", "[", "{"):
                    stack.append(op)
                elif op in (")", "]", "}"):
                    if not stack:
                        raise LexError(f"unbalanced '{op}'", line, col)
                    stack.pop()
                width = len(op)
                if op == "!=":
                    op = "~="
                elif op == "!":
                    op = "~"
                push("OP", op, line, col, space)
                i += width
                col += width
                space = False
                break
        else:
            raise LexError(f"unexpected character {ch!r}", line, col)
    if stack:
        raise LexError(f"unclosed '{stack[-1]}'", line, col)
    toks.append(Token("NL", "\n", line, col))
    toks.append(Token("EOF", "", line, col))
    return toks


def _is_command_syntax(rest: str) -> bool:
    """`word rest` is command syntax when rest does not look like an operator expression."""
    c = rest[0]
    if c in "=(":
        return False
    if c in "+-*/\\^<>&|~.,;:'" or rest.startswith("=="):
        # `a - b` is an expression, `a -b` would be command syntax in MATLAB
        if len(rest) > 1 and c in "+-" and rest[1] not in " \t":
            return True
        return False
    if c == "%":
        return False
    return c.isalnum() or c in "_\"'"
