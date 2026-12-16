"""A TerminusDB twin schema, read for path, class and cardinality checks (engine-independent).

Used by the mapping contract checks (`check_mapping`), the mapping generator's twin profile and the reviewed ontology
anchors (`shared.anchors`). Nothing here depends on an engine: RUML and a future SHACL compiler read the same schema the
same way.

Cardinality of a property declaration:
* a plain range (`"xsd:decimal"`, `"Platform"`): exactly one value (`one`);
* `Optional`: at most one (`optional`);
* `Set`, `List`, `Array`: any number (`many`);
* `Cardinality` (`@min_cardinality` / `@max_cardinality`, or `@cardinality` for an exact count): `many` unless at most
  one value is allowed, then `optional` (or `one` with a minimum of one).
An unknown declaration type is read as `many`: a reading that needs one value is then refused instead of being allowed
on a property that may hold several. This is what makes a cardinality change visible to every check that reads a path.
"""

from __future__ import annotations

ONE, OPTIONAL, MANY = "one", "optional", "many"
LIST_TYPES = ("Set", "List", "Array")


def cardinality(decl: object) -> str | None:
    """`one`, `optional` or `many` for a property declaration (see the module docstring); None if it is not one."""
    if isinstance(decl, str):
        return ONE
    if not isinstance(decl, dict):
        return None
    kind = decl.get("@type")
    if kind == "Optional":
        return OPTIONAL
    if kind == "Cardinality":
        exact, low, high = decl.get("@cardinality"), decl.get("@min_cardinality"), decl.get("@max_cardinality")
        if isinstance(exact, int) and not isinstance(exact, bool):
            low = high = exact
        if isinstance(high, int) and not isinstance(high, bool) and high <= 1:
            return ONE if isinstance(low, int) and low >= 1 else OPTIONAL
        return MANY
    return MANY  # Set, List, Array, and anything not known to be single-valued


def inverse_step(step: str) -> tuple[str, frozenset[str] | None]:
    """An inverse path step `^prop` or `^Class.prop` (`^Building|SchoolBuilding.storeys`) without its `^`: the property
    and the twin classes whose objects count as referring (None: any object). The qualified form is how a mapping
    reaches the one object of a kind when objects of several kinds list the current one (a room listed by its storey
    and by its usage unit); classes are matched exactly, so a subclass that refers too must be listed."""
    name = step[1:] if step.startswith("^") else step
    if "." not in name:
        return name, None
    listed, prop = name.rsplit(".", 1)
    return prop, frozenset(listed.split("|"))


class Schema:
    """A TerminusDB schema (JSON array of `@context`, `Class` and `Enum` documents), read for path checks."""

    def __init__(self, documents: list[dict]):
        context = next((d for d in documents if d.get("@type") == "@context"), None)
        if context is None or not isinstance(context.get("@schema"), str):
            raise ValueError("a TerminusDB schema needs an @context document with @schema")
        self.namespace: str = context["@schema"]
        self.classes = {d["@id"]: d for d in documents if d.get("@type") == "Class"}
        self.enums = {d["@id"]: d for d in documents if d.get("@type") == "Enum"}

    def ancestors(self, cls: str) -> list[str]:
        out, todo = [], [cls]
        while todo:
            c = todo.pop(0)
            if c in out or c not in self.classes:
                continue
            out.append(c)
            inherits = self.classes[c].get("@inherits") or []
            todo += [inherits] if isinstance(inherits, str) else list(inherits)
        return out

    def subclasses(self, cls: str) -> set[str]:
        return {c for c in self.classes if cls in self.ancestors(c)}

    def prop(self, cls: str, name: str) -> object:
        for c in self.ancestors(cls):
            if name in self.classes[c]:
                return self.classes[c][name]
        return None

    def target(self, decl: object) -> tuple[str | None, bool]:
        """(class or datatype a property holds, whether it may hold several values)."""
        if isinstance(decl, str):
            return decl, False
        if isinstance(decl, dict):
            return decl.get("@class"), cardinality(decl) == MANY
        return None, False

    def walk(self, cls: str, path: list[str]) -> tuple[str | None, bool, str | None]:
        """(type at the end of `path` from `cls`, whether it is a list, error)."""
        current: str | None = cls
        is_list = flattened = False
        for i, raw in enumerate(path):
            step, every = (raw[:-2], True) if raw.endswith("[]") else (raw, False)
            if step.startswith("^"):  # inverse: the class that declares `step` and refers to `current` through it
                if current is None or current not in self.classes:
                    return None, False, f"`{raw}`: {current!r} is not a class"
                here = self.ancestors(current)
                prop, allowed = inverse_step(step)
                if allowed is not None:  # `^Class.prop`: only objects of the listed classes count
                    if every:
                        return None, False, f"`{raw}`: an inverse step reads one object, not a list"
                    wrong = sorted(c for c in allowed if c not in self.classes or self.prop(c, prop) is None
                                   or self.target(self.prop(c, prop))[0] not in here)
                    if wrong:
                        return None, False, f"`{raw}`: {wrong} do not refer to {current!r} through {prop!r}"
                    top = sorted(c for c in allowed if all(c in self.ancestors(o) for o in allowed))
                    if not top:
                        return None, False, f"`{raw}`: one of the listed classes must be a superclass of the others"
                    unlisted = sorted(c for c in {s for c in allowed for s in self.subclasses(c)} - allowed
                                    if "@abstract" not in self.classes[c])
                    if unlisted:
                        return None, False, f"`{raw}`: objects of {unlisted} refer through {prop!r} too; list them"
                    current, is_list = top[0], flattened
                    continue
                owners = sorted({next(a for a in self.ancestors(c) if step[1:] in self.classes[a]) for c in self.classes
                                 if self.prop(c, step[1:]) is not None and self.target(self.prop(c, step[1:]))[0] in here})
                if len(owners) != 1:
                    return None, False, f"`{raw}`: {len(owners)} classes refer to {current!r} through {step[1:]!r} ({owners})"
                if every:
                    return None, False, f"`{raw}`: an inverse step reads one object, not a list"
                current, is_list = owners[0], flattened
                continue
            if current is None or current not in self.classes:
                return None, False, f"step {raw!r}: {current!r} is not a class (a value has no properties)"
            decl = self.prop(current, step)
            if decl is None:
                return None, False, f"{current!r} has no property {step!r}"
            target, listed = self.target(decl)
            if every and not listed:
                return None, False, f"{current}.{step} is not a list; `{raw}` needs one"
            if listed and not every and i < len(path) - 1:
                return None, False, f"{current}.{step} is a list; follow its items with `{step}[]`"
            flattened = flattened or every
            current, is_list = target, listed or flattened  # a value read through `name[]` is a list of such values
        return current, is_list, None

    def local_name(self, iri: str) -> str | None:
        """The class name of an IRI in this schema's namespace (`<@schema>Guardrail` -> `Guardrail`), else None."""
        if not iri.startswith(self.namespace):
            return None
        name = iri[len(self.namespace):]
        return name if name and "/" not in name and "#" not in name else None
