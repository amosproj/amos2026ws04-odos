"""Mathematics on a printed line: is it a formula, and is a leading number a quantity instead of a clause number?

The layout model labels a displayed formula as a heading, a text, a list item or a formula, so the decision is made on
what the line says. A formula relates something to something; a sentence that merely quotes a value is full of words that
are neither operands nor units.
"""

from __future__ import annotations

import re

_RELATION = r"(?:<=|>=|=<|=>|!=|≤|≥|≦|≧|⩽|⩾|≈|≠|≙|∝|=|<|>)"
_ARITHMETIC = r"[+×·∙*/^÷±√∑∏∫−]"  # not "-" or "–": they also join words and separate a number from its title
_UNIT = (r"(?:mm|cm|dm|km|µm|μm|nm|kg|mg|kN|MN|Nm|kNm|Pa|kPa|MPa|GPa|hPa|bar|mbar|ms|min|kV|mV|mA|kA|kW|MW|VA|kVA|Hz|kHz|MHz|GHz|"
         r"°C|°F|°|dB|lx|lm|ml|deg|rad|m|g|t|N|s|h|V|A|W|K|J|l|L|%|‰|Ω)(?:[²³]|\^\d)?(?:/(?:[a-zA-Zµ]{1,3})[²³]?)?")  # fmt: skip

RELATION_RX = re.compile(_RELATION)
ARITHMETIC_RX = re.compile(_ARITHMETIC)
# "(1)", "(2.3)", "(A.1)", "(4a)" at the right margin
EQUATION_NUMBER_RX = re.compile(r"\(\s*((?:[A-Z]{1,2}\s?[.\-]\s?)?\d{1,3}(?:[.\-]\d{1,3})?[a-z]?)\s*\)\s*$")
# what follows a leading number when that number is a value: an operator, or a unit that ends the line or is calculated with
_QUANTITY_REST_RX = re.compile(rf"^(?:{_RELATION}|{_ARITHMETIC}|{_UNIT}\s*(?:$|{_RELATION})|{_UNIT}\s+{_ARITHMETIC})")
# a unit directly after a number ("5.1 mm Spiel"), unless it opens an abbreviation ("5.1 s. o.")
_UNIT_NEXT_RX = re.compile(rf"^\s*{_UNIT}(?![\w-]|\.\s?[a-z]\.)")
_OPERATOR_END_RX = re.compile(rf"(?:{_RELATION}|{_ARITHMETIC}|\s[-–])\s*$")
_OPERATOR_START_RX = re.compile(rf"^\s*(?:{_RELATION}|{_ARITHMETIC}|[-–]\s)")
_NOT_PROSE = frozenset(
    "abs arccos arcsin arctan avg ceil cos cosh cot exp floor int lim log max mean min mod round sin sinh sqrt sum tan tanh "
    "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda omicron rho sigma tau upsilon phi chi psi omega".split())  # fmt: skip

MAX_FORMULA_LENGTH = 250
MAX_WORDS_NUMBERED, MAX_WORDS_WORD_FORMULA = 2, 6


def is_quantity_rest(rest: str) -> bool:
    """`rest` follows a leading number: True when the two read as a value ("30 ml <= ...", "3 × q", "1200 mm")."""
    return bool(_QUANTITY_REST_RX.match(rest.strip()))


def starts_with_unit(rest: str) -> bool:
    """`rest` follows a number and begins with a unit of measurement, so the number is a value."""
    return bool(_UNIT_NEXT_RX.match(rest))


def _prose_words(body: str) -> int:
    """Words that are neither a symbol, a function, a unit nor an operand next to an operator."""
    text = re.sub(r"\b\w*_\w+", " 0 ", body)  # subscripted symbols: "d_top", "b_R"
    count = 0
    for m in re.finditer(r"[^\W\d_]{3,}", text):
        word, before, after = m.group(), text[: m.start()], text[m.end() :]
        if word.lower() in _NOT_PROSE or re.fullmatch(_UNIT, word) or re.search(r"\d\s*$", before):
            continue
        if _OPERATOR_END_RX.search(before) or _OPERATOR_START_RX.match(after):
            continue
        count += 1
    return count


def equation_number(text: str) -> str | None:
    m = EQUATION_NUMBER_RX.search(text)
    return re.sub(r"\s", "", m.group(1)) if m else None


def is_formula(text: str) -> bool:
    """A displayed formula: two sides of a relation and next to no words. With an equation number a few words may remain
    (a formula written in words); without one the line must be pure notation that calculates or states a value."""
    t = (text or "").strip()
    if not t or len(t) > MAX_FORMULA_LENGTH:
        return False
    number = EQUATION_NUMBER_RX.search(t)
    body = (t[: number.start()] if number else t).strip()
    relations = list(RELATION_RX.finditer(body))
    if not relations or not body[: relations[0].start()].strip() or not body[relations[-1].end() :].strip():
        return False
    words = _prose_words(body)
    if number:
        arithmetic = bool(ARITHMETIC_RX.search(body)) and not re.search(r"[.!?]\s+[A-ZÄÖÜ]", body)
        return words <= MAX_WORDS_NUMBERED or (arithmetic and words <= MAX_WORDS_WORD_FORMULA)
    calculates = bool(re.search(r"\d", body) or ARITHMETIC_RX.search(body) or len(relations) > 1)
    return words == 0 and calculates and not body.endswith((".", ":", ";", ","))
