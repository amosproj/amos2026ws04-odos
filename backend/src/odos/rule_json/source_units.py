"""Unit conversion for comparing quantities of Rule JSON records with each other and with their source text.

Only exact, linear conversions within one dimension (1.03 m == 1030 mm, 40 % == 0.4). Units that are not listed are
compared by their code alone, never converted by guess. Temperatures (offset scales) are deliberately not converted.
"""

from __future__ import annotations

import math
import re

# code -> (dimension, factor to the dimension's base unit)
UNITS: dict[str, tuple[str, float]] = {
    "mm": ("length", 1e-3), "cm": ("length", 1e-2), "dm": ("length", 1e-1), "m": ("length", 1.0), "km": ("length", 1e3),
    "mm2": ("area", 1e-6), "cm2": ("area", 1e-4), "m2": ("area", 1.0), "ha": ("area", 1e4), "km2": ("area", 1e6),
    "cm3": ("volume", 1e-6), "l": ("volume", 1e-3), "m3": ("volume", 1.0),
    "g": ("mass", 1e-3), "kg": ("mass", 1.0), "t": ("mass", 1e3),
    "N": ("force", 1.0), "kN": ("force", 1e3), "MN": ("force", 1e6),
    "Pa": ("pressure", 1.0), "kPa": ("pressure", 1e3), "MPa": ("pressure", 1e6), "N/mm2": ("pressure", 1e6),
    "kN/m2": ("pressure", 1e3), "bar": ("pressure", 1e5),
    "s": ("time", 1.0), "min": ("time", 60.0), "h": ("time", 3600.0), "d": ("time", 86400.0),
    "W": ("power", 1.0), "kW": ("power", 1e3), "MW": ("power", 1e6),
    "deg": ("angle", 1.0), "%": ("ratio", 1e-2), "‰": ("ratio", 1e-3), "ppm": ("ratio", 1e-6), "1": ("ratio", 1.0),
}
# how the units are written in source text (German and English), as they map to codes
WRITTEN = {
    "m²": "m2", "m³": "m3", "mm²": "mm2", "cm²": "cm2", "°": "deg", "grad": "deg", "degree": "deg", "degrees": "deg",
    "meter": "m", "metern": "m", "metre": "m", "metres": "m", "meters": "m", "zentimeter": "cm", "millimeter": "mm",
    "kilometer": "km", "quadratmeter": "m2", "kubikmeter": "m3", "prozent": "%", "percent": "%", "v.h.": "%", "vomhundert": "%", "kilogramm": "kg",
    "tonnen": "t", "sekunde": "s", "sekunden": "s", "second": "s", "seconds": "s", "minute": "min", "minuten": "min",
    "minutes": "min", "stunde": "h", "stunden": "h", "hour": "h", "hours": "h",
}


def unit_code(written: str | None) -> str | None:
    """The unit code of a unit as written in text or in a record (`Meter` -> `m`, `°` -> `deg`); None if unknown."""
    if not written:
        return None
    text = written.strip()
    if text in UNITS:
        return text
    return WRITTEN.get(text.lower()) or WRITTEN.get(re.sub(r"\s+", "", text.lower())) or WRITTEN.get(text) or next((code for code in UNITS if code.lower() == text.lower()), None)


def to_base(value: float, unit: str | None) -> tuple[str, float] | None:
    """(dimension, value in the base unit), or None for a unit that cannot be converted."""
    code = unit_code(unit)
    if code is None:
        return None
    dimension, factor = UNITS[code]
    return dimension, value * factor


def same_quantity(a: float, unit_a: str | None, b: float, unit_b: str | None) -> bool:
    """Whether two quantities are equal: after conversion when both units are known and of one dimension, by value alone
    when one side states no unit, never across dimensions."""
    if unit_a and unit_b:
        base_a, base_b = to_base(a, unit_a), to_base(b, unit_b)
        if base_a and base_b:
            return base_a[0] == base_b[0] and math.isclose(base_a[1], base_b[1], rel_tol=1e-9, abs_tol=1e-12)
        if (unit_code(unit_a) or unit_a.lower()) != (unit_code(unit_b) or unit_b.lower()):
            return False
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
