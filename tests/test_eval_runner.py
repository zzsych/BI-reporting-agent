"""Tests for the eval runner's comparison rules (no LLM, no database)."""

from decimal import Decimal

import pytest
from run_eval import compare_case, compare_mode, load_cases

SCALAR = {"id": "s", "expected_status": "answered", "compare": "scalar"}
TABLE = {"id": "t", "expected_status": "answered", "compare": "table"}
DECLINED = {"id": "d", "expected_status": "declined"}


def answered(*tables: list[list]) -> dict:
    """Build an answered contract result from lists of rows."""
    return {"status": "answered", "tables": [{"columns": [], "rows": rows} for rows in tables]}


class TestStatus:
    def test_status_mismatch_fails_even_with_right_number(self) -> None:
        result = {"status": "clarify", "tables": [{"columns": ["n"], "rows": [[42]]}]}
        assert "status" in compare_case(SCALAR, {"rows": [[42]]}, result)

    def test_status_only_passes_on_status(self) -> None:
        assert compare_case(DECLINED, None, {"status": "declined", "tables": []}) is None


class TestScalar:
    def test_count_must_be_exact(self) -> None:
        assert compare_case(SCALAR, {"rows": [[1000]]}, answered([[1000]])) is None
        assert compare_case(SCALAR, {"rows": [[1000]]}, answered([[1001]])) is not None

    def test_amount_within_tolerance(self) -> None:
        expected = {"rows": [[Decimal("12345.678")]]}
        assert compare_case(SCALAR, expected, answered([["total", 12345.68]])) is None
        assert compare_case(SCALAR, expected, answered([[12500.0]])) is not None

    def test_labels_and_booleans_are_not_numbers(self) -> None:
        assert compare_case(SCALAR, {"rows": [[1]]}, answered([["1", True]])) is not None


class TestTable:
    EXPECTED = {"rows": [["SG", 10, 100.5], ["MY", 5, 50.25], ["Unknown", 1, 3.0]]}

    def test_labels_and_order_ignored(self) -> None:
        rows = [["Malaysia", 5, 50.25], ["Not attributable", 1, 3.0], ["Singapore", 10, 100.5]]
        assert compare_case(TABLE, self.EXPECTED, answered(rows)) is None

    def test_missing_unknown_group_fails(self) -> None:
        rows = [["SG", 10, 100.5], ["MY", 5, 50.25]]
        assert "rows" in compare_case(TABLE, self.EXPECTED, answered(rows))

    def test_extra_total_row_fails(self) -> None:
        rows = [*self.EXPECTED["rows"], ["Total", 16, 153.75]]
        assert compare_case(TABLE, self.EXPECTED, answered(rows)) is not None

    def test_extra_agent_columns_allowed(self) -> None:
        rows = [["SG", 10, 100.5, 0.6], ["MY", 5, 50.25, 0.3], ["Unknown", 1, 3.0, 0.1]]
        assert compare_case(TABLE, self.EXPECTED, answered(rows)) is None

    def test_any_table_may_match(self) -> None:
        other = [["x", 1]]
        assert compare_case(TABLE, self.EXPECTED, answered(other, self.EXPECTED["rows"])) is None


class TestLoadCases:
    def test_rejects_answered_case_without_sql(self, tmp_path) -> None:
        path = tmp_path / "cases.yaml"
        path.write_text(
            "cases:\n  - {id: a, question: q, as_of: '2026-01-01', expected_status: answered}\n"
        )
        with pytest.raises(ValueError, match="expected_sql"):
            load_cases(path)

    def test_table_set_is_an_alias_for_table(self) -> None:
        assert compare_mode({"expected_status": "answered", "compare": "table_set"}) == "table"

    def test_non_answered_case_ignores_compare(self, tmp_path) -> None:
        path = tmp_path / "cases.yaml"
        path.write_text(
            "cases:\n  - {id: d, question: q, as_of: '2026-01-01', expected_status: declined,"
            " compare: table, expected_sql: null}\n"
        )
        assert compare_mode(load_cases(path)[0]) == "status_only"

    def test_status_only_case_needs_no_sql(self, tmp_path) -> None:
        path = tmp_path / "cases.yaml"
        path.write_text(
            "cases:\n  - {id: d, question: q, as_of: '2026-01-01', expected_status: declined}\n"
        )
        assert load_cases(path)[0]["id"] == "d"
