from __future__ import annotations

import math
import time
from typing import Any, Optional

import httpx

from app.providers.base import ModelProvider, ProviderError, ProviderResult


def _parse_valid_cost(value: Any) -> Optional[float]:
    """Return non-negative finite float cost, or None when missing/invalid."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    cost = float(value)
    if not math.isfinite(cost) or cost < 0.0:
        return None
    return cost


def _parse_non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


class OpenRouterProvider(ModelProvider):
    """Text-only OpenRouter chat completions provider with zero retries and strict cost parsing."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://openrouter.ai/api/v1",
        reasoning_effort: str = "none",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        effort = (reasoning_effort or "none").strip().lower()
        self.reasoning_effort = effort if effort in {"none", "low", "medium", "high", "auto"} else "none"

    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        max_output_tokens: int,
        timeout_seconds: float,
        context: dict[str, Any],
    ) -> ProviderResult:
        if not self.api_key:
            raise ProviderError("Kein OpenRouter API-Key konfiguriert.")

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8787",
            "X-Title": "Agentenlabor",
        }
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": int(max_output_tokens),
            "temperature": 0.7,
            "usage": {"include": True},
        }
        reasoning_mandatory = bool(context.get("reasoning_mandatory", False))
        if self.reasoning_effort == "none":
            if reasoning_mandatory:
                body["reasoning"] = {"effort": "low"}
            else:
                body["reasoning"] = {"enabled": False}
        elif self.reasoning_effort in {"low", "medium", "high"}:
            body["reasoning"] = {"effort": self.reasoning_effort}

        start = time.monotonic()
        timeout = max(2.0, float(timeout_seconds))
        transport = httpx.AsyncHTTPTransport(retries=0)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
                response = await client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Zeitüberschreitung beim Modellaufruf ({timeout:.1f}s).") from exc
        except httpx.RequestError as exc:
            raise ProviderError(f"Netzwerkfehler beim Modellaufruf: {exc.__class__.__name__}") from exc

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
            raise ProviderError(f"OpenRouter HTTP {response.status_code}: {detail or 'Unbekannter Fehler'}")

        try:
            data = response.json()
        except Exception as exc:
            raise ProviderError("Ungültige JSON-Antwort von OpenRouter.") from exc

        if not isinstance(data, dict):
            raise ProviderError("Unerwartete Antwortstruktur von OpenRouter.")

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("Antwort enthält keine choices.")

        choice0 = choices[0] if isinstance(choices[0], dict) else {}
        finish_reason = str(choice0.get("finish_reason") or "").strip()
        message_obj = choice0.get("message") if isinstance(choice0.get("message"), dict) else {}

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        prompt_tokens = _parse_non_negative_int(usage.get("prompt_tokens"))
        completion_tokens = _parse_non_negative_int(usage.get("completion_tokens"))
        total_tokens = _parse_non_negative_int(usage.get("total_tokens")) or (prompt_tokens + completion_tokens)
        reported_cost = _parse_valid_cost(usage.get("cost"))

        content = message_obj.get("content")
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
            content = "\n".join(parts)
        if not isinstance(content, str) or not content.strip():
            has_reasoning = bool(message_obj.get("reasoning") or message_obj.get("reasoning_content"))
            if has_reasoning and finish_reason == "length":
                detail = (
                    f"Antwort leer (finish_reason=length): Das Modell hat alle Ausgabetokens "
                    f"({completion_tokens}/{int(max_output_tokens)}) im internen Reasoning verbraucht. "
                    "Setze OPENROUTER_REASONING_EFFORT=none oder erhöhe max. Ausgabetokens."
                )
            elif has_reasoning:
                detail = (
                    f"Antwort enthält nur Reasoning, aber keinen Textinhalt "
                    f"(finish_reason={finish_reason or 'unbekannt'}, completion_tokens={completion_tokens})."
                )
            elif finish_reason:
                detail = (
                    f"Antwort enthält keinen nutzbaren Textinhalt "
                    f"(finish_reason={finish_reason}, completion_tokens={completion_tokens})."
                )
            else:
                detail = "Antwort enthält keinen nutzbaren Textinhalt."
            raise ProviderError(
                detail,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                reported_cost_usd=reported_cost,
                latency_ms=latency_ms,
            )

        returned_model = str(data.get("model") or model)
        return ProviderResult(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            reported_cost_usd=reported_cost,
            model=returned_model,
            provider_name="openrouter",
            latency_ms=latency_ms,
            finish_reason=finish_reason or None,
        )
