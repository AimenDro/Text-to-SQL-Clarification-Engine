"""Build SQL from structured plans — and gate it.

Two safety rules, both enforced here:

1. SQL is built ONLY from a validated Pydantic `QueryPlan`, never by
   concatenating user input into a string. User input reaches the database
   exclusively as bound parameters (``%s`` placeholders).
2. `validate_sql()` is a second gate: it only allows a single ``SELECT``
   statement over the three known tables. Anything else is rejected,
   even if it somehow got built.

This is what makes the project safe to demo: no user sentence can ever
turn into a DROP, DELETE, or a second statement.
"""

from __future__ import annotations

import re
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

ALLOWED_TABLES = {"customers", "orders", "payments"}

TABLE_COLUMNS: dict[str, set[str]] = {
    "customers": {"id", "name", "email", "signup_date", "city"},
    "orders": {"id", "customer_id", "order_date", "total_amount", "status"},
    "payments": {"id", "order_id", "amount", "method", "paid_at"},
}

_AGG = {"count": "COUNT", "sum": "SUM", "avg": "AVG", "max": "MAX", "min": "MIN"}

# Columns SUM/AVG make sense on: ids and money amounts only. A plan
# that sums a text column (e.g. SUM(name)) is a model mistake — it
# builds fine but PostgreSQL rejects it, so catch it here instead.
_NUMERIC_COLUMNS = {"id", "customer_id", "order_id", "total_amount", "amount"}

# Words that must never appear in a generated statement. The list is
# deliberately broad: a read-only question-answering tool has no business
# with any of these.
FORBIDDEN_TOKENS = {
    "drop", "delete", "insert", "update", "union", "alter", "truncate",
    "grant", "revoke", "create", "replace", "attach", "detach", "pragma",
    "vacuum", "call", "exec", "execute", "into", "merge", "upsert",
}


class Filter(BaseModel):
    """One WHERE condition. `value` becomes a bound parameter, never SQL."""

    field: str
    op: Literal["=", "!=", ">", "<", ">=", "<=", "between", "in", "like"]
    value: Union[str, int, float, list[Union[str, int, float]]]


class QueryPlan(BaseModel):
    """A structured, LLM-friendly description of one read-only query."""

    table: Literal["customers", "orders", "payments"]
    metric: Literal["count", "sum", "avg", "max", "min", "list", "top_n"]
    column: str = "*"
    # Aggregation used only when metric == "top_n"
    # (e.g. top customers by SUM(total_amount) vs by COUNT(id)).
    # Null otherwise — Gemini returns agg: null for plain count/list
    # questions, and Pydantic used to reject that with a ValidationError.
    agg: Optional[Literal["count", "sum", "avg", "max", "min"]] = None
    # COUNT(DISTINCT column) — used for "most repeat visits"
    # (distinct days a customer ordered). Only with count.
    distinct: bool = False
    filters: list[Filter] = Field(default_factory=list)
    group_by: Optional[str] = None
    order_by: Optional[str] = None
    order_desc: bool = True
    limit: Optional[int] = None
    join: Optional[str] = None
    join_on: Optional[str] = None


def _known_columns(plan: QueryPlan) -> set[str]:
    """Bare and qualified column names the plan is allowed to use."""
    cols = set(TABLE_COLUMNS[plan.table])
    cols |= {f"{plan.table}.{c}" for c in TABLE_COLUMNS[plan.table]}
    if plan.join:
        cols |= set(TABLE_COLUMNS[plan.join])
        cols |= {f"{plan.join}.{c}" for c in TABLE_COLUMNS[plan.join]}
    cols.add("value")  # alias of the aggregated column in top_n queries
    return cols


def _check_column(plan: QueryPlan, name: str, what: str) -> None:
    if name == "*":
        return
    # "name, city" style lists are checked part by part.
    for part in (p.strip() for p in name.split(",")):
        if part not in _known_columns(plan):
            raise ValueError(f"Unknown {what} {part!r} for table {plan.table!r}")


def _validate_join_on(plan: QueryPlan) -> None:
    """join_on must be exactly one cross-table equality.

    It used to be interpolated into the SQL unchecked, so a plan could
    smuggle in "OR 1=1" (or worse) past both the builder and the gate.
    Only "table.column = table.column" across the two joined tables
    is allowed, with known columns on both sides.
    """
    if plan.join_on is None:
        return
    match = re.fullmatch(
        r"\s*([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
        r"([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\s*",
        plan.join_on,
    )
    if not match:
        raise ValueError(f"join_on must be 'table.column = table.column': {plan.join_on!r}")
    left_table, left_col, right_table, right_col = match.groups()
    tables = {plan.table, plan.join}
    if {left_table, right_table} != tables:
        raise ValueError(
            f"join_on must connect {plan.table!r} and {plan.join!r}: {plan.join_on!r}"
        )
    for table, col in ((left_table, left_col), (right_table, right_col)):
        if col not in TABLE_COLUMNS[table]:
            raise ValueError(f"Unknown column {table}.{col} in join_on")


def _validate_plan(plan: QueryPlan) -> None:
    if plan.join is not None and plan.join not in ALLOWED_TABLES:
        raise ValueError(f"Unknown join table {plan.join!r}")
    if (plan.join is None) != (plan.join_on is None):
        raise ValueError("join and join_on must be given together")
    _validate_join_on(plan)
    if plan.metric == "top_n" and not plan.group_by:
        raise ValueError("top_n queries need a group_by")
    if plan.metric == "top_n" and plan.agg is None:
        raise ValueError("top_n queries need an agg (count/sum/avg/max/min)")
    if plan.distinct and not (
        plan.metric == "count" or (plan.metric == "top_n" and plan.agg == "count")
    ):
        raise ValueError("distinct only makes sense with count")
    if plan.metric in _AGG and plan.column == "*":
        raise ValueError(f"metric {plan.metric!r} needs a column, not '*'")
    # SUM/AVG over a text column builds fine but PostgreSQL rejects it
    # ("function sum(text) does not exist") — a live Gemini plan did
    # exactly this for "best customer by revenue" (SUM(name)).
    agg = plan.agg if plan.metric == "top_n" else plan.metric
    if agg in {"sum", "avg"}:
        bare = plan.column.split(".")[-1]
        if bare not in _NUMERIC_COLUMNS:
            raise ValueError(
                f"cannot {agg} text column {plan.column!r} — use a numeric "
                "column (total_amount, amount, id)"
            )
    _check_column(plan, plan.column, "column")
    for f in plan.filters:
        _check_column(plan, f.field, "filter field")
        if f.op == "between" and (
            not isinstance(f.value, list) or len(f.value) != 2
        ):
            raise ValueError("'between' needs exactly two values")
        if f.op == "in" and not isinstance(f.value, list):
            raise ValueError("'in' needs a list of values")
        if f.op == "in" and len(f.value) == 0:
            raise ValueError("'in' needs at least one value (IN () is invalid SQL)")
    if plan.group_by:
        _check_column(plan, plan.group_by, "group_by")
    if plan.order_by:
        _check_column(plan, plan.order_by, "order_by")
    if plan.limit is not None and plan.limit <= 0:
        raise ValueError("limit must be positive")


def build_sql(plan: QueryPlan) -> tuple[str, list]:
    """Build ``(sql, params)`` from a plan. Params use ``%s`` placeholders
    (psycopg style); the caller binds them, they are never interpolated."""
    _validate_plan(plan)

    if plan.metric in _AGG:
        func = _AGG[plan.metric]
        col = plan.column
        if plan.distinct:
            col = f"DISTINCT {col}"
        select = f"{func}({col}) AS value"
        if plan.group_by:
            select = f"{plan.group_by}, {select}"
    elif plan.metric == "top_n":
        func = _AGG[plan.agg]
        col = plan.column
        if plan.distinct:
            col = f"DISTINCT {col}"
        select = f"{plan.group_by}, {func}({col}) AS value"
    else:  # list
        select = plan.column

    sql = f"SELECT {select} FROM {plan.table}"
    if plan.join:
        sql += f" JOIN {plan.join} ON {plan.join_on}"

    params: list = []
    if plan.filters:
        clauses = []
        for f in plan.filters:
            if f.op == "between":
                low, high = f.value  # type: ignore[assignment]
                clauses.append(f"{f.field} BETWEEN %s AND %s")
                params.extend([low, high])
            elif f.op == "in":
                marks = ", ".join(["%s"] * len(f.value))  # type: ignore[arg-type]
                clauses.append(f"{f.field} IN ({marks})")
                params.extend(f.value)  # type: ignore[arg-type]
            elif f.op == "like":
                clauses.append(f"{f.field} LIKE %s")
                params.append(f.value)
            else:
                clauses.append(f"{f.field} {f.op} %s")
                params.append(f.value)
        sql += " WHERE " + " AND ".join(clauses)

    if plan.group_by:
        sql += f" GROUP BY {plan.group_by}"
    if plan.metric == "top_n":
        # Rank groups by the aggregated value. ORDER BY the raw column
        # (e.g. total_amount) is invalid in PostgreSQL here — the column
        # is neither grouped nor aggregated — and SQLite silently
        # accepts it, so the eval never caught it. The eval's own plans
        # order by the "value" alias, and so must the builder.
        sql += f" ORDER BY value {'DESC' if plan.order_desc else 'ASC'}"
    elif plan.order_by:
        sql += f" ORDER BY {plan.order_by} {'DESC' if plan.order_desc else 'ASC'}"
    elif plan.group_by:
        sql += " ORDER BY value DESC"
    if plan.limit is not None:
        sql += f" LIMIT {plan.limit}"
    return sql, params


def _strip_string_literals(sql: str) -> Optional[str]:
    """Replace single-quoted literals with ``''``, or None if unterminated.

    The gate's checks (comments, ``;``, forbidden keywords) must look at
    SQL code, not at data: ``WHERE city = 'Lahore--North'`` is a value,
    not a comment. SQL escapes a quote inside a literal by doubling it
    (``'O''Brien'``); PostgreSQL ``E'...'`` literals also allow
    backslash escapes, so both forms are consumed correctly — anything
    the scanner cannot close is rejected rather than guessed at.
    """
    out: list[str] = []
    i = 0
    while i < len(sql):
        if sql[i] != "'":
            out.append(sql[i])
            i += 1
            continue
        # E'...' (backslash escapes) vs a plain '...' literal.
        escape = (
            i > 0
            and sql[i - 1] in "Ee"
            and (i == 1 or not (sql[i - 2].isalnum() or sql[i - 2] == "_"))
        )
        j = i + 1
        while j < len(sql):
            if escape and sql[j] == "\\":
                j += 2
            elif sql[j] == "'" and j + 1 < len(sql) and sql[j + 1] == "'":
                j += 2  # doubled quote: still inside the literal
            elif sql[j] == "'":
                break
            else:
                j += 1
        if j >= len(sql):
            return None  # unterminated literal
        out.append("''")
        i = j + 1
    return "".join(out)


def validate_sql(sql: str) -> bool:
    """True only for a single SELECT over the known tables.

    Rejects: anything not starting with SELECT, multiple statements,
    comments, and every forbidden keyword (DROP, DELETE, ...). This is
    the second gate — `build_sql` should never produce such SQL, but
    anything coming from the LLM is checked again here before it runs.
    String literals are stripped first, so comment markers, semicolons
    or keywords inside a quoted value do not false-positive.
    """
    s = sql.strip()
    if not s or not re.match(r"(?i)^SELECT\b", s):
        return False
    stripped = _strip_string_literals(s)
    if stripped is None:
        return False
    body = stripped[:-1].rstrip() if stripped.endswith(";") else stripped
    if ";" in body:
        return False
    if "--" in body or "/*" in body or "*/" in body:
        return False
    tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", body.lower()))
    if tokens & FORBIDDEN_TOKENS:
        return False
    tables = re.findall(r"(?i)\bFROM\s+([A-Za-z_][A-Za-z0-9_]*)", body)
    tables += re.findall(r"(?i)\bJOIN\s+([A-Za-z_][A-Za-z0-9_]*)", body)
    if not tables:
        return False
    return all(t.lower() in ALLOWED_TABLES for t in tables)


def build_and_validate(plan: QueryPlan) -> tuple[str, list]:
    """Build SQL from a plan and run it through the gate."""
    sql, params = build_sql(plan)
    if not validate_sql(sql):
        raise ValueError(f"Generated SQL failed validation: {sql!r}")
    return sql, params
