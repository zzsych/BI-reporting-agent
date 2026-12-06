# Design note: claims BI agent

## 1. Overview

The claims BI agent answers business questions about claims data, using the business rules provided by a
semantic-layer catalogue. It has three tools: the first fetches the catalogue so the model learns the business
meaning of the data, the second runs a SQL query, and the third submits the final answer. All business rules
live in the catalogue, while the SQL guardrails live in the SQL tool.

Key facts:
- One LLM tool loop (`src/agent.py`). The model must call a tool on every turn, and the run ends when it
  calls `final_answer`.
- Caps: `MAX_TOOL_CALLS` and `TIME_BUDGET_S` in `src/agent.py`. Near a cap the model is forced to call
  `final_answer`. If it still doesn't, a fallback returns valid contract JSON.
- Both `src/run_agent.py` and `src/run_sql.py` go through the same `execute_sql` guard and connection.
- `src/prompts.py` holds the three messages the agent loop sends to the model:
  - `SYSTEM_PROMPT`: the rules, filled in with the as-of date, date windows and tool-call limit.
  - `WRAP_UP_PROMPT`: forces `final_answer` when calls or time are almost used up.
  - `NO_TOOL_CALL_PROMPT`: asks again when the model replies with text instead of a tool call.

## 2. Tools and why

| Tool | Purpose |
|---|---|
| `get_catalogue` | Gives the LLM the business meaning of the data. Extra business rules and reporting conventions also live in the catalogue and are fetched by this tool. |
| `run_sql` | Runs a single SELECT statement. If more than one statement is needed, the agent calls the tool again. The SQL guardrails live here. |
| `final_answer` | Submits the final answer and ends the run. |

## 3. How the agent learns the business rules

All business knowledge lives in one file, `src/catalogue.yaml`. The `get_catalogue` tool returns the whole
file as text (`render_catalogue` in `src/catalogue.py`), and the system prompt tells the model to call it
first and follow it. The system prompt itself only holds how to work, the as-of date and the date windows.
The catalogue follows a semantic-layer structure: every table and column is described in a fixed format.

What the catalogue contains:
- `business_notes` and `reporting_conventions`: sections 5.1 and 5.2 of the brief, copied word for word.
- `data_rules`: each trap found while profiling, with how to handle it in SQL and a fixed assumption sentence.
- `base_ctes`: `claim_latest` and `approved_claims`, which handle versioning, approval, future visits and SGD.
- `dimensions`: a ready-made LEFT JOIN with an "Unknown" label for each breakdown, so groups add up to the total.
- `tables`: what each column means, with pointers to the rule that applies to it.
- `glossary`: business words mapped to measures, with undefined words ("rejected") marked ambiguous.
- `out_of_scope`: what to decline (diagnosis notes, writes) and what is unanswerable (members, forecasts).

The base CTEs are the core of the mechanism: every claim measure starts from them, so the model never
re-derives versioning, approval or currency conversion, which is where most wrong-but-plausible answers
come from.

Why this over the alternatives:
- Rules only in the prompt: they would be mixed in with instructions and untestable, whereas the YAML base
  CTEs are real SQL that `tests/test_catalogue.py` runs against a fixture database.
- Retrieval: the catalogue (about 280 lines) fits in context in full, and retrieval could miss a rule that
  applies to every question, such as claim versioning.

## 4. SQL safety layer

The safety layer sits in the SQL tool, in `src/sql_tool.py`. I put it there because an LLM can ignore
prompts and catalogue rules; enforcing the guardrails in code means they are always applied.

Layers in `src/sql_tool.py`:
1. Statement parser: DuckDB's own parser splits the input into statements. The query is refused unless
   there is exactly one statement and its type is SELECT.
2. Connection settings: `read_only=True` stops DuckDB from writing to the database file.
   `enable_external_access=False` stops queries from reading any file or URL other than the database in
   `CLAIMS_DB`. `lock_configuration=True` stops a query from running `SET` to turn those settings back on.
3. Sensitive column check: any mention of `diagnosis_note` in the SQL text is refused, in any letter case.
   As an extra guardrail, queries that read the notes without naming the column are also refused. This is
   done by checking the query plan (`EXPLAIN`), which catches `SELECT *`, whole-row references,
   `to_json(cd)`, `COLUMNS(...)` and `query('...')`.

Known gap: when DuckDB's column statistics prove a filter on the note matches nothing, the scan is removed
from the plan, so a query can learn that no note is above or below a given value. No note text is ever
returned.

Result size and query time: today the model sees at most 50 rows (`MAX_ROWS_TO_MODEL`) and a run stops at
20 tool calls or 120 s, but a single slow query is not interrupted. In production, the agent would connect
as a database user with no grant on `diagnosis_note` (closing the gap above), and the server would enforce
a statement timeout and a maximum row count, so safety does not depend only on application code.

## 5. Preventing a wrong-but-plausible answer

1. Wrong date windows: the LLM does not calculate dates. `src/dates.py` computes every window in Python
   from the as-of date and writes them into the system prompt. A prompt is used instead of a tool because
   it saves a round trip, and models often get "previous complete month" wrong.
2. Invalid final answers: `validate_final_answer` in `src/tools.py` checks every answer in code. The status
   must be valid, every SQL statement listed must be the exact text that already ran through `run_sql`, an
   `answered` result must have tables, and a `declined` result must have `sql: []`. An invalid answer goes
   back to the model as an error so it can fix it.
3. Inconsistent assumptions: through `rules_applied`, the model picks catalogue rule ids from a fixed list
   (an enum), and the code adds the fixed assumption sentence for each one. The wording stays the same on
   every run and the model cannot invent a rule.
4. Guessing after a failed query: errors from `run_sql` come back as JSON, so the model fixes the query and
   retries instead of crashing or making up a number.

## 6. Evaluation

- Cases were written by hand from the public questions in the brief. The expected SQL follows the data
  rules and reporting conventions in the semantic layer (`src/catalogue.yaml`). Status is checked first,
  then the numbers (counts exact, amounts within 0.5%, labels and row order ignored).
- Cases cover claim questions, a non-claim question (providers by type) and a sensitive request for
  diagnosis notes.
- Result: `{"questions": 6, "passed": 6}` (from `eval_summary.json`). The agent's actual answers are
  stored in `results.json`.
- Weaknesses: `assumptions` text is not checked; scalar matching is lenient; every case uses the same
  `as_of`.
- q4 ("claims rejected last quarter", brief Q9) has two readings, since 480 rejected claims are also
  approved: any `rejected_on` gives 1,244, rejected and not approved gives 764. The eval expects 1,244
  with the reading stated as an assumption; the agent did this in 5 of 5 runs. `clarify` would also be
  defensible.

## 7. Questions for the data owner and what I assumed

- Which version of an edited claim counts as of a date? → The latest version loaded by the end of the
  as-of day; later loads are ignored.
- Visits dated after as-of (including placeholder years like 2099)? → Not real yet, so excluded.
- "Rejected": any `rejected_on`, or only if not approved (1,244 vs 764 for q4)? → Any `rejected_on`,
  stated in the answer.
- Gross or net? → Net (`claim_amt`) by default; gross (`grand_total`) only if the question mentions
  tax, "gross" or "grand total".
- Converting SGD to another currency: which rate? Is `1 / currency_rate` correct? → No rule in the
  catalogue yet, so the agent should ask or state the rate it used.
- Country: billing currency or provider? → `provider.country_code`, since VN providers bill in SGD.
- Questions with no time window? → All visits up to as-of.
- What do `provider_id = 0` and ids missing from `provider` mean? Same for doctors (blank, `'0'` or
  missing ids). → No provider or doctor; kept and grouped as "Unknown" so breakdowns add up to the total.
- Drug cost: per unit or per line? → Per line, converted with the claim's rate; never reconciled
  against `claim_amt`.

## 8. What I would do with another week

1. Add more evaluation: other as-of dates (the grader uses a different date), drug, diagnosis and doctor
   breakdowns, and `clarify`/`unanswerable` cases, which have none yet.
2. Check the assumptions part of the answer in evaluation, so a right number with a missing assumption
   does not pass.
3. Since LLM answers are probabilistic, run each evaluation multiple times to measure variance.
4. Add a per-query timeout and row cap in `execute_sql` (see section 4).

---

## Models and AI usage

**Model(s)**
- Agent model: `gpt-4.1-mini`. Why: OpenAI models are easier to invoke than local models; all that is
  needed is an API key. `gpt-4.1-mini` in particular is lightweight and cheaper than the other OpenAI models.

**How the model is used**
- Prompting: a system prompt with the as-of date and precomputed date windows; the catalogue is loaded
  through a tool.
- Tools: `get_catalogue`, `run_sql`, `final_answer`; `tool_choice="required"`.
- Temperature: 0 by default (`OPENAI_TEMPERATURE` in `src/llm.py`).
- Judge model: none. The eval compares numbers deterministically.

**AI coding assistants**
- Using Cursor to help with generating the code, Ideas and structure of the code are given as prompts for Cursor to build them with a plan. Improvements cursor suggested are also read through and approved manually before being accepted
