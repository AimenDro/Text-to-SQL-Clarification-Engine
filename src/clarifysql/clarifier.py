"""Ambiguity detection — the Clarification Engine.

The idea (from the video): most Text-to-SQL projects fail on ambiguous
questions. They guess one meaning and confidently return a wrong answer.
A production system detects that the question is incomplete and asks the
user back *before* building any SQL.

This first version is deliberately rule-based, not LLM-based:

- It is deterministic, so the eval harness can measure it exactly.
- It is fast and free (no API call to decide "is this ambiguous?").
- The rules cover the ambiguity patterns in our question set.

A later version can add LLM classification on top (see docs/DECISIONS.md).
The public contract is the Pydantic model `ClarificationNeeded`, so the
detection method can change without changing the CLI or the eval harness.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field


def normalise_question(question: str) -> str:
    """Canonical form for question lookups.

    Lowercase, collapse runs of whitespace, and strip trailing
    punctuation. "Show me last month's best customer" and
    "Show me last month's best customer." are the same question —
    a human typing at a prompt does not reliably end with a period,
    and the offline stub must not crash on the difference.
    """
    collapsed = re.sub(r"\s+", " ", question.strip().lower())
    return collapsed.strip(" .!?").strip()


class ClarificationNeeded(BaseModel):
    """What is missing before SQL can be built."""

    ambiguous: bool
    missing_info: str = ""
    options: list[str] = Field(default_factory=list)


# (keyword pattern, what is missing, options offered to the user)
# Order matters: the first matching pattern wins.
AMBIGUOUS_PATTERNS: list[tuple[str, str, list[str]]] = [
    (
        "best customer",
        "what 'best' means",
        ["Most orders", "Most revenue", "Most repeat visits"],
    ),
    (
        "top customer",
        "what 'top' means",
        ["By total revenue", "By number of orders"],
    ),
    (
        "recent order",
        "how recent the orders should be",
        ["Last 7 days", "Last 30 days", "Last 10 orders"],
    ),
    (
        "latest order",
        "how recent the orders should be",
        ["Last 7 days", "Last 30 days", "Last 10 orders"],
    ),
    (
        "recent customer",
        "how recent the signups should be",
        [
            "Signed up in the last 7 days",
            "Signed up in the last 30 days",
            "Latest 10 signups",
        ],
    ),
    (
        "signed up recently",
        "how recent the signups should be",
        [
            "Signed up in the last 7 days",
            "Signed up in the last 30 days",
            "Latest 10 signups",
        ],
    ),
    (
        "latest customer",
        "how recent the signups should be",
        [
            "Signed up in the last 7 days",
            "Signed up in the last 30 days",
            "Latest 10 signups",
        ],
    ),
    (
        "placed recently",
        "how recent the orders should be",
        ["Last 7 days", "Last 30 days", "Last 10 orders"],
    ),
    (
        "biggest order",
        "what 'biggest' means",
        ["Highest total amount", "Most orders from one customer"],
    ),
    (
        "popular",
        "what 'popular' means",
        ["Most orders", "Most revenue"],
    ),
    (
        "best month",
        "what 'best' means",
        ["Highest revenue", "Most orders"],
    ),
    (
        "total sales",
        "which sales figure is wanted, and for which period",
        ["Sum of completed order totals", "Sum of payments received"],
    ),
    (
        "best-selling",
        "what 'best-selling' means",
        ["Most orders", "Most revenue"],
    ),
    # Bare "best" is the fallback for entities with no pattern above
    # ("best payment method", "best city"). Its options must stay
    # entity-neutral: "Most repeat visits" only makes sense for a
    # customer, and "best customer" is already matched first.
    # detect_ambiguity() restores the customer options when the
    # question mentions customers without that exact phrase
    # ("Which customer is the best?").
    (
        "best",
        "what 'best' means",
        ["Most orders", "Most revenue"],
    ),
]


# Phrases that pin the metric down, so there is nothing left to ask.
# "Who are our top customers by revenue?" already answers the question
# the clarifier would ask — flagging it was a false positive.
PINNED_METRIC_MARKERS: tuple[str, ...] = (
    "by revenue",
    "by total revenue",
    "by number of orders",
    "by orders",
    "by total spending",
    "by spending",
    "for revenue",
    "by repeat visits",
    "by visits",
)


def detect_ambiguity(question: str) -> ClarificationNeeded:
    """Return a ClarificationNeeded for `question`.

    Ambiguous -> ``ambiguous=True`` with the options the user can pick from.
    Clear     -> ``ambiguous=False`` with empty options.
    """
    lowered = question.strip().lower()
    if any(marker in lowered for marker in PINNED_METRIC_MARKERS):
        return ClarificationNeeded(ambiguous=False)
    # "top 3 customers" / "top 10 customers": the "top customer" pattern
    # below only matches the singular phrase, so a number in between
    # used to slip through as clear.
    if re.search(r"\btop\s+\d+\s+customers?\b", lowered):
        return ClarificationNeeded(
            ambiguous=True,
            missing_info="what 'top' means",
            options=["By total revenue", "By number of orders"],
        )
    for pattern, missing_info, options in AMBIGUOUS_PATTERNS:
        if pattern in lowered:
            if pattern == "best" and "customer" in lowered:
                options = ["Most orders", "Most revenue", "Most repeat visits"]
            return ClarificationNeeded(
                ambiguous=True, missing_info=missing_info, options=list(options)
            )
    return ClarificationNeeded(ambiguous=False)


def apply_choice(question: str, choice: str) -> str:
    """Fold the user's clarification choice back into the question.

    Example: ("Show me last month's best customer.", "Most revenue")
    -> "Show me last month's best customer. (Interpretation: Most revenue)"

    The refined question is what gets sent to the LLM for SQL generation,
    so the choice is recorded in plain text, not hidden in code.
    """
    return f"{question.strip()} (Interpretation: {choice.strip()})"
