"""The tool-calling loop: the LLM picks tools until it submits final_answer."""

import time
from typing import Any

import llm
from contract import log
from dates import format_windows
from prompts import NO_TOOL_CALL_PROMPT, SYSTEM_PROMPT, WRAP_UP_PROMPT
from tools import TOOL_SCHEMAS, RunState, dispatch

MAX_TOOL_CALLS = 20
TIME_BUDGET_S = 120.0


def _assistant_dict(message: Any) -> dict[str, Any]:
    """Turn an assistant message into a plain dict to send back in the next request."""
    out: dict[str, Any] = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        out["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            }
            for call in message.tool_calls
        ]
    return out


def _fallback(reason: str) -> dict[str, Any]:
    """Valid contract output for when the loop ends without an accepted final_answer."""
    return {
        "status": "unanswerable",
        "answer": f"I could not complete this question: {reason}",
        "tables": [],
        "sql": [],
        "assumptions": [],
    }


def run_agent(question: str, as_of: str) -> dict[str, Any]:
    """Answer one question with the LLM tool-calling loop.

    Args:
        question: The user's natural-language question.
        as_of: Reference date, YYYY-MM-DD ("today").

    Returns:
        The contract dict: status, answer, tables, sql, assumptions.
    """
    state = RunState(as_of=as_of)
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT.format(
                as_of=as_of,
                date_windows=format_windows(as_of),
                max_tool_calls=MAX_TOOL_CALLS,
            ),
        },
        {"role": "user", "content": question},
    ]
    started = time.monotonic()
    tool_calls_used = 0

    while tool_calls_used < MAX_TOOL_CALLS:
        wrap_up = (
            tool_calls_used >= MAX_TOOL_CALLS - 1 or time.monotonic() - started > TIME_BUDGET_S
        )
        if wrap_up:
            messages.append({"role": "user", "content": WRAP_UP_PROMPT})
        message = llm.chat(messages, TOOL_SCHEMAS, force_tool="final_answer" if wrap_up else None)
        messages.append(_assistant_dict(message))

        if not message.tool_calls:
            tool_calls_used += 1
            messages.append({"role": "user", "content": NO_TOOL_CALL_PROMPT})
            continue

        for call in message.tool_calls:
            tool_calls_used += 1
            log(f"[agent] tool call {tool_calls_used}: {call.function.name}")
            content, final = dispatch(call.function.name, call.function.arguments, state)
            if final is not None:
                return final
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
        if wrap_up:
            break

    return _fallback("the agent ran out of tool calls or time before giving a final answer.")
