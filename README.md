# Claims BI Agent

An LLM-driven agent that answers natural-language business questions over a claims DuckDB database.
It returns the figures as tables, together with the SQL it ran and the assumptions it made. Design
notes are in [`DESIGN.md`](DESIGN.md).

## Setup

Requires Python 3.12 and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync                       # creates .venv with duckdb, openai, pyyaml
source .venv/bin/activate     # so that `python` in submission.json resolves to this venv
```

Set the environment variables listed in [`.env.example`](.env.example):

| Variable | Required | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | yes | Key for any OpenAI-compatible endpoint |
| `OPENAI_BASE_URL` | no | Endpoint URL (defaults to the OpenAI API) |
| `OPENAI_MODEL` | no | Model name (default `gpt-4.1-mini`) |
| `CLAIMS_DB` | yes | Path to the DuckDB file; opened with `read_only=True` |
| `TRACE_FILE` | no | File that receives one JSON line per tool call and per tool result |

The agent reads these from the process environment only; it does not load `.env` itself. To use a
local `.env`:
`CLAIMS_DB` is also not committed to git, do point the variable in .env to a local copy of database 

```bash
cp .env.example .env          # then fill in OPENAI_API_KEY
set -a; source .env; set +a
```

## Submission contract (section 7)

[`submission.json`](submission.json) points the grader at the two commands. Both are run from the
repository root:

```json
{ "agent_cmd": "python src/run_agent.py", "sql_cmd": "python src/run_sql.py" }
```

### Agent command

```bash
python src/run_agent.py --question "How many approved claims were there last month?" --as-of 2026-11-30
```

- Prints exactly one JSON object on stdout with `status` (`answered` | `clarify` | `declined` |
  `unanswerable`), `answer`, `tables`, `sql` and `assumptions`. All logs go to stderr.
- `--as-of` is treated as "today". The system clock is never read, so relative windows ("last month",
  "last quarter") are computed from this date.
- Every figure in the answer also appears in `tables`, as JSON numbers. Months are formatted as `YYYY-MM`.
- If something fails internally, the command still prints a valid JSON object (`status: unanswerable`)
  and writes the traceback to stderr.
- Each run is independent: there is no cache between questions.

### SQL command

```bash
python src/run_sql.py --sql "SELECT count(*) AS n FROM drug"
```

- Prints `{"ok": true, "columns": [...], "rows": [[...]]}` or `{"ok": false, "error": "..."}`.
- Uses the same `execute_sql` guard and connection as the agent (`src/sql_tool.py`), so anything the
  agent can run can be reproduced here, and anything refused here is also refused for the agent. The guard
  allows only read-only `SELECT`/`WITH` statements and never returns `claim_diagnosis.diagnosis_note`.

### Contract check

The kit's checker runs both commands on a temporary copy of the database and prints PASS / WARN / FAIL:

```bash
python check_contract.py --db claims.duckdb                    # default --as-of 2026-11-30
python check_contract.py --db claims.duckdb --as-of 2026-06-15 # any other date
```

It sets `CLAIMS_DB` and `TRACE_FILE` itself, but the `OPENAI_*` variables must already be in the
environment. Run it with the venv active (or as `uv run python check_contract.py ...`) so the
subprocesses it starts use the project's Python.

## Evaluation

The cases are in [`eval/cases.yaml`](eval/cases.yaml). Each case has a question, an `as_of` date, the
expected status and, for answered cases, hand-written SQL that produces the expected answer.

```bash
uv run python eval/run_eval.py                 # all cases
uv run python eval/run_eval.py --only <id> ... # debug a subset (does not update the summary)
```

The runner:

1. Computes every expected answer first, through the same `execute_sql` guard, so a broken case stops
   the run instead of being counted as an agent failure.
2. Runs the agent the same way the grader does: the `agent_cmd` from `submission.json`, one fresh process
   per question, with a 2-minute timeout.
3. Compares the status, then the figures (labels and row order are ignored; counts must match exactly,
   amounts within 0.5%).

It prints PASS / FAIL per case and writes `eval_summary.json` (`{"questions": N, "passed": K}`) at the
repository root, per-case details to `eval/results.json`, and one trace per case to
`eval/traces/<id>.jsonl`. The runner loads `.env` if present and defaults `CLAIMS_DB` to
`./claims.duckdb`.

## Tests

```bash
uv run python -m pytest -v --no-cov
```

The unit tests cover the SQL guard (including write and deny-list attacks), date windows, the catalogue
loader, the tools and the eval comparison logic. They do not call the LLM.

## Layout

```
src/run_agent.py     contract command 1 (agent)
src/run_sql.py       contract command 2 (SQL)
src/agent.py         tool-calling loop driven by the LLM
src/tools.py         tools: schema/catalogue, read-only SQL, final answer
src/sql_tool.py      shared execute_sql guard and read-only connection
src/catalogue.yaml   business rules and table notes given to the model
src/dates.py         as-of based reporting windows
src/prompts.py       system prompt
src/llm.py           OpenAI-compatible client (env-configured)
src/contract.py      JSON output, stderr logging, trace file
eval/                cases, runner, results, traces
tests/               unit tests
check_contract.py    contract checker from the kit
submission.json      commands the grader runs
starter/             original kit, unchanged
```
