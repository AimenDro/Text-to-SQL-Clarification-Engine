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


def test_choice_on_clear_question_is_noted_not_silent(capsys):
    # REGRESSION (backlog item 1): `--choice "Most revenue"` with a
    # clear question was silently ignored — the user had no way to know
    # their pick changed nothing. The plan must stay the same (the
    # question already pins the metric down), but the CLI must say so.
    stub = cli.build_stub()
    question = "How many new customers signed up last month?"
    plain_plan, _ = cli.resolve_plan(stub, question, None)
    chosen_plan, check = cli.resolve_plan(stub, question, "Most revenue")
    assert check is None
    assert chosen_plan == plain_plan
    out = capsys.readouterr().out
    assert 'note: --choice "Most revenue" ignored' in out
    assert "already clear" in out


def test_ask_with_choice_on_clear_question_notes_it(capsys):
    # End to end: one-shot --question + --choice on a clear question
    # still answers (exit 0) and shows the note before the SQL.
    stub = cli.build_stub()
    code = cli.ask(
        stub, None, "How many new customers signed up last month?",
        "Most revenue",
    )
    assert code == 0
    out = capsys.readouterr().out
    assert 'note: --choice "Most revenue" ignored' in out
    assert "SELECT COUNT(id)" in out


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


def _completed_filter(plan) -> bool:
    return any(
        f.field == "status" and f.op == "=" and f.value == "completed"
        for f in plan.filters
    )


def test_revenue_choices_count_completed_orders_only():
    # REGRESSION: the CLI's "Most revenue" / "Most repeat visits" /
    # "By total revenue" choice plans summed ALL October orders, while
    # the project documents revenue as completed orders only
    # (docs/DECISIONS.md; eval c03/c06/c09 all filter status =
    # 'completed'). A big pending order would have changed the answer.
    stub = cli.build_stub()
    revenue_plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer.", "Most revenue"
    )
    assert _completed_filter(revenue_plan)
    visits_plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer.", "Most repeat visits"
    )
    assert _completed_filter(visits_plan)
    top_revenue_plan, _ = cli.resolve_plan(
        stub, "Who are our top customers?", "By total revenue"
    )
    assert _completed_filter(top_revenue_plan)
    popular_revenue_plan, _ = cli.resolve_plan(
        stub, "Who is our most popular customer?", "Most revenue"
    )
    assert _completed_filter(popular_revenue_plan)
    # "Most orders" counts every order placed, so it stays unfiltered:
    orders_plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer.", "Most orders"
    )
    assert not _completed_filter(orders_plan)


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


def test_ambiguous_question_without_period_resolves():
    # REGRESSION: the same question without its trailing period raised a
    # raw KeyError from the stub (CHOICE_PLANS keys all end with ".").
    stub = cli.build_stub()
    plan, _ = cli.resolve_plan(
        stub, "Show me last month's best customer", "Most revenue"
    )
    assert plan.column == "total_amount" and plan.agg == "sum"


def test_ask_unknown_question_prints_help_not_traceback(capsys):
    # REGRESSION: an offline question outside the eval set crashed the CLI
    # with a raw KeyError traceback. It must print help instead.
    stub = cli.build_stub()
    code = cli.ask(stub, None, "How many penguins live here?", None)
    assert code == 1
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "How many new customers signed up last month?" in out


def test_ask_handles_clarification_needed_plan(capsys):
    # REGRESSION: the interactive loop handles a ClarificationNeeded
    # plan from the LLM ("Sorry, I could not build a plan"), but the
    # one-shot ask() path did not — build_and_validate raised
    # AttributeError ("'ClarificationNeeded' object has no attribute
    # 'join'") and the CLI crashed with a traceback.
    from clarifysql import ClarificationNeeded

    stub = FakeLLMClient({
        "how many customers are from lahore?": ClarificationNeeded(
            ambiguous=True, missing_info="x", options=["a"]
        )
    })
    code = cli.ask(stub, None, "How many customers are from Lahore?", None)
    assert code == 1
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "could not build a plan" in out


def test_main_loop_unknown_question_does_not_crash(monkeypatch, capsys):
    # This test exercises the offline stub path. cli.py loads .env at
    # import, so on a machine with a real GEMINI_API_KEY the main loop
    # would build a real GeminiClient and call the API instead — the
    # test must not depend on the developer's .env.
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # Type an unknown question at the interactive prompt, then EOF to quit.
    answers = iter(["How many penguins live here?"])

    def fake_input(prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr("sys.argv", ["cli.py", "--dry-run"])
    assert cli.main() == 0
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "How many new customers signed up last month?" in out


def test_ask_llm_error_prints_message_not_traceback(capsys):
    # REGRESSION: a live Gemini error (503 "high demand") crashed the
    # CLI with a raw traceback. ask() must print one clean line and
    # return 1 instead.
    from clarifysql import LLMError

    class FailingLLM(FakeLLMClient):
        def plan(self, question):
            raise LLMError(
                "Gemini API error (503) with model gemini-3.6-flash: "
                "This model is currently experiencing high demand."
            )

    code = cli.ask(
        FailingLLM({}), None, "How many customers are from Lahore?", None
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "503" in out
    assert "gemini-3.6-flash" in out


def test_get_llm_name_includes_model(monkeypatch):
    # The banner must show which model is in use, so a 503 can be
    # traced to the right model without guessing.
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    _, name = cli.get_llm()
    assert name == "Gemini (gemini-3.6-flash)"
    monkeypatch.delenv("GEMINI_MODEL")
    _, name = cli.get_llm()
    assert name == "Gemini (gemini-3.8-flash)"


def test_ask_invalid_plan_prints_message_not_traceback(capsys):
    # REGRESSION: a plan that fails validation crashed ask() with a
    # raw traceback. It must print one clean line and return 1.
    class BrokenLLM(FakeLLMClient):
        def plan(self, question):
            raise ValueError("LLM returned an invalid plan: agg is null")

    code = cli.ask(
        BrokenLLM({}), None, "How many customers are from Lahore?", None
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "Could not build a plan" in out


def test_main_loop_invalid_plan_keeps_going(monkeypatch, capsys):
    # The interactive loop must survive a bad plan and ask the next
    # question instead of dying on a traceback.
    class BrokenLLM(FakeLLMClient):
        def plan(self, question):
            raise ValueError("LLM returned an invalid plan: agg is null")

    answers = iter(["How many customers are from Lahore?"])

    def fake_input(prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr("sys.argv", ["cli.py", "--dry-run"])
    monkeypatch.setattr(cli, "get_llm", lambda: (BrokenLLM({}), "stub (offline)"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert cli.main() == 0
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "Could not build a plan" in out


def test_print_rows_empty_result_still_shows_header(capsys):
    # REGRESSION (backlog item 5): an empty result printed only
    # "(no rows)" with no column names, so the user could not tell
    # which columns the query had returned.
    cli.print_rows(["customer_id", "total"], [])
    out = capsys.readouterr().out
    lines = out.strip().splitlines()
    assert lines[0] == "customer_id | total"
    assert lines[1] == "------------+------"
    assert lines[2] == "(no rows)"


def test_print_rows_with_rows_unchanged(capsys):
    cli.print_rows(["customer_id", "total"], [(2, "122000.00")])
    out = capsys.readouterr().out
    lines = [line.rstrip() for line in out.strip().splitlines()]
    assert lines[0] == "customer_id | total"
    assert lines[2] == "2" + " " * 10 + " | 122000.00"
    assert "(no rows)" not in out


def test_print_rows_no_columns(capsys):
    # A statement with no result columns (cur.description is None)
    # has no header to show.
    cli.print_rows([], [])
    assert capsys.readouterr().out.strip() == "(no rows)"
