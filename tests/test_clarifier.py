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


def test_pinned_metric_is_not_ambiguous():
    # REGRESSION: "Who are our top customers by revenue?" was flagged
    # ambiguous even though the question already pins the metric down —
    # the options it offered ("By total revenue", "By number of orders")
    # asked the user something they had just answered.
    assert not detect_ambiguity("Who are our top customers by revenue?").ambiguous
    assert not detect_ambiguity(
        "Show me last month's best customer by revenue."
    ).ambiguous
    assert not detect_ambiguity("What was our best month for revenue?").ambiguous
    assert not detect_ambiguity(
        "Who are the top 5 customers by number of orders?"
    ).ambiguous
    # And the un-pinned versions must still ask:
    assert detect_ambiguity("Who are our top customers?").ambiguous
    assert detect_ambiguity("Show me last month's best customer.").ambiguous


def test_top_n_customers_is_ambiguous():
    # REGRESSION: "Who are our top 3 customers?" was treated as clear,
    # but "top" without a metric is exactly the ambiguity the engine
    # exists for — by revenue or by number of orders? The "top customer"
    # pattern only matched the singular phrase, never "top 3 customers".
    result = detect_ambiguity("Who are our top 3 customers?")
    assert result.ambiguous
    assert result.options == ["By total revenue", "By number of orders"]
    # ...unless the metric is pinned, as before:
    assert not detect_ambiguity(
        "Who are the top 3 customers by total spending?"
    ).ambiguous


def test_relative_time_words_are_ambiguous():
    # REGRESSION: "recently" and "latest" questions were treated as
    # clear, but "recent" with no window is the same trap as the eval's
    # "recent orders" question — last 7 days, last 30 days, or the
    # latest 10? The patterns only covered the exact phrases "recent
    # orders" / "recent customers" / "latest order".
    result = detect_ambiguity("Which customers signed up recently?")
    assert result.ambiguous
    assert result.options == [
        "Signed up in the last 7 days",
        "Signed up in the last 30 days",
        "Latest 10 signups",
    ]
    result = detect_ambiguity("Which orders were placed recently?")
    assert result.ambiguous
    assert result.options == ["Last 7 days", "Last 30 days", "Last 10 orders"]
    result = detect_ambiguity("Show me the latest customers.")
    assert result.ambiguous
    assert result.options == [
        "Signed up in the last 7 days",
        "Signed up in the last 30 days",
        "Latest 10 signups",
    ]


def test_best_selling_gets_neutral_options():
    # REGRESSION: "What is the best-selling payment method?" fell
    # through to the generic "best" pattern and was offered
    # "Most repeat visits" — an option that makes no sense for a
    # payment method (or anything that is not a customer). The
    # hyphenated "best-selling" now gets entity-neutral options.
    result = detect_ambiguity("What is the best-selling payment method?")
    assert result.ambiguous
    assert "Most repeat visits" not in result.options
    assert result.options == ["Most orders", "Most revenue"]
    result = detect_ambiguity("Who is our best-selling customer?")
    assert result.ambiguous
    assert result.options == ["Most orders", "Most revenue"]


def test_bare_best_gets_neutral_options_for_non_customers():
    # REGRESSION: "What is our best payment method?" fell through to
    # the generic "best" pattern and was offered "Most repeat visits"
    # — a customer-only option. The same applied to any non-customer
    # entity with no pattern of its own ("best city").
    for question in (
        "What is our best payment method?",
        "Which city is best?",
    ):
        result = detect_ambiguity(question)
        assert result.ambiguous, question
        assert result.options == ["Most orders", "Most revenue"], question
    # A customer question without the exact "best customer" phrase
    # still gets all three customer interpretations:
    result = detect_ambiguity("Which customer is the best?")
    assert result.options == ["Most orders", "Most revenue", "Most repeat visits"]
    # And "best month" keeps its own options, not the neutral pair:
    result = detect_ambiguity("What was our best month?")
    assert result.options == ["Highest revenue", "Most orders"]


def test_apply_choice_records_the_interpretation():
    refined = apply_choice("Show me last month's best customer.", "Most revenue")
    assert "Most revenue" in refined
    assert refined.startswith("Show me last month's best customer.")
