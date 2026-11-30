"""LLM layer: the real Gemini client and an offline fake client.

The project must work with NO API key for tests and for the eval harness,
so the LLM is hidden behind a tiny protocol:

    class LLMClient(Protocol):
        def plan(self, question: str) -> QueryPlan | ClarificationNeeded: ...

- `GeminiClient` — talks to Gemini (free tier) and asks for a JSON
  `QueryPlan` via structured output. Needs `GEMINI_API_KEY`.
- `FakeLLMClient` — a deterministic lookup table. The eval harness fills
  it from `eval/questions.json`, so the harness measures the clarification
  engine in isolation instead of the LLM's mood that day. Tests use it
  with tiny hand-made tables.

Nothing else in the codebase imports `google.genai` directly, and
the import is lazy — importing this module never needs a key or the
package installed.
"""

from __future__ import annotations

import json
import os
from typing import Protocol, Union

from pydantic import ValidationError

from .clarifier import ClarificationNeeded, normalise_question
from .sqlgen import QueryPlan

SCHEMA_TEXT = """
Tables:
- customers(id, name, email, signup_date, city)
- orders(id, customer_id, order_date, total_amount, status)
  status is one of: completed, pending, cancelled. Amounts are in PKR.
- payments(id, order_id, amount, method, paid_at)
  method is one of: JazzCash, Easypaisa, COD, Bank Transfer, Debit Card.

Relationships: orders.customer_id -> customers.id,
payments.order_id -> orders.id.
"""

_PLAN_KEYS = (
    "table", "metric", "column", "agg", "distinct", "filters", "group_by",
    "order_by", "order_desc", "limit", "join", "join_on",
)


class LLMError(RuntimeError):
    """The LLM call itself failed (network, overload, bad key).

    Raised by GeminiClient.plan() instead of the raw google-genai
    exception, so the CLI can print one clean line instead of a
    traceback. A 503 "high demand" is temporary — retry later or
    switch models via GEMINI_MODEL.
    """


class LLMClient(Protocol):
    def plan(self, question: str) -> Union[QueryPlan, ClarificationNeeded]:
        ...


class FakeLLMClient:
    """Deterministic offline stand-in for an LLM.

    `answers` maps a question (case-insensitive) to the plan the "LLM"
    would return. Unknown questions raise KeyError on purpose — a stub
    that silently invents answers would hide gaps in the eval set.
    """

    def __init__(
        self, answers: dict[str, Union[QueryPlan, ClarificationNeeded]]
    ) -> None:
        # Keys are normalised (see clarifier.normalise_question) so
        # punctuation, case and extra whitespace do not matter.
        self._answers = {normalise_question(k): v for k, v in answers.items()}
        self._originals = {
            normalise_question(k): k.strip() for k in answers
        }

    def known_questions(self) -> list[str]:
        """The questions this stub can answer, in their original form."""
        return sorted(self._originals.values())

    def plan(self, question: str) -> Union[QueryPlan, ClarificationNeeded]:
        key = normalise_question(question)
        if key not in self._answers:
            raise KeyError(f"No stub answer for question: {question!r}")
        return self._answers[key]


class GeminiClient:
    """Gemini wrapper with structured output.

    Uses the current `google-genai` SDK (the old `google-generativeai`
    package is deprecated). Asks Gemini for a JSON `QueryPlan` (never
    free-form SQL text), then validates it with Pydantic. If the model
    returns something that is not a valid plan, `plan()` raises
    ValueError instead of guessing.
    """

    def __init__(self, api_key: str | None = None, model: str | None = None):
        # gemini-2.0-flash was retired by Google (404 on 2026-11-30); the
        # default is now gemini-3.8-flash, overridable via GEMINI_MODEL.
        model = model or os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Copy .env.example to .env and "
                "paste a free key from https://aistudio.google.com/ — "
                "or use FakeLLMClient for offline work."
            )
        try:
            from google import genai
        except ImportError as exc:  # pragma: no cover - needs the package
            raise RuntimeError(
                "google-genai is not installed. Run: "
                "pip install -r requirements.txt"
            ) from exc
        self._client = genai.Client(api_key=key)
        self._model = model

    @property
    def model(self) -> str:
        """The model id this client calls (shown in the CLI banner)."""
        return self._model

    def plan(self, question: str) -> Union[QueryPlan, ClarificationNeeded]:
        from google.genai import types

        prompt = (
            "You translate plain-English questions into a structured query plan.\n"
            f"{SCHEMA_TEXT}\n"
            "Reply with JSON ONLY, using exactly these keys:\n"
            f"{', '.join(_PLAN_KEYS)}\n"
            "table: customers | orders | payments. "
            "metric: count | sum | avg | max | min | list | top_n. "
            "column: the column to aggregate or list ('*' only for list). "
            "For revenue/sales questions the column is total_amount "
            "(orders) or amount (payments) — never sum a text column "
            "like name. "
            "agg: count | sum | avg | max | min, or null — set it only "
            "when metric is top_n, otherwise null. "
            "order_by: a column name, or 'value' to rank top_n results "
            "by the aggregated amount. "
            "distinct: true/false - COUNT(DISTINCT column), only with count. "
            "filters: list of {field, op, value}; op is one of "
            "=, !=, >, <, >=, <=, between, in, like. "
            "group_by / order_by: column names or null. "
            "order_desc: true/false. limit: number or null. "
            "join / join_on: the joined table and ON condition, or null.\n"
            "Dates use YYYY-MM-DD. 'Last month' relative to 2026-11-30 means "
            "2026-10-01 to 2026-10-31.\n"
            f"Question: {question}"
        )
        try:
            response = self._client.models.generate_content(
                model=self._model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as LLMError
            # A live 503 "high demand" (or 401 bad key, or a dropped
            # connection) used to crash the CLI with a raw traceback.
            # Keep the status and the short message, drop the rest.
            code = getattr(exc, "code", None)
            message = getattr(exc, "message", None) or str(exc)
            detail = f" ({code})" if code else ""
            raise LLMError(
                f"Gemini API error{detail} with model {self._model}: {message} "
                "Try again in a few minutes, or set GEMINI_MODEL in .env to "
                "another model (e.g. gemini-3.5-flash-lite)."
            ) from exc
        try:
            data = json.loads(response.text) if response.text else None
        except (ValueError, AttributeError) as exc:
            raise ValueError(f"LLM did not return JSON: {response.text!r}") from exc
        if data is None:
            raise ValueError("LLM returned an empty response")
        try:
            return QueryPlan.model_validate(data)
        except ValidationError as exc:
            # A live plan with agg: null used to crash the CLI with a
            # raw ValidationError traceback. The contract is ValueError
            # for any plan that is not valid — the CLI prints it cleanly.
            raise ValueError(f"LLM returned an invalid plan: {exc}") from exc
