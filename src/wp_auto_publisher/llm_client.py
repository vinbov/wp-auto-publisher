"""Unified LLM client supporting OpenRouter (free models), OpenAI, Gemini, and GitHub Models."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import requests

from wp_auto_publisher.config import AppConfig


@dataclass
class WebSource:
    title: str
    url: str


@dataclass
class LLMResponse:
    text: str
    sources: list[WebSource] = field(default_factory=list)


class LLMError(RuntimeError):
    """Raised when an LLM request fails or returns unparseable content."""


def _ascii_header(value: str) -> str:
    """HTTP headers must be latin-1; turn e.g. 'Bove — Consulenza' into 'Bove - Consulenza'."""
    text = (value or "").replace("—", "-").replace("–", "-")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return " ".join(text.split())


class LLMClient:
    """HTTP wrapper for OpenRouter, OpenAI, Gemini, and GitHub Models REST APIs."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.provider = config.llm.provider
        self.model = config.llm.model
        self.temperature = config.llm.temperature

    def generate(self, prompt: str, use_web_search: bool = False) -> LLMResponse:
        if self.provider == "openrouter":
            return self._generate_openrouter(prompt)
        if self.provider == "github_models":
            return self._generate_chat_completions(
                endpoint="https://models.github.ai/inference/chat/completions",
                token=self.config.secrets.github_token,
                model=self.model,
                prompt=prompt,
                provider_label="GitHub Models",
                extra_headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
        if self.provider == "openai":
            return self._generate_chat_completions(
                endpoint="https://api.openai.com/v1/chat/completions",
                token=self.config.secrets.openai_api_key,
                model=self.model,
                prompt=prompt,
                provider_label="OpenAI",
            )
        return self._generate_gemini_rest(prompt, use_web_search=use_web_search)

    def _generate_openrouter(self, prompt: str) -> LLMResponse:
        candidates = [self.model]
        if self.model.endswith(":free") and self.model != "openrouter/free":
            candidates.append("openrouter/free")

        headers = {
            "HTTP-Referer": self.config.secrets.wp_url or "https://github.com",
            "X-Title": _ascii_header(self.config.site.name) or "wp-auto-publisher",
        }
        # Free models are often busy or return an empty message: try each model
        # twice before giving up, and report every failure so the cause is visible.
        attempts = [m for m in candidates for _ in range(2)]
        errors: list[str] = []
        rate_limited: set[str] = set()
        for idx, model_name in enumerate(attempts):
            if model_name in rate_limited:
                continue  # 429 = shared free pool is full; retrying wastes minutes
            try:
                return self._generate_chat_completions(
                    endpoint="https://openrouter.ai/api/v1/chat/completions",
                    token=self.config.secrets.openrouter_api_key,
                    model=model_name,
                    prompt=prompt,
                    provider_label="OpenRouter",
                    extra_headers=headers,
                    # Long articles need room: without max_tokens some free
                    # providers cut the answer off and return empty content.
                    extra_payload={"max_tokens": 8192},
                    timeout=180,
                )
            except LLMError as exc:
                errors.append(f"tentativo {idx + 1}: {exc}")
                print(f"      [OpenRouter] {errors[-1][:300]}")
                if "HTTP 429" in str(exc):
                    rate_limited.add(model_name)
                if idx < len(attempts) - 1:
                    time.sleep(5)
        raise LLMError("OpenRouter non ha risposto correttamente.\n" + "\n".join(errors))

    def _generate_chat_completions(
        self,
        endpoint: str,
        token: str,
        model: str,
        prompt: str,
        provider_label: str,
        extra_headers: dict[str, str] | None = None,
        extra_payload: dict[str, Any] | None = None,
        timeout: int = 90,
    ) -> LLMResponse:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "wp-auto-publisher/0.2",
        }
        if extra_headers:
            headers.update(extra_headers)
        payload = {
            "model": model,
            "temperature": self.temperature,
            "stream": False,
            "messages": [
                {
                    "role": "system",
                    "content": "You are an expert editorial researcher and SEO content writer. Always follow JSON schema instructions strictly.",
                },
                {"role": "user", "content": prompt},
            ],
        }
        if extra_payload:
            payload.update(extra_payload)
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            raise LLMError(f"Errore di rete verso {provider_label} ({model}): {exc}") from exc

        if not resp.ok:
            raise LLMError(
                f"Errore HTTP {resp.status_code} da {provider_label} ({model}): {resp.text[:500]}"
            )

        if not resp.text or not resp.text.strip():
            raise LLMError(
                f"Risposta vuota (HTTP {resp.status_code}, Content-Type={resp.headers.get('Content-Type')}) "
                f"da {provider_label} ({model})."
            )

        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
        except Exception as exc:
            raise LLMError(
                f"Risposta non valida da {provider_label} (HTTP {resp.status_code}, "
                f"Content-Type={resp.headers.get('Content-Type')}): {exc} | Body: {resp.text[:400]}"
            ) from exc

        if not text or not text.strip():
            choice = data["choices"][0]
            raise LLMError(
                f"{provider_label} ({data.get('model') or model}) ha restituito un contenuto vuoto "
                f"(finish_reason={choice.get('finish_reason')}, "
                f"native_finish_reason={choice.get('native_finish_reason')}, "
                f"error={choice.get('error') or data.get('error')})."
            )
        used_model = data.get("model") or model
        if data["choices"][0].get("finish_reason") == "length":
            # The model hit its output limit: the JSON is cut off and unusable.
            raise LLMError(
                f"{provider_label} ({used_model}) ha interrotto la risposta per limite di lunghezza "
                f"({len(text)} caratteri)."
            )
        if used_model != model:
            print(f"      [{provider_label}] risposta generata da {used_model}")
        return LLMResponse(text=text, sources=[])

    def _generate_gemini_rest(self, prompt: str, use_web_search: bool) -> LLMResponse:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        )
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": self.temperature},
        }
        if use_web_search:
            payload["tools"] = [{"google_search": {}}]

        try:
            resp = requests.post(
                endpoint,
                params={"key": self.config.secrets.gemini_api_key},
                json=payload,
                timeout=90,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            raise LLMError(f"Errore chiamata Gemini REST API ({self.model}): {exc}") from exc

        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError("Gemini non ha restituito candidati validi.")

        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "\n".join(str(p.get("text", "")) for p in parts if p.get("text")).strip()
        if not text:
            raise LLMError("Gemini ha restituito una risposta vuota.")

        sources: list[WebSource] = []
        metadata = candidates[0].get("groundingMetadata") or {}
        seen_urls: set[str] = set()
        for chunk in metadata.get("groundingChunks") or []:
            web = chunk.get("web") or {}
            uri = str(web.get("uri", "")).strip()
            title = str(web.get("title", "")).strip() or uri
            if uri and uri not in seen_urls:
                seen_urls.add(uri)
                sources.append(WebSource(title=title, url=uri))

        return LLMResponse(text=text, sources=sources)


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract a JSON object from raw LLM output, tolerating markdown code fences."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]

    try:
        # strict=False accepts raw newlines inside strings, which models often emit in HTML.
        parsed = json.loads(cleaned, strict=False)
    except json.JSONDecodeError as exc:
        raise LLMError(f"Impossibile interpretare il JSON generato dal modello: {exc}\nRisposta: {text[:400]}") from exc

    if not isinstance(parsed, dict):
        raise LLMError("Il JSON restituito dal modello non è un oggetto.")
    return parsed
