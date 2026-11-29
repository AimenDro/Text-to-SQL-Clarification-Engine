"""Tests for the clarification engine (rule-based ambiguity detection)."""

import json
from pathlib import Path

from clarifysql import apply_choice, detect_ambiguity

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = json.loads((ROOT / "eval" / "questions.json").read_text())["questions"]


def test_all_ambiguous_questions_are_detected():
    for q in QUESTIONS:
        if q["type"] != "ambiguous":
            continue
        result = detect_ambiguity(q["question"])
        assert result.ambiguous, q["question"]
        assert result.options == q["expected_clarification"]["options"], q["id"]
        assert result.missing_info == q["expected_clarification"]["missing_info"]


def test_all_clear_questions_are_not_flagged():
    for q in QUESTIONS:
        if q["type"] != "clear":
            continue
        result = detect_ambiguity(q["question"])
        assert not result.ambiguous, q["question"]
        assert result.options == []


def test_best_customer_offers_three_interpretations():
    result = detect_ambiguity("Show me last month's best customer.")
    assert result.options == ["Most orders", "Most revenue", "Most repeat visits"]


def test_top_with_metric_is_clear():
    # "by total spending" pins the metric down, so nothing to ask.
    assert not detect_ambiguity(
        "Who are the top 5 customers by total spending?"
    ).ambiguous


def test_case_insensitive():
    assert detect_ambiguity("SHOW ME THE BEST CUSTOMER").ambiguous


def test_apply_choice_records_the_interpretation():
    refined = apply_choice("Show me last month's best customer.", "Most revenue")
    assert "Most revenue" in refined
    assert refined.startswith("Show me last month's best customer.")
