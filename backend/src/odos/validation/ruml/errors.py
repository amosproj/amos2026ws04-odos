"""Exceptions of the RUML validation engine (Issue #145).

Two families: a rule the converter cannot express safely is NOT an exception, it is recorded as `Unsupported` on the
conversion and turns into a needs-review result. The exceptions below are failures that must stop a run: an unsafe
expression produced by the converter (a bug), malformed inputs, or an engine that is missing, slow or answers
something we cannot trust. None of them may ever be turned into a pass."""

from __future__ import annotations


class RumlError(RuntimeError):
    """Base class of every RUML failure."""


class UnsafeExpression(RumlError):
    """A generated JSONata expression broke a safety invariant (unguarded datapoint, unknown function, bad identifier)."""


class InvalidInputs(RumlError):
    """Datapoint inputs do not match the datapoint declarations of the generated RUML document."""


class InvalidBinding(RumlError):
    """The twin binding specification is malformed."""


class RumlEngineError(RumlError):
    """The external RUML engine could not produce a trustworthy result."""


class EngineUnavailable(RumlEngineError):
    """No engine binary is configured, or it does not exist or cannot be executed."""


class EngineTimeout(RumlEngineError):
    """The engine did not answer within the configured time."""


class EngineProtocolError(RumlEngineError):
    """The engine answered with output that does not follow the JSON-lines protocol or is internally inconsistent."""


class DocumentRejected(RumlEngineError):
    """The engine's validator rejected a generated RUML document (a converter defect: it must be specification-valid)."""

    def __init__(self, message: str, issues: list[dict]):
        super().__init__(message)
        self.issues = issues
