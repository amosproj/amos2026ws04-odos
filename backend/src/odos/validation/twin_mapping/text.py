"""Text normalisation, lexical similarity and unit hints for mapping proposals.

Everything here is deterministic and language-independent: words are split from identifiers (snake_case, camelCase) and
labels, folded to ASCII (ä -> a, ß -> ss, é -> e), and compared by short prefix stems and character trigrams. The only
word list is a small set of function words (articles, prepositions, conjunctions in English, German and French) that
carry no meaning for matching. No domain vocabulary is built in.

Units are read from a twin in two documented ways only, and always reported with their source:
* a property-name suffix (`width_m`, `area_m2`, `current_a`) from `NAME_SUFFIX_UNITS`, a fixed table of lower-case
  naming conventions (property names are lower case, so `_a` cannot say whether it means ampere or year: the table
  says ampere, which is the convention of technical twins, and the reviewer sees that the unit came from the name);
* a unit symbol in a property's documentation, in parentheses or brackets (`(mm)`, `[m]`) or after "in" (`in mm²`),
  accepted only if the unit registry knows it."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from odos.rule_json import units

STEM = 5  # prefix stem length: "treppenraum" and "treppenraeume" share "trepp"; "material" and "materiau" share "mater"
MIN_WORD = 3

FUNCTION_WORDS = frozenset({
    # English
    "the", "a", "an", "of", "and", "or", "in", "on", "at", "to", "for", "by", "with", "from", "is", "are", "be", "has",
    "have", "its", "this", "that", "as", "per", "not", "if", "any", "all", "one",
    # German
    "der", "die", "das", "des", "dem", "den", "ein", "eine", "einer", "eines", "einem", "einen", "und", "oder", "im", "in",
    "am", "an", "auf", "aus", "bei", "mit", "von", "vom", "zu", "zum", "zur", "fur", "ist", "sind", "hat", "nicht", "je",
    # French
    "le", "la", "les", "un", "une", "du", "de", "des", "et", "ou", "en", "au", "aux", "par", "pour", "avec", "sur", "est",
})

# lower-case property-name suffix -> unit symbol of the unit registry (odos.rule_json.units)
NAME_SUFFIX_UNITS = {
    "mm": "mm", "cm": "cm", "m": "m", "km": "km", "mm2": "mm2", "cm2": "cm2", "m2": "m2", "km2": "km2", "ha": "ha",
    "m3": "m3", "l": "l", "s": "s", "ms": "ms", "min": "min", "h": "h", "d": "d", "deg": "deg", "kg": "kg", "g": "g",
    "t": "t", "mg": "mg", "ml": "ml", "a": "A", "ka": "kA", "ma": "mA", "v": "V", "kv": "kV", "w": "W", "kw": "kW", "hz": "Hz", "pct": "%",
    "lx": "lx", "lux": "lx", "db": "dB",
}
# "(mm)" or "[m]" after a space (not "door(s)"), or "in mm²" / "en m²"
_DOC_UNIT = re.compile(r"(?:^|(?<=\s))[(\[]\s*([^()\[\]\s,;]{1,6})\s*[)\]]|\b(?:in|en)\s+([^\s.,;()\[\]]{1,6})")
_SUPERSCRIPT = str.maketrans({"²": "2", "³": "3"})


def fold(text: str) -> str:
    """Lower-case ASCII: umlauts and accents dropped (ä -> a), ß -> ss; camelCase and snake_case become words."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).replace("ß", "ss").replace("_", " ")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def words(text: str) -> list[str]:
    return [w for w in re.split(r"[^0-9a-z]+", fold(text)) if w]


@lru_cache(maxsize=65536)
def stems(text: str) -> frozenset[str]:
    """Prefix stems of the meaningful words of `text` (function words and words shorter than 3 letters left out)."""
    return frozenset(w[:STEM] for w in words(text) if len(w) >= MIN_WORD and w not in FUNCTION_WORDS and not w.isdigit())


@lru_cache(maxsize=65536)
def trigrams(text: str) -> frozenset[str]:
    s = " ".join(w for w in words(text) if w not in FUNCTION_WORDS)
    s = f"  {s} "
    return frozenset(s[i:i + 3] for i in range(len(s) - 2))


def overlap(a: frozenset[str], b: frozenset[str], weight: dict[str, float] | None = None) -> float:
    """Overlap coefficient |A ∩ B| / min(|A|, |B|), 0 for an empty side. With `weight` (per stem, 1 where not given)
    the sizes are sums of weights: a word many candidates share counts less than one that tells them apart."""
    if not a or not b:
        return 0.0
    if weight is None:
        return len(a & b) / min(len(a), len(b))

    def size(x: frozenset[str]) -> float:
        return sum(weight.get(w, 1.0) for w in x)

    return size(a & b) / min(size(a), size(b))


def dice(a: frozenset[str], b: frozenset[str]) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def lexical(fact_texts: list[str], prop_texts: list[str], weight: dict[str, float] | None = None) -> float:
    """How well the words of a fact (name, label, symbol) match the words of a twin property (name, documentation,
    class): the better of stem overlap (see `overlap` for `weight`) and the trigram similarity of the two names
    (cognates such as categorie/category). In [0, 1]."""
    fs = frozenset().union(*(stems(t) for t in fact_texts)) if fact_texts else frozenset()
    ps = frozenset().union(*(stems(t) for t in prop_texts)) if prop_texts else frozenset()
    name = dice(trigrams(fact_texts[0]), trigrams(prop_texts[0])) if fact_texts and prop_texts else 0.0
    return max(overlap(fs, ps, weight), name)


def _known(symbol: str) -> str | None:
    try:
        units.parse(symbol)
    except Exception:  # noqa: BLE001 -- any unit the registry does not know is no hint
        return None
    return symbol


def unit_from_name(prop: str) -> str | None:
    """The unit a property name's suffix states by convention (`NAME_SUFFIX_UNITS`), or None. Two unit suffixes in a
    row name a unit per unit (`dosis_mg_l` mg/l, `tempo_km_h` km/h), never the last one alone."""
    # An explicit plural "Years" terminal token names a time
    # unit, unlike singular "Year" which may be a calendar year.
    # This is a naming hint, not a confirmed ontology mapping.
    if (
        re.search(r"(?<=[a-z0-9])Years$", prop)
        or prop.lower().endswith("_years")
    ):
        return _known("year")
    parts = prop.lower().split("_")
    if len(parts) < 2 or not parts[0]:
        return None
    symbol = NAME_SUFFIX_UNITS.get(parts[-1])
    if not symbol:
        return None
    if len(parts) >= 3 and parts[-2] in NAME_SUFFIX_UNITS:
        return _known(f"{NAME_SUFFIX_UNITS[parts[-2]]}/{symbol}")
    return _known(symbol)


def unit_from_doc(doc: str) -> str | None:
    """A unit symbol in a property's documentation: `(mm)`, `[m]`, `in mm²`. None if there is none or several differ."""
    found = set()
    for m in _DOC_UNIT.finditer(doc or ""):
        raw = (m.group(1) or m.group(2) or "").translate(_SUPERSCRIPT)
        symbol = _known(raw)
        if symbol and not symbol.isdigit():
            found.add(symbol)
    return found.pop() if len(found) == 1 else None


def dimension(symbol: str | None) -> tuple | None:
    if not symbol:
        return None
    try:
        return units.parse(symbol).dim
    except Exception:  # noqa: BLE001
        return None


# Grammar, not domain vocabulary: words that say how a value is computed from several (a total, the highest, how
# many) or whether a statement is about every item or some item. Folded to ASCII; English, German, French, Italian,
# Spanish and Dutch. They only rank derivation candidates and decide nothing: without a cue, the readings stay
# equally likely and a person chooses.
AGGREGATE_CUES = {
    "sum": {"total", "sum", "overall", "combined", "gesamt", "insgesamt", "summe", "gesamte", "totale", "somma",
            "complessivo", "complessiva", "totaal", "som", "suma", "somme", "cumule"},
    "max": {"highest", "maximum", "max", "largest", "greatest", "top", "longest", "farthest", "furthest", "hochste",
            "hoechste", "maximal", "grosste", "langste", "weiteste", "massimo", "massima", "piu alto", "hoogste",
            "maximaal", "maximo", "maxima", "plus haut", "plus grand"},
    "min": {"lowest", "minimum", "min", "smallest", "least", "shortest", "nearest", "closest", "niedrigste", "minimal",
            "kleinste", "geringste", "kurzeste", "nachste", "nachstgelegene", "minimo", "minima", "piu basso",
            "laagste", "minimaal", "plus bas", "plus petit"},
    "count": {"number", "count", "amount", "quantity", "anzahl", "zahl", "numero", "quantita", "aantal", "nombre",
              "cantidad"},
    "all": {"all", "every", "each", "alle", "aller", "jede", "jeder", "jedes", "samtliche", "tutti", "tutte", "ogni",
            "elke", "todos", "todas", "cada", "tous", "toutes", "chaque"},
    "some": {"a", "an", "any", "some", "at least one", "ein", "eine", "einen", "einem", "einer", "mindestens", "un",
             "una", "uno", "qualche", "almeno", "een", "enig", "minstens", "alguno", "alguna", "algun", "une",
             "quelque", "au moins"},
}


# Words that turn a statement into its opposite ("without windows", "nicht begehbar"); the same six languages, folded.
# A fact worded with one is true when the thing is absent: a reading that is true when it is present states the opposite.
NEGATIONS = ("ohne", "kein", "keine", "keinen", "keinem", "keiner", "keines", "nicht", "without", "no", "not", "non",
             "none", "sans", "pas", "aucun", "aucune", "senza", "nessun", "nessuna", "nessuno", "zonder", "geen", "niet",
             "sin", "ningun", "ninguna", "ninguno")


def negation(texts: list[str]) -> str | None:
    """The first negating word (`NEGATIONS`) in texts, as a whole word, or None."""
    for text in texts:
        found = next((w for w in words(text) if w in NEGATIONS), None)
        if found:
            return found
    return None


# Words that introduce what a measure is taken from or against ("Höhe über Standfläche", "clearance above the floor");
# the same six languages, folded. What follows names the reference, not the measured thing.
RELATING = ("uber", "oberhalb", "unter", "unterhalb", "gegenuber", "zwischen", "above", "below", "beneath", "between",
            "relative", "dessus", "dessous", "entre", "sopra", "sotto", "tra", "boven", "onder", "tussen", "sobre", "bajo")


def measured_against(text: str) -> tuple[frozenset[str], frozenset[str], str] | None:
    """For a label worded "<measure> <relating word> <reference>" (`RELATING`): the stems of the measure, the stems of
    the reference and the reference phrase. None for any other label."""
    ws = words(text)
    at = next((i for i, w in enumerate(ws) if i and w in RELATING), None)
    if at is None:
        return None
    head, tail = stems(" ".join(ws[:at])), stems(" ".join(ws[at + 1:]))
    raw = text.split()
    k = next((i for i, w in enumerate(raw) if i and fold(w).strip(".,;:()") == ws[at]), None)
    return (head, tail, " ".join(raw[k:]) if k is not None else " ".join(ws[at:])) if head and tail else None


def cues(texts: list[str]) -> set[str]:
    """The aggregate cues (`AGGREGATE_CUES` keys) found in texts: whole words or word sequences, folded."""
    found: set[str] = set()
    for text in texts:
        padded = " " + " ".join(words(text)) + " "
        for key, phrases in AGGREGATE_CUES.items():
            if any(f" {p} " in padded for p in phrases):
                found.add(key)
    return found
