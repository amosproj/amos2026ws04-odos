// The place of a passage as a reader cites it: "§ 6 Abs. 5 Satz 1", "Artikel 2, point 1", "ANHANG I, 2.11.1", "Clause 5.2 a) 2)".
// Made from the document's own markers and never from a list of documents; the element ids stay internal.
import type { DocElement } from "../types";
import { legalPlace } from "./ruml/explanation";

export interface Citation {
  label: string;
  /** the provision the passage belongs to (§, article, annex or top-level clause), for grouping */
  paragraph: string;
}

/** What a numbered provision is called when its marker is only the number. */
const WORD: Record<string, string> = { clause: "Clause", definition: "Clause", recital: "Recital" };
const LEFT_OUT = new Set(["document", "teil", "kapitel", "abschnitt", "unterabschnitt", "chapter", "section", "front_matter", "preamble", "toc", "footnote", "footnote_heading"]);
/** Only below a provision do these say where a passage is: "a)" alone names nothing. */
const PART_ONLY = new Set(["list_item", "dash_item", "point", "subpoint", "numbered_point", "text"]);
const bare = (marker: string) => marker.replace(/[.\s]+$/, "");
const numbered = (marker: string) => /^\d/.test(marker);

function build(e: DocElement, byId: ReadonlyMap<string, DocElement>): Citation | null {
  const chain: { type: string; marker: string }[] = [];
  for (let at: DocElement | undefined = e, n = 0; at && n < 16; at = at.parent_id ? byId.get(at.parent_id) : undefined, n++) {
    const marker = (at.marker ?? at.number)?.trim();
    if (marker && /[\p{L}\d]/u.test(marker) && !LEFT_OUT.has(at.type)) chain.unshift({ type: at.type, marker }); // a dash is no marker
  }
  // "2.", "2.11.", "2.11.1." name one place: the deepest number holds the others
  const parts = chain.filter((c, i) => !chain[i + 1] || !numbered(c.marker) || !chain[i + 1].marker.startsWith(`${bare(c.marker)}.`));
  const first = parts[0];
  if (!first || PART_ONLY.has(first.type)) return null;
  const word = WORD[first.type];
  const head = word ? `${word} ${bare(first.marker)}` : bare(first.marker);
  const label = parts.slice(1).reduce((text, { type, marker }) => text + (!numbered(marker) || marker.endsWith(")") ? `${/^[A-Z]\.\d/.test(marker) ? "," : ""} ${marker}`
    : type === "numbered_point" && !/\.\d/.test(bare(marker)) ? `, point ${bare(marker)}` : `, ${bare(marker)}`), head);
  const top = /^\d+/.exec(first.marker)?.[0];
  return { label, paragraph: word && top ? `${word} ${top}` : head };
}

/** The citation of each element of a document by its id; null for an id the document does not have or that has no marker. */
export function citations(elements: readonly DocElement[]): (id: string | null | undefined) => Citation | null {
  const byId = new Map(elements.map((e) => [e.id, e]));
  const known = new Map<string, Citation | null>();
  return (id) => {
    if (!id) return null;
    let found = known.get(id);
    if (found === undefined) {
      const e = byId.get(id);
      // German statutes are cited down to the sentence, which their ids hold and their markers do not
      const statute = /(^|\/)par-/.test(id) ? legalPlace(id) : null;
      found = statute ?? (e ? build(e, byId) : null) ?? legalPlace(id);
      known.set(id, found);
    }
    return found;
  };
}
