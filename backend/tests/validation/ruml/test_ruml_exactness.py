"""Safety of generated JSONata leaves and exact-or-refuse scaled integers: unguarded or unsafe expressions and inexact
numbers are rejected before any document reaches the engine."""

from decimal import Decimal
from fractions import Fraction

from odos.validation.ruml import expressions as X
from odos.validation.ruml.errors import UnsafeExpression
from odos.validation.ruml.numeric import DEFAULT_POLICY, LENGTH, RefusedValue, Resolution, resolution_for, SAFE_INTEGER, to_steps
import pytest


DECLARED = {"n": None, "b": None, "xs": {"h", "a"}, "xs__recorded": None}


def guarded(ref, body):
    return X.Cond(X.And((X.Exists(X.Ref(ref)),)), body, X.Null())


def test_a_guarded_comparison_renders():
    text = X.check_leaf(guarded("n", X.Cmp(">=", X.Ref("n"), X.Num(5))), DECLARED)
    assert text == "(($exists(n)) ? (n >= 5) : null)"


def test_guard_in_the_same_conjunction_counts():
    expr = X.Cond(X.Bool(True), X.And((X.Exists(X.Ref("b")), X.Cmp("=", X.Ref("b"), X.Bool(True)))), X.Null())
    X.check_leaf(expr, DECLARED)


@pytest.mark.parametrize("expr", [
    X.Cond(X.Bool(True), X.Cmp("=", X.Ref("n"), X.Num(5)), X.Null()),  # `absent = 5` is false in JSONata
    X.Cond(X.And((X.Exists(X.Ref("b")),)), X.Cmp("=", X.Ref("n"), X.Num(5)), X.Null()),  # guards the wrong datapoint
    X.Cond(X.And((X.Exists(X.Ref("n")),)), X.Num(1), X.Cmp("=", X.Ref("n"), X.Num(5))),  # use in the else branch
    X.Cmp(">=", X.Ref("n"), X.Num(5)),  # not `guard ? body : null`
])
def test_unguarded_datapoints_are_rejected(expr):
    with pytest.raises(UnsafeExpression):
        X.check_leaf(expr, DECLARED)


def quantifier(recorded=True, field_guard=True):
    p = X.Cmp("<", X.Field("h"), X.Num(1))
    pred = X.And((X.Exists(X.Field("h")), X.Not(p))) if field_guard else X.Not(p)
    count = X.Cmp(">", X.Count(X.Filter(X.Ref("xs"), pred)), X.Num(0))
    test = X.Recorded("xs__recorded", "xs") if recorded else X.Bool(True)
    return X.Cond(test, X.Cond(count, X.Bool(False), X.Bool(True)), X.Null())


def test_collections_need_their_recorded_flag_and_item_guards():
    X.check_leaf(quantifier(), DECLARED)
    with pytest.raises(UnsafeExpression, match="recorded flag"):
        X.check_leaf(quantifier(recorded=False), DECLARED)  # [] and absent look alike: $count(absent) = 0
    with pytest.raises(UnsafeExpression, match="item field 'h' is used without"):
        X.check_leaf(quantifier(field_guard=False), DECLARED)


@pytest.mark.parametrize(("expr", "message"), [
    (guarded("n", X.Cmp("=", X.Ref("Bad Name"), X.Num(1))), "identifier"),
    (guarded("n", X.Cmp("~>", X.Ref("n"), X.Num(1))), "comparison"),
    (guarded("n", X.Cmp("=", X.Arith("/", (X.Ref("n"), X.Num(2))), X.Num(1))), "arithmetic"),
    (guarded("zz", X.Cmp("=", X.Ref("zz"), X.Num(1))), "not declared"),
    (guarded("n", X.Cmp("=", X.Ref("n"), X.Num(1.5))), "not an integer"),
    (guarded("n", X.Cmp("=", X.Field("h"), X.Num(1))), "outside a filter"),
])
def test_other_unsafe_constructs_are_rejected(expr, message):
    with pytest.raises(UnsafeExpression, match=message):
        X.check_leaf(expr, DECLARED)


def test_string_literals_are_escaped_and_cannot_inject_functions():
    evil = 'x" or $map(n, function($v){$v}) or "'
    text = X.check_leaf(guarded("n", X.Cmp("=", X.Ref("n"), X.Str(evil))), DECLARED)
    assert '\\"' in text and text.count('"') == 4  # the quote stays inside one escaped string literal


UM = DEFAULT_POLICY[LENGTH]


@pytest.mark.parametrize(("value", "unit", "steps"), [
    (790, "mm", 790_000), (Decimal("170.7"), "mm", 170_700), (Decimal("277.9"), "mm", 277_900), (1.03, "m", 1_030_000),
    (Decimal("0.001"), "mm", 1), (-5, "mm", -5_000), (Fraction(1, 2), "mm", 500), (3, "um", 3)])
def test_exact_values_scale_to_whole_steps(value, unit, steps):
    assert to_steps(value, unit, UM) == steps


def test_the_float_trap_of_the_feasibility_test_is_exact_in_steps():
    # 3 * 170.7 + 277.9 is 789.9999999999999 in doubles; in micrometres it is exactly 790000
    assert 3 * to_steps(Decimal("170.7"), "mm", UM) + to_steps(Decimal("277.9"), "mm", UM) == 790_000
    assert 3 * 170.7 + 277.9 != 790  # the reason for this module


@pytest.mark.parametrize(("value", "unit", "code"), [
    (Decimal("277.8999999"), "mm", "not_exact"),  # 0.1 µm: refused, never rounded (feasibility case N01)
    (Decimal("0.0005"), "mm", "not_exact"),
    (10**13, "mm", "out_of_bounds"),
    (True, "mm", "not_a_number"), ("172", "mm", "not_a_number"), (Decimal("NaN"), "mm", "not_a_number"),
    (float("inf"), "mm", "not_a_number"),
    (5, "s", "wrong_dimension"), (5, "Cel", "offset_unit"), (5, "furlong", "unknown_unit")])
def test_values_that_are_not_exact_or_safe_are_refused(value, unit, code):
    with pytest.raises(RefusedValue) as exc:
        to_steps(value, unit, UM)
    assert exc.value.code == code


def test_resolution_requires_a_declared_dimension():
    assert resolution_for("mm") is UM
    assert resolution_for("m2") is resolution_for("ha") is resolution_for("mm²")  # one grid for every area unit
    assert resolution_for("cm2").step == Fraction(1, 10**8)  # 0.01 mm²
    with pytest.raises(RefusedValue, match="no resolution"):
        resolution_for("m3")  # volumes have no declared grid
    with pytest.raises(RefusedValue, match="no resolution"):
        resolution_for("A")  # nor electric currents


def test_resolution_bounds_are_checked():
    with pytest.raises(ValueError):
        Resolution(LENGTH, Fraction(1, 10**6), "um", SAFE_INTEGER + 1)
    with pytest.raises(ValueError):
        Resolution(LENGTH, Fraction(0), "um", 10)
