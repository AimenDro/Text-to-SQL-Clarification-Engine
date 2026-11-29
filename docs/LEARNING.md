# Learning notes

Beginner-friendly notes for building this project. Everything here uses
the real schema and seed data in this repo, so you can run every example
yourself: load `db/schema.sql` + `db/seed.sql` into PostgreSQL (or
SQLite), then try the queries. All amounts are in PKR.

## 1. Basic SQL

SQL is the language you use to ask a database questions. Four building
blocks cover most of what this project needs.

### SELECT — choose what to see

```sql
SELECT name, city FROM customers;
```

Reads as: "show me the name and city of every customer." First three
rows of our data: Ayesha Khan (Lahore), Bilal Ahmed (Karachi),
Fatima Malik (Islamabad). `SELECT *` means "all columns".

### WHERE — filter rows

```sql
SELECT COUNT(*) FROM customers WHERE city = 'Lahore';
-- answer: 7
```

`WHERE` keeps only the rows that match. `COUNT(*)` counts them.
The quotes matter: `'Lahore'` is a text value; without quotes the
database thinks it is a column name.

### GROUP BY — summarise per group

```sql
SELECT status, COUNT(*) FROM orders GROUP BY status;
-- cancelled: 5, completed: 68, pending: 7
```

`GROUP BY status` splits the 80 orders into three buckets by their
status, then `COUNT(*)` counts each bucket. This is how "revenue per
city" or "orders per customer" questions work — group first, then
aggregate (`COUNT`, `SUM`, `AVG`, `MAX`).

### ORDER BY + LIMIT — rank and take the top few

```sql
SELECT total_amount FROM orders ORDER BY total_amount DESC LIMIT 3;
-- 68000, 58600, 58200
```

`ORDER BY ... DESC` sorts biggest first; `LIMIT 3` keeps the top 3.
Flip to `ASC` for the smallest. This is the shape behind every
"top 5 customers" question in the project.

### Putting it together

```sql
SELECT c.city, SUM(o.total_amount) AS revenue
FROM orders o
JOIN customers c ON c.id = o.customer_id
WHERE o.status = 'completed'
GROUP BY c.city
ORDER BY revenue DESC
LIMIT 3;
-- Karachi: 563800, Lahore: 376600, Rawalpindi: 285100
```

`JOIN` connects two tables through a shared key (`customer_id`).
`WHERE` keeps completed orders, `GROUP BY` buckets by city, `SUM`
adds up the money, `ORDER BY` ranks the cities. This one query uses
all four building blocks — and it is exactly the kind of query the
`QueryPlan` model in `src/clarifysql/sqlgen.py` builds.

## 2. What a database schema is (and why the LLM needs it)

A **schema** is the blueprint of a database: the tables, their columns,
and how they connect. Ours (`db/schema.sql`) is three tables:

- `customers(id, name, email, signup_date, city)`
- `orders(id, customer_id, order_date, total_amount, status)`
- `payments(id, order_id, amount, method, paid_at)`

An LLM cannot write correct SQL from a question alone — "show me the
best customer" means nothing without knowing that customers have a
`signup_date`, orders have a `total_amount`, and `orders.customer_id`
points at `customers.id`. So the prompt we send Gemini (`SCHEMA_TEXT`
in `src/clarifysql/llm.py`) always includes the schema. This pattern —
*schema in the prompt, question after it* — is the core trick of
Text-to-SQL. Change the schema, and the same question can produce a
completely different query.

## 3. Prompt engineering for SQL generation

Prompt engineering is not magic words. It is giving the model exactly
what it needs and nothing it can misread:

1. **The schema** — tables, columns, and the relationships between them.
2. **The output format** — "reply with JSON only, using exactly these
   keys". If you do not say this, the model answers in sentences and
   your code has to parse prose.
3. **The rules of the world** — dates are `YYYY-MM-DD`; "last month"
   relative to 2026-11-30 means 2026-10-01 to 2026-10-31; amounts are
   in PKR; `status` is only completed / pending / cancelled.
4. **The question, last** — after all the context, so it is read in
   that context.

If the model still gets a query wrong, the fix is usually in the prompt
or the schema description — not in the model. That is a skill you can
practise: change one thing in the prompt, re-run the eval, and see if
the number moves.

## 4. Structured output (Pydantic) — why not free-form text?

Left alone, an LLM answers like a person: "Sure! Here is the SQL
query you asked for: SELECT ..." — with greetings, explanations, and
markdown fences. Code that extracts SQL from that breaks constantly.

**Structured output** means the model must reply with data that fits a
fixed shape. Here the shape is the `QueryPlan` model:

```python
class QueryPlan(BaseModel):
    table: Literal["customers", "orders", "payments"]
    metric: Literal["count", "sum", "avg", "max", "min", "list", "top_n"]
    column: str = "*"
    filters: list[Filter] = []
    ...
```

Pydantic checks the reply: is `table` one of the three real tables?
Is `metric` a known word? Are the filters well-formed? If anything is
off, it raises an error instead of letting a bad query run. Benefits:

- **No parsing.** You never write a regular expression to pull SQL out
  of a paragraph.
- **Fail loudly.** A bad plan is an error you see, not a wrong answer
  a user sees.
- **The SQL builder stays simple.** It only handles the model's fields.

The trade-off: the model must be told the exact JSON keys (see the
prompt above), and if it invents a new key, validation fails and you
have to retry. That is still far better than silently running a query
built from a sentence.

## 5. How the pieces fit (the learning path in this repo)

1. **Schema + seed data** (`db/`) — the world the questions are about.
2. **Clarifier** (`clarifier.py`) — is the question answerable as asked?
3. **LLM** (`llm.py`) — question + schema -> structured `QueryPlan`.
4. **SQL builder + gate** (`sqlgen.py`) — plan -> one safe, parameterised
   `SELECT`.
5. **CLI** (`cli.py`) — the loop a human uses.
6. **Eval** (`eval/`) — the measurement that proves step 2 matters:
   20/20 with clarification, 12/20 without it.

Work through them in that order, and change one thing at a time —
then re-run `pytest` and `python eval/run_eval.py` to see what moved.
