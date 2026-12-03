"""Where tables, pictures and their captions stand on the page, read from the boxes Docling reports.

Boxes are bottom-left based (a larger ``t`` is higher on the page). Without such boxes nothing is moved or guessed.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from odos.normalization.docling_reader import SourceItem

FLOAT_MOVED = "reading_order_repaired_float_moved_to_printed_position"
CAPTION_AMBIGUOUS = "caption_between_two_objects"
MAX_CAPTION_GAP = 72.0  # points between a caption and its table or figure
CLEAR_DIFFERENCE = 4.0  # a caption nearer to one object than to another by less than this decides nothing
TOUCH = 2.0
# printed footnote marks: "1) ", "1 ", "*", "†", superscript digits, "a) "
FOOTNOTE_MARK_RX = re.compile(r"^(?:N?\d{1,2}\)|\d{1,2}\s|\(\d{1,2}\)|[a-z]\)|\*|†|‡|[¹²³⁴⁵⁶⁷⁸⁹])")
_DOTTED_START_RX = re.compile(r"^(?:\d+|[A-Z]{1,2})(?:\.\d+)+\s+\S")


def box_of(item: SourceItem):
    """(page, box) of an item with a bottom-left box, else (None, None)."""
    p = next((p for p in item.provenance if p.bbox is not None), None)
    if p is None or not p.bbox.coord_origin.upper().startswith("BOTTOM"):
        return None, None
    return p.page_no, p.bbox


def is_object(item: SourceItem) -> bool:
    return item.table is not None or item.label == "picture"


def _side_by_side(a, b) -> bool:
    """True when two boxes share no horizontal range (different columns)."""
    return min(a.r, b.r) - max(a.l, b.l) <= 0


def _body_text_in_footnote_label(item: SourceItem) -> bool:
    """A "footnote" without a footnote mark that starts like a numbered paragraph: it may not belong to the table above it."""
    t = item.orig.strip()
    return item.label == "footnote" and not FOOTNOTE_MARK_RX.match(t) and bool(_DOTTED_START_RX.match(t))


def _blocks(items: list[SourceItem]) -> list[list[SourceItem]]:
    """Each table or picture together with the items Docling nests in it; every other item on its own."""
    out: list[list[SourceItem]] = []
    owner: str | None = None
    for it in items:
        if owner is not None and it.nested_in == owner and not _body_text_in_footnote_label(it):
            out[-1].append(it)
            continue
        out.append([it])
        if is_object(it):
            owner = it.ref
        elif it.nested_in != owner:
            owner = None
    return out


def repair_float_order(items: list[SourceItem]) -> list[SourceItem]:
    """Docling sometimes emits a table or picture after text that is printed below it, which puts it into the following
    clause. Evidence: the object's box lies entirely above the boxes of the items read just before it, in the same column,
    and what precedes those is not below the object. The object (with its nested items) is moved up to that place."""
    blocks = _blocks(items)
    k = 0
    while k < len(blocks):
        head = blocks[k][0]
        page, box = box_of(head)
        if not is_object(head) or box is None or any(f.startswith("parallel_edition") for f in head.hygiene_flags):
            k += 1
            continue
        j, passed = k - 1, 0
        while j >= 0:
            other = blocks[j][0]
            if other.is_page_furniture:
                j -= 1
                continue
            p, b = box_of(other)
            if p != page or b.t > box.b + TOUCH or _side_by_side(b, box):
                break
            passed += 1
            j -= 1
        if passed:
            before = box_of(blocks[j][0]) if j >= 0 else (None, None)
            if before[0] != page or before[1].b >= box.t - TOUCH or _side_by_side(before[1], box):
                moved = blocks.pop(k)
                moved[0].hygiene_flags.append(FLOAT_MOVED)
                blocks.insert(j + 1, moved)
        k += 1
    return [it for block in blocks for it in block]


def _gap(caption: SourceItem, obj: SourceItem, items: list[SourceItem]) -> float | None:
    """Vertical distance between a caption and an object on the same page and column with no body text between them."""
    (page, cap), (other_page, box) = box_of(caption), box_of(obj)
    if cap is None or box is None or page != other_page or _side_by_side(cap, box):
        return None
    if cap.b >= box.t - TOUCH:  # caption above
        low, high = box.t, cap.b
    elif cap.t <= box.b + TOUCH:  # caption below
        low, high = cap.t, box.b
    else:
        return None
    if high - low > MAX_CAPTION_GAP:
        return None
    for it in items:
        if it is caption or it is obj or it.nested_in is not None or it.is_page_furniture:
            continue
        p, b = box_of(it)
        if p == page and not _side_by_side(b, box) and low - TOUCH < (b.t + b.b) / 2 < high + TOUCH:
            return None
    return max(high - low, 0.0)


def pair_captions(
    items: list[SourceItem],
    kind_of_caption: Callable[[str], str | None],
    has_own_caption: Callable[[int], bool],
    skip: Callable[[SourceItem], bool],
) -> tuple[dict[str, SourceItem], dict[str, SourceItem], set[str]]:
    """Captions Docling did not nest under their table or picture, joined to it by position.

    Returns (object ref -> caption, caption ref -> object, refs of captions left open because two objects fit equally).
    A caption fits an object of its kind that is printed directly above or below it, or that is read directly next to it.
    """
    order = {it.ref: k for k, it in enumerate(items)}
    objects = [it for k, it in enumerate(items) if is_object(it) and not has_own_caption(k) and not skip(it)]
    body = [it for it in items if it.nested_in is None and not it.is_page_furniture]
    next_to = {}
    for a, b in zip(body, body[1:]):
        next_to.setdefault(a.ref, set()).add(b.ref)
        next_to.setdefault(b.ref, set()).add(a.ref)
    fits: dict[tuple[str, str], float] = {}  # (caption ref, object ref) -> distance
    captions = {}
    for it in body:
        if is_object(it) or (kind := kind_of_caption(it.orig.strip())) is None:
            continue
        captions[it.ref] = it
        for obj in objects:
            if ("table" if obj.table is not None else "figure") != kind:
                continue
            gap = _gap(it, obj, items)
            follows = order[obj.ref] > order[it.ref]
            adjacent = obj.ref in next_to.get(it.ref, set())
            if gap is None and adjacent and (box_of(it)[1] is None or box_of(obj)[1] is None or (kind == "table" and follows)):
                gap = MAX_CAPTION_GAP
            if gap is not None:
                fits[(it.ref, obj.ref)] = gap

    chosen: dict[str, str] = {}  # caption ref -> object ref
    open_pairs = dict(fits)
    ambiguous: set[str] = set()

    def take(cap: str, obj: str) -> None:
        chosen[cap] = obj
        for key in [key for key in open_pairs if key[0] == cap or key[1] == obj]:
            del open_pairs[key]

    while open_pairs:
        choices: dict[str, list[str]] = {}  # caption -> possible objects
        wanted: dict[str, int] = {}  # object -> number of captions that could take it
        for cap, obj in open_pairs:
            choices.setdefault(cap, []).append(obj)
            wanted[obj] = wanted.get(obj, 0) + 1
        # a caption with one possible object: in a series of captioned figures this settles one pair after the other
        if single := next(((cap, objs[0]) for cap, objs in choices.items() if len(objs) == 1), None):
            take(*single)
            continue
        # an object no other caption could take, beside objects that others could
        if lone := next(((cap, own[0]) for cap, objs in choices.items() if len(own := [o for o in objs if wanted[o] == 1]) == 1), None):
            take(*lone)
            continue
        (cap, obj), gap = min(open_pairs.items(), key=lambda kv: (kv[1], order[kv[0][0]]))
        rivals = [g for (c, o), g in open_pairs.items() if c == cap and o != obj]
        if rivals and min(rivals) - gap < CLEAR_DIFFERENCE:
            ambiguous.add(cap)
            for key in [key for key in open_pairs if key[0] == cap]:
                del open_pairs[key]
        else:
            take(cap, obj)
    by_ref = {it.ref: it for it in items}
    return ({obj: captions[cap] for cap, obj in chosen.items()}, {cap: by_ref[obj] for cap, obj in chosen.items()}, ambiguous)
