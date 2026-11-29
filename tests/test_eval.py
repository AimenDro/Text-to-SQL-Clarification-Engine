"""Tests for the eval harness itself — the measured comparison."""

import json
from pathlib import Path

import run_eval

ROOT = Path(__file__).resolve().parent.parent


def test_eval_comparison():
    data = json.loads((ROOT / "eval" / "questions.json").read_text())
    questions = data["questions"]
    con = run_eval._load_db()
    assert con is not None
    on_stats, _ = run_eval.run(questions, con, clarification_on=True)
    off_stats, _ = run_eval.run(questions, con, clarification_on=False)
    # The whole point of the project, measured:
    assert on_stats == {"correct": 20, "wrong": 0, "clarified": 8}
    assert off_stats == {"correct": 12, "wrong": 8, "clarified": 0}
