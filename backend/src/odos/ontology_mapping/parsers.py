"""Uploaded ontology files -> `Ontology`.

Supported and tested:
- TerminusDB schema JSON (an array with an `@context` document and `Class`, `TaggedUnion` and `Enum` documents),
- the earlier ODOS schema JSON `{"id", "classes": [{"id", "name", "description", "properties": [...]}]}`,
- RDF read with rdflib: Turtle, RDF/XML, N-Triples, N3, TriG and JSON-LD, with OWL classes and properties, RDFS
  classes and properties, and SKOS concepts.

Nothing is fetched: JSON-LD with a remote `@context` or `@import`, and XML with entity declarations, are refused;
`owl:imports` is not followed. Inheritance is read only from what the format states (`@inherits`, `rdfs:subClassOf`,
`rdfs:subPropertyOf`, `skos:broader`), never guessed from names.
"""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import quote

from odos.ontology_mapping.model import LangString, Ontology, OntologyTerm

MAX_BYTES = 10 * 1024 * 1024
MAX_TERMS = 50_000
XSD = "http://www.w3.org/2001/XMLSchema#"
_GENERIC_SEGMENTS = {"", "schema", "ontology", "ont", "onto", "ns", "vocab", "vocabulary", "owl", "rdf", "terms", "core"}
_STANDARD_NAMESPACES = ("http://www.w3.org/2002/07/owl#", "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
                        "http://www.w3.org/2000/01/rdf-schema#", XSD, "http://www.w3.org/2004/02/skos/core#")


class OntologyError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_ontology(data: bytes, filename: str | None = None) -> Ontology:
    """Parse an uploaded file; raises OntologyError with a message that names the problem, never the content."""
    if len(data) > MAX_BYTES:
        raise OntologyError("too_large", f"The ontology file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if not data.strip():
        raise OntologyError("empty", "The ontology file is empty.")
    digest = sha256(data)
    name = (filename or "").lower()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise OntologyError("encoding", "The ontology file is not UTF-8 text.") from None
    stripped = text.lstrip()
    if stripped[:1] in "[{" and not name.endswith((".ttl", ".nt", ".n3", ".trig", ".owl", ".rdf", ".xml")):
        try:
            value = json.loads(text)
        except ValueError as error:
            raise OntologyError("invalid_json", f"The ontology file is not valid JSON (line {getattr(error, 'lineno', '?')}).") from None
        if _is_terminusdb(value):
            ontology = _terminusdb(value, digest)
        elif isinstance(value, dict) and "classes" in value:
            ontology = _odos_schema(value, digest)
        elif _looks_like_jsonld(value):
            _refuse_remote_context(value)
            ontology = _rdf(text, "json-ld", digest)
        else:
            raise OntologyError("unsupported_format", "This JSON is neither a TerminusDB schema, an ODOS schema with "
                                                      "classes[], nor JSON-LD.")
    else:
        ontology = _rdf(text, None, digest, name)
    ontology.filename = filename
    return _finish(ontology)


# ── TerminusDB ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _is_terminusdb(value) -> bool:
    return isinstance(value, list) and any(isinstance(d, dict) and d.get("@type") == "@context" for d in value) \
        and any(isinstance(d, dict) and d.get("@type") in ("Class", "Enum", "TaggedUnion") for d in value)


def _documentation(doc) -> list[dict]:
    """TerminusDB `@documentation`: one object, or one object per language (`@language`)."""
    value = doc.get("@documentation")
    if isinstance(value, dict):
        return [value]
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _joined(comments: list[LangString]) -> str | None:
    return " ".join(c.value for c in comments) or None


def _terminusdb(documents: list, digest: str) -> Ontology:
    context = next(d for d in documents if isinstance(d, dict) and d.get("@type") == "@context")
    schema = context.get("@schema")
    if not isinstance(schema, str) or not schema:
        raise OntologyError("invalid_ontology", "The TerminusDB @context needs an @schema namespace.")
    prefixes = {k: v for k, v in context.items() if not k.startswith("@") and isinstance(v, str)}
    ids = {d.get("@id") for d in documents if isinstance(d, dict) and d.get("@type") in ("Class", "Enum", "TaggedUnion")}

    def expand(value: str) -> str:
        if value in ids:
            return schema + value
        prefix, _, local = value.partition(":")
        if local and prefix in prefixes:
            return prefixes[prefix] + local
        return value

    terms: list[OntologyTerm] = []
    for doc in documents:
        if not isinstance(doc, dict) or doc.get("@type") not in ("Class", "Enum", "TaggedUnion"):
            continue
        key = doc.get("@id")
        if not isinstance(key, str) or not key:
            raise OntologyError("invalid_ontology", "A TerminusDB class or enum is missing its @id.")
        docs = _documentation(doc)
        labels = [LangString(value=d["@label"], lang=d.get("@language")) for d in docs if isinstance(d.get("@label"), str)]
        comments = [LangString(value=d["@comment"], lang=d.get("@language")) for d in docs if isinstance(d.get("@comment"), str)]
        inherits = doc.get("@inherits")
        parents = [inherits] if isinstance(inherits, str) else [p for p in inherits or [] if isinstance(p, str)]
        kind = "enum" if doc["@type"] == "Enum" else "class"
        term_id = schema + key
        terms.append(OntologyTerm(id=term_id, iri=term_id, curie="", namespace=schema, localName=key, sourceKey=key, kind=kind,
                                  label=labels[0].value if labels else key, labels=labels,
                                  description=_joined(comments), descriptions=comments, parents=[schema + p for p in parents],
                                  abstract="@abstract" in doc))
        if kind == "enum":
            for value in doc.get("@value") or []:
                if isinstance(value, str) and value:
                    terms.append(OntologyTerm(id=f"{schema}{key}/{quote(value, safe='')}", iri=f"{schema}{key}/{quote(value, safe='')}",
                                              curie="", namespace=schema, localName=f"{key}/{value}", sourceKey=f"{key}/{value}",
                                              kind="enum_value", label=value, owner=term_id))
            continue
        documented: dict[str, dict[str, list]] = {}
        for d in docs:
            for prop, text in (d.get("@properties") or {}).items():
                entry = documented.setdefault(prop, {"labels": [], "comments": []})
                if isinstance(text, str):
                    entry["comments"].append(LangString(value=text, lang=d.get("@language")))
                elif isinstance(text, dict):
                    if isinstance(text.get("@label"), str):
                        entry["labels"].append(LangString(value=text["@label"], lang=d.get("@language")))
                    if isinstance(text.get("@comment"), str):
                        entry["comments"].append(LangString(value=text["@comment"], lang=d.get("@language")))
        for prop, value in doc.items():
            if prop.startswith("@"):
                continue
            target = value if isinstance(value, str) else value.get("@class") if isinstance(value, dict) else None
            wrapper = value.get("@type") if isinstance(value, dict) else None
            cardinality = ("one" if isinstance(value, str) else "optional" if wrapper == "Optional"
                           else "many" if wrapper in ("Set", "List", "Array", "Cardinality") else None)
            info = documented.get(prop, {"labels": [], "comments": []})
            terms.append(OntologyTerm(id=f"{term_id}/{prop}", iri=schema + prop, curie="", namespace=schema,
                                      localName=f"{key}/{prop}", sourceKey=f"{key}.{prop}", kind="property",
                                      label=info["labels"][0].value if info["labels"] else prop, labels=info["labels"],
                                      description=_joined(info["comments"]), descriptions=info["comments"], owner=term_id,
                                      range=expand(target) if isinstance(target, str) else None, cardinality=cardinality))
    namespaces = {**prefixes}
    prefix = _prefix_for(schema, set(namespaces))
    title = str(context.get("@documentation", {}).get("@title", "")) if isinstance(context.get("@documentation"), dict) else ""
    return Ontology(id=schema, title=title or prefix.replace("_", " "), version=digest[:12], format="terminusdb", sha256=digest,
                    namespaces={prefix: schema, **namespaces}, terms=terms)


# ── the earlier ODOS schema format ────────────────────────────────────────────────────────────────────────────────────


def _odos_schema(value: dict, digest: str) -> Ontology:
    if not isinstance(value.get("classes"), list):
        raise OntologyError("invalid_ontology", "An ODOS schema needs a classes[] array.")
    schema_id = value.get("id")
    if not isinstance(schema_id, str) or not schema_id:
        raise OntologyError("invalid_ontology", "An ODOS schema needs an id.")
    base = f"urn:odos:uploaded:{quote(schema_id, safe='')}:"
    terms = []
    for raw in value["classes"]:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"]:
            raise OntologyError("invalid_ontology", "Each class needs an id.")
        cls = base + quote(raw["id"], safe="")
        # `parentId` is not documented as inheritance in this format, so it is not read as such
        terms.append(OntologyTerm(id=cls, iri=cls, curie="", namespace=base, localName=raw["id"], sourceKey=raw["id"], kind="class",
                                  label=str(raw.get("name") or raw["id"]), description=_str(raw.get("description"))))
        props = raw.get("properties", [])
        if not isinstance(props, list):
            raise OntologyError("invalid_ontology", "Class properties must be an array.")
        for prop in props:
            if not isinstance(prop, dict) or not isinstance(prop.get("id"), str) or not prop["id"]:
                raise OntologyError("invalid_ontology", "Each property needs an id.")
            pid = f"{cls}/{quote(prop['id'], safe='')}"
            terms.append(OntologyTerm(id=pid, iri=pid, curie="", namespace=base, localName=f"{raw['id']}/{prop['id']}",
                                      sourceKey=f"{raw['id']}.{prop['id']}", kind="property", label=str(prop.get("name") or prop["id"]),
                                      description=_str(prop.get("description")), owner=cls, range=_str(prop.get("type"))))
    return Ontology(id=base, title=schema_id, version=str(value.get("version") or digest[:12]), format="odos-schema",
                    sha256=digest, namespaces={_prefix_for(base, set()): base}, terms=terms)


# ── RDF (rdflib) ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _looks_like_jsonld(value) -> bool:
    items = value if isinstance(value, list) else [value]
    return any(isinstance(i, dict) and ("@context" in i or "@graph" in i or "@id" in i) for i in items)


def _refuse_remote_context(value) -> None:
    """A string `@context` or an `@import` would make the JSON-LD processor fetch a URL."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "@import" or (k == "@context" and (isinstance(v, str) or isinstance(v, list) and any(isinstance(x, str) for x in v))):
                raise OntologyError("remote_context", "JSON-LD with a remote @context or @import is not supported: "
                                                      "inline the context. Nothing is fetched.")
            _refuse_remote_context(v)
    elif isinstance(value, list):
        for v in value:
            _refuse_remote_context(v)


def _rdf_formats(text: str, name: str) -> list[str]:
    head = text.lstrip()[:2000]
    by_name = {".ttl": "turtle", ".nt": "nt", ".n3": "n3", ".trig": "trig", ".jsonld": "json-ld",
               ".owl": "xml", ".rdf": "xml", ".xml": "xml"}
    first = next((f for ext, f in by_name.items() if name.endswith(ext)), None)
    if head.startswith("<?xml") or head.startswith("<rdf:RDF") or "<owl:Ontology" in head:
        first = "xml"
    elif re.search(r"(?mi)^\s*(@prefix|prefix|@base)\b", head):
        first = first if first in ("turtle", "n3", "trig") else "turtle"
    order = [first] if first else []
    return order + [f for f in ("turtle", "xml", "nt") if f not in order]


def _rdf(text: str, fmt: str | None, digest: str, name: str = "") -> Ontology:
    from rdflib import Graph
    if re.search(r"<!ENTITY", text[:20000], re.I):
        raise OntologyError("unsupported_xml", "XML entity declarations are not supported in ontology files.")
    errors = []
    for candidate in ([fmt] if fmt else _rdf_formats(text, name)):
        graph = Graph()
        try:
            graph.parse(data=text, format=candidate)
        except Exception as error:  # noqa: BLE001 - every rdflib parser raises its own error types
            errors.append(type(error).__name__)
            continue
        if len(graph):
            return _from_graph(graph, candidate, digest)
    raise OntologyError("unsupported_format", "The file could not be read as a TerminusDB schema, JSON-LD, Turtle, "
                                              "RDF/XML or N-Triples ontology.")


def _from_graph(graph, fmt: str, digest: str) -> Ontology:
    from rdflib import BNode, Literal, URIRef
    from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS
    OBO = "http://www.geneontology.org/formats/oboInOwl#"
    IAO_DEFINITION = URIRef("http://purl.obolibrary.org/obo/IAO_0000115")
    kinds: dict[URIRef, str] = {}
    for cls in (OWL.Class, RDFS.Class):
        for s in graph.subjects(RDF.type, cls):
            if isinstance(s, URIRef):
                kinds.setdefault(s, "class")
    for s, o in graph.subject_objects(RDFS.subClassOf):
        if isinstance(s, URIRef) and isinstance(o, URIRef) and not str(o).startswith(_STANDARD_NAMESPACES):
            kinds.setdefault(s, "class")
    for prop in (OWL.ObjectProperty, OWL.DatatypeProperty, RDF.Property):
        for s in graph.subjects(RDF.type, prop):
            if isinstance(s, URIRef):
                kinds.setdefault(s, "property")
    for s in graph.subjects(RDF.type, SKOS.Concept):
        if isinstance(s, URIRef):
            kinds.setdefault(s, "concept")
    kinds = {s: k for s, k in kinds.items() if not str(s).startswith(_STANDARD_NAMESPACES)}

    def literals(subject, *predicates) -> list[LangString]:
        out = []
        for p in predicates:
            values = [o for o in graph.objects(subject, p) if isinstance(o, Literal)]
            out += sorted((LangString(value=str(o), lang=o.language) for o in values), key=lambda x: (x.lang or "", x.value))
        return out

    def preferred(values: list[LangString]) -> str | None:
        for lang in (None, "en"):
            for v in values:
                if v.lang == lang:
                    return v.value
        return values[0].value if values else None

    def iri_list(subject, predicate) -> list[str]:
        return sorted(str(o) for o in graph.objects(subject, predicate) if isinstance(o, URIRef) and o in kinds)

    terms, warnings = [], []
    for subject, kind in kinds.items():
        iri = str(subject)
        namespace, local = split_iri(iri)
        labels = literals(subject, SKOS.prefLabel, RDFS.label)
        synonyms = literals(subject, SKOS.altLabel, SKOS.hiddenLabel, URIRef(OBO + "hasExactSynonym"),
                            URIRef(OBO + "hasRelatedSynonym"))
        descriptions = literals(subject, SKOS.definition, IAO_DEFINITION, RDFS.comment, DCTERMS.description)
        parents = iri_list(subject, SKOS.broader if kind == "concept" else RDFS.subPropertyOf if kind == "property" else RDFS.subClassOf)
        owner = range_ = None
        if kind == "property":
            domains = sorted(str(o) for o in graph.objects(subject, RDFS.domain) if isinstance(o, URIRef))
            ranges = sorted(str(o) for o in graph.objects(subject, RDFS.range) if isinstance(o, URIRef))
            owner, range_ = (domains[0] if domains else None), (ranges[0] if ranges else None)
            if len(domains) > 1:
                warnings.append(f"{local}: several rdfs:domain values; the first is shown as its class")
            if any(isinstance(o, BNode) for o in graph.objects(subject, RDFS.domain)):
                warnings.append(f"{local}: a class expression as rdfs:domain is not interpreted")
        seen, distinct = set(), []
        for d in descriptions:
            if d.value not in seen:
                seen.add(d.value)
                distinct.append(d)
        terms.append(OntologyTerm(id=iri, iri=iri, curie="", namespace=namespace, localName=local, sourceKey=iri, kind=kind,  # type: ignore[arg-type]
                                  label=preferred(labels) or local, labels=labels,
                                  synonyms=sorted({s.value for s in synonyms}), description=" | ".join(d.value for d in distinct) or None, descriptions=distinct,
                                  parents=parents, owner=owner, range=range_))
    ontology_iri = next((s for s in graph.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)), None)
    version = title = None
    if ontology_iri is not None:
        version = next((str(o) for o in graph.objects(ontology_iri, OWL.versionInfo)), None) or \
            next((str(o) for o in graph.objects(ontology_iri, OWL.versionIRI)), None)
        title = preferred(literals(ontology_iri, DCTERMS.title, RDFS.label))
    namespaces: dict[str, str] = {}
    used = {t.namespace for t in terms}
    for prefix, ns in sorted(graph.namespaces()):
        if prefix and str(ns) in used and str(ns) not in namespaces.values():
            namespaces[str(prefix)] = str(ns)
    if ontology_iri is not None:
        identifier = str(ontology_iri)
    else:
        counts: dict[str, int] = {}
        for t in terms:
            counts[t.namespace] = counts.get(t.namespace, 0) + 1
        identifier = max(sorted(counts), key=lambda ns: counts[ns]) if counts else f"urn:odos:ontology:{digest[:16]}"
    return Ontology(id=identifier, title=title or _slug(identifier), version=version or digest[:12],
                    format={"xml": "rdfxml", "nt": "ntriples"}.get(fmt, fmt), sha256=digest,  # type: ignore[arg-type]
                    namespaces=namespaces, terms=terms, warnings=sorted(set(warnings)))


# ── common ────────────────────────────────────────────────────────────────────────────────────────────────────────────


def split_iri(iri: str) -> tuple[str, str]:
    for sep in ("#", "/", ":"):
        i = iri.rfind(sep)
        if 0 < i < len(iri) - 1:
            return iri[: i + 1], iri[i + 1:]
    return iri, iri


def _str(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _slug(namespace: str) -> str:
    parts = [p for p in re.split(r"[/#:]+", namespace) if p]
    return parts[-1] if parts else namespace


def _prefix_for(namespace: str, taken: set[str]) -> str:
    """A CURIE prefix for a namespace without one: its last meaningful path segment(s), made a valid NCName."""
    parts = [p for p in re.split(r"[/#:]+", namespace) if p and not re.fullmatch(r"https?|urn|www\..*|.*\.(?:invalid|org|com|net|de|eu|io)", p)]
    while len(parts) > 1 and parts[-1].lower() in _GENERIC_SEGMENTS:
        parts = parts[:-1]
    base = re.sub(r"[^A-Za-z0-9_]", "_", parts[-1] if parts else "onto").strip("_") or "onto"
    if not base[0].isalpha():
        base = "ns_" + base
    prefix, n = base, 2
    while prefix in taken:
        prefix, n = f"{base}{n}", n + 1
    return prefix


def _finish(ontology: Ontology) -> Ontology:
    """Validate ids, assign CURIEs, resolve parents to known terms and sort deterministically."""
    terms = ontology.terms
    if not terms:
        raise OntologyError("no_terms", "No classes, properties or concepts were found in the ontology.")
    if len(terms) > MAX_TERMS:
        raise OntologyError("too_large", f"The ontology has more than {MAX_TERMS} terms.")
    ids = [t.id for t in terms]
    if len(set(ids)) != len(ids):
        duplicate = sorted({i for i in ids if ids.count(i) > 1})[0]
        raise OntologyError("duplicate_id", f"Duplicate class or property identifier: {split_iri(duplicate)[1]}")
    namespaces = dict(ontology.namespaces)
    for ns in sorted({t.namespace for t in terms}):
        if ns not in namespaces.values():
            namespaces[_prefix_for(ns, set(namespaces))] = ns
    by_ns = sorted(namespaces.items(), key=lambda kv: -len(kv[1]))
    known = set(ids)
    unknown_parents = set()
    for t in terms:
        prefix, ns = next((p, n) for p, n in by_ns if t.id.startswith(n)) if any(t.id.startswith(n) for _, n in by_ns) else ("", "")
        t.curie = f"{prefix}:{t.id[len(ns):]}" if prefix else t.id
        unknown_parents |= {p for p in t.parents if p not in known}
        t.parents = sorted(p for p in t.parents if p in known)
    warnings = list(ontology.warnings)
    if unknown_parents:
        warnings.append(f"{len(unknown_parents)} parent reference(s) name no term of this ontology and were left out")
    if not any(t.kind in ("class", "concept") for t in terms):
        warnings.append("The ontology has no classes or concepts, only properties")
    return ontology.model_copy(update={"terms": sorted(terms, key=lambda t: t.id), "namespaces": dict(sorted(namespaces.items())),
                                       "warnings": sorted(set(warnings))})
