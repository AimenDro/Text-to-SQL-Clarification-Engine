# Text-to-SQL with a Clarification Engine

Ask a database a question in plain English. Get an answer — or get asked a
better question first.

```text
You: Show me last month's best customer.
Bot: "Best" can mean three different things. Which one do you mean?
     1. Most orders
     2. Most revenue
     3. Most repeat visits
You: 2
Bot: SELECT c.name, SUM(o.total_amount) AS revenue ...
     → Bilal Ahmed — PKR 122,000 in October 2026
```

Most Text-to-SQL demos just build one query and confidently give a wrong
answer when the question is ambiguous. This project does what real systems
do: it **detects ambiguity first and asks a clarifying question**, then
builds the SQL only after the user answers.

## The point of this project (from the video)

Project 1 from Akber Shaikh's *"5 AI Engineer projects that will give you
unfair advantage in 2026"*. The differentiator is **measured**: the eval
harness (`eval/run_eval.py`) runs the same 20 questions twice — with the
clarification engine ON and OFF — and prints how many answers were right
each way. That before/after number is what goes on the resume, not "I built
Text-to-SQL".

## Stack

| Piece | Choice |
|---|---|
| Language | Python 3.12 |
| Database | PostgreSQL 16 |
| LLM | Gemini free tier (Google AI Studio key) |
| Structured output | Pydantic (`QueryPlan`) |
| SQL safety | Parameterised queries only, plus a `validate_sql()` gate |

Cost: zero (Gemini free tier + local PostgreSQL).

## What you learn building this

- **Basic SQL** — `SELECT`, `WHERE`, `GROUP BY`, `ORDER BY` (see `docs/LEARNING.md`)
- **Database schema** — what it is and why the LLM needs it to write SQL
- **Prompt engineering** — how to ask an LLM for SQL
- **Structured output** — why Pydantic beats free-form text for machine-readable answers

## Setup (Windows)

1. Install **Python 3.12** and **PostgreSQL 16** (remember the password you
   set for the `postgres` user).
2. Create the database and load the schema + seed data:

   ```powershell
   psql -U postgres -c "CREATE DATABASE clarifysql;"
   psql -U postgres -d clarifysql -f db/schema.sql
   psql -U postgres -d clarifysql -f db/seed.sql
   ```

3. Get a free Gemini API key from [Google AI Studio](https://aistudio.google.com/)
   and copy the env file:

   ```powershell
   copy .env.example .env
   # edit .env and paste your key
   ```

4. Install dependencies and run the tests (tests need **no** database and
   **no** API key — they run against a stub LLM):

   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   pytest
   ```

## Usage

```powershell
# With a database configured in .env (runs real queries)
python cli.py

# Without a database — dry run, prints the SQL but does not run it
python cli.py --dry-run

# Eval harness: accuracy with the clarification engine ON vs OFF
python eval/run_eval.py
```

## Project structure

```text
db/
  schema.sql          customers / orders / payments (Pakistani e-commerce data)
  seed.sql            25 customers, 80 orders, 80 payments
  generate_seed.py    deterministic generator for seed.sql (seed = 42)
src/clarifysql/
  clarifier.py        rule-based ambiguity detection + ClarificationNeeded model
  sqlgen.py           QueryPlan (Pydantic) → parameterised SQL + validate_sql()
  llm.py              Gemini client wrapper + offline FakeLLMClient (stub)
eval/
  questions.json      20 questions with expected answers (12 clear, 8 ambiguous)
  run_eval.py         runs the set twice: clarification ON vs OFF
tests/                pytest — no database, no API key needed
docs/
  DECISIONS.md        why each choice was made
  LEARNING.md         beginner notes: SQL, schema, prompts, structured output
cli.py                interactive loop
```

## How the clarification engine works

1. **Detect** — `clarifier.py` looks for ambiguous words (`best`, `top`,
   `recent`, `biggest`, `popular`) and checks whether the question pins
   down a metric. If not, it returns a `ClarificationNeeded` with options.
2. **Ask** — the CLI shows the options; the user picks one.
3. **Plan** — the LLM (or the stub, offline) turns the question + the chosen
   interpretation into a structured `QueryPlan`, never raw SQL text.
4. **Build + gate** — `sqlgen.py` builds one parameterised `SELECT` from the
   plan and `validate_sql()` rejects anything that is not a single `SELECT`
   on the three known tables.
5. **Run** — the query runs with bound parameters, so user input can never
   become SQL code.

## Architecture

```mermaid
flowchart LR
    U[User question\nin plain English] --> C{Clarifier:\nis it ambiguous?}
    C -- Yes --> Q[Ask back:\nwhich meaning?]
    Q --> U
    C -- No --> L[Gemini: question +\n schema -> QueryPlan]
    U -- picks an option --> L
    L --> B[sqlgen: plan ->\nparameterised SELECT]
    B --> V{validate_sql:\nsingle SELECT on\nknown tables?}
    V -- Reject --> E[Error, no query runs]
    V -- Pass --> R[(PostgreSQL:\nrun query)]
    R --> A[Answer]
```

## Eval results (measured on this seed data)

Verified run on 2026-11-30 with the offline stub LLM (20 questions: 12 clear,
8 ambiguous). Reproduce with `python eval/run_eval.py`:

```text
Mode              Correct  Wrong  Asked clarification
clarification ON     20      0       8
clarification OFF    12      8       0
```

Clarification avoided 8 confidently wrong answers (12 → 20 correct out of 20).

### Live run (real Gemini + PostgreSQL, 2026-11-30)

Four questions asked live on Windows against the real database — all four
answers matched the seed data exactly:

| Question | Answer |
|---|---|
| "Show me last month's best customer" (chose: Most revenue) | Bilal Ahmed — PKR 122,000 (Oct 2026, completed orders) |
| "Who are the top 3 customers?" (chose: By number of orders) | 3 customers, 6 orders each |
| "What is the total revenue from completed orders in October 2026?" | PKR 302,300 |
| "How many new customers signed up last month?" | 6 |

The live run also caught real bugs the offline eval could not: Google had
retired the default model (404), the flagship model was overloaded (503),
and Gemini once summed a text column and once returned `agg: null` —
all fixed, see the commit history.

## Decisions

See [`docs/DECISIONS.md`](docs/DECISIONS.md) — why PostgreSQL, why Pydantic
structured output, why rule-based ambiguity detection first, why
parameterised queries only.

## License

MIT
