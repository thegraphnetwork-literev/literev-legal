from __future__ import annotations

from django.conf import settings
from openai import OpenAI

from lt_legal import openai_llm_call as base_openai_llm_call

_openai_client = OpenAI(api_key=getattr(settings, "OPENAI_API_KEY", ""))


def openai_llm_call(
    system_prompt: str,
    user_prompt: str,
    *,
    model: str = "gpt-4.1-mini",
    temperature: float = 0.0,
    max_tokens: int | None = None,
    json_only: bool = True,
    retries: int = 1,
    base_backoff: float = 0.8,
) -> str:
    return base_openai_llm_call(
        system_prompt,
        user_prompt,
        client=_openai_client,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        json_only=json_only,
        retries=retries,
        base_backoff=base_backoff,
    )
