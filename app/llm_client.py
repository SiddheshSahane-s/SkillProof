"""Shared OpenAI-compatible LLM client helper (supports OpenAI and Gemini)."""

import os
from typing import Any

import requests
from flask import current_app, has_app_context

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def _get_setting(key: str, default: str = "") -> str:
    if has_app_context():
        val = current_app.config.get(key)
        if current_app.config.get("TESTING"):
            return str(val or "").strip()
        if val:
            return str(val).strip()
    env_val = os.environ.get(key)
    if not env_val:
        try:
            from dotenv import load_dotenv

            load_dotenv(override=False)
            env_val = os.environ.get(key)
        except Exception:
            pass
    return (env_val or default).strip()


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


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def chat_completion(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.2,
    json_mode: bool = False,
    timeout: int = 25,
) -> str | None:
    """Call an OpenAI-compatible /chat/completions endpoint; return text or None."""
    api_key, base_url, model = get_llm_config()
    if not api_key:
        return None

    candidate_models = [model]
    if "generativelanguage.googleapis.com" in base_url and model != DEFAULT_GEMINI_MODEL:
        candidate_models.append(DEFAULT_GEMINI_MODEL)

    for candidate_model in candidate_models:
        payload: dict[str, Any] = {
            "model": candidate_model,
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
            if resp.status_code in (400, 404) and candidate_model != candidate_models[-1]:
                continue
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                return None
            content = (choices[0].get("message") or {}).get("content")
            if not content:
                return None
            text = str(content).strip()
            return _strip_json_fences(text) if json_mode else text
        except Exception:
            if candidate_model == candidate_models[-1]:
                return None
    return None
