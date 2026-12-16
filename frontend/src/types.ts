// The slice of the ODOS DocumentModel the demonstration reads (backend/src/odos/document_model.py), loaded from a
// job's document_model.json; fields the demo never shows are left out.

/** A Docling bounding box in PDF points. */
export interface BoundingBox {
  l: number;
  t: number;
  r: number;
  b: number;
  coord_origin: string; // "BOTTOMLEFT" or "TOPLEFT"
}

/** Where a piece of text sits in the PDF: page, box and the character range of its source item. */
export interface Provenance {
  page_no: number;
  bbox: BoundingBox | null;
  charspan: [number, number] | null;
}

/** A segment of a split Docling item. Its box covers the whole item, not just this segment. */
export interface SourceSpan {
  ref: string;
  start: number;
  end: number;
  page_no: number | null;
  bbox: BoundingBox | null;
  bbox_scope: "docling_item";
}

export interface DocElement {
  id: string;
  type: string;
  region: "document" | "front" | "toc" | "preamble" | "body" | "conclusions" | "annex" | "furniture";
  parent_id: string | null;
  children_ids: string[];
  number: string | null;
  marker: string | null;
  title: string | null;
  original_text: string;
  content_text: string;
  source_refs: string[]; // the Docling items the text comes from (several when it runs over a page break)
  pages: number[];
  provenance: Provenance[];
  hygiene_flags?: string[]; // e.g. "page_break_continuation_merged_confirmed": the text runs over a page break
  uncertain: boolean; // parser metadata kept in the data; the demo does not display it
  uncertainty_reasons: string[];
  source_spans?: SourceSpan[]; // present only for segments of a split Docling item
  highlight_boxes?: Provenance[]; // exact per-line rectangles proven from the PDF glyphs (else provenance is drawn)
  table?: TableData | null;
  variables?: FormulaVariable[]; // a formula's symbols, read from the legend printed below it
}

/** A merged table cell: the grid repeats its text in every position it covers. */
export interface CellSpan {
  row: number;
  col: number;
  row_span: number;
  col_span: number;
}

export interface TableData {
  rows: string[][];
  spans?: CellSpan[];
}

export interface FormulaVariable {
  symbol: string;
  description: string;
  element_id: string; // the legend line
  in_expression?: boolean | null; // null: the formula is an image, the symbol could not be checked
}

/** An internal reference printed in an element's text; [start, end) are code points of its content_text. */
export interface CrossReference {
  id: string;
  source_element_id: string;
  start: number;
  end: number;
  text: string;
  kind: "clause" | "annex" | "table" | "figure" | "formula";
  number: string;
  target_id: string | null; // only when exactly one element carries kind and number
  candidate_ids?: string[]; // ambiguous: every element that does
  status: "resolved" | "unresolved" | "ambiguous";
  range?: string[]; // [first, last] when the reference is part of a printed range
}

/** One line of the document's printed table of contents, linked to its body element when that is proven. */
export interface TocEntry {
  id: string;
  marker: string;
  title: string | null;
  target_id: string | null; // confirmed body element (kind, number, title and hierarchy agree)
  status: "linked" | "candidate" | "unmatched" | "ambiguous";
  evidence: string;
}

/** A half-open range [start, end) of code points of an element's `content_text`; `text_sha256` is that text's SHA-256 (UTF-8). */
export interface SentenceRange {
  element_id: string;
  start: number;
  end: number;
  text_sha256: string;
}

/** A legal sentence as ranges over element texts (the text itself is never copied into the model). */
export interface Sentence {
  id: string;
  unit_id: string;
  number?: string | null;
  ranges: SentenceRange[];
  status?: string;
  method?: string;
}

/** A note of the parser about the structure it recognized; `element_id` is absent when it concerns the document as a whole. */
export interface ParserWarning {
  code: string;
  severity: "info" | "warning";
  message: string;
  element_id?: string | null;
  source_ref?: string | null;
  category?: string | null;
}

export interface DocumentModel {
  sentences?: Sentence[];
  warnings?: ParserWarning[]; // parser notes; absent in prepared examples
  profile?: string | null; // "eu_legislation"; absent for the German-law parser
  metadata?: { title?: string | null };
  source: { num_pages: number };
  root_id: string;
  elements: DocElement[];
  toc_entries?: TocEntry[]; // normalized TOC lines in printed order
  cross_references?: CrossReference[]; // technical standards; absent in older models
}
