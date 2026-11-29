"""Tests for the CLI's question -> plan wiring (dry run, no database)."""

import cli
from clarifysql import FakeLLMClient, QueryPlan


def test_clear_question_resolves_to_plan():
    stub = cli.build_stub()
    plan, check = cli.resolve_plan(
        stub, "How many new customers signed up last month?", None
    )
    assert check is None
    assert plan == QueryPlan.model_validate(
        {"table": "customers", "metric": "count", "column": "id",
         "filters": [{"field": "signup_date", "op": "between",
                      "value": ["2026-10-01", "2026-10-31"]}]},
    )


def test_ambiguous_question_without_choice_needs_input():
    stub = cli.build_stub()
    plan, check = cli.resolve_plan(
        stub, "Show me last month's best customer.", None
    )
    assert plan is None
    assert check is not None and check.ambiguous
    assert check.options[1] == "Most revenue"


def test_choice_picks_the_right_interpretation():
    stub = cli.build_stub()
    revenue_plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer.", "Most revenue"
    )
    orders_plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer.", "Most orders"
    )
    visits_plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer.", "Most repeat visits"
    )
    assert revenue_plan.column == "total_amount" and revenue_plan.agg == "sum"
    assert orders_plan.column == "id" and orders_plan.agg == "count"
    assert visits_plan.distinct is True
    assert revenue_plan != orders_plan != visits_plan


def test_ask_dry_run_returns_zero(capsys):
    stub = cli.build_stub()
    code = cli.ask(
        stub, None, "How many customers are from Lahore?", None
    )
    assert code == 0
    assert "SELECT COUNT(id)" in capsys.readouterr().out


def test_ask_ambiguous_without_choice_returns_two(capsys):
    stub = cli.build_stub()
    code = cli.ask(stub, None, "Show me last month's best customer.", None)
    assert code == 2
    assert "Most revenue" in capsys.readouterr().out


def test_build_stub_covers_every_eval_question():
    import json
    from pathlib import Path

    questions = json.loads(
        (Path(__file__).resolve().parent.parent / "eval" / "questions.json").read_text()
    )["questions"]
    stub = cli.build_stub()
    assert isinstance(stub, FakeLLMClient)
    for q in questions:
        assert stub.plan(q["question"]) is not None
