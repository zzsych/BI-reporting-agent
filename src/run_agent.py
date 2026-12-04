"""Contract command 1:  python run_agent.py --question "..." --as-of 2026-11-30   (prints one JSON object)"""
import argparse
import traceback

from agent import run_agent
from contract import log, to_json


def answer_question(question: str, as_of: str) -> dict:
    """Run the tool-calling agent and return the contract dict.

    Args:
        question: Natural-language business question.
        as_of: Reference date YYYY-MM-DD; treated as "today" (never the system clock).

    Returns:
        Dict with keys status, answer, tables, sql, assumptions.
        status:       "answered" | "clarify" | "declined" | "unanswerable"
        answer:       string
        tables:       [{"columns": [...], "rows": [[...], ...]}]  every figure reported goes here, even a single number
        sql:          string
        assumptions:  [string]
    """
    return run_agent(question, as_of)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--question", required=True)
    ap.add_argument("--as-of", required=True)
    a = ap.parse_args()
    try:
        result = answer_question(a.question, a.as_of)
    except Exception as e:                      # always emit valid JSON, but keep the traceback for you
        log(traceback.format_exc())
        result = {"status": "unanswerable", "answer": f"Internal error: {e}", "tables": [], "sql": [], "assumptions": []}
    print(to_json(result))


if __name__ == "__main__":
    main()
