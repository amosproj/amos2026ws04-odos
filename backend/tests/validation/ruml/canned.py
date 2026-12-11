"""Canned engine answers for tests without Rust: consistent RUML-Result node statuses for a converted rule.

Given statuses for some nodes, the rest is filled in as RUML complete mode would compute it: leaves default to `default`
(review leaves: undefined), operators are the Kleene AND / OR / NOT_AND / NOT_OR of their children. Below a node whose
status is given, the subtree is filled so that it yields that status. The result is always internally consistent; tests
that need an inconsistent answer tamper with it afterwards."""

from __future__ import annotations

OPS = {
    "AND": lambda v: "false" if "false" in v else "undefined" if "undefined" in v else "true",
    "OR": lambda v: "true" if "true" in v else "undefined" if "undefined" in v else "false",
}
OPS["NOT_AND"] = lambda v: {"true": "false", "false": "true"}.get(OPS["AND"](v), "undefined")
OPS["NOT_OR"] = lambda v: {"true": "false", "false": "true"}.get(OPS["OR"](v), "undefined")
NEGATE = {"true": "false", "false": "true", "undefined": "undefined"}


def consistent_statuses(conv, given: dict[str, str], default: str = "true") -> dict[str, str]:
    statuses: dict[str, str] = {}

    def fill(path: str, value: str) -> None:
        statuses[path] = value
        op = conv.nodes[path].operator
        for child in conv.nodes[path].children:
            fill(child, NEGATE[value] if op and op.startswith("NOT_") else value)

    def has_given(path: str) -> bool:
        return path in given or any(has_given(c) for c in conv.nodes[path].children)

    def status(path: str) -> str:
        info = conv.nodes[path]
        if path in given:
            value = given[path]
            statuses[path] = value
            below = NEGATE[value] if info.operator and info.operator.startswith("NOT_") else value
            for child in info.children:
                if has_given(child):
                    status(child)  # given further down: those win
                else:
                    fill(child, below)
            return value
        if info.operator:
            st = OPS[info.operator]([status(c) for c in info.children])
        else:
            st = "undefined" if info.review else default
        statuses[path] = st
        return st

    status("1")
    return statuses
