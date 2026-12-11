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
_SUFFIXES = ("innen", "ungen", "ern", "en", "er", "es", "ies", "e", "s", "n")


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
    if word.isdigit() or len(word) <= 3:
        return word
    # German umlaut plurals (Raum/Räume): both sides get the same key, so the vowel change does not matter
    word = word.replace("ae", "a").replace("oe", "o").replace("ue", "u")
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "s" and word[-2] in "su":  # Geschoss, class, Haus, status: no plural ending
                break
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def tokens(text: str, *, keep_stopwords: bool = False) -> tuple[str, ...]:
    """Stemmed tokens of a label, identifier or sentence."""
    words = fold(split_identifier(text)).split()
    return tuple(stem(w) for w in words if keep_stopwords or w not in STOPWORDS)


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
