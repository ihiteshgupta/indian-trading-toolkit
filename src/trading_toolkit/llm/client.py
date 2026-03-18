"""Shared Anthropic Claude client for all LLM-powered features.

Usage
-----
    from trading_toolkit.llm.client import call_llm, call_llm_json

    text = call_llm("Summarise this headline: ...")
    data = call_llm_json("Extract fields ...", schema_hint="Return JSON: {key: value}")

The module is intentionally thin — one cached client, two helpers.
If ANTHROPIC_API_KEY is not set the helpers raise RuntimeError so callers
can gracefully degrade (try/except RuntimeError).
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# Lazy import — anthropic is only available when [llm] extra is installed
_client = None


def _get_client():
    global _client
    if _client is not None:
        return _client

    try:
        import anthropic
    except ImportError as e:
        raise RuntimeError(
            "anthropic package not installed — run: pip install indian-trading-toolkit[llm]"
        ) from e

    import os
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY env var not set — add it to .env"
        )

    _client = anthropic.Anthropic(api_key=api_key)
    return _client


# Default model: Haiku — fast and cheap (~$0.001/call), sufficient for extraction tasks.
_DEFAULT_MODEL = "claude-haiku-4-5-20251001"


def call_llm(
    prompt: str,
    system: str = "",
    model: str = _DEFAULT_MODEL,
    max_tokens: int = 1024,
) -> str:
    """Call Claude and return the text response.

    Raises RuntimeError if key/package is missing (caller should degrade).
    """
    client = _get_client()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system

    response = client.messages.create(**kwargs)
    return response.content[0].text


def call_llm_json(
    prompt: str,
    system: str = "",
    model: str = _DEFAULT_MODEL,
    max_tokens: int = 1024,
) -> dict:
    """Call Claude expecting a JSON response. Returns parsed dict.

    Wraps the prompt with an instruction to return valid JSON.
    Raises RuntimeError (missing key/package) or ValueError (bad JSON).
    """
    json_system = (
        (system + "\n\n" if system else "")
        + "You MUST respond with valid JSON only. No markdown fences, no explanation."
    )
    text = call_llm(prompt, system=json_system, model=model, max_tokens=max_tokens)

    # Strip markdown fences if the model adds them despite instruction
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"LLM returned invalid JSON: {e}\nRaw: {text[:200]}") from e


def reset_client() -> None:
    """Clear the cached client (useful for testing with monkeypatching)."""
    global _client
    _client = None
