# Decisions

Every choice in this project, and why it was made. The video's rule was:
interviews ask about *decisions and trade-offs*, not about which project
you built — so the decisions are written down.

## Why PostgreSQL

- It is the stack the video names (Python, PostgreSQL, Pydantic, Gemini).
- It is what real companies use for this kind of data, so the skill
  transfers to jobs. SQLite would have been easier, but it teaches less.
- The schema and seed are written in standard SQL on purpose, so the
  same files also load into SQLite — that is how the tests verify the
  data without a PostgreSQL server in this environment.

## Why Pydantic structured output

The LLM never returns SQL text. It returns a JSON `QueryPlan`
(`table`, `metric`, `column`, `filters`, ...), which Pydantic validates
before anything is built from it.

- **Free-form text is fragile.** An LLM that replies in sentences can
  add a polite introduction, forget a column, or invent a table. Code
  that parses that text breaks in new ways every week.
- **A schema is a contract.** If the model returns a plan with an
  unknown table or a missing field, Pydantic rejects it and we fail
  loudly instead of running a wrong query quietly.
- **It makes the SQL builder trivial.** `build_sql()` only has to handle
  the fields of the model — there is no string parsing anywhere.

## Why rule-based ambiguity detection first

The clarifier is a list of keyword patterns (`best customer`, `recent
orders`, ...), not an LLM call.

- **Deterministic.** The eval harness can measure it exactly: the same
  question always gives the same clarification. An LLM classifier would
  add noise to the measurement.
- **Free and instant.** No API call to decide "is this ambiguous?".
- **Honest about its limits.** The rules only cover the patterns in our
  question set. That is documented, not hidden. The next step (see below)
  is to add LLM classification for questions the rules miss — but only
  after the rule-based baseline is measured, so the improvement is a
  number, not a feeling.

## Why parameterised queries only

User input reaches the database exclusively as bound parameters
(`%s` placeholders). The SQL string is built from the validated plan;
no user word ever becomes SQL code.

- This is what stops SQL injection. The test
  `test_user_input_never_becomes_sql` proves a hostile filter value
  stays a parameter.
- `validate_sql()` is a second gate: even if a plan somehow produced a
  `DROP` or a second statement, it is rejected before it runs.
- Defence in depth: the plan validator, the parameterised builder, and
  the SQL gate are three independent checks, so one bug does not open
  a hole.

## Why a stub LLM exists

There is no API key in this environment, and tests must run anywhere.
`FakeLLMClient` is a lookup table filled from `eval/questions.json`, so:

- `pytest` needs no key and no network.
- The eval harness measures the *clarification engine*, not the LLM.
  A real Gemini run adds LLM errors on top; the ON-vs-OFF gap is the
  engine's own contribution.
- The trade-off is real: the stub cannot answer questions outside the
  eval set. That is fine for a harness; the CLI with a real key can.

## Why `google-genai`, not `google-generativeai`

The old `google-generativeai` package is deprecated — installing it
prints an end-of-support warning. The current SDK is `google-genai`
(`from google import genai`). Same free tier, same models, supported API.

## Why "completed orders only" for revenue and spending

An order that is pending or cancelled is not money earned. So:

- "Total revenue" and "top customers by total spending" sum **completed**
  orders only.
- "Most orders" counts **every** order placed (placing an order is the
  activity being counted, whatever its status).

The eval questions document this per question. If a future user means
something else, that is exactly what the clarification engine is for.

## Why the reference date is 2026-11-30

"Last month" has to mean one fixed month, or the expected answers rot.
The eval set fixes the reference date to 2026-11-30, so "last month" is
October 2026 (2026-10-01 to 2026-10-31). The CLI prints this on startup.

## What is deliberately NOT in Phase 1

- **LLM-based ambiguity classification** — planned after the rule-based
  baseline is measured.
- **A web UI** — the CLI is the interface; a UI would hide the SQL,
  which is what the user is learning.
- **Auth / multi-user support** — out of scope for a learning project.
- **Real Gemini eval numbers** — the harness measures the stub. Running
  the same 20 questions against Gemini on Windows is the natural next
  step, and its numbers belong in the README's results section.
