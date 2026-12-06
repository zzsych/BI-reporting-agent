"""The SQL tool and its safety layer.

The agent and run_sql.py both call execute_sql, so the guard tested through run_sql.py is the
one the agent uses.

Layers, outermost first:

1. Statement: exactly one statement, and it must be a SELECT (WITH ... SELECT is a SELECT).
2. Connection: read_only=True, external (file/HTTP) access disabled, configuration locked.
3. Sensitive column, by name: the SQL text must not mention diagnosis_note.
4. Sensitive column, indirect: the query plan must not read diagnosis_note. This catches SELECT *,
   whole-row references (SELECT cd FROM claim_diagnosis cd), COLUMNS('.*note') and query('...').
"""

import functools
from typing import Any

import duckdb

from contract import db_path

SENSITIVE_COLUMN = "diagnosis_note"


class SqlGuardError(Exception):
    """Raised when a statement is refused by the safety layer."""


@functools.cache
def get_connection() -> duckdb.DuckDBPyConnection:
    """Open the one shared read-only connection to the claims database.

    Returns:
        A DuckDB connection to the file named by CLAIMS_DB.
    """
    return duckdb.connect(
        db_path(),
        read_only=True,
        config={"enable_external_access": False, "lock_configuration": True},
    )


def _single_select(sql: str) -> str:
    """Return the statement text if `sql` is exactly one SELECT, else raise.

    Args:
        sql: Raw SQL from the user or the model.

    Returns:
        The statement text without a trailing semicolon.

    Raises:
        SqlGuardError: If there is not exactly one statement or it is not a SELECT.
    """
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as e:
        raise SqlGuardError(f"Could not parse SQL: {e}") from e
    if len(statements) != 1:
        raise SqlGuardError(f"Exactly one statement is allowed (got {len(statements)}).")
    statement = statements[0]
    if statement.type != duckdb.StatementType.SELECT:
        raise SqlGuardError(f"Only SELECT statements are allowed (got {statement.type.name}).")
    return statement.query.strip().rstrip(";")


def _check_sensitive(conn: duckdb.DuckDBPyConnection, query: str) -> None:
    """Refuse queries that reference or read the sensitive column.

    Args:
        conn: The shared connection.
        query: A single SELECT statement.

    Raises:
        SqlGuardError: If diagnosis_note is named in the SQL or read by the query plan.
    """
    refusal = f"Access to claim_diagnosis.{SENSITIVE_COLUMN} is not allowed."
    if SENSITIVE_COLUMN in query.lower():
        raise SqlGuardError(refusal)
    # The plan lists the columns each table scan reads (projections and filters) after * and
    # whole-row references are expanded, and after unused columns are pruned.
    plan = conn.execute(f"EXPLAIN (FORMAT JSON) {query}").fetchall()
    if any(SENSITIVE_COLUMN in str(row).lower() for row in plan):
        raise SqlGuardError(f"{refusal} Select specific columns instead of * or whole rows.")


def execute_sql(sql: str) -> dict[str, Any]:
    """Run one statement through the safety layer.

    Args:
        sql: A single read-only SELECT statement in DuckDB SQL.

    Returns:
        {"columns": [...], "rows": [[...], ...]}.

    Raises:
        SqlGuardError: If the statement is refused by the guard.
        duckdb.Error: If the statement is allowed but fails to run.
    """
    query = _single_select(sql)
    conn = get_connection()
    _check_sensitive(conn, query)
    cursor = conn.execute(query)
    columns = [d[0] for d in cursor.description]
    return {"columns": columns, "rows": [list(r) for r in cursor.fetchall()]}
