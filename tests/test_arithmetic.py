"""Tests for the safe arithmetic evaluator and detection helpers (Qt-free)."""

import math

import pytest

from page.arithmetic import (
    evaluate, find_definitions, find_expression_around,
    find_reference_candidates, format_value,
)

LS = chr(0x2028)  # soft line break (Shift+Enter)


@pytest.mark.parametrize("expr,expected", [
    ("1 + 2 * 3", 7),
    ("2 ^ 10", 1024),
    ("5!", 120),
    ("-3 + abs(-4)", 1),
    ("log(8, 2)", 3.0),
    ("sqrt(9)", 3.0),
    ("max(1, 9, 4)", 9),
    ("round(3.14159, 2)", 3.14),
])
def test_scalar_evaluation(expr, expected):
    assert evaluate(expr) == expected


def test_arrays_and_broadcast():
    assert evaluate("[1, 2, 3] + 1") == [2, 3, 4]
    assert evaluate("[1, 2, 3] * 2") == [2, 4, 6]
    assert evaluate("[1, 2, 3] + [10, 20, 30]") == [11, 22, 33]
    assert evaluate("[1, 2] + [1, 2, 3]") is None  # length mismatch -> error -> None
    assert evaluate("sqrt([4, 9])") == [2, 3]


def test_aggregates_accept_array_or_n_args():
    assert evaluate("sum([1, 2, 3])") == 6
    assert evaluate("sum(1, 2, 3)") == 6
    assert evaluate("average(1, 2, 3)") == 2
    assert evaluate("median([1, 2, 3, 4])") == 2.5
    assert evaluate("count(1, 2, 3)") == 3


def test_errors_return_none():
    assert evaluate("1 / 0") is None
    assert evaluate("undefined_var * 2") is None
    assert evaluate("(") is None


def test_degrees_trig():
    assert evaluate("sin(90)", degrees=True) == pytest.approx(1.0)
    assert evaluate("sin(1.5707963267948966)", degrees=False) == pytest.approx(1.0)


def test_cross_page_resolver():
    def resolver(name, page):
        return {"x": 5}.get(name) if page == "Other" else None
    assert evaluate("x@Other * 2", resolver=resolver) == 10
    assert evaluate("x@Missing", resolver=resolver) is None


def test_sigil_prefixed_env_names():
    # table cell variables aren't valid identifiers; the evaluator rewrites them
    assert evaluate("$T_A1 + $T_B1", {"$T_A1": 5, "$T_B1": 7}) == 12


def test_find_definitions_basic_and_sigil():
    defs = find_definitions("a = 1\nb = a + 2\nnot a def", "")
    assert [(d[2], d[3]) for d in defs] == [("a", "1"), ("b", "a + 2")]
    sig = find_definitions("$x = 9\ny = 1", "$")
    assert [(d[2], d[3]) for d in sig] == [("x", "9")]


def test_find_definitions_normalizes_soft_break():
    # a definition and a reference sharing one paragraph (Shift+Enter)
    defs = find_definitions("xs = [1, 2, 3]" + LS + "xs * 2", "")
    assert len(defs) == 1 and defs[0][2] == "xs" and defs[0][3] == "[1, 2, 3]"


def test_find_expression_around_anchors_and_brackets():
    line = "I see 5^3 here"
    res = find_expression_around(line, line.index("3") + 1, {})
    assert res is not None and res[2] == "5^3" and res[3] == 125
    # cursor INSIDE an array literal still captures the whole array
    arr = "y = [1, 2, 3]"
    res2 = find_expression_around(arr, arr.index("2"), {})
    assert res2 is not None and res2[3] == [1, 2, 3]


def test_find_reference_candidates():
    spans = find_reference_candidates("total = days * 24", {"days"}, [])
    assert any("days * 24" in body for _s, _e, body in spans)


def test_format_value_array_roundtrip():
    for v in (5, 3.5, [1, 2, 3], [1.5, 2.0]):
        assert evaluate(format_value(v)) == v
    assert format_value(None) == "?"
    assert math.isclose(evaluate(format_value(1 / 3)), 1 / 3, rel_tol=1e-3)
