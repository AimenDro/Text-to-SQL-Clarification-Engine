"""Tests for the seed data itself.

The seed is loaded into an in-memory SQLite database (the schema is
standard SQL, so it loads there exactly as it would in PostgreSQL).
These tests are the reason the numbers in eval/questions.json can be
trusted: if the data changes, they fail.
"""

import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def db():
    con = sqlite3.connect(":memory:")
    con.executescript((ROOT / "db" / "schema.sql").read_text())
    con.executescript((ROOT / "db" / "seed.sql").read_text())
    yield con
    con.close()


def test_counts(db):
    assert db.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 25
    assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 80
    assert db.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 80


def test_october_metrics(db):
    assert db.execute(
        "SELECT COUNT(*) FROM customers "
        "WHERE signup_date BETWEEN '2026-10-01' AND '2026-10-31'"
    ).fetchone()[0] == 6
    assert db.execute(
        "SELECT COUNT(*) FROM orders "
        "WHERE order_date BETWEEN '2026-10-01' AND '2026-10-31'"
    ).fetchone()[0] == 18
    assert db.execute(
        "SELECT SUM(total_amount) FROM orders WHERE status = 'completed' "
        "AND order_date BETWEEN '2026-10-01' AND '2026-10-31'"
    ).fetchone()[0] == 302300


def test_best_customer_is_genuinely_ambiguous(db):
    """Three different winners, one per interpretation — the whole point."""
    by_orders = db.execute(
        "SELECT c.name FROM orders o JOIN customers c ON c.id = o.customer_id "
        "WHERE o.order_date BETWEEN '2026-10-01' AND '2026-10-31' "
        "GROUP BY c.name ORDER BY COUNT(*) DESC LIMIT 1"
    ).fetchone()[0]
    by_revenue = db.execute(
        "SELECT c.name FROM orders o JOIN customers c ON c.id = o.customer_id "
        "WHERE o.status = 'completed' "
        "AND o.order_date BETWEEN '2026-10-01' AND '2026-10-31' "
        "GROUP BY c.name ORDER BY SUM(o.total_amount) DESC LIMIT 1"
    ).fetchone()[0]
    by_days = db.execute(
        "SELECT c.name FROM orders o JOIN customers c ON c.id = o.customer_id "
        "WHERE o.status = 'completed' "
        "AND o.order_date BETWEEN '2026-10-01' AND '2026-10-31' "
        "GROUP BY c.name ORDER BY COUNT(DISTINCT o.order_date) DESC LIMIT 1"
    ).fetchone()[0]
    assert by_orders == "Ayesha Khan"
    assert by_revenue == "Bilal Ahmed"
    assert by_days == "Fatima Malik"
    assert len({by_orders, by_revenue, by_days}) == 3


def test_top5_by_spending(db):
    rows = db.execute(
        "SELECT c.name, SUM(o.total_amount) FROM orders o "
        "JOIN customers c ON c.id = o.customer_id "
        "WHERE o.status = 'completed' "
        "GROUP BY c.name ORDER BY SUM(o.total_amount) DESC LIMIT 5"
    ).fetchall()
    assert rows == [
        ("Maryam Siddiqui", 227200),
        ("Bilal Ahmed", 157900),
        ("Faisal Nadeem", 121900),
        ("Noor Fatima", 114300),
        ("Nadia Khan", 106300),
    ]


def test_other_eval_numbers(db):
    checks = [
        ("SELECT COUNT(*) FROM customers WHERE city = 'Lahore'", 7),
        ("SELECT COUNT(*) FROM customers WHERE signup_date LIKE '2025%'", 4),
        ("SELECT COUNT(*) FROM orders WHERE status = 'pending'", 7),
        ("SELECT COUNT(*) FROM payments WHERE method = 'JazzCash'", 18),
        ("SELECT MAX(total_amount) FROM orders", 68000),
        ("SELECT ROUND(AVG(total_amount), 2) FROM orders", 26935.0),
    ]
    for sql, expected in checks:
        assert db.execute(sql).fetchone()[0] == expected, sql
