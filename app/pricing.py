from __future__ import annotations

import time
from typing import Any, Optional

import httpx

CURATED_MODELS: list[dict[str, Any]] = [
    {
        "id": "deepseek/deepseek-v4.1-flash-1214",
        "label": "DeepSeek V4.1 Flash 1214 ($0.02 / $0.10)",
        "prompt_per_million": 0.02,
        "completion_per_million": 0.10,
        "reasoning_mandatory": False,
    },
    {
        "id": "qwen/qwen3.7-flash",
        "label": "Qwen 3.7 Flash ($0.03 / $0.13)",
        "prompt_per_million": 0.03,
        "completion_per_million": 0.13,
        "reasoning_mandatory": False,
    },
    {
        "id": "mistralai/mistral-small-3.2-24b-instruct",
        "label": "Mistral Small 3.2 24B ($0.075 / $0.20)",
        "prompt_per_million": 0.075,
        "completion_per_million": 0.20,
        "reasoning_mandatory": False,
    },
    {
        "id": "google/gemini-2.5-flash-lite",
        "label": "Gemini 2.5 Flash Lite ($0.10 / $0.40)",
        "prompt_per_million": 0.10,
        "completion_per_million": 0.40,
        "reasoning_mandatory": False,
    },
    {
        "id": "openai/gpt-4.1-nano",
        "label": "GPT-4.1 Nano ($0.10 / $0.40)",
        "prompt_per_million": 0.10,
        "completion_per_million": 0.40,
        "reasoning_mandatory": False,
    },
    {
        "id": "anthropic/claude-haiku-5.5",
        "label": "Claude Haiku 5.5 ($0.10 / $0.50)",
        "prompt_per_million": 0.10,
        "completion_per_million": 0.50,
        "reasoning_mandatory": False,
    },
    {
        "id": "openai/gpt-4o-mini",
        "label": "GPT-4o Mini ($0.15 / $0.60)",
        "prompt_per_million": 0.15,
        "completion_per_million": 0.60,
        "reasoning_mandatory": False,
    },
    {
        "id": "deepseek/deepseek-chat",
        "label": "DeepSeek V3 ($0.26 / $1.03)",
        "prompt_per_million": 0.257,
        "completion_per_million": 1.029,
        "reasoning_mandatory": False,
    },
    {
        "id": "openai/gpt-4.1-mini",
        "label": "GPT-4.1 Mini ($0.40 / $1.60)",
        "prompt_per_million": 0.40,
        "completion_per_million": 1.60,
        "reasoning_mandatory": False,
    },
    {
        "id": "meta-llama/llama-3.3-70b-instruct",
        "label": "Llama 3.3 70B ($0.59 / $0.79)",
        "prompt_per_million": 0.59,
        "completion_per_million": 0.79,
        "reasoning_mandatory": False,
    },
    {
        "id": "anthropic/claude-haiku-4.5",
        "label": "Claude Haiku 4.5 ($1.00 / $5.00)",
        "prompt_per_million": 1.00,
        "completion_per_million": 5.00,
        "reasoning_mandatory": False,
    },
]

DEFAULT_MIX_MODELS: list[str] = [
    "deepseek/deepseek-v4.1-flash-1214",
    "anthropic/claude-haiku-5.5",
    "qwen/qwen3.7-flash",
    "mistralai/mistral-small-3.2-24b-instruct",
    "google/gemini-2.5-flash-lite",
    "openai/gpt-4o-mini",
    "openai/gpt-4.1-mini",
    "meta-llama/llama-3.3-70b-instruct",
]


def _safe_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num < 0 or num != num:
        return None
    return num


class ModelCatalog:
    """Caches OpenRouter public model pricing ($0 unauthenticated GET) with curated offline fallback."""

    def __init__(self, base_url: str = "https://openrouter.ai/api/v1", ttl_seconds: float = 3600.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.ttl_seconds = ttl_seconds
        self._last_sync_ts: float = 0.0
        self.synced: bool = False
        self._models: dict[str, dict[str, Any]] = {}
        for m in CURATED_MODELS:
            self._models[m["id"]] = {
                "id": m["id"],
                "name": m["label"],
                "prompt_per_million": float(m["prompt_per_million"]),
                "completion_per_million": float(m["completion_per_million"]),
                "reasoning_mandatory": bool(m.get("reasoning_mandatory", False)),
                "price_known": True,
            }

    async def refresh_from_openrouter(self, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and self.synced and (now - self._last_sync_ts) < self.ttl_seconds:
            return True
        if "openrouter.ai" not in self.base_url and not force:
            return False
        url = f"{self.base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(url, headers={"User-Agent": "agentenlabor/1.0"})
            if resp.status_code != 200:
                return False
            raw_list = resp.json().get("data", [])
            if not isinstance(raw_list, list):
                return False
        except Exception:
            return False

        updated = 0
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid:
                continue
            pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
            pin = _safe_float(pricing.get("prompt"))
            pout = _safe_float(pricing.get("completion"))
            if pin is None or pout is None:
                continue
            reasoning = item.get("reasoning") if isinstance(item.get("reasoning"), dict) else {}
            self._models[mid] = {
                "id": mid,
                "name": str(item.get("name") or mid),
                "prompt_per_million": round(pin * 1_000_000.0, 6),
                "completion_per_million": round(pout * 1_000_000.0, 6),
                "reasoning_mandatory": bool(reasoning.get("mandatory", False)),
                "price_known": True,
            }
            updated += 1

        if updated > 0:
            self._last_sync_ts = now
            self.synced = True
            return True
        return False

    def get_model_info(self, model_id: str) -> dict[str, Any]:
        mid = (model_id or "").strip()
        if mid in self._models:
            return dict(self._models[mid])
        return {
            "id": mid,
            "name": mid,
            "prompt_per_million": None,
            "completion_per_million": None,
            "reasoning_mandatory": False,
            "price_known": False,
        }

    def list_curated(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in CURATED_MODELS:
            live = self._models.get(m["id"], {})
            pin = live.get("prompt_per_million", m["prompt_per_million"])
            pout = live.get("completion_per_million", m["completion_per_million"])
            out.append(
                {
                    "id": m["id"],
                    "label": m["label"],
                    "prompt_per_million": pin,
                    "completion_per_million": pout,
                    "reasoning_mandatory": bool(live.get("reasoning_mandatory", m.get("reasoning_mandatory", False))),
                    "price_known": True,
                }
            )
        return out

    def estimate_run_cost(
        self,
        *,
        agent_models: list[str],
        max_calls: int,
        max_output_tokens: int,
        max_cost_usd: float,
    ) -> dict[str, Any]:
        models = [m.strip() for m in agent_models if m and m.strip()]
        if not models:
            models = [CURATED_MODELS[0]["id"]]
        n_agents = len(models)
        calls = max(1, int(max_calls))
        out_tok_limit = max(100, int(max_output_tokens))
        limit_usd = max(0.01, float(max_cost_usd))

        per_agent_acc: list[dict[str, Any]] = []
        unknown_models: list[str] = []
        for idx, mid in enumerate(models):
            info = self.get_model_info(mid)
            if not info["price_known"] and mid not in unknown_models:
                unknown_models.append(mid)
            per_agent_acc.append(
                {
                    "agent": f"Agent-{idx + 1}",
                    "model": mid,
                    "calls": 0,
                    "typical_usd": 0.0,
                    "max_usd": 0.0,
                    "prompt_per_million": info["prompt_per_million"],
                    "completion_per_million": info["completion_per_million"],
                    "reasoning_mandatory": info["reasoning_mandatory"],
                    "price_known": info["price_known"],
                }
            )

        typical_total = 0.0
        max_total = 0.0
        for c in range(calls):
            slot = c % n_agents
            entry = per_agent_acc[slot]
            entry["calls"] += 1
            if not entry["price_known"]:
                continue
            pin = float(entry["prompt_per_million"]) / 1_000_000.0
            pout = float(entry["completion_per_million"]) / 1_000_000.0

            typ_in = min(14000, 1200 + c * 650)
            typ_out = int(out_tok_limit * 0.45)
            typ_cost = typ_in * pin + typ_out * pout

            max_in = min(20000, 1500 + c * 1100)
            max_out = out_tok_limit
            max_cost = max_in * pin + max_out * pout

            entry["typical_usd"] += typ_cost
            entry["max_usd"] += max_cost
            typical_total += typ_cost
            max_total += max_cost

        for entry in per_agent_acc:
            entry["typical_usd"] = round(entry["typical_usd"], 6)
            entry["max_usd"] = round(entry["max_usd"], 6)

        warning: Optional[str] = None
        severity = "ok"
        if unknown_models:
            severity = "warning"
            warning = f"Preis unbekannt für: {', '.join(unknown_models)}. Bitte niedrige Kostenschwelle setzen."
        elif typical_total > limit_usd * 0.9:
            severity = "danger"
            warning = (
                f"Geschätzte typische Kosten (~${typical_total:.4f}) liegen sehr nah an oder über "
                f"deiner Kostenschwelle (${limit_usd:.2f})."
            )
        elif max_total > limit_usd or max_total > 2.0:
            severity = "warning"
            warning = (
                f"Im Worst-Case (volle Kontext- & Ausgabetokens) könnten bis ca. ${max_total:.4f} anfallen "
                f"(deine Schwelle: ${limit_usd:.2f})."
            )
        elif typical_total > limit_usd * 0.6:
            severity = "warning"
            warning = (
                f"Typische Kosten (~${typical_total:.4f}) nutzen über 60 % deiner Schwelle (${limit_usd:.2f})."
            )

        mandatory_models = [e["model"] for e in per_agent_acc if e["reasoning_mandatory"]]
        if mandatory_models and severity == "ok":
            severity = "warning"
            warning = (
                f"Hinweis: Pflicht-Reasoning aktiv bei {', '.join(sorted(set(mandatory_models)))} "
                "(nutzt automatisch effort=low statt aus)."
            )

        return {
            "typical_usd": round(typical_total, 6),
            "max_usd": round(max_total, 6),
            "max_cost_usd": round(limit_usd, 4),
            "per_agent": per_agent_acc,
            "unknown_models": unknown_models,
            "warning": warning,
            "severity": severity,
            "catalog_synced": self.synced,
        }
