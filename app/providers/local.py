from __future__ import annotations

import time
from typing import Any

import httpx

from app.providers.base import ModelProvider, ProviderError, ProviderResult


def _parse_non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


class LocalOpenAIProvider(ModelProvider):
    """OpenAI-compatible local LLM provider (Ollama, LM Studio, llama.cpp, vLLM).

    Zero retries, no required API key, and always reports cost as $0.00.
    """

    def __init__(self, base_url: str, api_key: str = "") -> None:
        self.base_url = (base_url or "http://host.docker.internal:11434/v1").rstrip("/")
        self.api_key = (api_key or "").strip()

    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        max_output_tokens: int,
        timeout_seconds: float,
        context: dict[str, Any],
    ) -> ProviderResult:
        url = f"{self.base_url}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": int(max_output_tokens),
            "temperature": 0.7,
            "stream": False,
        }

        start = time.monotonic()
        timeout = max(5.0, float(timeout_seconds))
        transport = httpx.AsyncHTTPTransport(retries=0)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
                response = await client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Local LLM timeout after {timeout:.1f}s ({self.base_url}).") from exc
        except httpx.RequestError as exc:
            raise ProviderError(f"Local LLM connection error ({self.base_url}): {exc.__class__.__name__}") from exc

        latency_ms = int((time.monotonic() - start) * 1000)

        if response.status_code != 200:
            detail = ""
            try:
                err_json = response.json()
                err_obj = err_json.get("error")
                if isinstance(err_obj, dict):
                    detail = str(err_obj.get("message", ""))[:240]
                elif err_obj:
                    detail = str(err_obj)[:240]
            except Exception:
                detail = response.text[:240]
            raise ProviderError(f"Local LLM HTTP {response.status_code}: {detail or 'Unknown error'}")

        try:
            data = response.json()
        except Exception as exc:
            raise ProviderError("Invalid JSON response from local LLM endpoint.") from exc

        if not isinstance(data, dict):
            raise ProviderError("Unexpected response structure from local LLM endpoint.")

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("Local LLM response contained no choices.")

        choice0 = choices[0] if isinstance(choices[0], dict) else {}
        finish_reason = str(choice0.get("finish_reason") or "").strip()
        message_obj = choice0.get("message") if isinstance(choice0.get("message"), dict) else {}

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        prompt_tokens = _parse_non_negative_int(usage.get("prompt_tokens"))
        completion_tokens = _parse_non_negative_int(usage.get("completion_tokens"))
        total_tokens = _parse_non_negative_int(usage.get("total_tokens")) or (prompt_tokens + completion_tokens)

        content = message_obj.get("content")
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
            content = "\n".join(parts)
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(
                f"Local LLM returned empty content (finish_reason={finish_reason or 'unknown'}).",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                reported_cost_usd=0.0,
                latency_ms=latency_ms,
            )

        returned_model = str(data.get("model") or model)
        return ProviderResult(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            reported_cost_usd=0.0,
            model=returned_model,
            provider_name="local",
            latency_ms=latency_ms,
            finish_reason=finish_reason or None,
        )
