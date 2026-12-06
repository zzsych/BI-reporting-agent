"""Tests for the business catalogue: structure, no hard-coded data, and base CTE correctness."""

import re

import pytest
from conftest import AS_OF

from catalogue import CATALOGUE_PATH, base_ctes, load_catalogue, render_catalogue, rule_assumptions
from sql_tool import execute_sql

BAD_DATES = ["2030-13-01", "yesterday", "2030-06-15'; DROP TABLE claim; --"]


class TestStructure:
    def test_required_sections_present(self) -> None:
        cat = load_catalogue()
        for section in (
            "business_notes", "reporting_conventions", "data_rules", "base_ctes",
            "tables", "dimensions", "glossary", "out_of_scope",
        ):
            assert cat[section], section

    def test_all_reporting_conventions_present(self) -> None:
        assert len(load_catalogue()["reporting_conventions"]) == 6

    def test_every_schema_table_documented(self) -> None:
        documented = set(load_catalogue()["tables"])
        assert documented == {
            "claim", "provider", "doctor", "claim_diagnosis",
            "claim_drug", "drug", "ref_icd", "lookup",
        }

    def test_every_data_rule_has_an_assumption(self) -> None:
        rules = load_catalogue()["data_rules"]
        assumptions = rule_assumptions()
        assert list(assumptions) == [r["id"] for r in rules]
        assert all(text.strip() for text in assumptions.values())

    def test_no_hard_coded_dates(self) -> None:
        # Dates must come from --as-of. A year like 2026 in the catalogue would tie it to this data.
        assert not re.search(r"\b(19|20)\d{2}\b", CATALOGUE_PATH.read_text())


class TestRendering:
    def test_as_of_filled_in(self) -> None:
        text = render_catalogue(AS_OF)
        assert AS_OF in text
        assert "{as_of}" not in text

    @pytest.mark.parametrize("bad", BAD_DATES)
    def test_invalid_as_of_refused(self, bad: str) -> None:
        with pytest.raises(ValueError):
            base_ctes(bad)


@pytest.mark.usefixtures("tiny_db")
class TestBaseCtes:
    def _run(self, select: str) -> list[list]:
        return execute_sql(f"{base_ctes(AS_OF)}\n{select}")["rows"]

    def test_claim_latest_one_row_per_claim_loaded_by_as_of(self) -> None:
        rows = self._run("SELECT claim_id, claim_amt FROM claim_latest ORDER BY claim_id")
        # claim 2's approved version was loaded after as-of, so v1 is the latest "as of";
        # claim 5's second load on the as-of day counts.
        assert [(r[0], float(r[1])) for r in rows] == [(1, 100), (2, 50), (3, 70), (4, 33), (5, 40)]

    def test_approved_claims_applies_every_rule(self) -> None:
        rows = self._run("SELECT claim_id FROM approved_claims ORDER BY claim_id")
        # 1 voided, 2 not yet approved as of, 3 future visit -> only 4 and 5 remain
        assert [r[0] for r in rows] == [4, 5]

    def test_amount_sgd_converts_currency(self) -> None:
        rows = self._run("SELECT claim_id, round(amount_sgd, 2) FROM approved_claims ORDER BY 1")
        assert [(r[0], float(r[1])) for r in rows] == [(4, 10.0), (5, 40.0)]
