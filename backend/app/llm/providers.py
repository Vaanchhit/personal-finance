"""LLM providers behind one tiny interface, called over plain HTTPS (httpx)
so there is no SDK to install on the serverless backend.

  none       default; never calls anything
  open       any open model behind an OpenAI-style API (Groq, OpenRouter, Ollama)
  gemini     Google Generative Language API (generateContent, JSON mode)
  anthropic  Anthropic Messages API
"""
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from .. import budget

from ..config import get_settings


class LLMError(Exception):
    pass


@dataclass
class LLMResponse:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider:
    name = "none"
    model: str | None = None

    @property
    def enabled(self) -> bool:
        return False

    def complete_json(self, system: str, prompt: str, max_tokens: int = 800) -> LLMResponse:
        raise LLMError("LLM_PROVIDER is 'none'")


class NoneProvider(Provider):
    pass


class GeminiProvider(Provider):
    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str, timeout: float):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def complete_json(self, system: str, prompt: str, max_tokens: int = 800) -> LLMResponse:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens,
                                 "responseMimeType": "application/json"},
        }
        try:
            budget.check("an LLM call")
            r = httpx.post(self.URL.format(model=self.model), json=body, timeout=budget.timeout(self.timeout),
                           headers={"x-goog-api-key": self.api_key})
        except budget.BudgetExceeded as exc:
            raise LLMError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"gemini request failed: {exc.__class__.__name__}") from exc
        if r.status_code >= 300:
            raise LLMError(f"gemini HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError) as exc:
            raise LLMError("gemini returned no content") from exc
        usage = data.get("usageMetadata", {})
        return LLMResponse(text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))


class OpenModelProvider(Provider):
    """gpt-oss, Llama, Qwen … wherever they are hosted. Only a model on this very
    computer may be used without a key or over plain http."""
    name = "open"

    def __init__(self, url: str, api_key: str, model: str, timeout: float):
        self.url, self.api_key, self.model, self.timeout = url.strip().rstrip("/"), api_key, model, timeout

    @property
    def _local(self) -> bool:
        return urlsplit(self.url).hostname in ("localhost", "127.0.0.1", "::1")

    @property
    def enabled(self) -> bool:
        return bool(self.model) and (self._local or (self.url.startswith("https://") and bool(self.api_key)))

    def complete_json(self, system: str, prompt: str, max_tokens: int = 800) -> LLMResponse:
        body = {"model": self.model, "temperature": 0, "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if "gpt-oss" in self.model:         # it thinks before answering, and that uses up max_tokens
            body["reasoning_effort"] = "low"
            body["max_tokens"] = max(max_tokens, 1500)
        headers = {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            budget.check("an LLM call")
            r = httpx.post(f"{self.url}/chat/completions", json=body, headers=headers, timeout=budget.timeout(self.timeout))
        except budget.BudgetExceeded as exc:
            raise LLMError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"model request failed: {exc.__class__.__name__}") from exc
        if r.status_code >= 300:
            raise LLMError(f"model HTTP {r.status_code}: {r.text[:200]}")
        try:
            data = r.json()
            text = data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("the model returned no content") from exc
        usage = data.get("usage") or {}
        return LLMResponse(text, usage.get("prompt_tokens"), usage.get("completion_tokens"))


class AnthropicProvider(Provider):
    name = "anthropic"
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str, timeout: float):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def complete_json(self, system: str, prompt: str, max_tokens: int = 800) -> LLMResponse:
        body = {"model": self.model, "max_tokens": max_tokens, "temperature": 0, "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        try:
            budget.check("an LLM call")
            r = httpx.post(self.URL, json=body, headers=headers, timeout=budget.timeout(self.timeout))
        except budget.BudgetExceeded as exc:
            raise LLMError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"anthropic request failed: {exc.__class__.__name__}") from exc
        if r.status_code >= 300:
            raise LLMError(f"anthropic HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        return LLMResponse(text, usage.get("input_tokens"), usage.get("output_tokens"))


def get_provider() -> Provider:
    s = get_settings()
    name = s.llm_provider.strip().lower()
    if name == "gemini":
        return GeminiProvider(s.gemini_api_key, s.gemini_model, s.llm_timeout_seconds)
    if name == "open":
        return OpenModelProvider(s.open_model_url, s.open_model_key, s.open_model, s.llm_timeout_seconds)
    if name == "anthropic":
        return AnthropicProvider(s.anthropic_api_key, s.anthropic_model, s.llm_timeout_seconds)
    return NoneProvider()
