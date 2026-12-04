"""Interactive CLI: ask the database a question in plain English.

Usage:
    python cli.py                     interactive loop (uses .env if present)
    python cli.py --dry-run           print the SQL, never touch a database
    python cli.py --question "How many new customers signed up last month?"
    python cli.py --question "Show me last month's best customer." --choice "Most revenue"

How a question flows:
    1. `detect_ambiguity` checks whether the question pins down a metric.
       If not, the user picks an interpretation first.
    2. The LLM (Gemini, or the offline stub) turns the question into a
       structured `QueryPlan`.
    3. `build_and_validate` turns the plan into one parameterised SELECT
       and runs it through the safety gate.
    4. The query runs against PostgreSQL — or, with no DATABASE_URL
       configured, the SQL is printed in dry-run mode.

With the offline stub, step 2 is a lookup in eval/questions.json, and a
clarification choice is resolved through CHOICE_PLANS below. With Gemini,
the refined question text (question + chosen interpretation) is sent to
the model instead — that is the real behaviour; the table only exists so
the demo works with no API key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # python-dotenv is optional for the stub path
    pass

from clarifysql import (  # noqa: E402
    ClarificationNeeded,
    FakeLLMClient,
    GeminiClient,
    LLMError,
    QueryPlan,
    apply_choice,
    build_and_validate,
    detect_ambiguity,
    normalise_question,
)

REFERENCE_DATE = "2026-11-30"
LAST_MONTH = ("2026-10-01", "2026-10-31")

OCT = {"field": "order_date", "op": "between", "value": list(LAST_MONTH)}
# Revenue / spending / repeat visits count COMPLETED orders only
# (see docs/DECISIONS.md). "Most orders" counts every order placed.
COMPLETED = {"field": "status", "op": "=", "value": "completed"}
JOIN_CUSTOMERS = ("customers", "orders.customer_id = customers.id")


def _topn(
    column: str, agg: str, *, distinct: bool = False, filters=None, limit: int = 1
) -> QueryPlan:
    return QueryPlan(
        table="orders",
        metric="top_n",
        column=column,
        agg=agg,  # type: ignore[arg-type]
        distinct=distinct,
        group_by="customers.name",
        join="customers",
        join_on="orders.customer_id = customers.id",
        filters=filters or [],
        order_by="value",
        limit=limit,
    )


# (question, chosen interpretation) -> plan. Stub-only wiring, see module docstring.
CHOICE_PLANS: dict[tuple[str, str], QueryPlan] = {
    ("show me last month's best customer.", "most orders"): _topn(
        "id", "count", filters=[OCT]
    ),
    ("show me last month's best customer.", "most revenue"): _topn(
        "total_amount", "sum", filters=[OCT, COMPLETED]
    ),
    ("show me last month's best customer.", "most repeat visits"): _topn(
        "order_date", "count", distinct=True, filters=[OCT, COMPLETED]
    ),
    ("who are our top customers?", "by total revenue"): _topn(
        "total_amount", "sum", filters=[COMPLETED], limit=5
    ),
    ("who are our top customers?", "by number of orders"): _topn(
        "id", "count", limit=5
    ),
    ("what are the recent orders?", "last 7 days"): QueryPlan(
        table="orders", metric="list", column="*",
        filters=[{"field": "order_date", "op": "between",
                  "value": ["2026-11-23", "2026-11-30"]}],
        order_by="order_date", limit=10,
    ),
    ("what are the recent orders?", "last 30 days"): QueryPlan(
        table="orders", metric="list", column="*",
        filters=[{"field": "order_date", "op": "between",
                  "value": ["2026-10-31", "2026-11-30"]}],
        order_by="order_date", limit=10,
    ),
    ("what are the recent orders?", "last 10 orders"): QueryPlan(
        table="orders", metric="list", column="*",
        order_by="order_date", limit=10,
    ),
    ("show me the biggest orders.", "highest total amount"): QueryPlan(
        table="orders", metric="list", column="*",
        order_by="total_amount", limit=5,
    ),
    ("show me the biggest orders.", "most orders from one customer"): _topn(
        "id", "count", limit=5
    ),
    ("who is our most popular customer?", "most orders"): _topn("id", "count"),
    ("who is our most popular customer?", "most revenue"): _topn(
        "total_amount", "sum", filters=[COMPLETED]
    ),
    ("what is our total sales?", "sum of completed order totals"): QueryPlan(
        table="orders", metric="sum", column="total_amount",
        filters=[{"field": "status", "op": "=", "value": "completed"}],
    ),
    ("what is our total sales?", "sum of payments received"): QueryPlan(
        table="payments", metric="sum", column="amount"
    ),
    ("show me the recent customers.", "signed up in the last 7 days"): QueryPlan(
        table="customers", metric="list", column="*",
        filters=[{"field": "signup_date", "op": "between",
                  "value": ["2026-11-23", "2026-11-30"]}],
        order_by="signup_date", limit=10,
    ),
    ("show me the recent customers.", "signed up in the last 30 days"): QueryPlan(
        table="customers", metric="list", column="*",
        filters=[{"field": "signup_date", "op": "between",
                  "value": ["2026-10-31", "2026-11-30"]}],
        order_by="signup_date", limit=10,
    ),
    ("show me the recent customers.", "latest 10 signups"): QueryPlan(
        table="customers", metric="list", column="*",
        order_by="signup_date", limit=10,
    ),
    ("show me the biggest orders from last month.", "highest total amount"): QueryPlan(
        table="orders", metric="list", column="*",
        filters=[OCT], order_by="total_amount", limit=5,
    ),
    ("show me the biggest orders from last month.", "most orders from one customer"): _topn(
        "id", "count", filters=[OCT], limit=5
    ),
}


def build_stub() -> FakeLLMClient:
    """Offline LLM: answers come from eval/questions.json."""
    path = ROOT / "eval" / "questions.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    answers = {}
    for q in data["questions"]:
        plan = q.get("expected_plan") or q.get("stub_plan")
        answers[q["question"]] = QueryPlan.model_validate(plan)
    return FakeLLMClient(answers)


def get_llm():
    """Gemini if a key is configured, otherwise the offline stub."""
    if os.environ.get("GEMINI_API_KEY"):
        try:
            client = GeminiClient()
            return client, f"Gemini ({client.model})"
        except RuntimeError as exc:
            print(f"warning: {exc}\nFalling back to the offline stub.")
    return build_stub(), "stub (offline)"


def pick_option(options: list[str]) -> str:
    for i, option in enumerate(options, start=1):
        print(f"  {i}. {option}")
    while True:
        raw = input("Your pick (number): ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        print(f"Please type a number between 1 and {len(options)}.")


def resolve_plan(llm, question: str, choice: str | None):
    """Return the QueryPlan for a question, asking for clarification first.

    Returns (plan, clarification) where clarification is the
    ClarificationNeeded, or None when no clarification was needed.
    """
    check = detect_ambiguity(question)
    if not check.ambiguous:
        if choice is not None:
            # A --choice only means something when the question is
            # ambiguous. Ignoring it silently made users think their
            # pick had changed the answer, when the plan was identical.
            print(
                f'note: --choice "{choice}" ignored — the question is '
                "already clear, so there is nothing to clarify."
            )
        return llm.plan(question), None
    if choice is None:
        return None, check
    if isinstance(llm, FakeLLMClient):
        plan = _CHOICE_PLANS.get(
            (normalise_question(question), choice.strip().lower())
        )
        if plan is None:
            plan = llm.plan(question)  # fall back to the stub's first guess
            print("note: no stub plan for that choice — using the default guess.")
        return plan, check
    return llm.plan(apply_choice(question, choice)), check


# CHOICE_PLANS keyed by normalised question, so "--question ...customer"
# (no period) finds the same plan as "...customer." (with period).
_CHOICE_PLANS: dict[tuple[str, str], QueryPlan] = {
    (normalise_question(q), c.strip().lower()): p
    for (q, c), p in CHOICE_PLANS.items()
}


def _print_unknown_question(llm, question: str) -> None:
    """Help for a question the offline stub cannot answer.

    A raw KeyError traceback is not an answer. Tell the user what went
    wrong and what they can ask instead.
    """
    print(f"\nI don't know that question offline: {question!r}")
    if isinstance(llm, FakeLLMClient):
        print("The offline stub only knows these questions:")
        for known in llm.known_questions():
            print(f"  - {known}")
        print("Try one of those, or set GEMINI_API_KEY in .env to ask anything.")
    else:
        print("Try rephrasing the question.")


def print_rows(cols: list, rows: list) -> None:
    """Pretty-print a result set, header first.

    An empty result still shows the column names: "(no rows)" on its
    own leaves the user guessing which columns the query returned.
    """
    if not cols:
        print("(no rows)")
        return
    widths = [len(c) for c in cols]
    for row in rows:
        for i, value in enumerate(row):
            widths[i] = max(widths[i], len(str(value)))
    header = " | ".join(c.ljust(widths[i]) for i, c in enumerate(cols))
    print(header)
    print("-+-".join("-" * w for w in widths))
    if not rows:
        print("(no rows)")
        return
    for row in rows:
        print(" | ".join(str(v).ljust(widths[i]) for i, v in enumerate(row)))


def run_sql(database_url: str, sql: str, params: list):
    """Run one validated query and pretty-print the rows."""
    import psycopg

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
    print_rows(cols, rows)


def ask(llm, database_url: str | None, question: str, choice: str | None) -> int:
    try:
        plan, check = resolve_plan(llm, question, choice)
    except KeyError:
        _print_unknown_question(llm, question)
        return 1
    except LLMError as exc:
        print(f"\n{exc}")
        return 1
    except ValueError as exc:
        # A plan that fails validation (e.g. the LLM returned agg: null
        # or summed a text column) is a clean failure, not a crash.
        print(f"\nCould not build a plan: {exc}")
        return 1
    if plan is None and check is not None:
        print(f"\nThat question is ambiguous — {check.missing_info}.")
        print("What do you mean?")
        for i, option in enumerate(check.options, start=1):
            print(f"  {i}. {option}")
        print("Run again with --choice \"<option>\" to answer it.")
        return 2
    assert plan is not None
    if isinstance(plan, ClarificationNeeded):
        # The LLM answered with "I need clarification" instead of a plan
        # (the interactive loop already handles this; one-shot ask() did
        # not and crashed in build_and_validate).
        print("Sorry, I could not build a plan for that question.")
        return 1
    try:
        sql, params = build_and_validate(plan)
    except ValueError as exc:
        print(f"Could not build safe SQL: {exc}")
        return 1
    print(f"\nSQL: {sql}")
    if params:
        print(f"Parameters: {params}")
    if not database_url:
        print("(dry run — set DATABASE_URL in .env to run this against PostgreSQL)")
        return 0
    run_sql(database_url, sql, params)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask the database in plain English.")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the SQL, never touch a database")
    parser.add_argument("--question", help="ask one question and exit")
    parser.add_argument("--choice",
                        help="interpretation for an ambiguous question")
    parser.add_argument("--db", help="PostgreSQL URL (overrides DATABASE_URL)")
    args = parser.parse_args()

    llm, llm_name = get_llm()
    database_url = None if args.dry_run else (args.db or os.environ.get("DATABASE_URL"))
    print("Text-to-SQL with a Clarification Engine")
    print(f"LLM: {llm_name} | database: {'configured' if database_url else 'dry run'}")
    print(f"Reference date: {REFERENCE_DATE} — 'last month' is October 2026.")
    print("Type 'exit' to quit.\n")

    if args.question:
        return ask(llm, database_url, args.question, args.choice)

    while True:
        try:
            question = input("Ask a question: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            return 0
        if not question:
            continue
        if question.lower() in {"exit", "quit"}:
            print("Bye!")
            return 0
        try:
            plan, check = resolve_plan(llm, question, None)
        except KeyError:
            _print_unknown_question(llm, question)
            continue
        except LLMError as exc:
            print(f"\n{exc}\n")
            continue
        except ValueError as exc:
            print(f"\nCould not build a plan: {exc}\n")
            continue
        if plan is None and check is not None:
            print(f"\nThat question is ambiguous — {check.missing_info}.")
            print("What do you mean?")
            choice = pick_option(check.options)
            try:
                plan, _ = resolve_plan(llm, question, choice)
            except KeyError:
                _print_unknown_question(llm, question)
                continue
            except LLMError as exc:
                print(f"\n{exc}\n")
                continue
            except ValueError as exc:
                print(f"\nCould not build a plan: {exc}\n")
                continue
        if plan is None:
            print("Sorry, I could not build a plan for that question.")
            continue
        if isinstance(plan, ClarificationNeeded):
            print("Sorry, I could not build a plan for that question.")
            continue
        try:
            sql, params = build_and_validate(plan)
        except ValueError as exc:
            print(f"Could not build safe SQL: {exc}")
            continue
        print(f"\nSQL: {sql}")
        if params:
            print(f"Parameters: {params}")
        if not database_url:
            print("(dry run — set DATABASE_URL in .env to run this against PostgreSQL)")
            continue
        try:
            run_sql(database_url, sql, params)
        except Exception as exc:  # noqa: BLE001 - show DB errors, keep looping
            print(f"Database error: {exc}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
