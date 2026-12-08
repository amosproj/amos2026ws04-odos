import type { CrossReference, DocElement, DocumentModel, Provenance, TableData, TocEntry } from "./types";

// Document structure display: tree, labels, search filter and the PDF highlight geometry of elements.

export interface TreeNode {
  key: string;
  label: string;
  element: DocElement | null; // null for synthetic groups and normalized TOC entries
  children: TreeNode[];
  toc?: TocEntry; // a normalized TOC entry (read-only); clicking it opens its confirmed body element
}

export const TYPE_LABELS: Record<string, string> = {
  teil: "Teil",
  kapitel: "Kapitel",
  abschnitt: "Abschnitt",
  anlage: "Anlage",
  unterabschnitt: "Unterabschnitt",
  paragraph: "§",
  absatz: "Absatz",
  nummer: "Nummer",
  buchstabe: "Buchstabe",
  doppelbuchstabe: "Doppelbuchstabe",
  text: "Text",
  unmarked_list_item: "List item",
  footnote_heading: "Footnote",
  footnote: "Footnote text",
  table: "Table",
  toc: "Table of contents",
  toc_entry: "TOC entry",
  front_matter: "Front matter",
  unrecognized: "Unrecognized",
  // EU legislation
  doc_title: "Title",
  preamble: "Preamble",
  preamble_formula: "Opening formula",
  citation: "Citation",
  recitals_intro: "Recitals intro",
  recital: "Recital",
  enacting_formula: "Enacting formula",
  chapter: "Chapter",
  section: "Section",
  article: "Article",
  article_paragraph: "Paragraph",
  numbered_point: "Point (1.)",
  point: "Point (a)",
  subpoint: "Sub-point (i)",
  annex: "Annex",
  annex_part: "Annex part",
  annex_heading: "Annex heading",
  conclusions: "Conclusions",
  final_formula: "Final formula",
  signature: "Signature",
  // technical standards
  standard_title: "Title",
  foreword: "Foreword",
  introduction: "Introduction",
  clause: "Clause",
  definition: "Term",
  note: "Note",
  example: "Example",
  figure: "Figure",
  formula: "Formula",
  bibliography: "Bibliography",
  bibliographic_entry: "Bibliography entry",
  list_item: "List item",
  dash_item: "List item",
  index: "Index",
  standard_annex: "Annex",
};

const CONTAINER_TYPES = new Set(["document", "teil", "kapitel", "abschnitt", "unterabschnitt", "chapter", "section", "front_matter", "preamble", "toc"]);

/** Types whose printed marker is the whole reference ("Artikel 7", "§ 6", "Anhang B", "ANMERKUNG 1"). */
const SELF_NAMED = new Set(["article", "paragraph", "standard_annex", "note", "example", "figure"]);

/** The legal reference of an element as a reader cites it: the element and the provisions that contain it, e.g. "Artikel 7 · Paragraph (2)"
 *  or "§ 6 · Absatz (3) · Nummer 1.". Only the document's own markers and type names are used; chapters and parts are left out. */
export function legalReference(e: DocElement, byId: Map<string, DocElement>): string {
  const chain: DocElement[] = [];
  for (let cur: DocElement | undefined = e, n = 0; cur && n < 12; cur = cur.parent_id ? byId.get(cur.parent_id) : undefined, n++) {
    if (!CONTAINER_TYPES.has(cur.type)) chain.unshift(cur);
  }
  const part = (x: DocElement) => {
    const label = TYPE_LABELS[x.type] ?? x.type;
    const marker = x.marker?.trim();
    if (!marker) return label;
    return marker.toLowerCase().startsWith(label.toLowerCase()) || SELF_NAMED.has(x.type) ? marker : `${label} ${marker}`;
  };
  return chain.length ? chain.map(part).join(" · ") : (TYPE_LABELS[e.type] ?? e.type);
}

/** A split element's box is the box of the whole Docling item, not of its own text — unless the backend proved
 *  exact per-line rectangles from the PDF glyphs (`highlight_boxes`). */
export function hasPartialBox(e: DocElement): boolean {
  if (e.highlight_boxes?.length) return false;
  return (e.source_spans ?? []).some((s) => s.bbox_scope === "docling_item");
}

/** What the PDF viewer draws for an element: exact line rectangles where proven, otherwise its provenance boxes. */
export function highlightsOf(e: DocElement | null | undefined): { boxes: Provenance[]; approximate: boolean } {
  if (!e) return { boxes: [], approximate: false };
  if (e.highlight_boxes?.length) return { boxes: e.highlight_boxes, approximate: false };
  return { boxes: e.provenance, approximate: hasPartialBox(e) };
}

export function elementLabel(e: DocElement, max = 90): string {
  const head = [e.marker, e.title ?? e.content_text ?? e.original_text].filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
  const text = head || e.original_text.replace(/\s+/g, " ").trim() || TYPE_LABELS[e.type] || e.type;
  return text.length > max ? text.slice(0, max - 1) + "…" : text;
}

/** Builds the display tree from the flat model; nothing is hidden or reordered. */
export function buildTree(model: DocumentModel): { roots: TreeNode[]; byKey: Map<string, TreeNode>; parentOf: Map<string, string> } {
  const byId = new Map(model.elements.map((e) => [e.id, e]));
  const byKey = new Map<string, TreeNode>();
  const parentOf = new Map<string, string>();

  const make = (e: DocElement): TreeNode => {
    const children = e.children_ids.map((c) => byId.get(c)).filter((x): x is DocElement => !!x).map(make);
    const node: TreeNode = {
      key: e.id, label: elementLabel(e), element: e, children,
    };
    byKey.set(node.key, node);
    children.forEach((c) => parentOf.set(c.key, node.key));
    return node;
  };

  const root = byId.get(model.root_id);
  const top = (root?.children_ids ?? []).map((c) => byId.get(c)).filter((x): x is DocElement => !!x);
  const front = top.filter((e) => e.region === "front");
  const roots: TreeNode[] = [];
  if (front.length) {
    const kids = front.map(make);
    const group: TreeNode = {
      key: "group:front", label: `Front matter (${front.length})`, element: null, children: kids,
    };
    byKey.set(group.key, group);
    kids.forEach((k) => parentOf.set(k.key, group.key));
    roots.push(group);
  }
  for (const e of top.filter((e) => e.region !== "front")) {
    const node = make(e);
    if (e.type === "toc" && model.toc_entries?.length) tocView(node, model.toc_entries, byKey, parentOf);
    roots.push(node);
  }
  return { roots, byKey, parentOf };
}

/** What clicking a tree row does: select an element, open a TOC entry's confirmed body element, or toggle a group.
 *  An unconfirmed TOC entry does nothing (it is read-only and has no proven target). */
export function clickAction(n: TreeNode): { select: string } | { toggle: string } | null {
  if (n.toc) return n.toc.target_id ? { select: n.toc.target_id } : null;
  if (n.element) return { select: n.key };
  return { toggle: n.key };
}

/** The TOC shows the normalized entries in printed order; Docling's raw TOC items stay available
 *  in their own group. Nothing of the raw items is changed or hidden. */
function tocView(toc: TreeNode, entries: TocEntry[], byKey: Map<string, TreeNode>, parentOf: Map<string, string>): void {
  const raw = toc.children;
  const rawGroup: TreeNode = {
    key: "group:toc-raw", label: `Raw Docling TOC items (${raw.length})`, element: null, children: raw,
  };
  raw.forEach((c) => parentOf.set(c.key, rawGroup.key));
  const items: TreeNode[] = entries.map((t) => ({
    key: `tocentry:${t.id}`, label: [t.marker, t.title].filter(Boolean).join(" ") || t.id, element: null, children: [], toc: t,
  }));
  for (const n of [...items, rawGroup]) {
    byKey.set(n.key, n);
    parentOf.set(n.key, toc.key);
  }
  toc.children = [...items, rawGroup];
}

/** Keys of nodes whose text matches the search plus their ancestors. null = no search active. */
export function visibleKeys(byKey: Map<string, TreeNode>, parentOf: Map<string, string>, query: string): Set<string> | null {
  const q = query.trim().toLowerCase();
  if (!q) return null;
  const keep = new Set<string>();
  for (const n of byKey.values()) {
    const e = n.element;
    if (!e) continue;
    if ((e.original_text + " " + (e.title ?? "")).toLowerCase().includes(q)) {
      let k: string | undefined = n.key;
      while (k && !keep.has(k)) {
        keep.add(k);
        k = parentOf.get(k);
      }
    }
  }
  return keep;
}

export interface Rect { left: number; top: number; width: number; height: number }

/** Converts a Docling bounding box (PDF points) to CSS pixels on a page of height `pageHeight` points. */
export function bboxToRect(b: NonNullable<Provenance["bbox"]>, pageHeight: number, scale: number): Rect {
  const top = b.coord_origin.toUpperCase().includes("BOTTOM") ? pageHeight - b.t : b.t;
  const height = Math.abs(b.t - b.b);
  return { left: b.l * scale, top: top * scale, width: (b.r - b.l) * scale, height: height * scale };
}

/** The rectangles to draw on `page`: only the boxes of that page, converted to CSS pixels. */
export function rectsOnPage(highlights: Provenance[], page: number, pageHeight: number, scale: number): Rect[] {
  return highlights.filter((h) => h.page_no === page && h.bbox).map((h) => bboxToRect(h.bbox!, pageHeight, scale));
}

/** The page the PDF viewer jumps to when an element is selected: the first page its text is on. */
export const firstPage = (e: DocElement | null | undefined): number | null => e?.pages[0] ?? null;

/** The flag the parser sets on an element that received the rest of its text from the next page. */
export const PAGE_BREAK_MERGED = "page_break_continuation_merged_confirmed";
/** ... and on one whose text block Docling split into two boxes on the same page. */
export const BLOCK_SPLIT_MERGED = "block_split_on_page_merged_confirmed";

/** The element's complete own text as it reads: the pieces of a text that a page break (or a split box) cut are one
 *  running text (the model keeps them one per line, one per source item). Other line breaks, e.g. of a heading and
 *  its title, stay. */
export function fullText(e: DocElement): string {
  if (!e.hygiene_flags?.some((f) => f === PAGE_BREAK_MERGED || f === BLOCK_SPLIT_MERGED)) return e.original_text;
  return e.original_text.split("\n").map((piece) => piece.trim()).filter(Boolean).join(" ");
}

export interface TableCell { text: string; rowSpan: number; colSpan: number }

/** The table as printed: a merged cell appears once with its spans, the grid positions it covers are left out. */
export function tableLayout(t: TableData): TableCell[][] {
  const spans = new Map((t.spans ?? []).map((s) => [`${s.row}:${s.col}`, s]));
  const covered = new Set<string>();
  for (const s of spans.values()) {
    for (let r = s.row; r < s.row + s.row_span; r++) {
      for (let c = s.col; c < s.col + s.col_span; c++) if (r !== s.row || c !== s.col) covered.add(`${r}:${c}`);
    }
  }
  return t.rows.map((row, r) => row.flatMap((text, c) => {
    if (covered.has(`${r}:${c}`)) return [];
    const s = spans.get(`${r}:${c}`);
    return [{ text, rowSpan: s?.row_span ?? 1, colSpan: s?.col_span ?? 1 }];
  }));
}

/** The references printed in an element and the resolved references that point to it. */
export function referencesOf(refs: CrossReference[] | undefined, id: string): { outgoing: CrossReference[]; incoming: CrossReference[] } {
  const all = refs ?? [];
  return { outgoing: all.filter((r) => r.source_element_id === id), incoming: all.filter((r) => r.status === "resolved" && r.target_id === id) };
}
