"""Unit registry of Rule JSON 3.0: dimensional analysis and exact conversion.

A unit code is a product of atomic units with optional SI prefix and integer exponent, one `/` for division and `.` for
multiplication (UCUM style without spaces): `mm`, `m2`, `kN/m2`, `W/(m2.K)`, `m3/h`. Every atomic unit has a dimension
(a vector of base dimensions) and an exact factor to its base unit. Values are converted with `fractions.Fraction`, so a
comparison at a boundary is exact: 1.03 m == 1030 mm, 37.001 deg > 37 deg, and no tolerance can turn a value on the
wrong side of a normative threshold into a compliant one.

A unit that is not registered is an error (`UnknownUnit`), never dimensionless. The registry is extensible with
`register()`. Calendar months and years have their own dimension: their length in days varies, so they are not converted
to seconds. Offset scales (Cel) convert for comparison of absolute values; the validator reports arithmetic on them.
Logarithmic levels (dB) are their own dimensions and are only compared with themselves."""

from __future__ import annotations

import functools
import math
import re
from dataclasses import dataclass
from fractions import Fraction

Dim = tuple[tuple[str, int], ...]  # sorted (base dimension, exponent) pairs, zero exponents dropped
DIMENSIONLESS: Dim = ()


class UnknownUnit(ValueError):
    """The unit code is not in the registry (or cannot be parsed)."""


@dataclass(frozen=True)
class Unit:
    code: str
    dim: Dim
    factor: Fraction  # value in base units = value * factor + offset
    offset: Fraction = Fraction(0)
    prefixable: bool = False


def _dim(**exponents: int) -> Dim:
    return tuple(sorted((k, v) for k, v in exponents.items() if v))


_ATOMS: dict[str, Unit] = {}
PREFIXES = {"G": Fraction(10**9), "M": Fraction(10**6), "k": Fraction(1000), "h": Fraction(100), "d": Fraction(1, 10),
            "c": Fraction(1, 100), "m": Fraction(1, 1000), "u": Fraction(1, 10**6), "µ": Fraction(1, 10**6)}


def register(code: str, dim: Dim, factor: Fraction | int | str = 1, offset: Fraction | int | str = 0, prefixable: bool = False) -> None:
    """Add an atomic unit. Re-registering a code with a different definition is an error."""
    unit = Unit(code, dim, Fraction(factor), Fraction(offset), prefixable)
    if code in _ATOMS and _ATOMS[code] != unit:
        raise ValueError(f"Unit {code!r} is already registered differently")
    _ATOMS[code] = unit
    parse.cache_clear()


SUPERSCRIPTS = str.maketrans({"²": "2", "³": "3", "⁻": "-", "¹": "1", "·": "."})
TERM = re.compile(r"^(?P<atom>.+?)(?P<exp>-?\d+)?$")


def _atom(text: str) -> Unit:
    if text in _ATOMS:
        return _ATOMS[text]
    for prefix, scale in PREFIXES.items():
        if text.startswith(prefix) and (base := _ATOMS.get(text[len(prefix):])) and base.prefixable:
            return Unit(text, base.dim, scale * base.factor, base.offset, False)
    raise UnknownUnit(f"Unknown unit {text!r}")


def _term(text: str) -> tuple[Dim, Fraction, Fraction]:
    if text in _ATOMS or text == "1":  # "1", "dB(A)" and codes that end in a digit are atoms, not exponents
        unit = _ATOMS[text]
        return unit.dim, unit.factor, unit.offset
    match = TERM.match(text)
    if not match:
        raise UnknownUnit(f"Unknown unit {text!r}")
    unit, exp = _atom(match["atom"]), int(match["exp"] or 1)
    if exp == 0:
        raise UnknownUnit(f"Unit {text!r} has exponent 0")
    if unit.offset and exp != 1:
        raise UnknownUnit(f"Offset unit {match['atom']!r} cannot be raised to a power")
    return tuple(sorted((k, v * exp) for k, v in unit.dim)), unit.factor ** exp, unit.offset


def _product(text: str) -> tuple[Dim, Fraction, Fraction]:
    text = text[1:-1] if text.startswith("(") and text.endswith(")") else text
    dims: dict[str, int] = {}
    factor, offset, terms = Fraction(1), Fraction(0), [t for t in re.split(r"[.*]", text)]
    if not all(terms):
        raise UnknownUnit(f"Malformed unit {text!r}")
    for part in terms:
        dim, f, o = _term(part)
        if o and len(terms) > 1:
            raise UnknownUnit(f"Offset unit in a compound unit {text!r}")
        offset = o
        factor *= f
        for k, v in dim:
            dims[k] = dims.get(k, 0) + v
    return tuple(sorted((k, v) for k, v in dims.items() if v)), factor, offset


@functools.cache
def parse(code: str) -> Unit:
    """The unit of a code, e.g. parse("kN/m2"). Raises UnknownUnit for anything not registered."""
    if not isinstance(code, str) or not code or any(c.isspace() for c in code):
        raise UnknownUnit(f"Unknown unit {code!r}")
    text = code.translate(SUPERSCRIPTS)
    if text in ("°C", "℃"):  # the degree Celsius as documents write it (benchmark of 2026-12-03: a correct rule was invalid for it)
        text = "Cel"
    if text == "Nm":  # the newton metre as documents write it ("40 000 Nm"; live extraction of 2026-12-15: an unread
        text = "N.m"  # declaration in Nm blocked a whole export). "N" is no SI prefix, so the reading is unambiguous;
        # lowercase "nm" (the nanometre) is never read as it: the registry has no nano prefix, so "nm" stays unknown
    if text in ("rpm", "r/min", "U/min", "min-1"):  # revolutions per minute as documents and data sheets write them
        text = "1/min"
    if text in ("°", "º"):  # the degree of angle as documents write it ("75°"; benchmark of 2026-12-04: a correct rule was invalid)
        text = "deg"
    if text in _ATOMS:
        return _ATOMS[text]
    parts = text.split("/")
    if len(parts) > 2 or not all(parts):
        raise UnknownUnit(f"Malformed unit {code!r}")
    dim, factor, offset = _product(parts[0])
    if len(parts) == 2:
        den_dim, den_factor, den_offset = _product(parts[1])
        if offset or den_offset:
            raise UnknownUnit(f"Offset unit in a compound unit {code!r}")
        merged = dict(dim)
        for k, v in den_dim:
            merged[k] = merged.get(k, 0) - v
        dim, factor = tuple(sorted((k, v) for k, v in merged.items() if v)), factor / den_factor
    return Unit(code, dim, factor, offset)


def is_known(code: str) -> bool:
    try:
        parse(code)
        return True
    except UnknownUnit:
        return False


def exact(value) -> Fraction:
    """A JSON number as an exact fraction of its written decimal (0.1 is 1/10, not the nearest binary float)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise TypeError(f"Not a number: {value!r}")
    return value if isinstance(value, Fraction) else Fraction(repr(value)) if isinstance(value, float) else Fraction(value)


def to_base(value, code: str) -> tuple[Fraction, Dim]:
    """(exact value in base units, dimension)."""
    unit = parse(code)
    return exact(value) * unit.factor + unit.offset, unit.dim


def multiply(a: Dim, b: Dim, sign: int = 1) -> Dim:
    out = dict(a)
    for k, v in b:
        out[k] = out.get(k, 0) + sign * v
    return tuple(sorted((k, v) for k, v in out.items() if v))


def describe(dim: Dim | None) -> str:
    if dim is None:
        return "unknown"
    if not dim:
        return "dimensionless"
    return "·".join(k if v == 1 else f"{k}^{v}" for k, v in dim)


# ── the registry ──────────────────────────────────────────────────────────────────────────────────────────────────────
for _code, _dimv, _factor, _pre in [
    ("m", _dim(length=1), 1, True), ("g", _dim(mass=1), Fraction(1, 1000), True), ("s", _dim(time=1), 1, True),
    ("A", _dim(current=1), 1, True), ("K", _dim(temperature=1), 1, True), ("mol", _dim(amount=1), 1, True),
    ("cd", _dim(luminous_intensity=1), 1, True), ("deg", _dim(angle=1), 1, False),
    ("min", _dim(time=1), 60, False), ("h", _dim(time=1), 3600, False), ("d", _dim(time=1), 86400, False),
    ("wk", _dim(time=1), 604800, False),
    ("month", _dim(calendar=1), 1, False), ("year", _dim(calendar=1), 12, False), ("a", _dim(calendar=1), 12, False),
    ("t", _dim(mass=1), 1000, False), ("ha", _dim(length=2), 10000, False), ("l", _dim(length=3), Fraction(1, 1000), True),
    ("L", _dim(length=3), Fraction(1, 1000), True),
    ("N", _dim(mass=1, length=1, time=-2), 1, True), ("Pa", _dim(mass=1, length=-1, time=-2), 1, True),
    ("bar", _dim(mass=1, length=-1, time=-2), 100000, True), ("J", _dim(mass=1, length=2, time=-2), 1, True),
    ("W", _dim(mass=1, length=2, time=-3), 1, True), ("Wh", _dim(mass=1, length=2, time=-2), 3600, True),
    ("V", _dim(mass=1, length=2, time=-3, current=-1), 1, True), ("ohm", _dim(mass=1, length=2, time=-3, current=-2), 1, True),
    ("Hz", _dim(time=-1), 1, True), ("lm", _dim(luminous_intensity=1), 1, True), ("lx", _dim(luminous_intensity=1, length=-2), 1, True),
    ("%", DIMENSIONLESS, Fraction(1, 100), False), ("‰", DIMENSIONLESS, Fraction(1, 1000), False),
    ("ppm", DIMENSIONLESS, Fraction(1, 1000000), False), ("1", DIMENSIONLESS, 1, False),
    ("dB", _dim(decibel=1), 1, False), ("dB(A)", _dim(decibel_a=1), 1, False),
]:
    register(_code, _dimv, _factor, prefixable=_pre)
register("Cel", _dim(temperature=1), 1, Fraction("273.15"))
register("rad", _dim(angle=1), Fraction(180) / Fraction(math.pi), prefixable=True)  # approximate: pi is irrational
