"""Language-neutral text keys for matching: case folding, transliteration, identifier splitting and a light suffix
stemmer for German and English. Keys only: no text shown to a person is ever rewritten."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_TRANSLITERATION = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
# function words of German and English: they carry no meaning of their own for matching
STOPWORDS = frozenset("""
der die das des dem den ein eine einer eines einem einen und oder sowie von vom zu zum zur im in ins am an auf aus fuer mit
bei nach ueber unter als wie nicht kein keine ist sind wird werden sein ihre seine deren dessen dieser diese dieses jeder jede
jedes alle sich auch nur so the a an of and or to in on at for with by from as is are be not no any all each its their this
that these those which who whose
""".split())
# light inflection endings (German plural and case endings, English plural); longest first
_SUFFIXES = ("innen", "ern", "ies", "en", "er", "es", "e", "s", "n")


def fold(text: str) -> str:
    """Case-folded, umlauts transliterated, other accents removed, everything but letters and digits a space."""
    text = unicodedata.normalize("NFKC", text or "").casefold().translate(_TRANSLITERATION)
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def split_identifier(text: str) -> str:
    """`OccupiedRoom` -> `Occupied Room`, `floor_elevation_m` -> `floor elevation m`, `HTTPServer` -> `HTTP Server`."""
    text = re.sub(r"([a-zäöüß0-9])([A-ZÄÖÜ])", r"\1 \2", text or "")
    text = re.sub(r"([A-ZÄÖÜ]+)([A-ZÄÖÜ][a-zäöüß])", r"\1 \2", text)
    return re.sub(r"[_\-./:#]+", " ", text)


@lru_cache(maxsize=65536)
def stem(word: str) -> str:
    """The same key for every inflection of a word. Endings are taken off until none is left, because the base form can
    itself end like an inflection: Hersteller/Herstellers, Funktion/Funktionen, person/persons."""
    if word.isdigit() or len(word) <= 3:
        return word
    # German umlaut plurals (Raum/Räume): both sides get the same key, so the vowel change does not matter
    word = word.replace("ae", "a").replace("oe", "o").replace("ue", "u")
    if word.endswith("ungen") and len(word) > 7:  # Rohrleitungen -> Rohrleitung, the same key as the singular
        return word[:-2]
    while (shorter := _without_ending(word)) != word:
        word = shorter
    return word


def _without_ending(word: str) -> str:
    if word.endswith("niss"):  # Ereignisse -> Ereigniss -> Ereignis
        return word[:-1]
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "s" and word[-2] in "siu":  # Geschoss, class, Haus, status, Ereignis, basis: no plural ending
                return word
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def tokens(text: str, *, keep_stopwords: bool = False) -> tuple[str, ...]:
    """Stemmed tokens of a label, identifier or sentence."""
    words = fold(split_identifier(text)).split()
    return tuple(stem(w) for w in words if keep_stopwords or w not in STOPWORDS)


# function words of one of the two languages only: "in" and "an" are words of both
_GERMAN = frozenset("der die das und oder ein eine einer eines einem einen mit von vom fuer zur zum ist sind wird werden im auf den dem des bei nach durch als".split())
_ENGLISH = frozenset("the a and or of with for that which who is are by to at from on".split())


def language(text: str) -> str | None:
    """"de" or "en" by its function words; None when they do not tell."""
    words = fold(text).split()
    german, english = sum(w in _GERMAN for w in words), sum(w in _ENGLISH for w in words)
    return "de" if german > english else "en" if english > german else None


_PRIVATIVE = re.compile(r"\b(?:(?:nicht|non-?|un)(\w{5,})|(\w{5,})(?:los|frei|less|free)(?:e[nmrs]?)?)\b", re.I)


def privatives(text: str) -> set[str]:
    """What the words of a text say is absent, as tokens: "fensterloser" -> fenster, "nichtleitend" -> leitend,
    "non-metallic" -> metallic."""
    return {t for m in _PRIVATIVE.finditer(text) for t in tokens(m.group(1) or m.group(2))}


def key(text: str) -> str:
    """Exact-match key: the stemmed tokens joined without spaces (`Gebäude` = `Gebaeude` = `gebaeude`)."""
    return "".join(tokens(text, keep_stopwords=True))


def trigrams(text: str) -> frozenset[str]:
    value = f"  {key(text)} "
    return frozenset(value[i:i + 3] for i in range(len(value) - 2))


def dice(a: frozenset | set, b: frozenset | set) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def contains_phrase(haystack: tuple[str, ...], needle: tuple[str, ...]) -> bool:
    """The needle's tokens as a contiguous run of the haystack's tokens."""
    n = len(needle)
    return bool(n) and any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


_HYPHENATED = re.compile(r"[^\W\d_]-[^\W\d_]")  # letters joined by a hyphen: one compound word
_ELLIPSIS = re.compile(r"(?<![\w-])([^\W\d_]+)-\s*(/|und|oder|bzw\.|and|or)\s*((?:[^\W\d_]+-)+)([^\W\d_]+)")


def expand_ellipsis(text: str) -> str:
    """`EG-/EU-Prüfung`, `Vor- und Haupt-Prüfung` -> `EG-Prüfung / EU-Prüfung`, `Vor-Prüfung und Haupt-Prüfung`: the
    head a hyphen stands for is written out, so that each compound can be found as a phrase. Only where the second
    part writes its hyphen: where `Ein- und Ausgänge` divides cannot be told."""
    for _ in range(4):  # `A-/B-/C-Wert`: one pair at a time
        text, changed = _ELLIPSIS.subn(lambda m: f"{m.group(1)}-{m.group(4)} {m.group(2)} {m.group(3)}{m.group(4)}", text or "")
        if not changed:
            break
    return text


def covered(sequence: tuple[str, ...], phrases: tuple[tuple[str, ...], ...]) -> set[int]:
    """The positions of `sequence` that lie inside an occurrence of one of the phrases."""
    out: set[int] = set()
    for phrase in phrases:
        n = len(phrase)
        for i in range(len(sequence) - n + 1):
            if sequence[i:i + n] == phrase:
                out.update(range(i, i + n))
    return out


PhraseWords = list[tuple[str, int, int]]  # token, number of its word, tokens of that word if it is a compound (else 0)


def phrase_words(text: str) -> PhraseWords:
    """The tokens of a text for `phrase_in`: prepared once when many phrases are looked up in it."""
    words: PhraseWords = []
    for k, word in enumerate(expand_ellipsis(text or "").split()):
        own = tokens(word)
        words += [(t, k, len(own) if _HYPHENATED.search(word) else 0) for t in own]
    return words


def phrase_in(words: PhraseWords, needle: tuple[str, ...], within: tuple[tuple[str, ...], ...] = ()) -> bool:
    """`names_phrase` on prepared words."""
    n = len(needle)
    hits = [i for i in range(len(words) - n + 1) if words[i][0] == needle[0] and tuple(t for t, _, _ in words[i:i + n]) == needle
            and not (len({k for _, k, _ in words[i:i + n]}) == 1 and words[i][2] > n)] if n else []
    if not hits or not within:
        return bool(hits)
    other = covered(tuple(t for t, _, _ in words), within)
    return any(not other.issuperset(range(i, i + n)) for i in hits)


def names_phrase(text: str, needle: tuple[str, ...], within: tuple[tuple[str, ...], ...] = ()) -> bool:
    """`contains_phrase` on the tokens of `text`, without the runs that are only a part of one hyphenated compound: the
    "Anlage" of "WC-Anlage" or the "Tür" of "Brandschutz-Tür" names another, narrower thing than the term "Anlage" or
    "Tür". The whole compound, and a run across several words, count as before. A run inside an occurrence of one of
    the longer phrases `within` (other terms the document defines: "unvollständige Maschine" for "Maschine") names
    that other term and does not count either. An elliptic compound (`EG-/EU-Prüfung`) is read written out."""
    return phrase_in(phrase_words(text), needle, within)
