"""The errors of rule extraction, shared by the planning (`odos.llm.chunking`) and the extraction (`odos.llm.extraction`).
Errors of Bedrock itself are `odos.llm.bedrock.BedrockError`."""


class RuleExtractionError(Exception):
    """Base class of the errors of rule extraction (errors of Bedrock itself are `odos.llm.bedrock.BedrockError`)."""


class InvalidScopeError(RuleExtractionError):
    """An element ID given for `element_ids` is not in the document, or the Legal JSON has no structure."""


class NotApplicableError(InvalidScopeError):
    """The requested part exists, but LLM input reduction and applicability filtering left nothing to extract from it
    (for example procedural provisions or an annex). Not an error of the IDs: nothing is sent for it."""


class DocumentTooLargeError(RuleExtractionError):
    """The request would not fit the model's context window. Nothing was sent."""


class ExtractionCancelled(Exception):
    """The caller asked to stop. An in-flight model request may already have been sent; its answer is not used."""
