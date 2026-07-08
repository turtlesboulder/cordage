"""Random tools: domain activation/serialization (Qt-free) + editor
integration (insert/extract, click-to-roll, variable publication)."""

import json
import random

import pytest

from page import Page, PageDocument, RandomSpan, RandomSpec, TextBlock
from page.random import (
    RANDOM_CHAR, activate, numeric_result, random_spec_from_dict,
    random_spec_to_dict, sample, shuffle,
)


def _eval_num(env=None):
    """A tiny evaluator good enough for tests: name lookup or float literal."""
    env = env or {}

    def ev(expr):
        expr = expr.strip()
        if expr in env:
            return float(env[expr])
        try:
            return float(expr)
        except ValueError:
            return None
    return ev


# ---- domain ---------------------------------------------------------------

def test_number_roll_within_bounds():
    spec = RandomSpec(kind="number", min_expr="3", max_expr="7")
    rng = random.Random(1)
    for _ in range(50):
        assert activate(spec, _eval_num(), rng=rng) is not None
        assert 3 <= float(spec.result) <= 7
        assert float(spec.result).is_integer()


def test_number_bounds_from_variables():
    spec = RandomSpec(kind="number", min_expr="lo", max_expr="hi")
    rng = random.Random(2)
    result = activate(spec, _eval_num({"lo": 10, "hi": 12}), rng=rng)
    assert result is not None and 10 <= float(result) <= 12


def test_number_bad_bounds_is_none():
    spec = RandomSpec(kind="number", min_expr="nope", max_expr="7")
    assert activate(spec, _eval_num()) is None
    assert spec.result == ""


def test_die_roll():
    spec = RandomSpec(kind="die", sides_expr="20")
    rng = random.Random(3)
    seen = {int(float(activate(spec, _eval_num(), rng=rng)))
            for _ in range(200)}
    assert min(seen) >= 1 and max(seen) <= 20 and len(seen) > 10


def test_spinner_picks_a_section():
    spec = RandomSpec(kind="spinner", sections=["a", "b", "c"])
    rng = random.Random(4)
    result = activate(spec, _eval_num(), rng=rng)
    assert result in ("a", "b", "c")
    assert spec.sections[spec.sel] == result


def test_cards_draw_exhaust_and_auto_reshuffle():
    spec = RandomSpec(kind="cards", cards=["x", "y", "z"])
    rng = random.Random(5)
    drawn = [activate(spec, _eval_num(), rng=rng) for _ in range(3)]
    assert sorted(drawn) == ["x", "y", "z"]  # each card once
    # An exhausted deck reshuffles itself on the next draw.
    fourth = activate(spec, _eval_num(), rng=rng)
    assert fourth in ("x", "y", "z")
    assert len(spec.drawn) == 1 and len(spec.order) == 2
    shuffle(spec, rng)  # manual shuffle still resets everything
    assert len(spec.order) == 3 and spec.drawn == [] and spec.result == ""
    # A deck with no cards at all is the only unrollable state.
    assert activate(RandomSpec(kind="cards"), _eval_num(), rng=rng) is None


def test_weighted_table_respects_zero_weights():
    spec = RandomSpec(kind="table", rows=[["0", "never"], ["5", "always"]])
    rng = random.Random(6)
    for _ in range(50):
        assert activate(spec, _eval_num(), rng=rng) == "always"


def test_weighted_table_chains_and_breaks_cycles():
    outer = RandomSpec(kind="table", name="Outer", rows=[["1", "@Inner"]])
    inner = RandomSpec(kind="table", name="Inner", rows=[["1", "treasure"]])
    cyclic = RandomSpec(kind="table", name="Loop", rows=[["1", "@Loop"]])
    specs = {"Inner": inner, "Loop": cyclic}
    rng = random.Random(7)
    assert activate(outer, _eval_num(), lookup=specs.get, rng=rng) == "treasure"
    # A self-reference falls back to the literal row text instead of looping.
    assert activate(cyclic, _eval_num(), lookup=specs.get, rng=rng) == "@Loop"


def test_sample_does_not_mutate_cards():
    spec = RandomSpec(kind="cards", cards=["x", "y"])
    out = sample(spec, _eval_num(), rng=random.Random(8))
    assert out is not None and out[0] in ("x", "y")
    assert spec.order == [] and spec.drawn == [] and spec.result == ""


def test_numeric_result():
    assert numeric_result(RandomSpec(result="4")) == 4.0
    assert numeric_result(RandomSpec(result="goblin")) is None
    assert numeric_result(RandomSpec(result="")) is None


def test_numeric_result_evaluates_expressions():
    # A text outcome that is an expression resolves through eval_num.
    ev = _eval_num({"num": 3})

    def eval_expr(expr):
        if expr == "num + 5":
            return 8.0
        return ev(expr)
    assert numeric_result(RandomSpec(result="num + 5"), eval_expr) == 8.0
    assert numeric_result(RandomSpec(result="goblin"), ev) is None
    assert numeric_result(RandomSpec(result=""), ev) is None


def test_spec_dict_round_trip():
    spec = RandomSpec(kind="cards", name="Deck", cards=["a", "b"],
                      order=[1], drawn=[0], result="a", sel=0, width=200)
    again = random_spec_from_dict(random_spec_to_dict(spec))
    assert again == spec


def test_page_round_trip(tmp_path):
    spec = RandomSpec(kind="die", name="d6", sides_expr="6", result="4")
    doc = PageDocument(blocks=[TextBlock(
        text=f"roll: {RANDOM_CHAR}", randoms=[RandomSpan(6, spec)])])
    page = Page(tmp_path / "T.cordage")
    page.write_document(doc)
    loaded = page.read_document()
    assert loaded.blocks[0].randoms == [RandomSpan(6, spec)]
    # The JSON stays tidy: only die-relevant fields are written.
    data = json.loads(page.path.read_text(encoding="utf-8"))
    rn = data["blocks"][0]["randoms"][0]
    assert set(rn["spec"]) == {"kind", "name", "sides", "result"}


# ---- editor ---------------------------------------------------------------

pytestmark_gui = pytest.mark.gui


@pytest.mark.gui
def test_insert_and_extract_random(editor):
    editor.insert_random(RandomSpec(kind="spinner", sections=["a", "b"]))
    randoms = [rn for b in editor.to_document().blocks
               if isinstance(b, TextBlock) for rn in b.randoms]
    assert len(randoms) == 1
    assert randoms[0].spec.kind == "spinner"
    assert randoms[0].spec.sections == ["a", "b"]


@pytest.mark.gui
def test_activate_random_commits_result(editor):
    editor.insert_random(RandomSpec(kind="die", sides_expr="6"))
    start, spec = next(iter(editor._iter_random_frags()))
    editor.activate_random(start, spec)
    _s, after = next(iter(editor._iter_random_frags()))
    assert 1 <= float(after.result) <= 6


@pytest.mark.gui
def test_named_random_publishes_variable(editor):
    editor.set_document(PageDocument(blocks=[TextBlock(
        text=f"{RANDOM_CHAR}\n",
        randoms=[RandomSpan(0, RandomSpec(kind="die", name="hp",
                                          result="4"))])]))
    env = editor._build_env()
    assert env.get("hp") == 4.0


@pytest.mark.gui
def test_named_spinner_expression_result_publishes(editor):
    # The spinner landed on "num + 5"; with num defined on the page, the
    # tool's variable resolves to the evaluated value (was "?" before).
    editor.set_document(PageDocument(blocks=[TextBlock(
        text=f"num = 3\n{RANDOM_CHAR}",
        randoms=[RandomSpan(8, RandomSpec(
            kind="spinner", name="spinner", sections=["num + 5"],
            result="num + 5", sel=0))])]))
    assert editor._build_env().get("spinner") == 8.0


@pytest.mark.gui
def test_cards_click_reshuffles_when_empty(editor):
    editor.random_animations_enabled = False
    editor.insert_random(RandomSpec(kind="cards", cards=["a", "b"],
                                    order=[], drawn=[0, 1], result="b",
                                    sel=1))
    start, spec = next(iter(editor._iter_random_frags()))
    editor.activate_random(start, spec)  # exhausted: reshuffles and draws
    _s, after = next(iter(editor._iter_random_frags()))
    assert after.result in ("a", "b")
    assert len(after.drawn) == 1 and len(after.order) == 1


@pytest.mark.gui
def test_spinner_animation_tags_final_spec(editor):
    # Even mid-animation, the poster's stored spec is the committed outcome
    # (a save during the spin persists the real result).
    editor.insert_random(RandomSpec(kind="spinner", sections=["a", "b"]))
    start, spec = next(iter(editor._iter_random_frags()))
    editor.activate_random(start, spec)  # starts the spin (frame 0 applied)
    _s, after = next(iter(editor._iter_random_frags()))
    assert after.result in ("a", "b") and after.sel >= 0
    editor._finish_random_anim()  # lands it without waiting for the timer
    assert editor._rand_anim is None


@pytest.mark.gui
def test_tool_output_feeds_definition_feeds_tool(editor):
    # spinner1 -> num = spinner1 + 5 -> spinner2 option "num + 10".
    # The mutual dependency (a definition on a tool, and a tool on that
    # definition) resolves via the env fixpoint.
    text = f"{RANDOM_CHAR}\nnum = spinner1 + 5\n{RANDOM_CHAR}"
    editor.set_document(PageDocument(blocks=[TextBlock(
        text=text,
        randoms=[
            RandomSpan(0, RandomSpec(kind="spinner", name="spinner1",
                                     sections=["7"], result="7", sel=0)),
            RandomSpan(text.index(RANDOM_CHAR, 1),
                       RandomSpec(kind="spinner", name="spinner2",
                                  sections=["num + 10"], result="num + 10",
                                  sel=0)),
        ])]))
    env = editor._build_env()
    assert env["spinner1"] == 7
    assert env["num"] == 12
    assert env["spinner2"] == 22


@pytest.mark.gui
def test_tool_chains_directly_through_another_tool(editor):
    # No intermediate definition: spinner2's option reads spinner1 directly.
    text = f"{RANDOM_CHAR}\n{RANDOM_CHAR}"
    editor.set_document(PageDocument(blocks=[TextBlock(
        text=text,
        randoms=[
            RandomSpan(0, RandomSpec(kind="spinner", name="a",
                                     sections=["3"], result="3", sel=0)),
            RandomSpan(2, RandomSpec(kind="spinner", name="b",
                                     sections=["a * 4"], result="a * 4",
                                     sel=0)),
        ])]))
    env = editor._build_env()
    assert env["a"] == 3 and env["b"] == 12


@pytest.mark.gui
def test_exhausted_deck_click_plays_shuffle_then_draw(editor):
    editor.insert_random(RandomSpec(kind="cards", cards=["a", "b"],
                                    order=[], drawn=[0, 1], result="b",
                                    sel=1))
    start, spec = next(iter(editor._iter_random_frags()))
    editor.activate_random(start, spec)
    st = editor._rand_anim
    assert st is not None
    assert [mode for mode, _spec in st["stages"]] == ["shuffle", "draw"]
    # The draw stage's display state is the freshly shuffled full deck.
    mid = st["stages"][1][1]
    assert len(mid.order) == 2 and mid.drawn == []
    editor._finish_random_anim()
    _s, after = next(iter(editor._iter_random_frags()))
    assert len(after.drawn) == 1 and len(after.order) == 1


@pytest.mark.gui
def test_shuffle_animation_lands_full_deck(editor):
    editor.insert_random(RandomSpec(kind="cards", cards=["a", "b", "c"],
                                    order=[2], drawn=[0, 1], result="b",
                                    sel=1))
    start, spec = next(iter(editor._iter_random_frags()))
    editor.shuffle_random(start, spec)  # animates
    editor._finish_random_anim()
    _s, after = next(iter(editor._iter_random_frags()))
    assert sorted(after.order) == [0, 1, 2] and after.drawn == []
    assert after.result == "" and after.sel == -1


@pytest.mark.gui
def test_random_bounds_use_page_variables(editor):
    editor.set_document(PageDocument(blocks=[TextBlock(
        text=f"n = 5\n{RANDOM_CHAR}",
        randoms=[RandomSpan(6, RandomSpec(kind="number", min_expr="n",
                                          max_expr="n"))])]))
    start, spec = next(iter(editor._iter_random_frags()))
    editor.activate_random(start, spec)
    _s, after = next(iter(editor._iter_random_frags()))
    assert after.result == "5"
