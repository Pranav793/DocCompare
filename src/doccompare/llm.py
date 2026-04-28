"""Shared LLM calling infrastructure with timeouts, logging, and error handling."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import TypeVar

import litellm
import instructor
from litellm import acompletion
from pydantic import BaseModel

from doccompare.config import settings

litellm.suppress_debug_info = True
logging.getLogger("LiteLLM").setLevel(logging.ERROR)
logging.getLogger("litellm").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.ERROR)

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

client = instructor.from_litellm(acompletion, mode=instructor.Mode.JSON)

DEFAULT_TIMEOUT = 180  # seconds


def _mask_key(key: str | None) -> str:
    if not key:
        return "(not set)"
    if len(key) <= 8:
        return "****"
    return key[:4] + "..." + key[-4:]


def print_llm_config() -> None:
    """Print the current LLM configuration for debugging."""
    from rich.console import Console
    c = Console(stderr=True)

    model = settings.model
    openai_key = os.environ.get("OPENAI_API_KEY")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    gemini_key = os.environ.get("GEMINI_API_KEY")

    c.print(f"  [dim]LLM model:[/dim]       {model}")
    c.print(f"  [dim]Temperature:[/dim]      {settings.temperature}")
    if openai_key:
        c.print(f"  [dim]OPENAI_API_KEY:[/dim]   {_mask_key(openai_key)}")
    if anthropic_key:
        c.print(f"  [dim]ANTHROPIC_API_KEY:[/dim] {_mask_key(anthropic_key)}")
    if gemini_key:
        c.print(f"  [dim]GEMINI_API_KEY:[/dim]   {_mask_key(gemini_key)}")
    if not any([openai_key, anthropic_key, gemini_key]):
        c.print("  [bold red]No API key found![/bold red] Set OPENAI_API_KEY, ANTHROPIC_API_KEY, or GEMINI_API_KEY")


async def llm_call(
    response_model: type[T],
    messages: list[dict[str, str]],
    timeout: int | None = None,
) -> T:
    """Make an LLM call with timeout, logging, and clear error reporting."""
    if timeout is None:
        timeout = settings.timeout
    model = settings.model
    prompt_preview = messages[-1]["content"][:200] if messages else ""
    logger.debug("LLM call: model=%s, response_model=%s", model, response_model.__name__)
    logger.debug("Prompt preview: %s...", prompt_preview)

    start = time.monotonic()
    try:
        result = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                response_model=response_model,
                messages=messages,
                temperature=settings.temperature,
            ),
            timeout=timeout,
        )
        elapsed = time.monotonic() - start
        logger.debug("LLM call completed in %.1fs", elapsed)
        return result

    except asyncio.TimeoutError:
        elapsed = time.monotonic() - start
        raise TimeoutError(
            f"LLM call timed out after {elapsed:.0f}s (limit: {timeout}s). "
            f"Model: {model}. Try a faster model or check your network."
        )
    except Exception as e:
        elapsed = time.monotonic() - start
        # Unwrap nested retry/instructor wrappers to get the actual API error.
        # Chain: InstructorRetryException -> RetryError -> real cause in __cause__/__context__
        real_error = e
        for _ in range(10):
            candidate = getattr(real_error, "__cause__", None) or getattr(real_error, "__context__", None)
            if candidate is not None and candidate is not real_error:
                real_error = candidate
            else:
                break

        err_str = str(real_error)
        err_type = type(real_error).__name__

        if "AuthenticationError" in err_type or "401" in err_str:
            raise RuntimeError(
                f"LLM authentication failed. Check your API key. "
                f"Model: {model}, Error: {err_str}"
            ) from e
        elif "RateLimitError" in type(e).__name__ or "429" in err_str:
            raise RuntimeError(
                f"LLM rate limit hit. Wait a moment and retry, or use a different key. "
                f"Model: {model}, Error: {err_str}"
            ) from e
        elif "NotFoundError" in type(e).__name__ or "404" in err_str:
            raise RuntimeError(
                f"Model not found: '{model}'. Check the model name is correct. "
                f"Error: {err_str}"
            ) from e
        elif "connection" in err_str.lower() or "connect" in err_str.lower():
            raise RuntimeError(
                f"Cannot connect to LLM API. Check your internet connection. "
                f"Model: {model}, Error: {err_str}"
            ) from e
        else:
            raise RuntimeError(
                f"LLM call failed after {elapsed:.1f}s. "
                f"Model: {model}, Error: {err_type}: {err_str}"
            ) from e
