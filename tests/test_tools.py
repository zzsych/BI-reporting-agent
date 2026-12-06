"""Tests for final_answer handling: rules_applied validation and assumption merging."""

import json
from typing import Any

import pytest

from tools import RULE_ASSUMPTIONS, RunState, dispatch, merge_assumptions

SQL = "SELECT 1 AS n"


def _final(state: RunState, **overrides: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
    args = {
        "status": "answered",
        "answer": "One.",
        "tables": [{"columns": ["n"], "rows": [[1]]}],
        "sql": [SQL],
        "assumptions": ["Counted approved claims."],
        **overrides,
    }
    content, final = dispatch("final_answer", json.dumps(args), state)
    return json.loads(content), final


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch) -> RunState:
    monkeypatch.delenv("TRACE_FILE", raising=False)
    return RunState(as_of="2030-06-15", executed_sql=[SQL])


class TestMergeAssumptions:
    def test_appends_rule_wording_after_model_text(self) -> None:
        merged = merge_assumptions(["Mine."], ["unknown_provider"])
        assert merged == ["Mine.", RULE_ASSUMPTIONS["unknown_provider"]]

    def test_drops_duplicates(self) -> None:
        text = RULE_ASSUMPTIONS["future_visits"]
        assert merge_assumptions([text], ["future_visits", "future_visits"]) == [text]


class TestFinalAnswerRules:
    def test_rules_applied_added_to_assumptions(self, state: RunState) -> None:
        content, final = _final(state, rules_applied=["unknown_provider", "claim_versions"])
        assert content == {"ok": True}
        assert final is not None
        assert final["assumptions"] == [
            "Counted approved claims.",
            RULE_ASSUMPTIONS["unknown_provider"],
            RULE_ASSUMPTIONS["claim_versions"],
        ]
        assert "rules_applied" not in final

    def test_rules_applied_is_optional(self, state: RunState) -> None:
        _, final = _final(state)
        assert final is not None
        assert final["assumptions"] == ["Counted approved claims."]

    def test_unknown_rule_id_rejected(self, state: RunState) -> None:
        content, final = _final(state, rules_applied=["always_left_join"])
        assert final is None
        assert "Unknown rule ids" in content["error"]

    def test_rules_applied_must_be_list(self, state: RunState) -> None:
        content, final = _final(state, rules_applied="unknown_provider")
        assert final is None
        assert "must be a list" in content["error"]

    def test_declined_rejects_sql(self, state: RunState) -> None:
        content, final = _final(
            state,
            status="declined",
            answer="I can't return diagnosis notes.",
            tables=[],
            sql=[SQL],
            assumptions=[],
        )
        assert final is None
        assert "empty 'sql' list" in content["error"]

    def test_declined_accepts_empty_sql(self, state: RunState) -> None:
        content, final = _final(
            state,
            status="declined",
            answer="I can't return diagnosis notes.",
            tables=[],
            sql=[],
            assumptions=[],
        )
        assert content == {"ok": True}
        assert final is not None
        assert final["sql"] == []

    def test_contract_keys_unchanged(self, state: RunState) -> None:
        _, final = _final(state, rules_applied=["currency"])
        assert final is not None
        assert list(final) == ["status", "answer", "tables", "sql", "assumptions"]
