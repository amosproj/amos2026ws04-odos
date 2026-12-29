"""Stage 0 (S1): Digital Twin ingestion & RDF/JSON-LD Pattern Card Indexer.

Parses heterogeneous customer Digital Twins (`.ttl`, JSON-LD `.json`/`.jsonld`,
or plain `.json` without `@context`) into an `rdflib.Graph` and collapses
tens of thousands of raw triples into ~30-60 compact structural Pattern Cards
(class, 1..3-hop predicate paths, XSD datatypes, entity counts, 1 real sample
entity snippet, and a deterministic structural hash).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Literal

from rdflib import BNode, Graph, Literal as RdfLiteral, Namespace, RDF, RDFS, URIRef
from rdflib.namespace import OWL

from odos.validation.shared.models import PatternCard, PropertyPathSummary, TwinIndex

ODOS_TWIN_NS = Namespace("urn:odos:twin:")
_IFC_PREFIX_RE = re.compile(r"^(Ifc[A-Za-z0-9]+?)(?:_[A-Za-z0-9\-]+)?$")
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9_.\-]")


class TwinGraph(Graph):
    """A twin with what triples cannot say: `recorded_empty` holds (object, property) of every relation that the source states and leaves
    empty (`"windows": []`). Without it, an object that has none looks like one for which nobody recorded any."""

    def __init__(self) -> None:
        super().__init__()
        self.recorded_empty: set[tuple[Any, Any]] = set()


def recorded_empty(graph: Graph) -> set[tuple[Any, Any]]:
    """The relations that a twin records as empty. None for a twin in RDF, which has no way to state that."""
    return {(s, p) for s, p in getattr(graph, "recorded_empty", ()) if (s, p, None) not in graph}


def _local_name(iri: str) -> str:
    if "#" in iri:
        return iri.rsplit("#", 1)[-1]
    if "/" in iri:
        return iri.rstrip("/").rsplit("/", 1)[-1]
    if ":" in iri:
        return iri.rsplit(":", 1)[-1]
    return iri


def _compact_iri(graph: Graph, term: URIRef) -> str:
    try:
        prefix, _, local = graph.compute_qname(term, generate=False)
        if prefix and local:
            return f"{prefix}:{local}"
    except Exception:
        pass
    return _local_name(str(term))


def _sanitize_key(key: str) -> str:
    cleaned = _SAFE_KEY_RE.sub("_", key.strip())
    return cleaned or "field"


def _collect_object_iris(data: Any, found: dict[str, URIRef]) -> dict[str, URIRef]:
    """Map the string `@id`/`id` of every object `_lift_plain_json_node` lifts to the IRI it mints for that object."""
    if isinstance(data, dict):
        own_id = data.get("@id") or data.get("id")
        if isinstance(own_id, str):
            found[own_id] = ODOS_TWIN_NS[_sanitize_key(own_id)]
        for k, v in data.items():
            if k not in ("@id", "@type", "@context") and isinstance(v, (dict, list)):
                _collect_object_iris(v, found)
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                _collect_object_iris(item, found)
    return found


def _lift_scalar(value: Any, refs: dict[str, URIRef], own_id: Any) -> URIRef | RdfLiteral:
    """A string naming another object of the twin (TerminusDB-style reference) is an edge to it, anything else a literal."""
    # Exact match only, so free text that happens to equal another object's id (say a `name`) becomes an edge as well;
    # the object's own id (its `id` attribute) stays a literal.
    if isinstance(value, str) and value != own_id and value in refs:
        return refs[value]
    return RdfLiteral(value)


def _lift_plain_json_node(
    graph: Graph,
    data: Any,
    node: URIRef | BNode,
    path_prefix: str = "root",
    refs: dict[str, URIRef] | None = None,
) -> None:
    """Deterministically lift plain JSON objects/arrays into RDF triples under `urn:odos:twin:`.

    `refs` is the id -> IRI map of the whole twin; the outermost call builds it, so that references are resolved
    whatever the order of the objects.
    """
    if refs is None:
        refs = _collect_object_iris(data, {})
    if isinstance(data, dict):
        own_id = data.get("@id") or data.get("id")
        raw_type = data.get("@type") or data.get("type") or data.get("class")
        if isinstance(raw_type, str) and raw_type.strip():
            graph.add((node, RDF.type, ODOS_TWIN_NS[_sanitize_key(raw_type)]))
        elif (node, RDF.type, None) not in graph:
            graph.add((node, RDF.type, ODOS_TWIN_NS[_sanitize_key(path_prefix)]))

        # Support `{nodes: [...], edges: [{source, target, type}]}` graph-JSON exports directly.
        if isinstance(data.get("nodes"), list) and isinstance(data.get("edges"), list):
            for edge in data["edges"]:
                if not isinstance(edge, dict):
                    continue
                src = edge.get("source")
                tgt = edge.get("target")
                etype = edge.get("type") or edge.get("label") or "relatedTo"
                if isinstance(src, str) and isinstance(tgt, str) and isinstance(etype, str):
                    graph.add(
                        (
                            ODOS_TWIN_NS[_sanitize_key(src)],
                            ODOS_TWIN_NS[_sanitize_key(etype)],
                            ODOS_TWIN_NS[_sanitize_key(tgt)],
                        )
                    )

        for k, v in data.items():
            if k in ("@id", "@type", "@context"):
                continue
            pred = ODOS_TWIN_NS[_sanitize_key(k)]
            if isinstance(v, list):
                if not v and isinstance(graph, TwinGraph):
                    graph.recorded_empty.add((node, pred))
                for item in v:
                    if isinstance(item, dict):
                        child_id = item.get("@id") or item.get("id")
                        child = (
                            ODOS_TWIN_NS[_sanitize_key(str(child_id))]
                            if child_id is not None
                            else BNode()
                        )
                        graph.add((node, pred, child))
                        _lift_plain_json_node(graph, item, child, path_prefix=k, refs=refs)
                    elif item is not None:
                        graph.add((node, pred, _lift_scalar(item, refs, own_id)))
            elif isinstance(v, dict):
                child_id = v.get("@id") or v.get("id")
                child = (
                    ODOS_TWIN_NS[_sanitize_key(str(child_id))]
                    if child_id is not None
                    else BNode()
                )
                graph.add((node, pred, child))
                _lift_plain_json_node(graph, v, child, path_prefix=k, refs=refs)
            elif v is not None:
                graph.add((node, pred, _lift_scalar(v, refs, own_id)))
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            if isinstance(item, dict):
                item_id = item.get("@id") or item.get("id") or f"{path_prefix}_{idx}"
                child = ODOS_TWIN_NS[_sanitize_key(str(item_id))]
                _lift_plain_json_node(graph, item, child, path_prefix=path_prefix, refs=refs)


def _prepare_offline_jsonld(payload: Any) -> Any:
    """Replace unreachable remote `@context` strings/URLs with a local `@vocab` so rdflib parses offline."""
    if isinstance(payload, dict) and "@context" in payload:
        ctx = payload["@context"]
        if isinstance(ctx, str) and ctx.startswith(("http://", "https://")):
            cloned = dict(payload)
            cloned["@context"] = {"@vocab": str(ODOS_TWIN_NS)}
            return cloned
        if isinstance(ctx, dict):
            new_ctx = dict(ctx)
            if "@base" in new_ctx and isinstance(new_ctx["@base"], str) and new_ctx["@base"].startswith(("http://", "https://")):
                new_ctx["@base"] = str(ODOS_TWIN_NS)
            if "@schema" in new_ctx and "@vocab" not in new_ctx:
                new_ctx["@vocab"] = str(ODOS_TWIN_NS)
            cloned = dict(payload)
            cloned["@context"] = new_ctx
            return cloned
    return payload


def load_twin_graph(
    source: Path | str | bytes,
    filename: str | None = None,
) -> tuple[Graph, Literal["turtle", "json-ld", "json"]]:
    """Load a Digital Twin (`.ttl`, JSON-LD `.json`/`.jsonld`, or plain `.json`) into an `rdflib.Graph`."""
    if isinstance(source, Path):
        raw_bytes = source.read_bytes()
        name = filename or source.name
    elif isinstance(source, bytes):
        raw_bytes = source
        name = filename or "twin.ttl"
    else:
        path = Path(source)
        if path.exists() and path.is_file():
            raw_bytes = path.read_bytes()
            name = filename or path.name
        else:
            raw_bytes = source.encode("utf-8")
            name = filename or "twin.ttl"

    ext = Path(name).suffix.lower()
    text = raw_bytes.decode("utf-8")
    graph: Graph = TwinGraph()
    graph.bind("odos", ODOS_TWIN_NS)

    if ext in (".ttl", ".turtle", ".n3") or (ext == "" and not text.lstrip().startswith(("{", "["))):
        graph.parse(data=text, format="turtle")
        return graph, "turtle"

    payload = json.loads(text)
    has_context = (isinstance(payload, dict) and "@context" in payload) or (
        isinstance(payload, list) and any(isinstance(x, dict) and "@context" in x for x in payload)
    )
    if has_context:
        try:
            prepared = _prepare_offline_jsonld(payload)
            graph.parse(data=json.dumps(prepared, ensure_ascii=False), format="json-ld")
            if len(graph) > 0:
                return graph, "json-ld"
        except Exception:
            # Fall back to deterministic JSON lifting if JSON-LD context is non-standard (e.g. TerminusDB).
            graph = TwinGraph()
            graph.bind("odos", ODOS_TWIN_NS)

    if isinstance(payload, dict):
        root_id = payload.get("@id") or payload.get("id") or "root"
        _lift_plain_json_node(
            graph,
            payload,
            ODOS_TWIN_NS[_sanitize_key(str(root_id))],
            path_prefix="Document",
        )
    elif isinstance(payload, list):
        _lift_plain_json_node(
            graph,
            payload,
            ODOS_TWIN_NS["root"],
            path_prefix="Item",
        )
    return graph, "json-ld" if has_context else "json"


def _infer_entity_group_key(graph: Graph, subject: URIRef | BNode) -> list[tuple[str, str]]:
    """Determine semantic class key(s) for a subject, refining generic `bot:Element` via IFC `owl:sameAs` hints."""
    types = [t for t in graph.objects(subject, RDF.type) if isinstance(t, URIRef)]
    if not types:
        return []

    ifc_hint: str | None = None
    for candidate in list(graph.objects(subject, OWL.sameAs)) + [subject]:
        if isinstance(candidate, URIRef):
            m = _IFC_PREFIX_RE.match(_local_name(str(candidate)))
            if m:
                ifc_hint = m.group(1)
                break

    groups: list[tuple[str, str]] = []
    for t in types:
        t_str = str(t)
        label = _compact_iri(graph, t)
        # In RWTH IFCtoLBD exports (e.g. Duplex_LBD.ttl), windows/doors share generic bot:Element.
        # Refine by IFC subtype so Pattern Cards separate IfcWindow from IfcWall/IfcDoor.
        if ifc_hint and _local_name(t_str) in ("Element", "Product", "BuildingElement"):
            groups.append((f"{t_str}#{ifc_hint}", f"{label} ({ifc_hint})"))
        else:
            groups.append((t_str, label))
    return groups


def _collect_entity_paths(
    graph: Graph,
    start_node: URIRef | BNode,
    max_hops: int,
) -> dict[str, tuple[int, set[str], list[str]]]:
    """Bounded BFS collecting 1..max_hops outgoing predicate paths and literal datatypes."""
    found: dict[str, tuple[int, set[str], list[str]]] = {}
    queue: deque[tuple[URIRef | BNode, list[str], int]] = deque([(start_node, [], 0)])
    visited_nodes: set[Any] = {start_node}

    while queue:
        node, path_parts, depth = queue.popleft()
        if depth >= max_hops:
            continue
        for pred, obj in graph.predicate_objects(node):
            if pred in (RDF.type, RDFS.comment):
                continue
            pred_label = _compact_iri(graph, pred) if isinstance(pred, URIRef) else str(pred)
            next_parts = [*path_parts, pred_label]
            path_str = " / ".join(next_parts)
            hop_count = depth + 1

            entry = found.setdefault(path_str, (hop_count, set(), []))
            if isinstance(obj, RdfLiteral):
                dt = _compact_iri(graph, obj.datatype) if obj.datatype else "xsd:string"
                entry[1].add(dt)
                if len(entry[2]) < 2:
                    entry[2].append(str(obj)[:60])
            elif isinstance(obj, (URIRef, BNode)):
                entry[1].add("iri" if isinstance(obj, URIRef) else "bnode")
                if obj not in visited_nodes and hop_count < max_hops:
                    visited_nodes.add(obj)
                    queue.append((obj, next_parts, hop_count))
    return found


def _extract_sample_turtle(
    graph: Graph,
    sample_node: URIRef | BNode,
    max_hops: int = 3,
    max_triples: int = 35,
    max_literal_chars: int = 120,
) -> str:
    """Serialize a compact 1..3-hop subgraph around one representative entity as Turtle.

    Truncates giant literal blobs (e.g. 30k-char 3D WKT wireframe polygons) so LLM prompts
    stay around ~1.5k-3k tokens while preserving all numeric/bounding-box predicates.
    """
    sub = Graph()
    for prefix, ns in graph.namespaces():
        sub.bind(prefix, ns)

    queue: deque[tuple[URIRef | BNode, int]] = deque([(sample_node, 0)])
    visited: set[Any] = {sample_node}
    added = 0

    while queue and added < max_triples:
        node, depth = queue.popleft()
        # Sort so short/structural predicates (e.g. hasBoundingBox, x-min/y-min) come before huge WKT blobs.
        preds_objs = sorted(
            graph.predicate_objects(node),
            key=lambda po: (
                1 if isinstance(po[1], RdfLiteral) and len(str(po[1])) > max_literal_chars else 0,
                str(po[0]),
            ),
        )
        for pred, obj in preds_objs:
            if added >= max_triples:
                break
            stored_obj: Any = obj
            if isinstance(obj, RdfLiteral) and len(str(obj)) > max_literal_chars:
                stored_obj = RdfLiteral(str(obj)[:max_literal_chars] + "...[truncated]", datatype=obj.datatype)
            sub.add((node, pred, stored_obj))
            added += 1
            if depth + 1 < max_hops and isinstance(obj, (URIRef, BNode)) and obj not in visited:
                visited.add(obj)
                queue.append((obj, depth + 1))

    return sub.serialize(format="turtle").strip()


def compute_pattern_hash(class_iri: str, paths: list[PropertyPathSummary]) -> str:
    """Deterministic SHA-256 over structural class + sorted paths/datatypes (never entity values)."""
    canonical = {
        "classIri": class_iri,
        "paths": [
            {"path": p.path, "hopCount": p.hopCount, "datatypes": sorted(p.datatypes)}
            for p in sorted(paths, key=lambda item: item.path)
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def index_twin(
    source: Graph | Path | str | bytes,
    twin_name: str | None = None,
    *,
    max_hops: int = 3,
    max_entities_per_class_scan: int = 25,
    max_sample_triples: int = 30,
) -> tuple[Graph, TwinIndex]:
    """Build a `TwinIndex` of structural `PatternCard`s from a Digital Twin file or `rdflib.Graph`."""
    if isinstance(source, Graph):
        graph = source
        fmt: Literal["turtle", "json-ld", "json"] = "turtle"
        name = twin_name or "in-memory-twin.ttl"
    else:
        name = twin_name or (source.name if isinstance(source, Path) else "twin.ttl")
        graph, fmt = load_twin_graph(source, filename=name)

    grouped: dict[str, list[URIRef | BNode]] = defaultdict(list)
    labels: dict[str, str] = {}

    for subj in sorted(set(graph.subjects(RDF.type, None)), key=str):
        if not isinstance(subj, (URIRef, BNode)):
            continue
        for class_iri, class_label in _infer_entity_group_key(graph, subj):
            grouped[class_iri].append(subj)
            labels[class_iri] = class_label

    cards: list[PatternCard] = []
    all_paths: set[str] = set()

    for class_iri in sorted(grouped):
        entities = grouped[class_iri]
        merged_paths: dict[str, tuple[int, set[str], list[str]]] = {}
        for entity in entities[:max_entities_per_class_scan]:
            for path_str, (hop_count, dts, samples) in _collect_entity_paths(graph, entity, max_hops).items():
                if path_str not in merged_paths:
                    merged_paths[path_str] = (hop_count, set(dts), list(samples[:2]))
                else:
                    old_hop, old_dts, old_samples = merged_paths[path_str]
                    old_dts.update(dts)
                    for sv in samples:
                        if len(old_samples) < 2 and sv not in old_samples:
                            old_samples.append(sv)
                    merged_paths[path_str] = (min(old_hop, hop_count), old_dts, old_samples)

        path_summaries = [
            PropertyPathSummary(
                path=p_str,
                hopCount=hop_c,
                datatypes=sorted(dts),
                sampleValues=samples,
            )
            for p_str, (hop_c, dts, samples) in sorted(merged_paths.items())
        ]
        for p in path_summaries:
            all_paths.add(f"{class_iri}|{p.path}")

        sample_entity = entities[0]
        sample_ttl = _extract_sample_turtle(graph, sample_entity, max_hops=max_hops, max_triples=max_sample_triples)
        p_hash = compute_pattern_hash(class_iri, path_summaries)

        cards.append(
            PatternCard(
                classIri=class_iri,
                classLabel=labels[class_iri],
                instanceCount=len(entities),
                paths=path_summaries,
                sampleEntityIri=str(sample_entity),
                sampleTurtle=sample_ttl,
                patternHash=p_hash,
            )
        )

    cards.sort(key=lambda c: (-c.instanceCount, c.classLabel))
    return graph, TwinIndex(
        twinName=name,
        sourceFormat=fmt,
        tripleCount=len(graph),
        patternCards=cards,
        allPaths=sorted(all_paths),
    )
