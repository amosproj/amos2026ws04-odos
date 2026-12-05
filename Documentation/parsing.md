# Legal and technical-standard parsing

The parser converts Docling extraction into a canonical `DocumentModel`. The German-law, EU-legislation and technical-standard profiles share one processing lifecycle, while each profile defines its own heading vocabulary, hierarchy and recognition rules.

## Entry point and profile selection

```python
from odos.parsing import parse_document

model = parse_document("output/law/docling_raw.json", "german_law")
```

`parse_document` takes an explicit profile. The CLI also requires an explicit mode for `process`. The web pipeline attempts the configured profiles and accepts a document only when exactly one recognizes its legal structure. This selection is based on document structure, not the uploaded filename.

The profiles were developed around German legislation and German-language EU legislation, including the MBO and Regulation (EU) 2023/1230. Recognition of a new document does not guarantee a correct parse; review warnings and representative passages.

## Processing stages

| Stage | Main responsibility |
|---|---|
| Read source | Load Docling items, text and page information |
| Load evidence | Read PDF text-layer evidence bound to the extraction |
| Preprocess | Handle repeated headers/footers, reading order, evidence-based text restoration and source segmentation; derive highlight geometry |
| Parse structure | Use the profile recognizer to create legal units and assign element IDs |
| Finalize structure | Move remaining page furniture out of the legal tree |
| Resolve footnotes | Associate reference marks with footnote content when supported by evidence |
| Segment sentences | Derive logical sentences as text ranges, including sentences spanning list items |
| Normalize TOC | Reconstruct logical table-of-contents entries and resolve supported targets |
| Resolve references | Profiles that declare it (technical standards): recognise internal cross-references and resolve unambiguous ones |
| Report unsupported content | Warn about pages printed as images only (no text layer); nothing is read from them |

Validation and public JSON export follow parsing. They inspect the finished model; they are not legal-rule interpretation.

## Modules

| Location under `backend/src/odos/` | Purpose |
|---|---|
| `normalization/docling_reader.py` | Docling items and source text |
| `normalization/reading_order.py` | PDF evidence and reading-order handling |
| `normalization/hygiene.py` | Preprocessing orchestration |
| `normalization/source_text.py` | Evidence-based restoration of text differences |
| `normalization/source_marks.py` | Superscript marks and their roles |
| `normalization/highlight.py` | PDF highlight geometry |
| `parsing/engine.py` | Shared lifecycle |
| `parsing/builder.py` | Element construction, IDs and hierarchy |
| `parsing/profiles/german_law/` | German legal recognition and mappings |
| `parsing/profiles/eu_legislation/` | EU legal recognition and mappings |
| `parsing/profiles/technical_standard/` | Technical-standard recognition (DIN, DIN EN, DIN ISO, DIN EN ISO, DIN VDE, DIN SPEC, ISO, IEC, EN) |
| `parsing/sentences.py`, `footnotes.py`, `toc.py` | Derived annotations and links |
| `parsing/unsupported.py` | Reports image-only pages (out of scope) |
| `parsing/accounting.py` | Content accounting and report writing |

## German-law annexes

A German act may end with numbered annexes (`Anlage 2 …`, `Anhang 3 …`) or with one unnumbered annex that has a title (`Anhang Anforderungen und Maßnahmen …`). Both close the last § and become top-level `annex` nodes. A numbered annex keeps the id `doc/anlage-<n>`; an unnumbered one is named by the act's own word (`doc/anhang`, `doc/anlage`) and flagged `unnumbered_annex_heading`. A title must start like one (a capital, `(`, `zu`), so `Anlagen zum Gesetz` or a facility called `Anlage` in running text is no annex.

| Inside an annex | Result |
|---|---|
| Its own contents list (`Inhaltsübersicht` as a heading, or at the end of the annex heading) | a second `tableOfContents` node `doc/<annex>-toc` with its lines and a contents table whose first column holds the numbers; not annex text. It ends where the text begins: its first number again, an Absatz, a structural heading, or a long text. A short note before the list (`(Fundstelle …)`) stays annex text |
| `1 Allgemeine Anforderungen`, `2.3 Fluchtwege`, `4.1. Sanitärräume` | `heading` nodes nested by their numbers (`doc/anhang/h-2/h-2.3`); a heading closes every open heading whose number it does not extend |
| A numbered heading that Docling labelled as text or list item | a heading only when it is short, ends no sentence and its number continues the annex's numbering (`1.11` → `2`, `2.1`, `1.12`); `2 Meter hohe Regale …` stays text. Flag `annex_heading_labelled_text_by_docling_confirmed` |
| A letter-spaced heading (`1 A l l geme i ne An f o r de r ungen`) | the title takes the spacing of the annex's contents list when only whitespace differs (flag `title_spacing_from_annex_contents`); `original_text` keeps the printed form |
| `(1)`, `a)` under a heading | Absätze (`subsection`) under the heading, letters under the Absatz or heading |

A heading without Absätze is a sentence unit of its own; its nested headings are units of their own and are not repeated in its sentences. Known limit: a contents line that ends with a bare `§ n` (`Anlage (zu § 3)`) is still read as a further § entry by the contents parser.

## Technical-standard parser (`technical_standard`)

A generic structural parser for the layout shared by DIN, DIN EN, DIN ISO, DIN EN ISO, DIN VDE, DIN SPEC and standalone ISO / IEC / EN standards. It extracts structure only; the technical meaning is not interpreted. Document numbers in the examples below are fictional. Run it with `odos process <pdf> -o <dir> --mode technical_standard`.

| Structure | How it is recognised |
|---|---|
| Title block, issue | `DIN EN ISO 9900001`, `DIN VDE 9900100-730:2093-06`, `ISO 9900016:2085` ...; an issue printed as a running cover header ("März 2091") becomes `version.date` |
| Cover of an adopted EN/ISO text | a second title block (`EUROPÄISCHE NORM`, `EN ISO 9900001`) is front matter with its own `standardTitle` |
| Forewords, introduction | `Vorwort`, `Foreword`, `Einleitung`, `Introduction`, and in the front matter qualified forewords (`Nationales Vorwort`, `Europäisches Vorwort`, `European foreword`, `Avant-propos`: a short capitalised heading with at most two words before the foreword word); unnumbered sub-headings inside are kept as text and flagged |
| Table of contents | `Inhalt`/`Contents` becomes `tableOfContents`; entries are rebuilt and linked to clauses, annexes and unnumbered units (dot leaders and page numbers are not part of the title, see below). The contents end where a heading they name starts on a page without contents lines; the contents heading repeated on a further contents page is flagged `toc_heading_repeated` and is no entry |
| Clauses | hierarchy follows the printed number: `1` > `1.1` > `1.1.1`; annex clauses `A.1` > `A.1.1` |
| Definitions | in the terms-and-definitions clause a numbered entry with a term is a `definition`. `3.1` and its term may be two headers. An entry with numbered entries below it is a group heading (`clause`) |
| Notes, examples | `ANMERKUNG [n]`, `NOTE [n]`, `BEISPIEL`, `EXAMPLE` in capitals; in ordinary case (`Anmerkung 1:`, `Note 2 to entry:`, `Example:`) only with the colon, so prose such as "Note that ..." never matches |
| Figures, tables | captions `Bild N - ...`, `Table N: ...`, `Tabelle N / ...`, `Tabelle N (fortgesetzt)`, `Table N (cont.)`, joined to their table or picture by Docling nesting or by position (see below). A table printed over a page break becomes one table (see below) |
| Annexes | `Anhang A (informativ)` on one or several lines, `Nationaler Anhang NA`; `classification` is `normative`/`informative`. A national annex holds its own bibliography |
| Bibliographies, footnotes, lists, formulas | `Literaturhinweise`/`Bibliography`; Docling footnotes; `—`, `⎯`, `a)`, `1)`, `ii)` items; displayed formulas (see below) |

Reading order and page breaks: a zone heading whose box lies entirely above every earlier item of its page is moved before them (flag `reading_order_repaired_heading_moved_before_lower_page_items`); unmarked text that runs over a page break joins its element through the shared continuation rule. Nothing is invented: unnumbered headings, definitions Docling split mid-sentence and entries whose start is not recognised stay as flagged text.

Docling keeps captions only as children of their table or picture. `read_docling_json(path, include_nested=True)` reads them; the German and EU profiles do not (`LegalProfile.read_nested_items`), so their output is unchanged.

**Formulas and numbers.** A displayed formula is recognised by what it says, whatever Docling calls it (heading, text, list item, formula): two sides of a relation (`=`, `<=`, `≥` ...) and, without an equation number, nothing but notation; with one (`(4)`, `(2.3)`, `(A.1)`) a few words may remain. It becomes a `formula` in the unit that is open where it is printed. A leading number is not a unit number when it reads as a value (`30 ml <= ...`, a lone `1200 mm`), when it stands between two consecutive numbers without belonging there (`2`, `250`, `3`), or when a top-level title starts in lower case far out of sequence. Such a line is kept as `text` with the reason in `uncertainty_reasons`. A capitalised gap in the numbering stays a clause and is reported (`TS_CLAUSE_NUMBER_GAP`).

**Footnote labels.** Docling can label the paragraph below a table as its footnote. A "footnote" without a footnote mark whose number continues the open clause, followed by a capital, becomes that clause (`footnote_label_overridden_by_numbering`). Every other footnote without a mark stays a footnote and is flagged `footnote_without_footnote_mark`.

**Tables, figures and captions.** A table or picture that Docling reads after text printed below it, in the same column, is moved back to its printed place (`reading_order_repaired_float_moved_to_printed_position`). A caption that is not nested is joined to the table or picture directly above or below it with no text in between. A caption that fits two objects equally, or none, stays on its own and is flagged. Text inside a captioned picture is a child of the figure and never opens structure. A figure or table stays in the unit where it is printed; if its caption names another unit, `TS_CAPTION_NAMES_OTHER_UNIT` reports it.

**Metadata outside the known families.** When no identifier of a known family is found, the identifier, issue and language are read from labelled cover fields (`Dokumentnummer`, `Document number`, `Ausgabe`, `Issue date`, `Sprache` ...) and from a repeated running header such as `ABC-SP 12:2091-04`; the title is the labelled title or the most prominent heading of the first page. Conflicting identifiers are reported (`TS_METADATA_CONFLICT`) and none is chosen. Such an identifier has no `nativeDocumentType` and does not count for automatic recognition.

**Contents lists without leaders.** A page column of a contents table (named `Seite`/`Page`, or the last column with rising numbers beside the titles) is not part of the entries. Page numbers after plain titles are removed when most titles end in a rising number that the body headings do not print.

**Automatic recognition.** An upload runs every profile and accepts the document only when exactly one finds its structure. A technical standard needs numbered clauses **and** either an identifier of a known standard family or the Scope / Normative-references clauses of the ISO/IEC drafting rules; numbered clauses alone (a manual, a contract) are refused. If the technical-standard parser itself fails during automatic recognition, the failure is logged and another profile's result is used; if no other profile reads the document, the job fails. An excerpt that holds only an identified standard's table of contents is accepted (structure empty, `tableOfContents` filled). The identifier is read from the title line (`DIN EN ISO 9900001:2091-03`, `DIN SPEC 9900015:2086-04 (D)`, `ETSI EN 999 001 V7.1.1 (2090-06)`, `DIN VDE 9900100-730 (VDE 9900100-730):2093-06`, `ISO/IEC 9900017:2088(E)`), or from the most frequent running header when the cover has none; the edition from `März 2091` / `Edition 7.0 2090-04`.

**Also handled:** nested lists by indentation (`⎯` > `1)` > `a)` > `ii)`), numbered paragraphs without title (`6.4.1.1 Das Summen ...`, kept only when the number continues the open clause), introduction numbering `0.1`, bilingual PDFs (the second language restarts at `1` and is flagged `numbering_restarts_second_part`), a cover table or logo as front matter.

**Also handled:** IEV-style terminology (`997-11-01`) as definitions under `HAUPTABSCHNITT 997-11 – …` divisions, with the English and French headings of a division kept beside it (`parallel_language_heading`) and `[IEV …]` source lines flagged; part-prefixed numbering without `1 Scope` (`760`, `760.1`, `761.3.2.1`); a paragraph number alone on its line (`761.3.2.5`); forewords to amendments (`Europäisches Vorwort zur Änderung A11`); `Stichwortverzeichnisse` as an `index` unit; identifiers such as `DIN VDE 9900300-4 (VDE 9900300-4) Berichtigung 1:2096-12`, `DIN CLC/TS 9900025 (VDE V 9900400-11)`, `VDE-AR-N 9900027 (VDE-AR-N 9900027) Anwendungsregel:2096-03`, `DIN EN ISO 9900016:2095-11 (D/E)`. A contents list that Docling puts in one table (heading inside the table) is recognised by its dot-leader rows.

**Document variants.** Drafts (`E DIN …`, trailing `Entwurf`), amendments (`/A1`, `/AA`, glued `…443A3`), corrigenda (`Berichtigung 1`, `Ber1 zur Anwendungsregel`), supplements (`Beiblatt 2`) and pre-standards (`DIN VDE V …`) carry the base standard's number, so the variant is recorded in `metadata.document_variant` and becomes part of the document id and `shortTitle` (`din-vde-9900100-752-beiblatt-1`, not the id of the base standard). An identified document is accepted even without clauses when it has a foreword, annex, bibliography, table or contents list, because corrigenda, amendment drafts and supplements often consist of nothing else. An amendment's instruction lines (`Ändere Abschnitt 743.6.2 … wie folgt:`) and quoted old/new text stay text: a number only becomes a clause when it continues the open clause's numbering.

**Language editions.** A language mark printed with the identifier, or in a running header that carries the same number (`(D)`, `(E)`, `(F)`, `(D/E)`, `(D/E/F)`) is the language edition of that file: it goes into `metadata.language`, the exported `language` and the document id (`din-spec-9900015-de` vs `din-spec-9900015-en`). Without a mark the id is unchanged and the exported `language` is read from the document's own unit headings (Vorwort / Foreword / Avant-propos, Scope / Anwendungsbereich ...; at least two per language; both languages are listed for a bilingual file, e.g. `en,fr`).

**Bilingual parallel columns.** A bilingual edition (`Deutsche und Englische Fassung`) sets German and English side by side. A column-aware reading order alternates them page by page, which cuts both hierarchies in half. When consecutive pages have at least three items in each column and a heading stands in both (the same clause number, or `Vorwort`/`Foreword`), the run is reordered into two complete editions (the whole left column, then the whole right column). Every item keeps its page and gets the flag `parallel_edition:1` or `:2`, and the second edition's top-level clauses carry `numbering_restarts_second_part`. Without a repeated heading the reading order is left alone. Newer DIN covers print the issue as a bare `2091-01`; that is read as the issue too.

**Amendments.** Instruction lines (`Ändere Abschnitt 743.6.2 … wie folgt:`, `Replace Clause 5.1.1 as follows:`) end the foreword or front matter. They and the text after them are top-level `text` units flagged `amendment_instruction` / `amendment_base_title`; no clause or other hierarchy is invented. The foreword keeps what belongs to it (its text, the comment table, the list of changes). An instruction inside an open clause stays where it is printed and is only flagged. Identifiers such as `EN ISO 9900016:2085/A1:2094` and `ISO 9900016:2085/Amd 1:2094` carry the amendment as the variant.

**Test coverage.** The layout rules were developed with reference to how published standards are laid out. The committed tests use only fictional content (synthetic Docling output, and generated PDFs that run through the real Docling conversion, marked `slow`; see `backend/data/input/SOURCE.md`). They do not establish how well any particular published standard is parsed.

Contents tables: a cell that holds two numbers (`7.4 7.5`) becomes two entries, and a row that prints two languages side by side (the number repeated in the middle of the row) becomes two entries with clean titles. Rows without a number (`Vorwort | … | Foreword`) stay one entry.

**Contents read from the text layer.** Docling's table model sometimes fuses two PDF rows and drops one title, or loses the page column. When nearly every printed line across a contents table's band ends with a page number and the table has fewer rows with a page number than the page prints such lines, the entries are rebuilt from those PDF lines (`pdf_text_lines.json`, `contents_lines`); the page number is not part of the title. Such entries carry `textSource: "pdfTextLayer"` in `tableOfContentsEntries` instead of ranges into a node. Contents lines without a number (`Vorwort .... 3`, `Literaturhinweise .... 9`) are entries of their own and link by kind and title to an unnumbered heading. A page cell holding two merged rows (`24 25`) counts as page column. These rules are switched on per profile (`TocVocabulary.unnumbered_entries`, `pdf_line_fallback`); the German and EU profiles do not use them.

**Tables over page breaks.** A table segment on the next page joins the table before it into one `table` element (flag `table_segments_joined`; `table.segments` records each part's source, page and first row) only with positive evidence: the same column count, and either a caption that repeats the table number (with or without `(fortgesetzt)`/`(continued)`), or no caption, nothing but page furniture before it on its page, only notes and footnotes between the two parts, and left and right edges within 6 pt. Identical header rows alone never join tables. Header rows that a segment repeats are kept as source but appear once in `rows`. Merged cells keep the repeated text in every grid position and are listed in `mergedCells` (row, column, spans).

**Formulas.** A lone equation number (`(3)`) that Docling reads as an item of its own joins the one unnumbered formula printed on the same line to its left (`equation_number_joined`). The legend printed below a formula (`Dabei ist` / `where`, then `symbol = description` lines) is linked to it as `variables` (symbol, description, the legend line's element ID); the lines stay text, flagged `formula_legend`. A symbol must occur in the formula's text; for a formula printed as an image only symbol-like tokens with `=`, `:` or a dash are taken, and `inExpression` stays null. A formula whose text layer holds nothing or only its number is reported (`TS_IMAGE_ONLY_CONTENT`, category `unsupported_content`): its box and source reference are kept, its content is not read.

**Internal cross-references.** References printed in running text (`siehe 4.2`, `nach Abschnitt 5 und 6`, `Table 3`, `Bild B.1`, `Gleichung (2)`, `Anhang C`) become `crossReferences` with the wording verbatim and its offsets in the source node (`parsing/profiles/technical_standard/references.py`). `nach`, `gemäß`, `according to` count only before a dotted number, as do exception wordings (`abweichend von`, `ungeachtet`, `unbeschadet`, `notwithstanding`, `by way of derogation from`) and nouns for document content (`die Alternativen aus`, `the requirements of`); a verb alone (`gilt 4.2.1`, `bleibt 4.2.1 anzuwenden`, `4.2.1 applies`) counts only with a number that cannot be a decimal value (`4.2.1`, `A.3`). A number followed by a unit is a value; a number before or after another document's identifier (`DIN 9900001, Abschnitt 4`, `nach 5.1 der ISO 9900002`) is external and left out. Headings and table cells are no sources. A reference is `resolved` only when exactly one element carries that kind and number (in a bilingual edition, one in the source's own edition). Otherwise it is `unresolved` (`UNRESOLVED_INTERNAL_REFERENCE`) or `ambiguous` (`AMBIGUOUS_INTERNAL_REFERENCE`, with `candidateElementIds`); no target is guessed. Rule extraction gives a chunk the resolved targets of the references printed in it as context, once each, not recursively, under the same token budget as cited German provisions; unresolved, ambiguous and omitted targets are reported in `contextFindings`.

**Out of scope: image-only content.** ODOS reads digitally generated PDFs through their text layer and runs no OCR. A page printed only as an image (a scanned page) is reported with `IMAGE_ONLY_PAGE_NOT_SUPPORTED` (category `unsupported_content`); what Docling extracted from it is kept as it is, and nothing is inferred. Raster formulas and diagrams keep their picture and source reference; arrows and other drawn relations in figures are not modelled.

Other limits that come from the extraction: Docling may shift a page number into the number column or split one annex title over several rows. The parser keeps what Docling delivers and does not invent the rest. Not supported: tables or figures that Docling reports as neither table nor picture.

## Text that runs over a page break

A page break is a layout event, never a legal boundary. Docling delivers the tail of a unit cut by the page end as a separate item on the next page. `parsing/continuation.py` holds the one rule both profiles apply when a recognizer meets such an unmarked item: it is appended to the element that was open at the end of the previous page (`StructureBuilder.extend`), so the element keeps its complete own text, every page that carries it (`pages: [9, 10]`), one source reference, provenance box and source span per piece, and exact highlight rectangles on each page. IDs are those of the element; no `txt-n` is allocated for the fragment, and genuine children (numbered items, letters) stay separate.

No single signal decides. The element must be text-bearing with no child yet and still the innermost open container; the item must start on a later page, carry no legal marker (Absatz, Nummer, Buchstabe, Satz number, heading, EU point), have intact segmentation and reading order, sit at the page head while the element ends at the page foot (box geometry), and the text must support it: the element is not closed (no sentence end, colon or semicolon; abbreviations like "Abs." do not close it) and the item starts in lowercase, or the element ends in an unfinished phrase (comma, hyphen, dangling article/preposition/conjunction) or a sentence-sized text without any end and the geometry confirms the page boundary. A footnote or bare number labelled as body text never hosts a continuation. Page-foot notes that Docling labelled as body text (the Docker run does this for the MBO: "1 nach Landesrecht") are recognised conservatively (a run of numbered short lines in the foot zone of one page, numbered consecutively, below the text) and skipped when looking for the open text: the continuation joins the text above them, and the notes stay separate elements (flag `page_foot_note_labelled_as_body_by_docling`) or page furniture, never part of a paragraph's text. They are not retyped to `footnote`: that needs Docling's `footnote` label or reference-mark evidence (`parsing/footnotes.py`). Merged elements carry the hygiene flag `page_break_continuation_merged_confirmed`; a line-end hyphen at the break is kept as printed (`page_break_line_end_hyphen_kept`). Items that look like continuations but fail a condition stay separate and flagged (`continuation_across_page_break_attached_to_previous_element`, `possible_continuation_of_previous_element`).

Running page numbers and headers that Docling labelled as body text are found by the hygiene layer (`furniture_labelled_as_body_by_docling`) and treated as furniture by both recognizers (`SourceItem.is_page_furniture`) before any structural decision, so they cannot stand between a text and its continuation. Docling's labels differ between machines (the Docker image renders non-embedded fonts with Liberation fonts; see `DOCKER.md`), so the structure must not depend on them.

## Preservation and uncertainty

Preserve source text and source references while adding structure. Merge fragments only where supported by the evidence above; retain ambiguous continuations and warnings.

Text-layer evidence can support repairs to hyphenation and typography. It does not justify paraphrasing. Keep Docling's raw output unchanged and record repair decisions in the model.

Unknown headings, ambiguous sentence boundaries and unresolved footnote/TOC links must remain visible in diagnostics. Review those diagnostics when judging a result.

## Extending a profile

Update its recognizer and declarations for hierarchy, public types, sentence units and TOC vocabulary. Preserve coherent IDs and source links. For a new profile, also register it and add the processing mode and output mappings.

Before claiming support, manually compare representative PDFs with the structure and JSON output, including lists, page breaks, tables, footnotes and annexes. Other languages and layouts need additional work; they are not supported merely because they use a similar legal hierarchy.
