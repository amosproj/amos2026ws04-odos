"""Text helpers for definition extraction: term normalisation and sentence boundaries of legal prose.

Nothing here rewrites definition text: these functions produce match keys and spans; the definitions keep the verbatim
wording of Legal JSON.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

SOFT_HYPHEN = re.compile("­\\s*")  # PDF line-break hyphenation kept in Legal JSON text ("Ver­ ordnung")
QUOTES = "„“”\"'‚‘’«»"
# an apostrophe is written like a closing quotation mark: "“ship’s agent”", "“owners’ meeting”"
APOSTROPHE = r"(?:(?<=\w)[’'](?=\w)|(?<=s)[’'](?=\s\w))"
# a term in quotation marks; it does not end at an apostrophe before its own closing mark. Of a term in single marks that ends in
# "s" the closing mark looks the same: a verb or a conjunction after it tells ("‘goods’ means the seller’s wares")
AFTER_TERM = r"\s(?:also\s+)?(?:means?|shall|includes?|refers?|denotes?|has|have|is|are|and|or|in|if|when|where)\b"
QUOTED_TERM = (rf"(?:(?P<double>[„\"“«])|[‚‘'])\s*(?P<t>(?!\s)(?:(?!{APOSTROPHE})[^„“”\"‘’«»]|{APOSTROPHE}){{1,160}}?)\s*"
               rf"(?(double)(?!{APOSTROPHE}[^„“”\"«»]{{1,80}}[“”\"»])|"
               rf"(?!{APOSTROPHE}(?!{AFTER_TERM})[\w-]*(?:\s[\w-]+){{0,4}}[’'](?!\w)))[“”\"‘’'»]")
LEADING_ARTICLE = re.compile(r"^(?:der|die|das|den|dem|des|ein|eine|einen|einem|einer|eines|the|a|an)\s+", re.I)
OBLIQUE_CASE_RULES = {"handelt-es-sich", "unter-versteht-man", "unter-zu-verstehen"}  # the term follows a preposition
# printed "Satz" number, after a footnote mark too: "2 Höhe ist ...", "3 3 Einer ..."
SENTENCE_NUMBER = re.compile(r"^\s*(?:\[?\s*)?(?:[\d¹²³⁴⁵⁶⁷⁸⁹]{1,2}\s*){1,2}(?=[A-ZÄÖÜ„\"])")
ABBREVIATIONS = {"abs", "nr", "nrn", "art", "s", "buchst", "bzw", "vgl", "ggf", "ca", "z", "b", "d", "h", "u", "a", "ziff", "lit",
                 "no", "e", "g", "i", "etc", "dr", "sog", "gem", "anh", "kap", "abschn", "bspw", "usw", "inkl", "evtl", "abl"}
# a full stop, also inside a closing bracket ("… geprüft.] 3 3 Einer …"), before the next sentence (and its numbers)
SENTENCE_END = re.compile(r"[.!?][\])]?(?=\s+(?:[\d¹²³]{1,2}\s*){0,2}[A-ZÄÖÜ„\"'‘(\[])")


def without_soft_hyphens(text: str) -> str:
    return SOFT_HYPHEN.sub("", text)


def clean_term(term: str) -> str:
    """The defined term as written, without surrounding quotes or punctuation, soft hyphens or a leading article."""
    written = re.sub(r"\s+", " ", without_soft_hyphens(term)).strip(" ,:;.")
    term = LEADING_ARTICLE.sub("", written.strip(" ,:;." + QUOTES)).strip(" ,:;." + QUOTES)
    term = re.sub(rf"^(?:Begriff|Ausdruck)\s+(?=[{QUOTES}]*[A-ZÄÖÜ])", "", term).strip(QUOTES)  # "dem Begriff Lager" names "Lager"
    # "Teile mit „festem Sitz“": the closing mark belongs to a quotation inside the term
    return term + written[-1] if "„" in term and "“" not in term and written[-1:] == "“" else term


def normalize_term(term: str) -> str:
    """Match key of a term: NFC, no quotes or soft hyphens, case-folded, whitespace collapsed."""
    term = unicodedata.normalize("NFC", without_soft_hyphens(term))
    term = "".join(c for c in term if c not in QUOTES).casefold()
    return re.sub(r"\s+", " ", term).strip(" :,;.")


def citation_form(term: str) -> str:
    """Nominative form of a German term taken from an oblique case ("internen Fertigungskontrolle" after "Bei der" ->
    "interne Fertigungskontrolle"): weak adjective endings before the first noun become "-e". Nouns are kept."""
    words = term.split()
    out: list[str] = []
    for k, word in enumerate(words):
        if word[:1].isupper():
            return " ".join(out + words[k:])
        out.append(re.sub(r"(?<=[a-zäöüß]{3})en$", "e", word))
    return " ".join(out)


def folded_letters(text: str) -> str:
    """Case-folded, without combining marks ("Gebäude" -> "gebaude"). No stemming and no hyphen policy: `stem` (the last
    word of a term) and context.loose (every word, soft hyphens removed) build their match keys on it."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def stem(term: str) -> str:
    """A rough key for "the same term again" within one provision (singular/plural, umlauts): Gebäude ~ Gebäudes."""
    words = folded_letters(clean_term(term)).split()
    if not words:
        return ""
    return " ".join([*words[:-1], re.sub(r"(?:innen|en|er|es|e|n|s)$", "", words[-1])])


def same_term(a: str, b: str | None) -> bool:
    return b is not None and stem(a) == stem(b)


def sentences(text: str) -> list[tuple[int, int]]:
    """Sentence spans [start, end) of a provision text; abbreviations ("Abs.", "Nr.") and numbers do not end one."""
    spans, start = [], 0
    for match in SENTENCE_END.finditer(text):
        before = re.search(r"(\S+)$", text[:match.start()])
        token = before.group(1).lower().strip("([") if before else ""
        if token in ABBREVIATIONS or (token.isdigit() and len(token) <= 2):
            continue
        spans.append((start, match.end()))
        start = match.end()
        while start < len(text) and text[start] == " ":
            start += 1
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def clauses(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """The clauses of a sentence that a top-level semicolon separates (not one inside brackets or quotation marks)."""
    spans, depth, quoted, first = [], 0, False, start
    for i in range(start, end):
        ch = text[i]
        if quoted:
            quoted = ch not in "“”‘’»\""
        elif ch in "„‚«“‘\"":
            quoted = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == ";" and depth == 0:
            spans.append((first, i))
            first = i + 1
    spans.append((first, end))
    return [span for a, b in spans if (span := trimmed(text, a, b))[0] < span[1]]


def trimmed(text: str, start: int, end: int) -> tuple[int, int]:
    """[start, end) without surrounding whitespace."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


# ── normalised reading (never replaces the verbatim text) ─────────────────────────────────────────────────────────────
WORD = re.compile(r"[^\W\d_][^\W_]*", re.U)
SPLIT = re.compile(r"(?<![^\W\d_])(?P<a>[^\W\d_]{2,})\s(?=(?P<b>[a-zäöüß][^\W\d_]*))")


def vocabulary(texts) -> frozenset[str]:
    """The case-folded words of a document (soft hyphens removed): the dictionary for joining split words. A first piece
    of a split word ("Nutzungseinhei" in "Nutzungseinhei ten") counts as a word only where it also occurs on its own."""
    texts = [without_soft_hyphens(t) for t in texts]
    counts = Counter(w.casefold() for t in texts for w in WORD.findall(t))
    for t in texts:
        for m in SPLIT.finditer(t):
            if (m.group("a") + m.group("b")).casefold() in counts:
                counts[m.group("a").casefold()] -= 1
    return frozenset(w for w, n in counts.items() if n > 0)


def normalized_text(text: str, words: frozenset[str] = frozenset()) -> str:
    """A reading of `text` for display and matching: soft hyphens with their line-break space removed, and a word split
    by a stray space ("Nutzungseinhei ten") joined only where the joined word occurs unsplit elsewhere in the same
    document and the first piece is no word of its own. The verbatim text and its offsets stay authoritative."""
    text = without_soft_hyphens(text)

    def join(m: re.Match) -> str:
        a, b = m.group("a"), m.group("b")
        whole = (a + b).casefold()
        return a if whole in words and a.casefold() not in words else m.group(0)

    return SPLIT.sub(join, text) if words else text
