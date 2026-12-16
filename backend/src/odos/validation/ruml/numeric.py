"""Exact-or-refuse scaled integers for RUML (feasibility condition C3).

RUML evaluates `ruml:query` with JSONata, whose numbers are IEEE doubles: 3 × 170.7 + 277.9 is 789.9999999999999, not
790. Every quantity is therefore sent to the engine as an integer number of steps of a declared resolution (lengths in
micrometres by default). Integers up to 2^53 - 1 are exact in a double, and sums and integer multiples of them stay
exact as long as every intermediate value stays below that bound, which the converter checks statically.

A value that is not a whole number of steps, lies outside the declared bounds, has an offset unit (°C) or another
dimension is REFUSED with a reason, never rounded. A refused input value becomes missing data (needs data); a refused
constant in a rule makes the rule unsupported (needs review)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from odos.rule_json import units

SAFE_INTEGER = 2**53 - 1  # the largest integer n for which every integer in [-n, n] is exact in an IEEE double


class RefusedValue(ValueError):
    """A value that cannot be represented exactly within the declared resolution and bounds."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code  # not_a_number | unknown_unit | offset_unit | wrong_dimension | not_exact | out_of_bounds


@dataclass(frozen=True)
class Resolution:
    """The integer grid of one dimension: one step is `step` base units (SI); |steps| must not exceed `max_abs_steps`."""

    dim: units.Dim
    step: Fraction
    label: str
    max_abs_steps: int

    def __post_init__(self) -> None:
        if self.step <= 0:
            raise ValueError("a resolution step must be positive")
        if not 0 < self.max_abs_steps <= SAFE_INTEGER:
            raise ValueError("max_abs_steps must be in (0, 2^53 - 1]")


LENGTH = units.parse("m").dim
AREA = units.parse("m2").dim
ANGLE = units.parse("deg").dim
TIME = units.parse("s").dim
DIMENSIONLESS = units.DIMENSIONLESS

# The prototype's declared grids (an explicit policy, not a tolerance). Each bound keeps every value below 2^53:
#   lengths     1 µm        at most 10^12 µm (1000 km)
#   areas       0.01 mm²    at most 10^14 steps (1 km² = 100 ha). Fine enough for conductor cross-sections (0.75 mm²)
#                           and coarse enough for land (ha); the larger bound still leaves room below 2^53 for a
#                           comparison with a constant of denominator up to 90 (2.5 % = 1/40, 1/8). Every unit of the
#                           dimension length^2 (mm², cm², m², ha, km²) is converted exactly by the unit registry. An area
#                           is never the product of two lengths here: a product of two measured values stays
#                           unsupported (its scale is not declared)
#   angles      1 µ°        at most 10^12 µ° (10^6 degrees)
#   durations   1 µs        at most 10^12 µs (about 11.6 days)
#   numbers     whole numbers only, at most 10^12
# A twin value that is not a whole number of steps is refused (needs data), never rounded. Rule constants may be any
# exact rational (0.15, 4.5 s): the converter keeps them as fractions and compares by cross-multiplication. Every other
# dimension (volume, pressure, power, ...) has no grid and is refused with the reason "no resolution declared".
# Calendar dates are whole days since 1970-01-01 (proleptic Gregorian); differences of dates and durations of whole
# days or weeks are whole days. Both are their own grids, so a date is never compared with a length of time in seconds
# and a calendar year or month (not a fixed number of days) never meets a day count.
DATE = Resolution(TIME, Fraction(86400), "date (days since 1970-01-01)", 10**7)
DAYS = Resolution(TIME, Fraction(86400), "d (whole days)", 10**7)

DEFAULT_POLICY: dict[units.Dim, Resolution] = {
    LENGTH: Resolution(LENGTH, Fraction(1, 10**6), "um", 10**12),
    AREA: Resolution(AREA, Fraction(1, 10**8), "0.01mm2", 10**14),
    ANGLE: Resolution(ANGLE, Fraction(1, 10**6), "udeg", 10**12),
    TIME: Resolution(TIME, Fraction(1, 10**6), "us", 10**12),
    DIMENSIONLESS: Resolution(DIMENSIONLESS, Fraction(1), "1", 10**12),
}


def exact_number(value: object) -> Fraction:
    """The exact value of a JSON number. Decimals (from `json.load(parse_float=Decimal)`) and ints are exact; a float is
    read as its shortest decimal representation, as the Rule JSON unit registry does. Booleans and strings are refused."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, Fraction)):
        raise RefusedValue("not_a_number", f"not a number: {value!r}")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise RefusedValue("not_a_number", f"not a finite number: {value!r}")
        return Fraction(value)
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        raise RefusedValue("not_a_number", f"not a finite number: {value!r}")
    return units.exact(value)


def resolution_for(unit_code: str, policy: dict[units.Dim, Resolution] = DEFAULT_POLICY) -> Resolution:
    try:
        unit = units.parse(unit_code)
    except units.UnknownUnit as exc:
        raise RefusedValue("unknown_unit", str(exc)) from exc
    if unit.offset:
        raise RefusedValue("offset_unit", f"unit {unit_code!r} has an offset scale; differences and sums are not supported")
    if unit.dim not in policy:
        raise RefusedValue("wrong_dimension", f"no resolution declared for the dimension {units.describe(unit.dim)} of {unit_code!r}")
    return policy[unit.dim]


def to_fraction_steps(value: object, unit_code: str, resolution: Resolution) -> Fraction:
    """`value` in `unit_code` as an exact (possibly fractional) number of resolution steps; for rule constants."""
    number = exact_number(value)
    try:
        unit = units.parse(unit_code)
    except units.UnknownUnit as exc:
        raise RefusedValue("unknown_unit", str(exc)) from exc
    if unit.offset:
        raise RefusedValue("offset_unit", f"unit {unit_code!r} has an offset scale")
    if unit.dim != resolution.dim:
        raise RefusedValue("wrong_dimension", f"{unit_code!r} is {units.describe(unit.dim)}, expected {units.describe(resolution.dim)}")
    return number * unit.factor / resolution.step


def to_steps(value: object, unit_code: str, resolution: Resolution) -> int:
    """`value` in `unit_code` as a whole number of resolution steps, or RefusedValue. Never rounds."""
    number = exact_number(value)
    try:
        unit = units.parse(unit_code)
    except units.UnknownUnit as exc:
        raise RefusedValue("unknown_unit", str(exc)) from exc
    if unit.offset:
        raise RefusedValue("offset_unit", f"unit {unit_code!r} has an offset scale")
    if unit.dim != resolution.dim:
        raise RefusedValue("wrong_dimension", f"{unit_code!r} is {units.describe(unit.dim)}, expected {units.describe(resolution.dim)}")
    steps = number * unit.factor / resolution.step
    if steps.denominator != 1:
        raise RefusedValue("not_exact", f"{value} {unit_code} is not a whole number of {resolution.label} steps")
    if abs(steps.numerator) > resolution.max_abs_steps:
        raise RefusedValue("out_of_bounds", f"{value} {unit_code} exceeds the bound of {resolution.max_abs_steps} {resolution.label}")
    return steps.numerator
