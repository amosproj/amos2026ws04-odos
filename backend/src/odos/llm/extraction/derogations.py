"""Whether the wording around a citation makes an exception to the provision it cites.

"Abweichend von § 5 …", "§ 5 gilt nicht für Zelte", "für Zelte gilt § 5 nicht", "Zelte sind von § 5 ausgenommen", "statt der
Wand nach § 5 genügt …" and the English forms do. The direction counts: "§ 6 gilt nicht für Anlagen nach § 2" is an exception
to § 6, not to § 2. What extends a provision is none: "§ 5 gilt auch für nicht genutzte Hallen", "§ 5 gilt nicht nur für
Hallen, sondern auch für Höfe". Other exception wording near a citation is uncertain (`uncertain`): it is reported, never
given as an exception, unless the sentence clearly excepts another provision.
"""

from __future__ import annotations

import re

WORD = r"(?:Nr\.|Abs\.|Art\.|[^\s.;:,]+)"
PREPOSITION = r"(?:für|bei|in|im|auf|an|am|mit|von|vom|aus|zu|zum|zur)\b"
# before "nicht", what makes it a part of a description and no negation of the verb: "für nicht genutzte Hallen"
DESCRIBING = r"(?:für|bei|in|im|auf|an|am|mit|von|vom|aus|zu|zum|zur|nach|als|der|die|das|den|dem|des|ein\w{0,2}|alle\w?|und|oder|sowie)\s"
NOT = (rf"(?:(?:\s+(?!{PREPOSITION}){WORD}){{0,6}}?\s+nicht\b"
       rf"|(?:\s+{WORD}){{0,14}}?\s+(?!{DESCRIBING}){WORD}\s+nicht(?=\s*(?:[.;:,)]|$)|\s+(?:für|bei|in|im|auf|wenn|soweit|sofern|gegenüber|mehr)\b))"
       r"(?!\s+(?:nur|allein|lediglich|ausschließlich)\b)")
NO_APPLICATION = r"[^.;:,]{0,80}?\bkeine\s+(?:entsprechende\s+)?Anwendung\b"
NOT_TO_APPLY = r"[^.;:,]{0,80}?\bnicht\s+(?:anzuwenden|anwendbar)\b"
NON_APPLICATION = (rf"(?:(?:gilt|gelten)\b{NOT}|(?:findet|finden)\b{NO_APPLICATION}|(?:ist|sind)\b{NOT_TO_APPLY}|"
                   r"(?:(?:shall|does|do)\s+not\s+apply|(?:is|are)\s+not\s+applicable)\b(?!\s+(?:only|solely|merely)\b))")
DEROGATION = (r"(?:abweichend\s+von|(?:in\s+)?Abweichung(?:en)?\s+von|Ausnahmen?\s+von|ausgenommen\s+von|befreit\s+von|Befreiung(?:en)?\s+von|"
              r"ungeachtet|(?:by\s+way\s+of\s+|in\s+)?derogations?\s+from|derogat(?:e|es|ed|ing)\s+from|notwithstanding|exceptions?\s+to|"
              r"exempt(?:ed|ions?)?\s+from|excluded\s+from|relieved\s+(?:from|of)|released\s+from|deviat(?:e|es|ed|ing|ions?)\s+from|"
              r"depart(?:s|ed|ing|ures?)?\s+from|not\s+(?:be\s+)?subject\s+to)")
# what the cited provision demands, named before its number: "von den Anforderungen des § 5", "from the requirements of Article 7"
OF = (r"\s+(?:(?:den|dem|der|des|die|the|any|all)\s+)*(?:(?:Vorschriften|Bestimmungen|Anforderungen|Regelungen|Pflicht(?:en)?|Verpflichtung(?:en)?|"
      r"Verbot(?:en|e?s)?|provisions?|requirements?|obligations?|prohibitions?|duty|duties|scope)\s+(?:des|der|nach|in|aus|gemäß|of|under|"
      r"(?:set\s+out|laid\s+down|referred\s+to)\s+in)\s+(?:the\s+)?)?$")
BEFORE = re.compile(rf"\b{DEROGATION}{OF}|\b(?:statt|anstatt|anstelle|an\s+Stelle|instead\s+of|in\s+place\s+of|in\s+lieu\s+of)\b[^.;:,]{{0,80}}$", re.I)
AFTER = re.compile(r"(?:\s*(?:Satz|Nr\.|Nummer|Buchstabe|Unterabsatz|sentence|point|subparagraph)\s+\S+)*\s*" + NON_APPLICATION, re.I)
# the verb before the citation, what it says after it: "für Zelte gilt § 5 nicht" (but not § 2 in "§ 6 gilt für Anlagen nach
# § 2 nicht"), "auf Zelte findet § 5 keine Anwendung", "von § 5 kann abgewichen werden"
AROUND = tuple((re.compile(before, re.I), re.compile(after, re.I)) for before, after in (
    (rf"\b(?:gilt|gelten)\s+(?!(?:nach|gemäß)\b)(?:(?!{PREPOSITION}){WORD}\s+){{0,6}}$", NOT),
    (rf"\b(?:findet|finden)\s+(?:(?!{PREPOSITION}){WORD}\s+){{0,6}}$", NO_APPLICATION),
    (rf"\b(?:ist|sind)\s+(?:(?!{PREPOSITION}){WORD}\s+){{0,6}}$", NOT_TO_APPLY),
    (rf"\bvon{OF}", r"(?:(?!\bvo[nm]\b)[^.;:]){0,120}?\b(?:ausgenommen|befreit|freigestellt|entbunden|abgewichen|abweichen|abzuweichen|abweichend\w*)\b"),
))
CLEAR = re.compile(rf"\b{DEROGATION}\b|\b{NON_APPLICATION}", re.I)
WORDING = re.compile(r"\b(?:Ausnahmen?|ausgenommen|abweichend|Abweichung|ungeachtet|nicht\s+anzuwenden|keine\s+Anwendung|exceptions?|except|exempt\w*|"
                     r"derogat\w*|notwithstanding)\b", re.I)
# further words of the forms above: near a citation alone they say nothing
OTHER_WORDING = re.compile(r"\b(?:abweichen\w*|abgewichen|abzuweichen|befreit|freigestellt|entbunden|statt|anstatt|anstelle|an\s+Stelle|instead|in\s+place|in\s+lieu)\b", re.I)
# a text after a list that goes on with its sentence ("…, soweit dies möglich ist") or says for what the list holds ("Satz 1
# gilt nicht für Zelte.", "Dies gilt nur für Neubauten.", "Ausgenommen sind Zelte.")
CLOSES_A_LIST = re.compile(
    r"\W*(?:\d{1,2}\s+)?(?:[a-zäöü]|Ausgenommen\b|Ausnahmen?\b|Exceptions?\b|(?:Dies|Das|This|(?:Die\s+)?(?:Satz|Sätze|Absatz|Nummern?|Buchstaben?)\s+\S+(?:\s+(?:und|bis)\s+\S+)?|"
    r"(?:Sentences?|Paragraph|Points?)\s+\S+(?:\s+(?:and|to)\s+\S+)?|The\s+first\s+(?:sentence|subparagraph))\s+"
    r"(?:gilt|gelten|findet|finden|ist|sind|appl(?:y|ies)|does|do|shall|is|are)\b)")


def may_except(text: str) -> bool:
    """Whether a text has any of this wording (a quick look before its citations are read)."""
    return any(p.search(text) for p in (WORDING, CLEAR, OTHER_WORDING))


def excepts(text: str, start: int, end: int) -> bool:
    """Whether the text makes an exception to what text[start:end] cites."""
    before = text[max(0, start - 160):start]
    return bool(BEFORE.search(before) or AFTER.match(text, end) or any(b.search(before) and a.match(text, end) for b, a in AROUND))


def uncertain(sentence: str) -> bool:
    return bool(WORDING.search(sentence)) and not CLEAR.search(sentence)
