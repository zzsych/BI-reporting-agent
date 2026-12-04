"""Shared fixtures: a tiny database with the real schema and hand-made rows that hit each trap."""

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

import sql_tool

SCHEMA = Path(__file__).resolve().parents[1] / "schema.sql"
AS_OF = "2030-06-15"

# (claim_id, provider_id, doctor_id, visit_date, approved_on, rejected_on, voided_on,
#  currency_code, currency_rate, claim_amt, grand_total, visit_type, loaded_at)
CLAIMS = [
    # 1: approved in v1, voided in v2 (both loaded before as-of) -> not approved
    (1, 1, "1", "2030-05-10", "2030-05-11", None, None, "SGD", 1.0, 100, 110, "1", "2030-05-11"),
    (1, 1, "1", "2030-05-10", "2030-05-11", None, "2030-05-20", "SGD", 1.0, 100, 110, "1", "2030-05-20"),
    # 2: unapproved in v1, approved in v2 loaded the day after as-of -> not approved as of
    (2, 1, "1", "2030-05-12", None, None, None, "SGD", 1.0, 50, 55, "1", "2030-05-12"),
    (2, 1, "1", "2030-05-12", "2030-06-16", None, None, "SGD", 1.0, 50, 55, "1", "2030-06-16 02:00"),
    # 3: approved, but the visit is after as-of -> excluded
    (3, 1, "1", "2099-01-01", "2030-05-01", None, None, "SGD", 1.0, 70, 77, "1", "2030-05-01"),
    # 4: approved, MYR 33 at 3.3 per SGD = 10 SGD, unknown provider 0 and blank doctor
    (4, 0, "", "2030-05-13", "2030-05-14", None, None, "MYR", 3.3, 33, 36, "2", "2030-05-14"),
    # 5: approved and rejected -> still approved; amount edited 20 -> 40 in v2; loaded on as-of day
    (5, 1, "0", "2030-06-15", "2030-06-15", "2030-06-15", None, "SGD", 1.0, 20, 22, "1", "2030-06-15"),
    (5, 1, "0", "2030-06-15", "2030-06-15", "2030-06-15", None, "SGD", 1.0, 40, 44, "1", "2030-06-15 23:00"),
]


@pytest.fixture
def tiny_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Build a small database with the real schema and point CLAIMS_DB at it."""
    path = tmp_path / "tiny.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute(SCHEMA.read_text())
        conn.execute("INSERT INTO drug VALUES (1, 'Paracetamol', 'A'), (2, 'Ibuprofen', 'B')")
        conn.execute(
            "INSERT INTO claim_diagnosis VALUES (10, 100, 'secret note'), (11, NULL, 'other note')"
        )
        conn.execute("INSERT INTO provider VALUES (1, 'Clinic A', 1, 'SG', 'C')")
        conn.executemany("INSERT INTO claim VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", CLAIMS)
    monkeypatch.setenv("CLAIMS_DB", str(path))
    sql_tool.get_connection.cache_clear()
    yield path
    sql_tool.get_connection.cache_clear()
