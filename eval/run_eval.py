"""Evaluation runner: python eval/run_eval.py

For every case in eval/cases.yaml:
1. Compute the expected answer by running the case's hand-written SQL through execute_sql
   (the same guard and connection the agent uses). All expected answers are computed before any
   agent run, so a broken case stops the runner instead of being scored as an agent failure.
2. Run the agent exactly as the grader does: the agent_cmd from submission.json, one fresh
   process per question, with a 2-minute timeout.
3. Compare: status first, then figures (see compare_case).

Prints PASS / FAIL <id>: <reason> per case, writes eval_summary.json ({"questions": N,
"passed": K}) at the repo root, per-case details to eval/results.json and one trace per case
to eval/traces/<id>.jsonl. A filtered run (--only) does not overwrite eval_summary.json.
"""

import argparse
import json
import math
import os
import shlex
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from contract import to_json  # noqa: E402
from sql_tool import execute_sql  # noqa: E402

CASES_FILE = ROOT / "eval" / "cases.yaml"
RESULTS_FILE = ROOT / "eval" / "results.json"
TRACES_DIR = ROOT / "eval" / "traces"
SUMMARY_FILE = ROOT / "eval" / "eval_summary.json"
STATUSES = {"answered", "clarify", "declined", "unanswerable"}
COMPARE_MODES = {"scalar", "table", "status_only"}
AGENT_TIMEOUT_S = 120
DEFAULT_REL_TOL = 0.005


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines from .env without overriding variables already set.

    Args:
        path: Path to the .env file; ignored if it does not exist.
    """
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def load_cases(path: Path) -> list[dict[str, Any]]:
    """Load and validate the case file.

    Args:
        path: Path to cases.yaml.

    Returns:
        The list of case dicts.

    Raises:
        ValueError: If a case is missing a field or uses an unknown status or compare mode.
    """
    cases = yaml.safe_load(path.read_text())["cases"]
    seen: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError(f"each case must be a mapping (got {case!r})")
        cid = case.get("id", "<missing id>")
        for key in ("id", "question", "as_of", "expected_status"):
            if not case.get(key):
                raise ValueError(f"{cid}: missing '{key}'")
        if cid in seen:
            raise ValueError(f"{cid}: duplicate id")
        seen.add(cid)
        if case["expected_status"] not in STATUSES:
            raise ValueError(f"{cid}: unknown expected_status {case['expected_status']!r}")
        mode = compare_mode(case)
        if mode not in COMPARE_MODES:
            raise ValueError(f"{cid}: unknown compare mode {mode!r}")
        if mode != "status_only" and not case.get("expected_sql"):
            raise ValueError(f"{cid}: compare '{mode}' needs expected_sql")
    return cases


def compare_mode(case: dict[str, Any]) -> str:
    """Return the compare mode. Non-answered cases are always scored on status alone.

    Args:
        case: One case dict.

    Returns:
        "scalar", "table" or "status_only" ("table_set" is accepted as "table").
    """
    if case["expected_status"] != "answered":
        return "status_only"
    mode = case.get("compare") or "table"
    return "table" if mode == "table_set" else mode


def to_number(value: Any) -> float | None:
    """Return value as a float if it is a number (not a bool), else None.

    Args:
        value: A table cell.

    Returns:
        The float value, or None for labels, dates, nulls and booleans.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    return float(value)


def numbers_match(expected: float, actual: float, rel_tol: float) -> bool:
    """Compare two numbers: exact for whole numbers (counts), relative tolerance otherwise.

    Args:
        expected: Value from the hand-written SQL.
        actual: Value reported by the agent.
        rel_tol: Relative tolerance for non-integer values.

    Returns:
        True if the agent's value matches.
    """
    if float(expected).is_integer():
        return math.isclose(expected, actual, rel_tol=0, abs_tol=1e-9)
    return math.isclose(expected, actual, rel_tol=rel_tol, abs_tol=0.01)


def row_numbers(row: list[Any]) -> list[float]:
    """Return the numeric cells of a row in order (labels are free text and ignored)."""
    return [n for n in (to_number(v) for v in row) if n is not None]


def row_contains(expected: list[float], actual: list[float], rel_tol: float) -> bool:
    """True if every expected number has its own matching number in the agent's row.

    Args:
        expected: Numeric cells of the expected row.
        actual: Numeric cells of the agent's row (may contain extra columns).
        rel_tol: Relative tolerance for non-integer values.

    Returns:
        Whether all expected numbers are matched, each by a different agent cell.
    """
    unused = list(actual)
    for value in expected:
        hit = next((a for a in unused if numbers_match(value, a, rel_tol)), None)
        if hit is None:
            return False
        unused.remove(hit)
    return True


def compare_scalar(
    expected: dict[str, Any], tables: list[dict[str, Any]], rel_tol: float
) -> str | None:
    """Pass if the expected single number appears in any numeric cell of the agent's tables.

    Args:
        expected: Result of the expected SQL; must be exactly one row with one numeric cell.
        tables: The agent's tables.
        rel_tol: Relative tolerance for non-integer values.

    Returns:
        None on a match, else the failure reason.
    """
    numbers = row_numbers(expected["rows"][0]) if len(expected["rows"]) == 1 else []
    if len(numbers) != 1:
        return f"expected_sql must return one number for compare: scalar (got {expected['rows']})"
    target = numbers[0]
    reported = [n for t in tables for r in t.get("rows", []) for n in row_numbers(r)]
    if any(numbers_match(target, n, rel_tol) for n in reported):
        return None
    return f"expected {target:g}, agent reported {reported[:10] or 'no numbers'}"


def compare_table(
    expected: dict[str, Any], tables: list[dict[str, Any]], rel_tol: float
) -> str | None:
    """Pass if one agent table has the same rows as the expected result, ignoring labels and order.

    Each expected row must be matched by a different agent row whose numeric cells contain the
    expected numbers. Row counts must be equal, so a missing "Unknown" group or an extra total
    row fails. Labels (country names, "Unknown" wording, month format) are not compared.

    Args:
        expected: Result of the expected SQL.
        tables: The agent's tables.
        rel_tol: Relative tolerance for non-integer values.

    Returns:
        None on a match, else the failure reason of the closest table.
    """
    want = [row_numbers(r) for r in expected["rows"]]
    if not tables:
        return f"expected {len(want)} rows, agent returned no tables"
    reasons = []
    for i, table in enumerate(tables):
        got = [row_numbers(r) for r in table.get("rows", [])]
        if len(got) != len(want):
            reasons.append(f"table {i}: {len(got)} rows, expected {len(want)}")
            continue
        unused = list(range(len(got)))
        missing = []
        for row in want:
            hit = next((j for j in unused if row_contains(row, got[j], rel_tol)), None)
            if hit is None:
                missing.append(row)
            else:
                unused.remove(hit)
        if not missing:
            return None
        reasons.append(f"table {i}: {len(missing)} expected rows unmatched, e.g. {missing[0]}")
    return "; ".join(reasons)


def compare_case(
    case: dict[str, Any], expected: dict[str, Any] | None, result: dict[str, Any]
) -> str | None:
    """Score one agent result. A status mismatch fails regardless of the figures.

    Args:
        case: The case dict.
        expected: Result of the expected SQL, or None for status_only cases.
        result: The agent's contract JSON.

    Returns:
        None if the case passes, else the failure reason.
    """
    status = result.get("status")
    if status != case["expected_status"]:
        return f"status {status!r}, expected {case['expected_status']!r}"
    mode = compare_mode(case)
    if mode == "status_only" or expected is None:
        return None
    rel_tol = float(case.get("rel_tol", DEFAULT_REL_TOL))
    tables = result.get("tables") or []
    if mode == "scalar":
        return compare_scalar(expected, tables, rel_tol)
    return compare_table(expected, tables, rel_tol)


def agent_command() -> list[str]:
    """Build the agent command from submission.json, using this interpreter for 'python'.

    Returns:
        The command as an argument list.
    """
    cmd = shlex.split(json.loads((ROOT / "submission.json").read_text())["agent_cmd"])
    if cmd and cmd[0] in ("python", "python3"):
        cmd[0] = sys.executable
    return cmd


def run_agent_process(case: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None, float]:
    """Run the agent for one case in a fresh process, as the grader does.

    Args:
        case: The case dict.

    Returns:
        (contract JSON or None, error message or None, seconds taken).
    """
    TRACES_DIR.mkdir(exist_ok=True)
    trace_path = TRACES_DIR / f"{case['id']}.jsonl"
    trace_path.unlink(missing_ok=True)
    env = {**os.environ, "TRACE_FILE": str(trace_path)}
    args = ["--question", case["question"], "--as-of", str(case["as_of"])]
    started = time.monotonic()
    try:
        proc = subprocess.run(
            agent_command() + args,
            capture_output=True,
            text=True,
            timeout=AGENT_TIMEOUT_S,
            env=env,
            cwd=ROOT,
        )
    except subprocess.TimeoutExpired:
        return None, f"timed out after {AGENT_TIMEOUT_S}s", time.monotonic() - started
    seconds = time.monotonic() - started
    try:
        return json.loads(proc.stdout), None, seconds
    except json.JSONDecodeError:
        tail = proc.stderr.strip()[-300:]
        return None, f"stdout is not one JSON object (exit {proc.returncode}): {tail}", seconds


def compute_expected(cases: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    """Run every case's expected SQL before any agent run.

    Args:
        cases: The case dicts.

    Returns:
        Map of case id to the expected result (None for status_only cases).

    Raises:
        SystemExit: If any expected SQL fails, naming the case.
    """
    expected: dict[str, dict[str, Any] | None] = {}
    for case in cases:
        if compare_mode(case) == "status_only":
            expected[case["id"]] = None
            continue
        try:
            expected[case["id"]] = execute_sql(case["expected_sql"])
        except Exception as e:
            sys.exit(f"Expected SQL for {case['id']} failed; fix the case, not the agent: {e}")
    return expected


def main() -> None:
    """Run the evaluation and write the summary."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", type=Path, default=CASES_FILE)
    ap.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    a = ap.parse_args()

    load_dotenv(ROOT / ".env")
    os.environ.setdefault("CLAIMS_DB", str(ROOT / "claims.duckdb"))
    try:
        cases = load_cases(a.cases)
    except (ValueError, KeyError, TypeError, yaml.YAMLError) as e:
        sys.exit(f"Invalid case file {a.cases}: {e}")
    if a.only:
        unknown = set(a.only) - {c["id"] for c in cases}
        if unknown:
            sys.exit(f"Unknown case ids: {sorted(unknown)}")
        cases = [c for c in cases if c["id"] in a.only]
    expected = compute_expected(cases)

    results = []
    for case in cases:
        result, error, seconds = run_agent_process(case)
        reason = error or compare_case(case, expected[case["id"]], result or {})
        passed = reason is None
        print(f"PASS {case['id']}" if passed else f"FAIL {case['id']}: {reason}", flush=True)
        results.append(
            {
                "id": case["id"],
                "question": case["question"],
                "as_of": str(case["as_of"]),
                "passed": passed,
                "reason": reason,
                "seconds": round(seconds, 1),
                "expected_status": case["expected_status"],
                "expected": expected[case["id"]],
                "agent": result,
            }
        )

    passed_count = sum(r["passed"] for r in results)
    print(f"\n{passed_count}/{len(results)} passed")
    RESULTS_FILE.write_text(to_json(results) + "\n")
    if a.only:
        print(f"Filtered run: {SUMMARY_FILE.name} not updated.")
        return
    SUMMARY_FILE.write_text(json.dumps({"questions": len(results), "passed": passed_count}) + "\n")


if __name__ == "__main__":
    main()
