"""Definitions JSON from Legal JSON: the document structure and regular expressions, no NLP model, no LLM.

`extract_definitions` takes the candidates `structure.Extractor` finds and records for each what the Definitions JSON
keeps: verbatim parts, qualifications, scope, references, provenance and uncertainty, under a stable id.
Definitions of the same term are never merged; they point to each other in `sameTermIds`. `context.enrich` then adds
what the surrounding text says about each definition (context items, scope status and evidence); it never changes
which definitions are found or their text.
"""

from __future__ import annotations

import hashlib
from collections import Counter
import re

from odos.definitions import context, model, semantics, validation
from odos.definitions.structure import DEFINITIONS_INTRO, UNIT_KINDS, Candidate, Document, Extractor, Part
from odos.definitions.text import normalized_text, sentences, vocabulary, without_soft_hyphens
from odos.legal_structure_reviews import digest

# ── scope ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
UNIT = r"\s+(?P<unit>[A-Za-zÄÖÜäöü]+)\b"
SCOPE_PHRASE = re.compile(  # "in dieser Nummer" is where something is written, "im Sinne dieser Nummer" what a term is for
    r"\b(?:im\s+Sinne|für\s+(?:die\s+)?(?:Zwecke|Anwendung)|bei\s+(?:der\s+)?Anwendung|for\s+the\s+purposes?\s+of|"
    r"within\s+the\s+meaning\s+of|in(?!\s+(?:dieser|this)\s+(?:Nummer|Ziffer|point)\b))\s+"
    r"(?:dieses|dieser|des\s+vorliegenden|der\s+vorliegenden|this|the\s+present)" + UNIT, re.I)
SENTENCE_SCOPE = re.compile(r"\bim\s+Sinne\s+des\s+Satzes\s+\d", re.I)  # "im Sinne des Satzes 1": for that sentence only
FRAMING_SCOPE = re.compile(r"^\s*(?:[\d.]+\s+)?In\s+(?:diesem|dieser)" + UNIT)  # "In diesem Anhang bezeichnet …"
FOR_THIS = r"\b(?:für|for)\s+(?:diese[ns]?|d(?:as|en|ie)\s+vorliegenden?|this|the\s+present)" + UNIT
WORDS_FOR_TERMS = r"\b(?:Begriff(?:e|s)?(?:bestimmung(?:en)?)?|Definition(?:en|s)?|Terms?)\b"
DEFINITIONS_FOR = (  # "Für dieses Kapitel gelten folgende Begriffsbestimmungen:", "Begriffsbestimmungen für dieses Kapitel"
    re.compile(FOR_THIS + r"(?=[^.;:]{0,80}?" + WORDS_FOR_TERMS + ")", re.I),
    re.compile(WORDS_FOR_TERMS + r"[^.;:]{0,60}?" + FOR_THIS, re.I))
OF_THE_ENTRY = re.compile(r"\W*(?:dies|das|diese\s+(?:begriffsbestimmung|definition|bedeutung)|der\s+begriff|er|sie|es|this|the\s+term|it|they)\b", re.I)
DEICTIC = re.compile(r"(?<![\w-])(?:hier|here)(?![\w-])", re.I)  # "„Normativ“ bezeichnet hier …": the unit it stands in
DOCUMENT_WORDS = {"gesetz", "verordnung", "richtlinie", "norm", "dokument", "spezifikation", "regulation", "directive", "act",
                  "document", "standard", "specification"}
SCOPE_UNITS = {  # scope word -> (scope kind, the Legal JSON germanType or type of such a unit)
    "anhang": ("annex", {"annex"}), "annex": ("annex", {"annex"}),
    "teil": ("part", {"Teil", "part"}), "part": ("part", {"Teil", "part"}),
    "kapitel": ("section", {"Kapitel", "chapter"}), "chapter": ("section", {"Kapitel", "chapter"}),
    "abschnitt": ("section", {"Abschnitt", "Unterabschnitt", "division", "clause"}),
    "unterabschnitt": ("section", {"Unterabschnitt", "subdivision"}), "section": ("section", {"Abschnitt", "division", "clause"}),
    "clause": ("clause", {"clause"}), "subclause": ("clause", {"clause"}),
    "paragraph": ("paragraph", {"Paragraph", "Absatz", "paragraph", "subsection"}), "paragraphen": ("paragraph", {"Paragraph"}),
    "paragrafen": ("paragraph", {"Paragraph"}),
    "artikel": ("paragraph", {"Artikel", "article"}), "article": ("paragraph", {"Artikel", "article"}),
    "absatz": ("paragraph", {"Absatz", "subsection"}), "subparagraph": ("paragraph", {"Unterabsatz", "Absatz"}),
    "unterabsatz": ("paragraph", {"Unterabsatz"}), "satz": ("sentence", {"Satz", "sentence"}),
    "nummer": ("paragraph", {"Nummer", "number"}), "ziffer": ("paragraph", {"Ziffer", "Nummer", "number"}),
    "buchstaben": ("paragraph", {"Buchstabe", "letter"}), "point": ("paragraph", {"Nummer", "Buchstabe", "number", "letter", "point"}),
    "vorschrift": ("paragraph", {"Paragraph", "Artikel", "article"}), "provision": ("paragraph", {"Paragraph", "Artikel", "article"}),
}
DIVISION_TYPES = {"part", "division", "title"}
ANNEX_SECTION_TYPES = {"heading", "section", "clause", "chapter"}  # numbered sections of an annex (not its parts "Teil B")

# ── references ────────────────────────────────────────────────────────────────────────────────────────────────────────
ACT = r"(?:Verordnung|Richtlinie|Regulation|Directive|\w*[Gg]esetz\w*|\b(?-i:Act|ISO|IEC|DIN|EN))"  # case-sensitive: not "…en", "contract"
EXTERNAL_REFERENCE = re.compile(
    r"(?:im\s+Sinne\s+(?:des|der|von)|gemäß\s+der\s+(?:Definition|Begriffsbestimmung)\s+in|as\s+defined\s+in|"
    r"within\s+the\s+meaning\s+of|has\s+the\s+(?:same\s+)?meaning\s+(?:given|assigned)\s+(?:to\s+it\s+)?in|"
    rf"bestimmt\s+sich\s+(?:im\s+Übrigen\s+)?nach|nach\s+der\s+Definition\s+in)\s+(?P<ref>[^;:]{{0,120}}?{ACT}\b[^;,]{{0,40}})", re.I)
THIS_INSTRUMENT = re.compile(r"\b(?:dieses|dieser|this|the\s+present)\s+(?:\w+\s+)?(?:Gesetz|Verordnung|Richtlinie|Norm|Regulation|"
                             r"Directive|Act|document|standard)", re.I)
INTERNAL_REFERENCE = re.compile(
    r"im\s+Sinne\s+(?:des|der)\s+(?:§|Artikels?|Absatzes|Abs\.|Nummer|Satzes|Buchstabens?)\s*[\w.]+"
    r"(?:\s+(?:Abs\.|Absatz|Satz|Nr\.|Nummer)\s*\d+\w?)*(?!\s+(?:der|des)\s+(?:Verordnung|Richtlinie|\w*gesetz))", re.I)
DEFINED_ELSEWHERE = re.compile(r"\b(?:as\s+defined\s+in|has\s+the\s+(?:same\s+)?meaning|gemäß\s+der\s+(?:Definition|Begriffsbestimmung)|"
                               r"nach\s+der\s+Definition|bestimmt\s+sich\s+(?:im\s+Übrigen\s+)?nach)\b", re.I)
STANDARD_IMPORT = re.compile(
    r"(?:terms\s+and\s+definitions\s+given\s+in|Begriffe\s+nach|Begriffe\s+(?:und\s+Definitionen\s+)?(?:aus|gemäß))\s+"
    r"(?P<ref>(?:(?:DIN|EN|ISO|IEC|VDE|ISO/IEC)[\s/]*)+[\d\-:]+(?:\s*(?:und|and|,)\s*(?:(?:DIN|EN|ISO|IEC)[\s/]*)+[\d\-:]+)*)", re.I)
ADDITIONAL_TO = re.compile(r"(?:in\s+addition\s+to|zusätzlich\s+zu)[^:]*?(?P<ref>(?:Regulation|Directive|Verordnung|Richtlinie)\s*\([^)]*\)\s*"
                           r"(?:No\s*|Nr\.\s*)?[\d/]+)", re.I)

ABBREVIATION = re.compile(r"[A-ZÄÖÜ][A-Za-zÄÖÜ]{0,6}[A-ZÄÖÜ]")


def extract_definitions(legal: dict, *, source: model.Source = "original", legal_json_sha256: str | None = None) -> model.DefinitionsDocument:
    """The Definitions JSON of a Legal JSON document (`source`: the original document.json or its reviewed text;
    `legal_json_sha256`: its canonical digest, when the caller has already computed it)."""
    d = Document(legal)
    extractor = Extractor(d)
    kept, rejected = validation.validate(d, extractor.candidates())
    candidates = sorted(_unique(kept), key=lambda c: (_position(d, c), c.key))
    shared = Counter((c.anchor, c.key) for c in candidates)
    ids = [definition_id(c, cased=shared[c.anchor, c.key] > 1) for c in candidates]
    words = vocabulary(d.text(e) for e in d.order)
    markers = _satz_markers(d)
    for c in candidates:  # a part starts at its sentence, not at the printed Satz number before it ("1 Gebäude sind …")
        c.parts = [_after_marker(d, p, markers) for p in c.parts]
    definitions = [_definition(d, c, ids[k], [ids[j] for j, other in enumerate(candidates) if other.same == c.same and j != k], words)
                   for k, c in enumerate(candidates)]
    roles = {ids[k]: (c.equation, c.role) for k, c in enumerate(candidates) if c.role}
    context.enrich(d, definitions, {ids[k]: c.unit_id for k, c in enumerate(candidates)}, citation, roles, extractor.equations)
    for m in definitions:
        if "amending_text" in m.validation.reasons:
            m.scope.status = "unresolved"  # the definition belongs to the act the quoted text is inserted into
    language = legal.get("language")
    return model.DefinitionsDocument(language=language if isinstance(language, str) and language else d.lang,
                                     legalJsonSha256=legal_json_sha256 or digest(legal), legalJsonSource=source, definitions=definitions,
                                     importedDefinitions=imported_definitions(d), diagnostics=[_diagnostic(d, x) for x in rejected])


def _unique(candidates: list[Candidate]) -> list[Candidate]:
    """One candidate per term and anchor (a designation that became an alias may now share the term of another)."""
    seen: set[tuple[str, str]] = set()
    out = []
    for c in candidates:
        if (c.same, c.anchor) not in seen:
            seen.add((c.same, c.anchor))
            out.append(c)
    return out


def _satz_markers(d: Document) -> dict[tuple[str, int], int]:
    """(element, start) -> end of each printed Satz number in the Legal JSON sentence index."""
    return {(s["marker"]["elementId"], s["marker"]["start"]): s["marker"]["end"]
            for s in d.legal.get("sentences") or [] if s.get("marker")}


NUMBERED_UNIT = re.compile(r"1 (?=[A-ZÄÖÜ„(\[])")
SATZ_NUMBER = re.compile(r"\d{1,2} (?=[A-ZÄÖÜ„(\[])")


def _after_marker(d: Document, p: Part, markers: dict[tuple[str, int], int]) -> Part:
    """The part without the printed Satz number it starts with: the marker of a Legal JSON sentence, or (in a unit the
    index could not segment) a number at a sentence start of a text that itself starts with "1 " and a capital."""
    if p.row is not None:
        return p
    text = d.text(p.element_id)
    end = markers.get((p.element_id, p.start))
    if end is None and NUMBERED_UNIT.match(text) and (m := SATZ_NUMBER.match(text, p.start)) \
            and (p.start == 0 or text[:p.start].rstrip()[-1:] in ".;:!?"):  # fmt: skip
        end = m.end() - 1
    if end is None:
        return p
    while end < p.end and text[end].isspace():
        end += 1
    return p._replace(start=end) if end < p.end else p


def _diagnostic(d: Document, x: validation.Diagnostic) -> model.Diagnostic:
    p = x.part
    return model.Diagnostic(term=x.term, reason=x.reason, rule=x.rule, elementId=p.element_id, start=p.start, end=p.end,
                            text=d.part_text(p))


def definition_id(c: Candidate, cased: bool = False) -> str:
    """Stable across regenerations: it depends only on where the definition starts and on its term (`cased`: with its
    spelling, for symbols that differ only in case at the same place, such as "R" and "r" in one table)."""
    key = f"{c.key}\x1f{c.term}" if cased else c.key
    return "def-" + hashlib.sha256(f"{c.anchor}\x1f{key}".encode()).hexdigest()[:16]


def _position(d: Document, c: Candidate) -> tuple[int, int]:
    first = c.parts[0] if c.parts and c.parts[0].element_id == c.anchor else None
    return d.rank[c.anchor], first.start if first else 0


def _definition(d: Document, c: Candidate, definition_id: str, same_term: list[str], words: frozenset[str] = frozenset()) -> model.Definition:
    parts = [p for p in dict.fromkeys(c.parts) if d.part_text(p)]
    dparts = [p for p in dict.fromkeys(c.definiens or []) if d.part_text(p)]
    definiens = None
    if dparts and c.category != "alias":  # an alias's term is its full form: there is no further defining expression
        dtext = " ".join(d.part_text(p) for p in dparts)
        definiens = model.Definiens(text=dtext, parts=[model.DefiniensPart(**_text_part(d, p).model_dump(), column=p.column) for p in dparts],
                                    normalizedText=_normalized(dtext, words))
    designations = [model.Designation(text=x, type=t, elementId=p.element_id if p else None, start=p.start if p else None,
                                      end=p.end if p else None) for x, t, p in c.designations]
    known = {normalize_designation(g.text) for g in designations}
    designations += [model.Designation(text=a) for a in c.aliases if normalize_designation(a) not in known]
    aliases = list(dict.fromkeys([*c.aliases, *(g.text for g in designations)]))
    notes = [p for p in dict.fromkeys(c.notes) if d.part_text(p)]
    elements = sorted({c.anchor, *(p.element_id for p in parts + notes)}, key=d.rank.__getitem__)
    pages = sorted({p for e in elements for p in d.nodes[e].get("pages") or [] if isinstance(p, int)})
    scope = _scope(d, c, parts)
    flags = list(c.flags)
    if not parts:
        flags.append("missing_definition_text")
    if len(pages) > 1:
        flags.append("spans_pages")
    if scope.basis == "default":
        flags.append("scope_default")
    if ABBREVIATION.fullmatch(c.term):
        flags.append("abbreviation")
    if same_term:
        flags.append("duplicate_term")
    references = _references(d, parts)
    if any(r.kind == "external" for r in references) and DEFINED_ELSEWHERE.search(" ".join(d.part_text(p) for p in parts)):
        flags.append("external_definition")
    anchor_pages = d.nodes[c.anchor].get("pages") or []
    text = " ".join(d.part_text(p) for p in parts)
    return model.Definition(
        id=definition_id,
        term=model.Term(original=c.term, normalized=c.key, citationForm=c.citation, aliases=aliases, designations=designations),
        kind=c.kind, location=c.location,
        text=text,
        parts=[_text_part(d, p) for p in parts], notes=[_text_part(d, p) for p in notes],
        qualifications=semantics.components(d, parts, c.term, dparts if c.category == "supplementary" or c.kind == "deeming" else None),
        provenance=model.Provenance(anchorElementId=c.anchor, elementIds=elements, citation=citation(d, c.anchor), pages=pages,
                                    pageStart=anchor_pages[0] if anchor_pages and isinstance(anchor_pages[0], int) else None),
        scope=scope, references=references, method=list(dict.fromkeys(c.rules)),
        uncertainty=list(dict.fromkeys(flags)), sameTermIds=same_term,
        category=c.category, definiens=definiens, designates=c.designates if c.category == "designation" else None,
        validation=model.Validation(status=c.status, reasons=list(dict.fromkeys(c.reasons))), normalizedText=_normalized(text, words))


def normalize_designation(text: str) -> str:
    return re.sub(r"\s+", " ", without_soft_hyphens(text)).strip().casefold()


def _normalized(text: str, words: frozenset[str]) -> str | None:
    reading = normalized_text(text, words)
    return reading if reading != text else None


def _text_part(d: Document, p: Part) -> model.TextPart:
    return model.TextPart(elementId=p.element_id, start=p.start, end=p.end, row=p.row, text=d.part_text(p))


def citation(d: Document, eid: str) -> str | None:
    """The printed markers from the top-level unit down to the element: "§ 2 (3) 1.", "Artikel 3 Nr. 4". An equation
    number is no provision marker: a formula is cited by its provision ("§ 3 (1)", not "§ 3 (1) (1)")."""
    markers = [(x, str(d.nodes[x].get("marker") or "").strip()) for x in [*reversed(d.ancestors(eid)), eid]]
    return " ".join(m for x, m in markers if m and not _equation_number(d, x, m)) or None


def _equation_number(d: Document, eid: str, marker: str) -> bool:
    """The marker numbers a formula: of a formula element, or printed after an equation in a text ("R = H / u (1)")."""
    text = d.text(eid).rstrip()
    return d.type(eid) == "formula" or ("=" in text and text.endswith(marker))


# ── scope ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _sentence_element(d: Document, part: Part, number: str) -> str | None:
    """"im Sinne des Satzes N": the element in which sentence N of the unit of the part starts, read from the Legal JSON
    sentence index. The defining sentence usually stands in a later element than the sentence it is written for; None
    when the index does not know the part's sentence or the unit has no sentence N."""
    index = d.legal.get("sentences") or []
    here = next((s for s in index for r in s.get("ranges") or []
                 if r.get("elementId") == part.element_id and r.get("start", 0) <= part.start < r.get("end", 0)), None)
    if here is None or part.row is not None:
        return None
    target = next((s for s in index if s.get("unitId") == here.get("unitId") and str(s.get("number")) == number and s.get("ranges")), None)
    governed = target["ranges"][0].get("elementId") if target else None
    return governed if governed in d.nodes else None


def _scope(d: Document, c: Candidate, parts: list[Part]) -> model.Scope:
    """An explicit scope phrase in the definition or in a sentence introducing it within its unit ("Im Sinne dieses
    Gesetzes ist"); else the structure."""
    if c.governs:  # a symbol of an equation: the provision that contains the equation
        kind = "clause" if d.type(c.governs) == "definition" else UNIT_KINDS.get(d.type(c.governs), "paragraph")
        return model.Scope(kind=kind, governsElementId=c.governs, basis="structure")  # type: ignore[arg-type]
    own = next((p for p in parts if p.element_id == c.anchor), parts[0] if parts else None)
    sources = [_about_the_term(d.part_text(own), c) if own else ""]
    if c.unit_id in d.nodes:
        ancestors = d.ancestors(c.anchor)
        for x in ancestors[:ancestors.index(c.unit_id) + 1] if c.unit_id in ancestors else [c.unit_id]:
            first_child = d.children.get(x, [])[:1]
            sources += [d.text(x), *(d.text(y) for y in first_child if d.type(y) == "text")]
    introductions = [*sources[1:], *([d.title(c.unit_id)] if c.unit_id in d.nodes else [])]
    for source in map(without_soft_hyphens, filter(None, sources)):
        if m := SENTENCE_SCOPE.search(source):
            governed = _sentence_element(d, parts[0], m.group(0).split()[-1]) if parts else None
            return model.Scope(kind="sentence", governsElementId=governed or c.anchor, basis="text", phrase=m.group(0))
        for m in [*SCOPE_PHRASE.finditer(source), *FRAMING_SCOPE.finditer(source)]:
            if scope := _scope_unit(d, c.anchor, m.group("unit"), m.group(0).strip()):
                return scope
    for source in map(without_soft_hyphens, introductions):
        for m in [m for pattern in DEFINITIONS_FOR for m in pattern.finditer(source)]:
            if scope := _scope_unit(d, c.anchor, m.group("unit"), m.group(0).strip()):
                return scope
    if parts and parts[0].row is None and (m := DEICTIC.search(without_soft_hyphens(_defining_sentence(d, c, parts[0])))):
        unit = next((x for x in [c.anchor, *d.ancestors(c.anchor)] if d.type(x) in UNIT_KINDS and x != c.anchor or d.type(x) == "annex"), None)
        if unit is not None:
            return model.Scope(kind=UNIT_KINDS[d.type(unit)], governsElementId=unit, basis="text", phrase=m.group(0))  # type: ignore[arg-type]
    # structure: an annex governs itself — except that a definitions unit in a later section or part of an annex governs
    # that section ("3.1.1 Begriffsbestimmungen" in section 3, as "Teil 3" below); a later top-level division (Teil 3)
    # its own definitions unit
    base = c.unit_id if c.unit_id in d.nodes else c.anchor
    top = d.top.get(base, base)
    in_unit = c.location == "dedicated" or c.unit_id in d.nodes
    if d.type(top) == "annex":
        if in_unit and (section := _annex_section(d, top, base)):
            return model.Scope(kind="section", governsElementId=section, basis="structure")
        return model.Scope(kind="annex", governsElementId=top, basis="structure" if in_unit else "default")
    if in_unit and d.type(top) in DIVISION_TYPES and top not in (d.first_top, base):
        return model.Scope(kind="part", governsElementId=top, basis="structure")
    return model.Scope(kind="document", basis="structure" if in_unit else "default")


def _annex_section(d: Document, annex: str, unit: str) -> str | None:
    """The section of `annex` a definitions unit below its first section or part governs (None: the unit governs the
    annex — it stands in the first section or part, or directly in the annex)."""
    chain = [x for x in reversed(d.ancestors(unit)) if x != annex and annex in d.ancestors(x)] + [unit]
    divisions = [x for x in d.children.get(annex, []) if d.type(x) in ANNEX_SECTION_TYPES | DIVISION_TYPES]
    if len(chain) < 2 or not divisions or chain[0] == divisions[0]:
        return None
    return next((x for x in chain[:-1] if d.type(x) in ANNEX_SECTION_TYPES), chain[0])


def _defining_sentence(d: Document, c: Candidate, part: Part) -> str:
    """The sentence of the source statement that holds the defining expression (or the statement's first sentence)."""
    text = d.text(part.element_id)
    target = (c.definiens or [part])[0]
    for a, b in sentences(text[part.start:part.end]):
        if target.element_id != part.element_id or part.start + a <= target.start < part.start + b:
            return text[part.start + a:part.start + b]
    return text[part.start:part.end]


def _about_the_term(text: str, c: Candidate) -> str:
    """The text of an entry without the later clauses about another word ("…, in dem Waren gelagert werden; Waren im Sinne
    dieser Nummer sind bewegliche Sachen"): what they say their word is for is not the scope of the entry's term."""
    first, *later = re.split(r"(?<=;)\s+", text)
    return " ".join([first, *(x for x in later if OF_THE_ENTRY.match(x) or semantics.names(x, c.term))])


def _scope_unit(d: Document, anchor: str, word: str, phrase: str) -> model.Scope | None:
    word = word.casefold()
    if word.removesuffix("es").removesuffix("s") in DOCUMENT_WORDS or word in DOCUMENT_WORDS:
        return model.Scope(kind="document", basis="text", phrase=phrase)
    unit = next((SCOPE_UNITS[w] for w in (word, word.removesuffix("s"), word.removesuffix("es")) if w in SCOPE_UNITS), None)
    if unit is None:
        return None
    kind, names = unit
    governs = next((x for x in [anchor, *d.ancestors(anchor)] if d.type(x) in names or str(d.nodes[x].get("germanType") or "") in names), None)
    if governs is None and kind == "section" and d.type(d.top.get(anchor, anchor)) == "annex":
        # "dieses Abschnitts" in an annex: its numbered section ("3." above "3.1.1 Begriffsbestimmungen"), a heading in Legal JSON
        governs = next((x for x in reversed(d.ancestors(anchor)) if d.type(x) in ANNEX_SECTION_TYPES), None)
    if governs is None and kind in ("paragraph", "sentence", "clause"):
        governs = anchor  # an unmarked provision: its element. A division the structure lacks ("dieses Anhangs") stays open
    if governs and d.type(governs) == "clause":
        kind = "clause"
    return model.Scope(kind=kind, governsElementId=governs, basis="text", phrase=phrase)


# ── references and qualifications ─────────────────────────────────────────────────────────────────────────────────────
def _references(d: Document, parts: list[Part]) -> list[model.Reference]:
    """Cross-references Legal JSON resolved inside the definition text, then the references its wording makes."""
    out: list[model.Reference] = []
    for p in parts:
        for ref in d.cross_references.get(p.element_id, []):
            if p.row is None and isinstance(ref.get("start"), int) and p.start <= ref["start"] < p.end:
                written, at = str(ref.get("text") or ""), ref["start"]
                where = {"elementId": p.element_id, "start": at, "end": at + len(written)} \
                    if written and d.text(p.element_id)[at:at + len(written)] == written else {}
                out.append(model.Reference(kind="internal", text=written, targetElementId=ref.get("targetElementId"), status=ref.get("status"),
                                           **where))
    text = without_soft_hyphens(" ".join(d.part_text(p) for p in parts))  # "Ver­ ordnung" would hide the cited act
    for m in EXTERNAL_REFERENCE.finditer(text):
        if not THIS_INSTRUMENT.search(m.group("ref")):
            out.append(model.Reference(kind="external", text=m.group(0).strip(), target=m.group("ref").strip()))
    for m in INTERNAL_REFERENCE.finditer(text):
        written = m.group(0).strip()
        if not any(written in r.text or r.text in written for r in out if r.text):
            # where it is written verbatim, its place: a longer citation over it ("… der Buchstaben a und b") absorbs it
            at = next(((p.element_id, k) for p in parts if p.row is None and (k := d.text(p.element_id).find(written, p.start, p.end)) >= 0), None)
            where = {"elementId": at[0], "start": at[1], "end": at[1] + len(written)} if at else {}
            out.append(model.Reference(kind="internal", text=written, **where))
    return out


def imported_definitions(d: Document) -> list[model.ImportedDefinitions]:
    """Definitions a document takes over as a whole: "the terms and definitions given in ISO 99778 apply",
    "In addition to the definitions in Regulation (EU) …", "Der Begriff … bestimmt sich nach dem …gesetz"."""
    out = []
    for eid in d.order:
        text = without_soft_hyphens(d.text(eid))
        if not text or d.skipped(eid):
            continue
        found = list(STANDARD_IMPORT.finditer(text))
        if DEFINITIONS_INTRO.search(text) and (m := ADDITIONAL_TO.search(text)):
            found.append(m)
        if re.search(r"\bBegriff\w*\b[^.]{0,40}\bbestimmt\s+sich\b", text) and (m := EXTERNAL_REFERENCE.search(text)):
            found.append(m)
        out += [model.ImportedDefinitions(elementId=eid, text=m.group(0).strip(), target=m.group("ref").strip()) for m in found]
    return out
