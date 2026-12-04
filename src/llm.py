"""Thin OpenAI-compatible chat client. Endpoint, key and model come from the environment."""

import functools
import os
from typing import Any

from openai import OpenAI

REQUEST_TIMEOUT_S = 25.0


@functools.cache
def get_client() -> OpenAI:
    """Build the client once per process from OPENAI_BASE_URL and OPENAI_API_KEY.

    Returns:
        An OpenAI client pointed at any OpenAI-compatible endpoint.

    Raises:
        RuntimeError: If OPENAI_API_KEY is not set.
    """
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set (see .env.example).")
    return OpenAI(
        base_url=os.environ.get("OPENAI_BASE_URL") or None,
        api_key=api_key,
        timeout=REQUEST_TIMEOUT_S,
        max_retries=1,
    )


def chat(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]], force_tool: str | None = None
) -> Any:
    """Send one chat turn and require the model to answer with a tool call.

    Args:
        messages: The conversation so far, in OpenAI chat format.
        tools: Tool schemas the model may call.
        force_tool: If set, the model must call this tool by name.

    Returns:
        The assistant message (with `.content` and `.tool_calls`).
    """
    tool_choice: Any = "required"
    if force_tool:
        tool_choice = {"type": "function", "function": {"name": force_tool}}
    kwargs: dict[str, Any] = {
        "model": os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"),
        "messages": messages,
        "tools": tools,
        "tool_choice": tool_choice,
    }
    temperature = os.environ.get("OPENAI_TEMPERATURE", "0")
    if temperature:
        kwargs["temperature"] = float(temperature)
    response = get_client().chat.completions.create(**kwargs)
    return response.choices[0].message
