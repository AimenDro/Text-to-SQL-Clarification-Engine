"""Eval harness — the measurement that makes this project resume-worthy.

Runs the 20 questions in eval/questions.json twice:

- clarification ON:  detect ambiguity first. Ambiguous questions are
  answered by asking the user (counted as correct behaviour); clear
  questions go to the LLM and the generated SQL + result are checked.
- clarification OFF: the question goes straight to the LLM. The stub
  guesses the first interpretation of every ambiguous question, which
  is exactly what most tutorial Text-to-SQL projects do.

The stub LLM (FakeLLMClient) is filled from this same file, so the
harness measures the CLARIFICATION ENGINE in isolation — not how good
the LLM is at SQL. A real Gemini run would add LLM errors on top of
these numbers; the gap between ON and OFF is the engine's contribution.

Results are checked three ways for clear questions:
1. the generated QueryPlan matches the expected plan,
2. the generated SQL matches the expected SQL (whitespace-normalised),
3. the SQL runs against the seed data (SQLite in-memory, same standard
   SQL) and returns the expected result.

Usage:  python eval/run_eval.py [--questions eval/questions.json]
Exit code is 0 only if the ON run gets everything right.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from clarifysql import (  # noqa: E402
    ClarificationNeeded,
    FakeLLMClient,
    QueryPlan,
    build_and_validate,
    detect_ambiguity,
)


def _norm_sql(sql: str) -> str:
    return " ".join(sql.split())


def _load_db() -> sqlite3.Connection | None:
    """Load schema + seed into an in-memory SQLite DB (standard SQL)."""
    schema = ROOT / "db" / "schema.sql"
    seed = ROOT / "db" / "seed.sql"
    if not schema.exists() or not seed.exists():
        return None
    con = sqlite3.connect(":memory:")
    con.executescript(schema.read_text(encoding="utf-8"))
    con.executescript(seed.read_text(encoding="utf-8"))
    return con


def _run_sql(con: sqlite3.Connection, sql: str, params: list):
    """Run generated SQL against SQLite (%s -> ? placeholders)."""
    lite_sql = sql.replace("%s", "?")
    rows = con.execute(lite_sql, params).fetchall()
    if len(rows) == 1 and len(rows[0]) == 1:
        return {"value": rows[0][0]}
    return {"rows": [list(r) for r in rows]}


def _check_result(actual, expected) -> bool:
    if "value" in expected:
        got = actual.get("value")
        exp = expected["value"]
        if isinstance(exp, float):
            return got is not None and abs(float(got) - exp) < 0.01
        return got == exp
    if "rows" in expected:
        return actual.get("rows") == expected["rows"]
    return False


def _make_stub(questions: list[dict]) -> FakeLLMClient:
    answers = {}
    for q in questions:
        plan = q.get("expected_plan") or q.get("stub_plan")
        answers[q["question"]] = QueryPlan.model_validate(plan)
    return FakeLLMClient(answers)


def run(questions: list[dict], con, clarification_on: bool):
    stub = _make_stub(questions)
    stats = {"correct": 0, "wrong": 0, "clarified": 0}
    lines = []
    for q in questions:
        qid, text, kind = q["id"], q["question"], q["type"]
        if clarification_on:
            check = detect_ambiguity(text)
            if check.ambiguous:
                if kind == "ambiguous":
                    stats["correct"] += 1
                    stats["clarified"] += 1
                    lines.append(f"  {qid} OK   asked clarification: {check.options}")
                else:
                    stats["wrong"] += 1
                    lines.append(f"  {qid} FAIL asked clarification for a clear question")
                continue
        plan = stub.plan(text)
        if isinstance(plan, ClarificationNeeded):
            stats["wrong"] += 1
            lines.append(f"  {qid} FAIL stub returned clarification")
            continue
        if kind == "ambiguous":
            # Without the engine the system guessed an interpretation.
            stats["wrong"] += 1
            lines.append(
                f"  {qid} WRONG (guessed, no clarification asked) "
                f"— {q.get('note', '')}"
            )
            continue
        ok = True
        reasons = []
        if plan != QueryPlan.model_validate(q["expected_plan"]):
            ok = False
            reasons.append("plan differs")
        try:
            sql, params = build_and_validate(plan)
        except ValueError as exc:
            stats["wrong"] += 1
            lines.append(f"  {qid} FAIL invalid SQL: {exc}")
            continue
        if _norm_sql(sql) != _norm_sql(q["expected_sql"]):
            ok = False
            reasons.append(f"SQL differs: {sql}")
        if con is not None and "expected_result" in q:
            actual = _run_sql(con, sql, params)
            if not _check_result(actual, q["expected_result"]):
                ok = False
                reasons.append(f"result {actual} != expected {q['expected_result']}")
        if ok:
            stats["correct"] += 1
            lines.append(f"  {qid} OK   {text}")
        else:
            stats["wrong"] += 1
            lines.append(f"  {qid} FAIL {text} — {'; '.join(reasons)}")
    return stats, lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--questions", default=str(ROOT / "eval" / "questions.json")
    )
    args = parser.parse_args()
    data = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    questions = data["questions"]
    con = _load_db()
    if con is None:
        print("warning: db/schema.sql or db/seed.sql missing — skipping result checks")

    print(f"Eval set: {len(questions)} questions "
          f"({sum(1 for q in questions if q['type'] == 'clear')} clear, "
          f"{sum(1 for q in questions if q['type'] == 'ambiguous')} ambiguous)")
    print(f"Reference date: {data.get('reference_date')} — "
          f"'last month' = {data.get('last_month')}\n")

    results = {}
    for label, on in (("clarification ON", True), ("clarification OFF", False)):
        print(f"--- {label} ---")
        stats, lines = run(questions, con, on)
        results[label] = stats
        print("\n".join(lines))
        print(f"  => correct {stats['correct']}, wrong {stats['wrong']}, "
              f"asked clarification {stats['clarified']}\n")

    print("=== Comparison ===")
    print(f"{'Mode':<20}{'Correct':>9}{'Wrong':>8}{'Clarified':>11}")
    for label, stats in results.items():
        print(f"{label:<20}{stats['correct']:>9}{stats['wrong']:>8}"
              f"{stats['clarified']:>11}")
    on = results["clarification ON"]
    off = results["clarification OFF"]
    print(f"\nClarification engine: {off['wrong']} wrong answers avoided "
          f"({off['correct']} -> {on['correct']} correct out of {len(questions)}).")
    return 0 if on["wrong"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
