"""Shared OpenAI-compatible LLM client helper (supports OpenAI and Gemini)."""

import os

import requests
from flask import current_app, has_app_context

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _get_setting(key: str, default: str = "") -> str:
    if has_app_context():
        val = current_app.config.get(key)
        if val:
            return str(val).strip()
    return (os.environ.get(key) or default).strip()


def get_llm_config() -> tuple[str, str, str]:
    """Return (api_key, base_url, model_name) from app config or environment."""
    api_key = _get_setting("LLM_API_KEY")
    if not api_key:
        return "", "", ""

    base_url = _get_setting("LLM_BASE_URL").rstrip("/")
    model = _get_setting("LLM_MODEL")

    if not base_url:
        base_url = (
            DEFAULT_OPENAI_BASE_URL
            if api_key.startswith("sk-")
            else GEMINI_OPENAI_BASE_URL
        )

    if not model:
        model = (
            DEFAULT_OPENAI_MODEL
            if base_url == DEFAULT_OPENAI_BASE_URL
            else DEFAULT_GEMINI_MODEL
        )

    return api_key, base_url, model


def chat_completion(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    json_mode: bool = False,
    timeout: int = 20,
) -> str | None:
    """Call an OpenAI-compatible /chat/completions endpoint; return text or None."""
    api_key, base_url, model = get_llm_config()
    if not api_key:
        return None

    payload: dict = {
        "model": model,
        "temperature": temperature,
        "messages": messages,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        resp = requests.post(
            f"{base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return None
        content = (choices[0].get("message") or {}).get("content")
        return str(content).strip() if content else None
    except Exception:
        return None
