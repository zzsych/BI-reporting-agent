"""Tool schemas the LLM can call, and the dispatcher that runs them and writes the trace."""

import json
from dataclasses import dataclass, field
from typing import Any

from catalogue import render_catalogue, rule_assumptions
from contract import to_json, trace
from sql_tool import execute_sql

MAX_ROWS_TO_MODEL = 50
STATUSES = ("answered", "clarify", "declined", "unanswerable")
RULE_ASSUMPTIONS = rule_assumptions()

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_catalogue",
            "description": (
                "Return the business catalogue: reporting conventions, data rules, the base CTEs every "
                "claim measure must start from, tables and columns, safe joins per dimension, glossary "
                "and out-of-scope topics. Call this first."
            ),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": (
                "Run ONE read-only DuckDB SELECT (WITH ... SELECT allowed). Returns columns and rows "
                f"(at most {MAX_ROWS_TO_MODEL} rows shown), or an error to fix and retry."
            ),
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "A single SELECT statement."}},
                "required": ["sql"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "final_answer",
            "description": "Submit the final answer. This ends the run.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": list(STATUSES)},
                    "answer": {"type": "string", "description": "Short plain-language answer."},
                    "tables": {
                        "type": "array",
                        "description": "Every reported figure, copied from run_sql results.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "columns": {"type": "array", "items": {"type": "string"}},
                                "rows": {"type": "array", "items": {"type": "array"}},
                            },
                            "required": ["columns", "rows"],
                        },
                    },
                    "sql": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "The run_sql statements the answer is based on, verbatim.",
                    },
                    "assumptions": {"type": "array", "items": {"type": "string"}},
                    "rules_applied": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(RULE_ASSUMPTIONS)},
                        "description": (
                            "Ids of catalogue data rules that affected this answer. Their standard "
                            "wording is added to assumptions automatically; do not repeat it."
                        ),
                    },
                },
                "required": ["status", "answer", "tables", "sql", "assumptions"],
                "additionalProperties": False,
            },
        },
    },
]


@dataclass
class RunState:
    """What the agent has done so far in one run.

    Attributes:
        as_of: Reference date, YYYY-MM-DD.
        executed_sql: Statements that ran successfully, in order.
    """

    as_of: str
    executed_sql: list[str] = field(default_factory=list)


def validate_final_answer(args: dict[str, Any], state: RunState) -> str | None:
    """Check a final_answer payload against the contract.

    Args:
        args: Arguments the model passed to final_answer.
        state: The current run state (for the list of executed SQL).

    Returns:
        An error message for the model, or None if the payload is valid.
    """
    if args.get("status") not in STATUSES:
        return f"status must be one of {list(STATUSES)}."
    for key, typ in (("answer", str), ("tables", list), ("sql", list), ("assumptions", list)):
        if not isinstance(args.get(key), typ):
            return f"'{key}' must be a {typ.__name__}."
    for table in args["tables"]:
        if not (
            isinstance(table, dict)
            and isinstance(table.get("columns"), list)
            and isinstance(table.get("rows"), list)
            and all(isinstance(row, list) for row in table["rows"])
        ):
            return "Each table needs a 'columns' list and a 'rows' list of lists."
    rules = args.get("rules_applied", [])
    if not isinstance(rules, list):
        return "'rules_applied' must be a list."
    unknown = [r for r in rules if r not in RULE_ASSUMPTIONS]
    if unknown:
        return (
            f"Unknown rule ids in 'rules_applied': {unknown}. "
            f"Valid ids: {list(RULE_ASSUMPTIONS)}."
        )
    ran = {s.strip() for s in state.executed_sql}
    not_run = [s for s in args["sql"] if s.strip() not in ran]
    if not_run:
        return "Every entry in 'sql' must be a statement that ran successfully via run_sql, verbatim."
    if args["status"] == "answered" and not args["tables"]:
        return "An answered question must put its figures in 'tables'."
    if args["status"] == "declined" and args["sql"]:
        return "A declined request must have an empty 'sql' list. Do not include any statement."
    return None


def merge_assumptions(assumptions: list[str], rules_applied: list[str]) -> list[str]:
    """Append the catalogue wording of each applied rule to the model's own assumptions.

    Args:
        assumptions: Assumptions the model wrote.
        rules_applied: Validated catalogue rule ids.

    Returns:
        The model's assumptions followed by one sentence per rule, without duplicates, order kept.
    """
    merged = [*assumptions, *(RULE_ASSUMPTIONS[r] for r in rules_applied)]
    return list(dict.fromkeys(merged))


def _run_sql(sql: str, state: RunState) -> dict[str, Any]:
    """Run SQL through the shared guard and shape the result for the model."""
    try:
        result = execute_sql(sql)
    except Exception as e:  # guard refusals and DuckDB errors both go back to the model
        return {"ok": False, "error": str(e)[:500]}
    state.executed_sql.append(sql)
    rows = result["rows"]
    out: dict[str, Any] = {"ok": True, "columns": result["columns"], "rows": rows[:MAX_ROWS_TO_MODEL]}
    if len(rows) > MAX_ROWS_TO_MODEL:
        out["note"] = f"Showing {MAX_ROWS_TO_MODEL} of {len(rows)} rows; aggregate or add LIMIT."
    return out


def dispatch(name: str, raw_args: str, state: RunState) -> tuple[str, dict[str, Any] | None]:
    """Run one tool call and trace it.

    Args:
        name: Tool name chosen by the model.
        raw_args: JSON-encoded arguments from the model.
        state: The current run state.

    Returns:
        (content for the tool message, final contract dict if final_answer was accepted else None).
    """
    try:
        args = json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        args = None
    trace("tool_call", name=name, args=args if args is not None else raw_args)

    final: dict[str, Any] | None = None
    if not isinstance(args, dict):
        content: Any = {"ok": False, "error": "Arguments must be a JSON object."}
    elif name == "get_catalogue":
        content = render_catalogue(state.as_of)
    elif name == "run_sql":
        content = _run_sql(str(args.get("sql", "")), state)
    elif name == "final_answer":
        error = validate_final_answer(args, state)
        if error:
            content = {"ok": False, "error": error}
        else:
            final = {k: args[k] for k in ("status", "answer", "tables", "sql")}
            final["assumptions"] = merge_assumptions(
                args["assumptions"], args.get("rules_applied", [])
            )
            content = {"ok": True}
    else:
        content = {"ok": False, "error": f"Unknown tool '{name}'."}

    trace("tool_result", name=name, content=content)
    return (content if isinstance(content, str) else to_json(content)), final
