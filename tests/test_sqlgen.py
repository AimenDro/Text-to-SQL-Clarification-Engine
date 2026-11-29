"""Tests for plan -> SQL building and the safety gate."""

import pytest

from clarifysql import QueryPlan, build_and_validate, build_sql, validate_sql


def test_count_with_between_filter():
    plan = QueryPlan(
        table="customers", metric="count", column="id",
        filters=[{"field": "signup_date", "op": "between",
                  "value": ["2026-10-01", "2026-10-31"]}],
    )
    sql, params = build_sql(plan)
    assert sql == (
        "SELECT COUNT(id) AS value FROM customers "
        "WHERE signup_date BETWEEN %s AND %s"
    )
    assert params == ["2026-10-01", "2026-10-31"]


def test_top_n_with_join():
    plan = QueryPlan(
        table="orders", metric="top_n", column="total_amount", agg="sum",
        group_by="customers.name", join="customers",
        join_on="orders.customer_id = customers.id",
        filters=[{"field": "status", "op": "=", "value": "completed"}],
        limit=5,
    )
    sql, params = build_sql(plan)
    assert sql == (
        "SELECT customers.name, SUM(total_amount) AS value FROM orders "
        "JOIN customers ON orders.customer_id = customers.id "
        "WHERE status = %s GROUP BY customers.name ORDER BY value DESC LIMIT 5"
    )
    assert params == ["completed"]


def test_count_distinct_for_repeat_visits():
    plan = QueryPlan(
        table="orders", metric="top_n", column="order_date", agg="count",
        distinct=True, group_by="customers.name", join="customers",
        join_on="orders.customer_id = customers.id", limit=1,
    )
    sql, _ = build_sql(plan)
    assert "COUNT(DISTINCT order_date)" in sql


def test_list_query():
    sql, params = build_sql(
        QueryPlan(table="orders", metric="list", column="*",
                  order_by="total_amount", limit=5)
    )
    assert sql == "SELECT * FROM orders ORDER BY total_amount DESC LIMIT 5"
    assert params == []


def test_in_filter_expands_placeholders():
    sql, params = build_sql(
        QueryPlan(table="customers", metric="count", column="id",
                  filters=[{"field": "city", "op": "in",
                            "value": ["Lahore", "Karachi"]}]),
    )
    assert sql.endswith("WHERE city IN (%s, %s)")
    assert params == ["Lahore", "Karachi"]


def test_user_input_never_becomes_sql():
    # A hostile filter value must stay a bound parameter.
    sql, params = build_sql(
        QueryPlan(table="customers", metric="count", column="id",
                  filters=[{"field": "city", "op": "=",
                            "value": "Lahore'; DROP TABLE customers; --"}]),
    )
    assert "DROP" not in sql
    assert params == ["Lahore'; DROP TABLE customers; --"]
    assert validate_sql(sql)


@pytest.mark.parametrize("bad_sql", [
    "SELECT * FROM customers; DROP TABLE customers",
    "DELETE FROM customers WHERE id = 1",
    "INSERT INTO customers VALUES (99, 'x', 'x', '2026-01-01', 'Lahore')",
    "UPDATE orders SET total_amount = 0",
    "SELECT * FROM customers UNION SELECT * FROM orders",
    "SELECT * FROM customers -- comment",
    "SELECT * FROM users",
    "SELECT * FROM customers; SELECT * FROM orders",
    "DROP TABLE customers",
    "",
    "hello world",
])
def test_validate_sql_rejects(bad_sql):
    assert not validate_sql(bad_sql)


@pytest.mark.parametrize("good_sql", [
    "SELECT COUNT(id) AS value FROM customers WHERE city = %s",
    "SELECT customers.name, SUM(total_amount) AS value FROM orders "
    "JOIN customers ON orders.customer_id = customers.id "
    "GROUP BY customers.name ORDER BY value DESC LIMIT 5",
    "SELECT * FROM orders;",
])
def test_validate_sql_accepts(good_sql):
    assert validate_sql(good_sql)


def test_unknown_column_rejected():
    with pytest.raises(ValueError):
        build_sql(QueryPlan(table="orders", metric="sum", column="price"))


def test_unknown_table_rejected():
    with pytest.raises(ValueError):
        build_sql(QueryPlan(table="products", metric="count", column="id"))  # type: ignore[arg-type]


def test_top_n_without_group_by_rejected():
    with pytest.raises(ValueError):
        build_sql(QueryPlan(table="orders", metric="top_n", column="total_amount"))


def test_distinct_with_sum_rejected():
    with pytest.raises(ValueError):
        build_sql(QueryPlan(table="orders", metric="sum",
                            column="total_amount", distinct=True))


def test_build_and_validate_runs_the_gate():
    sql, _ = build_and_validate(
        QueryPlan(table="customers", metric="count", column="id")
    )
    assert validate_sql(sql)
