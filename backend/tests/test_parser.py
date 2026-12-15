import pytest

from m2c.matlab.lexer import LexError, tokenize
from m2c.matlab.parser import ParseError, parse_source
from m2c.matlab import ast as A


def kinds(src):
    return [(t.kind, t.value) for t in tokenize(src) if t.kind not in ("NL", "EOF")]


def test_transpose_vs_string():
    # ' after an identifier is a transpose, after an operator it starts a string
    assert ("OP", "'") in kinds("y = x';")
    assert ("STR", "abc") in kinds("s = 'abc';")
    assert ("OP", ".'") in kinds("y = x.';")


def test_comments_and_block_comments():
    toks = kinds("a = 1; % comment\n%{\nb = 2;\n%}\nc = 3;")
    ids = [v for k, v in toks if k == "ID"]
    assert ids == ["a", "c"]


def test_numbers():
    vals = [v for k, v in kinds("x = [1 2.5 .5e-3 1e3];") if k == "NUM"]
    assert vals[:4] == ["1", "2.5", ".5e-3", "1e3"]


def test_matrix_whitespace_separates_elements():
    f = parse_source("function y = f(a)\ny = [a -1 a - 1 a(1)];\nend\n", "f.m")
    stmt = f.functions[0].body[0]
    assert isinstance(stmt.value, A.Matrix)
    # MATLAB's space rule: [a -1 a - 1 a(1)] is [a, -1, a-1, a(1)]
    row = stmt.value.rows[0]
    assert [type(e).__name__ for e in row] == ["Id", "Un", "Bin", "Index"]


def test_function_with_arguments_block():
    src = """function y = g(x, n)
arguments
    x (1,8) double {mustBeFinite}
    n (1,1) int32 {mustBePositive}
end
y = x * double(n);
end
"""
    f = parse_source(src, "g.m").functions[0]
    assert f.name == "g" and f.params == ["x", "n"] and f.outputs == ["y"]
    assert [a.name for a in f.arguments] == ["x", "n"]
    assert f.arguments[1].cls == "int32"


def test_control_flow_parses():
    src = """function s = h(x)
s = 0;
for k = 1:numel(x)
    if x(k) > 0
        s = s + x(k);
    elseif x(k) < -1
        s = s - 1;
    else
        continue
    end
end
while s > 10
    s = s / 2;
end
switch round(s)
    case 1
        s = 1;
    case {2, 3}
        s = 2;
    otherwise
        s = 0;
end
end
"""
    f = parse_source(src, "h.m").functions[0]
    assert len(f.body) == 4


def test_unterminated_string_is_reported():
    with pytest.raises((LexError, ParseError)):
        parse_source("function y = f()\ny = 'abc;\nend\n", "f.m")


def test_syntax_error_has_line():
    with pytest.raises(ParseError) as e:
        parse_source("function y = f(x)\ny = x + ;\nend\n", "f.m")
    assert "2" in str(e.value)
