"""Definition extraction from Legal JSON (Definitions JSON 1.3): structure and regular expressions, no NLP model or LLM; definitions come with their context (`odos.definitions.context`)."""

from odos.definitions.extractor import extract_definitions
from odos.definitions.model import EXTRACTOR_VERSION, DefinitionsDocument

__all__ = ["EXTRACTOR_VERSION", "DefinitionsDocument", "extract_definitions"]
