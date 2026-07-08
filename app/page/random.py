"""Inline randomization tools for a page.

A random tool is an inline object (a single U+FFFC char in the owning
``TextBlock``'s text, like a chart) carrying a ``RandomSpec``. Five kinds:

- ``number`` — a value between ``min_expr`` and ``max_expr``.
- ``die``    — 1..``sides_expr`` (rendered as a die).
- ``spinner``— one of ``sections`` (rendered as a wheel).
- ``cards``  — a deck of ``cards``; activation draws the next card from the
  shuffled ``order`` (``drawn`` counts cards already taken).
- ``table``  — one of ``rows`` (``[weight_expr, text]``) picked by weight.
  A row whose text is ``@Name`` chains into the tool named ``Name`` — its
  result becomes this roll's result (cycles fall back to the literal text).

Numeric bounds/weights are arithmetic *expressions*: the caller supplies
``eval_num(expr) -> float | None`` (the editor wraps its page env), so a die
can have ``sides = dragons * 2``. A tool with a ``name`` whose ``result``
parses as a number publishes it as a page variable (the editor folds
``numeric_result`` into its env), so rolls cascade into expressions.

Activation itself lives here (``activate`` / ``sample``) so the randomness is
testable headlessly; the editor only renders and commits. Pure data + stdlib
``random`` — no Qt.
"""

from __future__ import annotations

import math
import random as _random
from dataclasses import dataclass, field

# Same object-replacement character images/videos/charts use (U+FFFC).
RANDOM_CHAR = "￼"

RANDOM_KINDS = ("number", "die", "spinner", "cards", "table")

# Per-kind default poster sizes (spec width/height 0 means "use these").
DEFAULT_SIZES = {
    "number": (240, 110),
    "die": (150, 160),
    "spinner": (280, 300),
    "cards": (280, 170),
    "table": (300, 180),
}


@dataclass
class RandomSpec:
    """Configuration + state for one random tool. Only the fields relevant to
    ``kind`` are meaningful (and serialized). ``result`` is the last outcome's
    display text; ``sel`` the winning index (section/row/card) for rendering."""

    kind: str = "number"
    name: str = ""                 # optional: variable name / @chain target
    min_expr: str = "1"            # number
    max_expr: str = "100"          # number
    whole: bool = True             # number: integers only
    sides_expr: str = "6"          # die
    sections: list[str] = field(default_factory=list)   # spinner
    cards: list[str] = field(default_factory=list)      # cards: deck texts
    order: list[int] = field(default_factory=list)      # cards: remaining draw order
    drawn: list[int] = field(default_factory=list)      # cards: taken, in draw order
    rows: list[list[str]] = field(default_factory=list) # table: [weight_expr, text]
    result: str = ""
    sel: int = -1
    width: int = 0                 # 0 = kind default
    height: int = 0


@dataclass
class RandomSpan:
    """An inline random tool at offset ``start`` in the owning block's text."""

    start: int
    spec: RandomSpec = field(default_factory=RandomSpec)


def default_size(spec: RandomSpec) -> tuple[int, int]:
    dw, dh = DEFAULT_SIZES.get(spec.kind, DEFAULT_SIZES["number"])
    return (spec.width or dw, spec.height or dh)


def random_spec_to_dict(spec: RandomSpec) -> dict:
    """Plain-dict form of a spec, omitting fields irrelevant to its kind so
    the on-disk JSON stays tidy."""
    data: dict = {"kind": spec.kind}
    if spec.name:
        data["name"] = spec.name
    if spec.kind == "number":
        data["min"] = spec.min_expr
        data["max"] = spec.max_expr
        if not spec.whole:
            data["whole"] = False
    elif spec.kind == "die":
        data["sides"] = spec.sides_expr
    elif spec.kind == "spinner":
        data["sections"] = list(spec.sections)
    elif spec.kind == "cards":
        data["cards"] = list(spec.cards)
        if spec.order:
            data["order"] = list(spec.order)
        if spec.drawn:
            data["drawn"] = list(spec.drawn)
    elif spec.kind == "table":
        data["rows"] = [[w, t] for w, t in spec.rows]
    if spec.result:
        data["result"] = spec.result
    if spec.sel >= 0:
        data["sel"] = spec.sel
    if spec.width:
        data["width"] = spec.width
    if spec.height:
        data["height"] = spec.height
    return data


def random_spec_from_dict(data: dict) -> RandomSpec:
    if not isinstance(data, dict):
        data = {}
    kind = str(data.get("kind", "number"))
    if kind not in RANDOM_KINDS:
        kind = "number"
    rows = []
    for row in data.get("rows", []):
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            rows.append([str(row[0]), str(row[1])])
    return RandomSpec(
        kind=kind,
        name=str(data.get("name", "")),
        min_expr=str(data.get("min", "1")),
        max_expr=str(data.get("max", "100")),
        whole=bool(data.get("whole", True)),
        sides_expr=str(data.get("sides", "6")),
        sections=[str(s) for s in data.get("sections", [])],
        cards=[str(c) for c in data.get("cards", [])],
        order=[int(i) for i in data.get("order", [])],
        drawn=[int(i) for i in data.get("drawn", [])],
        rows=rows,
        result=str(data.get("result", "")),
        sel=int(data.get("sel", -1)),
        width=int(data.get("width", 0) or 0),
        height=int(data.get("height", 0) or 0),
    )


# ---- activation ------------------------------------------------------------

def _fmt(value: float) -> str:
    """Display form of a numeric outcome (whole floats shown as ints)."""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.6g}"


def numeric_result(spec: RandomSpec, eval_num=None) -> float | None:
    """The last result as a number (this is what a named tool publishes as a
    page variable). A non-literal result (a spinner section / card / table row
    reading e.g. ``num + 5``) is resolved through ``eval_num`` when given, so
    text outcomes that are arithmetic expressions still publish a value."""
    try:
        return float(spec.result)
    except (TypeError, ValueError):
        pass
    if eval_num is not None and spec.result.strip():
        return eval_num(spec.result)
    return None


def _remaining(spec: RandomSpec) -> list[int]:
    """Card indices a draw could produce. An empty ``order`` means the deck
    would (re)shuffle on the next draw, so every card is possible."""
    if spec.order:
        return list(spec.order)
    return list(range(len(spec.cards)))


def sample(spec: RandomSpec, eval_num, lookup=None, rng=None,
           _seen: set | None = None) -> tuple[str, int] | None:
    """One random outcome as ``(display_text, sel_index)`` WITHOUT mutating
    ``spec`` (chained @-references peek, they don't draw). Returns None when
    the spec can't produce a result (bad bounds, empty deck, zero weights).

    ``eval_num(expr) -> float | None`` resolves arithmetic expressions;
    ``lookup(name) -> RandomSpec | None`` resolves ``@Name`` table chains."""
    rng = rng or _random
    if spec.kind == "number":
        lo, hi = eval_num(spec.min_expr), eval_num(spec.max_expr)
        if lo is None or hi is None:
            return None
        if lo > hi:
            lo, hi = hi, lo
        if spec.whole:
            lo_i, hi_i = math.ceil(lo), math.floor(hi)
            if lo_i > hi_i:
                return None
            return (_fmt(rng.randint(lo_i, hi_i)), -1)
        return (_fmt(rng.uniform(lo, hi)), -1)
    if spec.kind == "die":
        sides = eval_num(spec.sides_expr)
        if sides is None or int(sides) < 2:
            return None
        return (_fmt(rng.randint(1, int(sides))), -1)
    if spec.kind == "spinner":
        if not spec.sections:
            return None
        sel = rng.randrange(len(spec.sections))
        return (spec.sections[sel], sel)
    if spec.kind == "cards":
        remaining = _remaining(spec)
        if not remaining:
            return None
        sel = rng.choice(remaining)
        return (spec.cards[sel], sel)
    if spec.kind == "table":
        return _sample_table(spec, eval_num, lookup, rng, _seen or set())
    return None


def _sample_table(spec: RandomSpec, eval_num, lookup, rng,
                  seen: set) -> tuple[str, int] | None:
    weights = []
    for w_expr, _text in spec.rows:
        w = eval_num(w_expr) if w_expr.strip() else 1.0
        weights.append(max(0.0, w) if w is not None else 0.0)
    total = sum(weights)
    if total <= 0:
        return None
    pick = rng.uniform(0, total)
    sel = len(weights) - 1
    acc = 0.0
    for i, w in enumerate(weights):
        acc += w
        if pick <= acc and w > 0:
            sel = i
            break
    text = spec.rows[sel][1]
    # ``@Name`` chains into another tool; a cycle or unknown name falls back
    # to the literal row text.
    if text.startswith("@") and lookup is not None:
        target_name = text[1:].strip()
        if target_name and target_name not in seen:
            target = lookup(target_name)
            if target is not None:
                sub = sample(target, eval_num, lookup, rng,
                             seen | {target_name})
                if sub is not None:
                    return (sub[0], sel)
    return (text, sel)


def activate(spec: RandomSpec, eval_num, lookup=None, rng=None) -> str | None:
    """Roll and COMMIT: write the outcome into ``spec.result``/``spec.sel``
    (cards actually draw — the drawn card leaves ``order``). Returns the
    result text, or None when nothing could be rolled."""
    rng = rng or _random
    if spec.kind == "cards":
        if not spec.cards:
            return None
        if not spec.order:
            # A fresh deck shuffles implicitly on the first draw, and an
            # exhausted one reshuffles itself instead of refusing.
            shuffle(spec, rng)
        sel = spec.order.pop(0)
        spec.drawn.append(sel)
        spec.sel = sel
        spec.result = spec.cards[sel]
        return spec.result
    out = sample(spec, eval_num, lookup, rng)
    if out is None:
        return None
    spec.result, spec.sel = out
    return spec.result


def shuffle(spec: RandomSpec, rng=None) -> None:
    """Return every card to the deck and shuffle (cards kind only)."""
    rng = rng or _random
    spec.order = list(range(len(spec.cards)))
    rng.shuffle(spec.order)
    spec.drawn = []
    spec.result = ""
    spec.sel = -1


__all__ = ["RandomSpec", "RandomSpan", "RANDOM_CHAR", "RANDOM_KINDS",
           "random_spec_to_dict", "random_spec_from_dict", "default_size",
           "sample", "activate", "shuffle", "numeric_result"]
