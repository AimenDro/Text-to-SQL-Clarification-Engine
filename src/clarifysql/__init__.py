"""Text-to-SQL with a Clarification Engine."""

from .clarifier import ClarificationNeeded, apply_choice, detect_ambiguity
from .clarifier import normalise_question
from .llm import FakeLLMClient, GeminiClient, LLMClient, LLMError, SCHEMA_TEXT
from .sqlgen import Filter, QueryPlan, build_and_validate, build_sql, validate_sql

__version__ = "0.1.0"

__all__ = [
    "ClarificationNeeded",
    "apply_choice",
    "detect_ambiguity",
    "normalise_question",
    "FakeLLMClient",
    "GeminiClient",
    "LLMClient",
    "LLMError",
    "SCHEMA_TEXT",
    "Filter",
    "QueryPlan",
    "build_and_validate",
    "build_sql",
    "validate_sql",
]
