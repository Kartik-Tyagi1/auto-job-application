"""Thin wrapper around the Anthropic SDK for typed (structured-output) calls."""

from __future__ import annotations

from functools import lru_cache
from typing import TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

# Server-side refusal fallback: if a safety classifier declines a request (security job
# descriptions can occasionally trip the cyber classifier), the API retries it on a
# fallback model inside the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(Exception):
    pass


@lru_cache
def client() -> anthropic.Anthropic:
    return anthropic.Anthropic(max_retries=4)


def structured_call(
    *,
    model: str,
    system: str,
    cached_context: str,
    prompt: str | list[dict],
    output_type: type[T],
    effort: str = "medium",
    max_tokens: int = 16000,
) -> tuple[T, dict[str, int]]:
    """Run one request whose reply must match `output_type`. `prompt` may be text or content blocks.

    `cached_context` (your profile) sits in the system prompt behind a cache breakpoint, so
    repeated calls during a run read it from the prompt cache instead of paying full price.
    """
    try:
        response = client().beta.messages.parse(
            model=model,
            max_tokens=max_tokens,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=[{"type": "text", "text": system}]
            + ([{"type": "text", "text": cached_context, "cache_control": {"type": "ephemeral"}}] if cached_context else []),
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort},
            output_format=output_type,
        )
    except ValidationError as exc:
        # The SDK parses before we can look at stop_reason, so a cut-off reply lands here.
        raise LLMError("The reply was cut off or did not match the expected format. Try again.") from exc
    # Opus 5.6 and Sonnet 5.6 report output that never matched the schema this way (HTTP 200).
    if response.stop_reason == "schema_enforcement_failed":
        raise LLMError("The reply did not match the expected format. Try again.")
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None) if response.stop_details else None
        raise LLMError(f"The model declined this request (category: {category}).")
    if response.stop_reason == "max_tokens":
        raise LLMError("The reply hit max_tokens before finishing.")
    parsed = response.parsed_output
    if parsed is None:
        raise LLMError("The reply did not match the expected format.")
    usage = response.usage
    return parsed, {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_input_tokens": usage.cache_read_input_tokens or 0,
        "cache_creation_input_tokens": usage.cache_creation_input_tokens or 0,
    }
