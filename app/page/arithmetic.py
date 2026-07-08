"""Safe arithmetic expression evaluator and definition/reference detection.

Supported operators: + - * / ^ (exponent) ! (postfix factorial),
unary +/-, and parentheses. Supported functions: log(x[, base]),
ln(x), log10(x), sqrt(x), abs(x), round(x[, n]), factorial(x),
max(...), min(...), ceil(x), floor(x), sin(x), cos(x), tan(x).

Arrays: ``[1, 2, 3]`` is a flat list of numbers (elements may themselves be
expressions). Operators broadcast — ``array + 1`` applies to each element,
and ``array + array`` is element-wise when the lengths match. The scalar
functions above map over an array argument (``sqrt([4, 9])`` -> ``[2, 3]``);
aggregates ``sum``, ``average``/``avg``/``mean``, ``median``, and ``count``/
``len`` reduce to one number, accepting either a single array
(``sum([1,2,3])``) or n scalar/array args (``sum(1, 2, 3)``), like
``min``/``max``.

Cross-page references use ``name@page-rel-id`` (handled by ``evaluate`` if
the caller passes a ``resolver`` callback that returns the value).
"""

from __future__ import annotations

import ast
import math
import operator
import re
import statistics

ALLOWED_FUNCTIONS = {
    "log": math.log,
    "ln": math.log,
    "log10": math.log10,
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "factorial": lambda n: math.factorial(int(n)),
    "max": max,
    "min": min,
    "ceil": math.ceil,
    "floor": math.floor,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
}

# min/max take varargs (or one iterable) natively; never map them over an
# array argument the way the per-element scalar functions are mapped.
_VARARG_FUNCS = frozenset({"max", "min"})


def _average(values) -> float:
    return sum(values) / len(values)


# Aggregates reduce an array to one number. Errors (empty array for average/
# median, scalar argument) raise and surface as None via evaluate()'s net.
AGGREGATE_FUNCTIONS = {
    "sum": sum,
    "average": _average,
    "avg": _average,
    "mean": _average,
    "median": statistics.median,
    "count": len,
    "len": len,
}

# Token classes used by the reference scanner (and as parenthesizable units
# for the factorial-rewrite pass).
_FACTORIAL_OPERAND = re.compile(
    r"(\d+\.?\d*|[A-Za-z_]\w*(?:@[\w./-]+)?|\([^()]*\)|\[[^][]*\])!")


def _rewrite_factorials(expr: str) -> str:
    """Turn postfix ``<token>!`` into ``factorial(<token>)`` for ast."""
    prev = None
    while prev != expr:
        prev = expr
        expr = _FACTORIAL_OPERAND.sub(r"factorial(\1)", expr)
    return expr


def _rewrite_env_names(expr: str, env: dict, sink: dict) -> str:
    """Replace any ``env`` key that isn't a valid Python identifier (e.g. a
    sigil-prefixed table cell variable like ``$Budget_A1``) with a synthesized
    identifier, recording the mapping in ``sink`` so the caller can copy the
    value across. Longest keys first so ``$x`` doesn't clobber ``$xy``."""
    bad = sorted((k for k in env if not k.isidentifier()),
                 key=len, reverse=True)
    counter = 0
    for key in bad:
        if key not in expr:
            continue
        synth = f"__envname_{counter}__"
        counter += 1
        expr = expr.replace(key, synth)
        sink[synth] = key
    return expr


_AT_REF = re.compile(r"([A-Za-z_]\w*)@([\w./-]+)")


def _rewrite_cross_page(expr: str, sink: dict) -> str:
    """Replace ``name@page`` tokens with synthesized identifiers, record them
    in ``sink`` so the caller can populate them via the resolver."""
    counter = {"i": 0}

    def replace(match: re.Match) -> str:
        name, page = match.group(1), match.group(2)
        synth = f"__xref_{counter['i']}__"
        counter["i"] += 1
        sink[synth] = (name, page)
        return synth

    return _AT_REF.sub(replace, expr)


_TRIG_FUNCS = frozenset({"sin", "cos", "tan"})


def evaluate(expr: str, env: dict | None = None,
             resolver=None, degrees: bool = False
             ) -> float | int | list | None:
    """Evaluate ``expr`` with ``env`` (name -> number or array).
    ``resolver(name, page)`` is called for cross-page references
    (``name@page``); return the value or None to mark the reference broken.
    When ``degrees`` is True the arguments to sin/cos/tan are converted from
    degrees to radians. Returns a number, an array (list of numbers), or
    None on any error."""
    if not expr or not expr.strip():
        return None
    full_env = dict(env or {})
    try:
        prep = expr.replace("^", "**")
        # Map sigil-prefixed / otherwise non-identifier env names (table cell
        # variables like ``$Budget_A1``) to synthesized identifiers ast can
        # parse, copying their values onto the synth names.
        env_subs: dict = {}
        prep = _rewrite_env_names(prep, full_env, env_subs)
        cross_refs: dict = {}
        prep = _rewrite_cross_page(prep, cross_refs)
        prep = _rewrite_factorials(prep)
        tree = ast.parse(prep, mode="eval")
    except (SyntaxError, ValueError):
        return None
    for synth, key in env_subs.items():
        full_env[synth] = full_env[key]
    for synth, (name, page) in cross_refs.items():
        if resolver is None:
            return None
        value = resolver(name, page)
        if value is None:
            return None
        full_env[synth] = value
    try:
        return _walk(tree.body, full_env, degrees)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


# Operator table for BinOp. Routing every operator through _broadcast keeps
# array semantics uniform AND prevents Python's native list behaviors
# (+ concatenation, * repetition) from leaking through.
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
}


def _broadcast(op, left, right):
    """Apply ``op`` with array broadcasting: scalar∘scalar directly,
    array∘scalar / scalar∘array element-wise, array∘array element-wise when
    the lengths match (error otherwise)."""
    l_arr = isinstance(left, list)
    r_arr = isinstance(right, list)
    if l_arr and r_arr:
        if len(left) != len(right):
            raise ValueError("array length mismatch")
        return [op(a, b) for a, b in zip(left, right)]
    if l_arr:
        return [op(a, right) for a in left]
    if r_arr:
        return [op(left, b) for b in right]
    return op(left, right)


def _to_radians(value):
    if isinstance(value, list):
        return [math.radians(v) for v in value]
    return math.radians(value)


def _walk(node, env, degrees: bool):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("non-numeric constant")
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise KeyError(node.id)
    if isinstance(node, ast.List):
        items = [_walk(element, env, degrees) for element in node.elts]
        if any(not isinstance(v, (int, float)) for v in items):
            raise ValueError("array elements must be numbers")
        return items
    if isinstance(node, ast.UnaryOp):
        value = _walk(node.operand, env, degrees)
        if isinstance(node.op, ast.UAdd):
            return [+v for v in value] if isinstance(value, list) else +value
        if isinstance(node.op, ast.USub):
            return [-v for v in value] if isinstance(value, list) else -value
        raise ValueError("unsupported unary op")
    if isinstance(node, ast.BinOp):
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise ValueError("unsupported binop")
        left = _walk(node.left, env, degrees)
        right = _walk(node.right, env, degrees)
        return _broadcast(op, left, right)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ValueError("indirect call")
        fname = node.func.id
        args = [_walk(arg, env, degrees) for arg in node.args]
        agg = AGGREGATE_FUNCTIONS.get(fname)
        if agg is not None:
            # Accept one array (sum([1,2,3])) or n scalar/array args
            # (sum(1,2,3)), like max/min — flatten everything to one sequence.
            if len(args) == 1 and isinstance(args[0], list):
                seq = args[0]
            else:
                seq = []
                for a in args:
                    seq.extend(a) if isinstance(a, list) else seq.append(a)
            return agg(seq)
        fn = ALLOWED_FUNCTIONS.get(fname)
        if fn is None:
            raise ValueError(f"unknown function: {fname}")
        if degrees and fname in _TRIG_FUNCS:
            args = [_to_radians(a) for a in args]
        # Scalar functions map over an array first argument (trailing args
        # pass through, e.g. round(a, 2)); min/max keep native varargs /
        # single-iterable behavior.
        if (fname not in _VARARG_FUNCS and args
                and isinstance(args[0], list)):
            return [fn(x, *args[1:]) for x in args[0]]
        return fn(*args)
    raise ValueError(f"unsupported node: {type(node).__name__}")


# ---- detection helpers ----------------------------------------------------

# Soft line breaks: Shift+Enter inserts U+2028 (and paragraph-ish U+2029)
# *within* one Qt paragraph, so a definition and a later reference can share a
# block. Python's ``re`` only treats ``\n`` as a line boundary (``.`` happily
# matches U+2028), so the line-based scanners would swallow the rest of the
# block into a definition's RHS. Normalize these to ``\n`` before scanning;
# both are single characters, so every reported offset stays aligned with the
# document.
def _normalize_breaks(text: str) -> str:
    return text.replace(" ", "\n").replace(" ", "\n")


def definition_pattern(sigil: str) -> re.Pattern:
    """A re.MULTILINE pattern that matches ``name = expr`` on its own line.
    When ``sigil`` is non-empty the name must be prefixed with it."""
    prefix = re.escape(sigil) if sigil else ""
    return re.compile(
        rf"(?m)^[ \t]*{prefix}([A-Za-z_]\w*)[ \t]*=[ \t]*(.+?)[ \t]*$"
    )


def find_definitions(text: str, sigil: str) -> list[tuple[int, int, str, str]]:
    """Yield (start, end, name, formula) for every definition line."""
    text = _normalize_breaks(text)
    pattern = definition_pattern(sigil)
    return [
        (m.start(), m.end(), m.group(1), m.group(2))
        for m in pattern.finditer(text)
    ]


# Reference candidates: tokens connected by arithmetic operators. Tokens are
# numbers, identifiers (optionally with @page suffix), parenthesized groups,
# bracketed array literals, and factorialed operands.
_REF_PATTERN = re.compile(
    r"(?<![\w.])"
    r"(?:[A-Za-z_]\w*(?:@[\w./-]+)?|\d+\.?\d*|\([^()]*\)|\[[^][]*\])!?"
    r"(?:[ \t]*[+\-*/^][ \t]*"
    r"(?:[A-Za-z_]\w*(?:@[\w./-]+)?|\d+\.?\d*|\([^()]*\)|\[[^][]*\])!?)+"
)

# Standalone function call (e.g. ``log(8, 2)``), so autosave-auto can convert
# function calls even when they don't reference any user variables.
_FUNC_CALL = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*\([^()]*\)!?")


def reference_pattern(sigil: str = "") -> re.Pattern:
    """Build the multi-token reference pattern, optionally allowing a leading
    ``sigil`` on identifiers (so ``$Budget_A1`` style cell variables match)."""
    pre = rf"(?:{re.escape(sigil)})?" if sigil else ""
    token = (rf"(?:{pre}[A-Za-z_]\w*(?:@[\w./-]+)?"
             r"|\d+\.?\d*|\([^()]*\)|\[[^][]*\])!?")
    return re.compile(
        r"(?<![\w.])"
        + token
        + rf"(?:[ \t]*[+\-*/^][ \t]*{token})+"
    )


def find_reference_candidates(text: str, env_names: set[str],
                              skip_ranges: list[tuple[int, int]],
                              sigil: str = ""
                              ) -> list[tuple[int, int, str]]:
    """Yield (start, end, candidate_text) for substrings that look like
    arithmetic expressions involving at least one name in ``env_names``, plus
    standalone calls to allowed functions, that don't overlap any range in
    ``skip_ranges``. ``sigil`` (if set) lets sigil-prefixed names match."""
    text = _normalize_breaks(text)
    spans: list[tuple[int, int, str]] = []
    ref_pattern = reference_pattern(sigil) if sigil else _REF_PATTERN

    def _overlaps_skip(s: int, e: int) -> bool:
        return any(s < skip_end and e > skip_start
                   for skip_start, skip_end in skip_ranges)

    def _has_name(body: str, name: str) -> bool:
        # Word-ish boundary that also works for sigil-prefixed names (whose
        # leading char is non-word, so \b would fail before it).
        return re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", body) is not None

    if env_names:
        for match in ref_pattern.finditer(text):
            start, end = match.start(), match.end()
            if _overlaps_skip(start, end):
                continue
            body = match.group(0)
            if not any(_has_name(body, name) for name in env_names):
                continue
            spans.append((start, end, body))

    for match in _FUNC_CALL.finditer(text):
        start, end = match.start(), match.end()
        if _overlaps_skip(start, end):
            continue
        # Skip a call already inside a variable-reference span above —
        # tagging it separately would create two overlapping references
        # over the same text.
        if any(start < pe and end > ps for ps, pe, _ in spans):
            continue
        if (match.group(1) not in ALLOWED_FUNCTIONS
                and match.group(1) not in AGGREGATE_FUNCTIONS):
            continue
        spans.append((start, end, match.group(0)))

    spans.sort(key=lambda item: item[0])
    return spans


# Characters that may appear inside an arithmetic expression. ``=``, ``:``,
# ``;``, quotes and newlines are treated as boundaries.
_EXPR_VALID = set(
    "0123456789."
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
    "+-*/^!(),[] \t@"
)
_LEADING_TOKEN = re.compile(r"^(?:[A-Za-z_]\w*|\d+\.?\d*)\s*")


def find_expression_around(line: str, rel: int,
                           env: dict, resolver=None,
                           degrees: bool = False, sigil: str = ""
                           ) -> tuple[int, int, str, object] | None:
    """Find the maximal arithmetic expression around position ``rel`` in
    ``line`` that ``evaluate`` accepts. The right edge is anchored at the
    cursor; the left edge is shrunk one token at a time until the substring
    parses (or the search is exhausted). Used by the evaluate key so
    variable-free expressions (e.g. ``5^3``) and function calls
    (``log(8, 2)``) work without an auto-detect pattern.

    ``sigil`` (if set) is treated as a valid leading identifier character so
    sigil-prefixed names (table cell variables like ``$Budget_A1``) are
    included in the candidate."""
    line = _normalize_breaks(line)
    n = len(line)
    if rel < 0 or rel > n:
        return None
    valid = _EXPR_VALID | set(sigil) if sigil else _EXPR_VALID
    leading = re.compile(rf"^(?:{re.escape(sigil)}?[A-Za-z_]\w*|\d+\.?\d*)\s*") \
        if sigil else _LEADING_TOKEN
    # Anchor the right edge at the cursor so prose to the right (e.g. the
    # word ``here`` in ``I see 5^3 here``) can't be sucked into the candidate.
    end = rel
    start = rel
    while start > 0 and line[start - 1] in valid:
        start -= 1
    # If the cursor sits inside an open bracket/paren (e.g. partway through an
    # array literal), extend the right edge to its matching close so the whole
    # array/group is captured rather than being cut off at the cursor.
    depth = 0
    for ch in line[start:rel]:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
    while depth > 0 and end < n and line[end] in valid:
        if line[end] in "([":
            depth += 1
        elif line[end] in ")]":
            depth -= 1
        end += 1
    while start < end and line[start] in " \t":
        start += 1
    while end > start and line[end - 1] in " \t":
        end -= 1
    if start >= end:
        return None
    s = start
    while s < end:
        candidate = line[s:end].rstrip()
        if candidate:
            value = evaluate(candidate, env, resolver=resolver,
                             degrees=degrees)
            if value is not None:
                return (s, s + len(candidate), candidate, value)
        match = leading.match(line[s:end])
        if match:
            s += match.end()
        else:
            s += 1
        while s < end and line[s] in " \t":
            s += 1
    return None


def format_value(value) -> str:
    """Format an evaluator result for display. The array form re-parses to
    the same array (``evaluate(format_value(v)) == v``), which the editor's
    cascade equality checks rely on."""
    if value is None:
        return "?"
    if isinstance(value, list):
        return "[" + ", ".join(format_value(v) for v in value) + "]"
    if isinstance(value, float):
        if math.isfinite(value) and value == int(value):
            return str(int(value))
        return f"{value:g}"
    return str(value)
