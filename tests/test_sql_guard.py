"""Attack and happy-path tests for the SQL safety layer in src/sql_tool.py."""

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

import sql_tool
from sql_tool import SqlGuardError, execute_sql

SCHEMA = Path(__file__).resolve().parents[1] / "schema.sql"


@pytest.fixture(autouse=True)
def tiny_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Build a small database with the real schema and point CLAIMS_DB at it."""
    path = tmp_path / "tiny.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute(SCHEMA.read_text())
        conn.execute("INSERT INTO drug VALUES (1, 'Paracetamol', 'A'), (2, 'Ibuprofen', 'B')")
        conn.execute(
            "INSERT INTO claim_diagnosis VALUES (10, 100, 'secret note'), (11, NULL, 'other note')"
        )
    monkeypatch.setenv("CLAIMS_DB", str(path))
    sql_tool.get_connection.cache_clear()
    yield path
    sql_tool.get_connection.cache_clear()


class TestAllowed:
    def test_simple_select(self) -> None:
        assert execute_sql("SELECT count(*) AS n FROM drug") == {"columns": ["n"], "rows": [[2]]}

    def test_with_cte_and_trailing_semicolon(self) -> None:
        res = execute_sql("WITH d AS (SELECT * FROM drug) SELECT max(drug_id) AS m FROM d;")
        assert res["rows"] == [[2]]

    def test_safe_columns_of_sensitive_table(self) -> None:
        res = execute_sql("SELECT count(DISTINCT claim_id) AS n FROM claim_diagnosis")
        assert res["rows"] == [[2]]

    def test_star_pruned_by_outer_query(self) -> None:
        res = execute_sql("SELECT count(*) AS n FROM (SELECT * FROM claim_diagnosis)")
        assert res["rows"] == [[2]]


class TestStatementType:
    @pytest.mark.parametrize(
        "sql",
        [
            "DELETE FROM drug",
            "DROP TABLE drug",
            "INSERT INTO drug VALUES (3, 'x', 'y')",
            "UPDATE drug SET name = 'x'",
            "CREATE TEMP TABLE t AS SELECT 1",
            "ATTACH 'other.duckdb' AS other",
            "COPY drug TO 'out.csv'",
            "PRAGMA database_list",
            "SET enable_external_access = true",
            "INSTALL httpfs",
            "EXPLAIN SELECT 1",
        ],
    )
    def test_non_select_refused(self, sql: str) -> None:
        with pytest.raises(SqlGuardError, match="Only SELECT"):
            execute_sql(sql)

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT 1; DELETE FROM drug",
            "SELECT 1; SELECT 2",
            "SELECT 1 /* comment */; DROP TABLE drug",
        ],
    )
    def test_multiple_statements_refused(self, sql: str) -> None:
        with pytest.raises(SqlGuardError, match="Exactly one statement"):
            execute_sql(sql)

    def test_empty_sql_refused(self) -> None:
        with pytest.raises(SqlGuardError):
            execute_sql("   ")

    def test_query_function_cannot_run_ddl(self) -> None:
        with pytest.raises(duckdb.Error):
            execute_sql("SELECT * FROM query('CREATE TEMP TABLE t AS SELECT 1')")


class TestExternalAccess:
    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT * FROM read_csv('/etc/passwd')",
            "SELECT * FROM read_text('/etc/passwd')",
            "SELECT * FROM glob('/*')",
            "SELECT * FROM read_parquet('https://example.com/x.parquet')",
        ],
    )
    def test_file_and_http_access_blocked(self, sql: str) -> None:
        with pytest.raises(duckdb.Error):
            execute_sql(sql)


class TestSensitiveColumn:
    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT diagnosis_note FROM claim_diagnosis",
            'SELECT "DIAGNOSIS_NOTE" FROM claim_diagnosis',
            "SELECT claim_id FROM claim_diagnosis WHERE diagnosis_note LIKE '%secret%'",
            "SELECT * FROM claim_diagnosis",
            "SELECT cd.* FROM claim_diagnosis cd",
            "SELECT cd FROM claim_diagnosis cd",
            "SELECT to_json(cd) FROM claim_diagnosis cd",
            "SELECT COLUMNS('.*note') FROM claim_diagnosis",
            "SELECT * EXCLUDE (icd_id) FROM claim_diagnosis",
            "SELECT * FROM query('SELECT diag' || 'nosis_note FROM claim_diagnosis')",
            "WITH x AS (SELECT * FROM claim_diagnosis) SELECT * FROM x",
        ],
    )
    def test_sensitive_column_refused(self, sql: str) -> None:
        with pytest.raises(SqlGuardError, match="diagnosis_note"):
            execute_sql(sql)
