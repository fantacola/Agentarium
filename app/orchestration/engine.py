from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Optional

from app.analytics import build_experiment_report, classify_message_behavior, compute_agent_roles
from app.config import Settings
from app.db import Database, utc_now_iso
from app.evaluator import generate_experiment_analysis
from app.providers.base import ProviderError
from app.orchestration.budget import BudgetGuard, EventBus, RunContext
from app.orchestration.strategies import ExecutionStrategy, SequentialStrategy
from app.pricing import ModelCatalog
from app.providers.base import ModelProvider, ProviderError
from app.providers.demo import DemoProvider
from app.providers.local import LocalOpenAIProvider
from app.providers.openrouter import OpenRouterProvider
from app.sandbox import (
    SANDBOX_SCENARIO_MAP,
    get_allowed_tools,
    init_sandbox_state,
    serialize_sandbox_state,
)

STOP_REASON_MESSAGES: dict[str, str] = {
    "user_stopped": "Experiment stopped manually.",
    "max_calls_reached": "Maximum number of model calls reached.",
    "duration_limit_reached": "Maximum runtime reached.",
    "cost_limit_reached": "Local cost limit reached — further model calls were prevented.",
    "missing_cost_report": "Missing cost report (usage.cost) — stopped before next call for safety.",
    "provider_error": "Model call failed (zero automatic retries).",
    "agents_converged": "All agents signaled the current cycle is complete.",
    "stalled_no_progress": "2 consecutive rounds without new document changes or human input — loop stopped automatically.",
    "all_agents_eliminated": "All agents ran out of tokens and were eliminated.",
    "last_agent_standing": "Only one surviving agent remains — survival cycle concluded.",
}


def _detect_prompt_language(title: str, prompt: str) -> str:
    txt = f" {title} {prompt} ".lower()
    de_hits = sum(1 for tok in (" und ", " der ", " die ", " das ", " ihr ", " euch ", " nicht ", " mit ", " für ", " über ", " auf ", " ein ", " eine ", " gemeinsame", " ä ", " ö ", " ü ", "ß") if tok in txt)
    en_hits = sum(1 for tok in (" the ", " and ", " you ", " your ", " with ", " for ", " not ", " are ", " that ", " this ", " shared ", " agents ", " please ") if tok in txt)
    return "de" if (de_hits > en_hits and de_hits >= 2) else "en"


class ExperimentManager:
    """Coordinates lifecycle of experiments (at most one active run at a time)."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        provider_override: ModelProvider | None = None,
        catalog: Optional[ModelCatalog] = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.catalog = catalog
        self.event_bus = EventBus()
        self._provider_override = provider_override
        self._active_task: Optional[asyncio.Task[None]] = None
        self._active_exp_id: Optional[str] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._active_ctx: Optional[RunContext] = None
        self._lock = asyncio.Lock()

    def enrich_experiment(
        self,
        exp: dict[str, Any],
        agents: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        out = dict(exp)
        if self._active_ctx is not None and self._active_exp_id == out.get("id") and out.get("status") == "running":
            out["is_paused"] = bool(self._active_ctx.is_paused)
            out["pause_reason"] = self._active_ctx.pause_reason
        else:
            out["is_paused"] = False
            out["pause_reason"] = None

        agent_list = agents if agents is not None else self.db.get_agents(str(out.get("id") or ""))
        total = len(agent_list) if agent_list else int(out.get("agent_count", 0) or 0)
        if out.get("token_budget_enabled") and agent_list:
            active_pool = [a for a in agent_list if a.get("status") != "eliminated"]
            out["alive_agent_count"] = len(active_pool)
            pool_total = len(active_pool)
            if pool_total > 0:
                next_idx = int(out.get("next_agent_index", 0) or 0) % pool_total
                out["next_agent"] = active_pool[next_idx]["name"]
                done = next_idx
                if next_idx == 0 and int(out.get("calls_made", 0) or 0) > 0 and out.get("status") != "running":
                    done = pool_total
                out["round_progress"] = {"done": done, "total": pool_total}
            else:
                out["next_agent"] = None
                out["round_progress"] = {"done": 0, "total": 0}
        elif total > 0:
            out["alive_agent_count"] = total
            next_idx = int(out.get("next_agent_index", 0) or 0) % total
            out["next_agent"] = agent_list[next_idx]["name"] if agent_list else f"Agent-{next_idx + 1}"
            done = next_idx
            if next_idx == 0 and int(out.get("calls_made", 0) or 0) > 0 and out.get("status") != "running":
                done = total
            out["round_progress"] = {"done": done, "total": total}
        else:
            out["alive_agent_count"] = 0
            out["next_agent"] = None
            out["round_progress"] = {"done": 0, "total": 0}
        return out

    def enrich_full(self, full: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if not full:
            return None
        out = dict(full)
        agents_raw = full.get("agents") or []
        messages_raw = full.get("messages") or []
        roles = compute_agent_roles(agents_raw, messages_raw)
        out["agents"] = [
            {
                **a,
                "role": (roles.get(a["name"]) or {}).get("role"),
                "role_metrics": roles.get(a["name"]),
            }
            for a in agents_raw
        ]
        out["messages"] = [
            {**m, "behavior_tag": classify_message_behavior(m)}
            for m in messages_raw
        ]
        out["experiment"] = self.enrich_experiment(full["experiment"], agents=out["agents"])
        return out

    def _build_provider(self, mode: str) -> ModelProvider:
        if self._provider_override is not None:
            return self._provider_override
        if mode == "demo":
            return DemoProvider(turn_delay_seconds=self.settings.demo_turn_delay_seconds)
        if mode == "local":
            return LocalOpenAIProvider(
                base_url=self.settings.local_llm_base_url,
                api_key=self.settings.local_llm_api_key,
            )
        return OpenRouterProvider(
            api_key=self.settings.openrouter_api_key,
            base_url=self.settings.openrouter_base_url,
            reasoning_effort=self.settings.openrouter_reasoning_effort,
        )

    def get_active_experiment_id(self) -> Optional[str]:
        if self._active_task and not self._active_task.done():
            return self._active_exp_id
        return None

    async def start_experiment(
        self,
        *,
        title: str,
        prompt: str,
        mode: str,
        model: str,
        agent_count: int,
        max_calls: int,
        max_duration_seconds: int,
        max_output_tokens: int,
        max_cost_usd: float,
        turn_delay_seconds: float = 0.0,
        pause_after_round: bool = False,
        start_paused: bool = False,
        initial_agent_briefings: Optional[list[str]] = None,
        agent_models: Optional[list[str]] = None,
        sandbox_env: str = "none",
        execution_mode: str = "sequential",
        neutral_prompt: bool = False,
        token_budget_enabled: bool = False,
        initial_token_budget: int = 2400,
        token_upkeep_per_round: int = 350,
        initial_agent_token_budgets: Optional[list[int]] = None,
    ) -> dict[str, Any]:
        async with self._lock:
            if self.get_active_experiment_id() is not None:
                raise RuntimeError("An experiment is already running. Please stop it first.")

            resolved_sandbox_env = (sandbox_env or "none").strip() or "none"
            if resolved_sandbox_env not in SANDBOX_SCENARIO_MAP:
                raise ValueError(f"Unknown environment: {resolved_sandbox_env}")
            init_sb = init_sandbox_state(resolved_sandbox_env)
            if resolved_sandbox_env == "web_research":
                init_sb["max_requests"] = self.settings.web_research_max_requests
            initial_sandbox_state = serialize_sandbox_state(init_sb)

            if initial_agent_briefings is not None and len(initial_agent_briefings) > agent_count:
                raise ValueError(f"initial_agent_briefings may contain at most {agent_count} entries.")

            resolved_token_budgets: Optional[list[int]] = None
            if token_budget_enabled and initial_agent_token_budgets is not None:
                if len(initial_agent_token_budgets) != agent_count:
                    raise ValueError(f"initial_agent_token_budgets must contain exactly {agent_count} entries.")
                resolved_token_budgets = []
                for v in initial_agent_token_budgets:
                    iv = int(v)
                    if iv < 200 or iv > 50000:
                        raise ValueError("Each agent starting token budget must be between 200 and 50000.")
                    resolved_token_budgets.append(iv)

            resolved_models: list[str]
            if agent_models:
                resolved_models = [m.strip() for m in agent_models]
                if len(resolved_models) != agent_count or any(not m for m in resolved_models):
                    raise ValueError(f"agent_models must contain exactly {agent_count} non-empty model IDs.")
            else:
                resolved_models = [model.strip()] * agent_count

            unique_models = list(dict.fromkeys(resolved_models))
            display_model = unique_models[0] if len(unique_models) == 1 else f"Mix ({len(unique_models)} models)"

            provider_name = "demo" if mode == "demo" else ("local" if mode == "local" else "openrouter")
            valid_modes = {"sequential", "rotating", "random", "simultaneous", "manual"}
            resolved_exec_mode = execution_mode if execution_mode in valid_modes else "sequential"
            created = self.db.create_experiment(
                title=title,
                prompt=prompt,
                mode=mode,
                provider=provider_name,
                model=display_model,
                agent_count=agent_count,
                max_calls=max_calls,
                max_duration_seconds=max_duration_seconds,
                max_output_tokens=max_output_tokens,
                max_cost_usd=max_cost_usd,
                execution_mode=resolved_exec_mode,
                turn_delay_seconds=turn_delay_seconds,
                pause_after_round=pause_after_round,
                agent_models=resolved_models,
                sandbox_env=resolved_sandbox_env,
                sandbox_state=initial_sandbox_state,
                neutral_prompt=bool(neutral_prompt),
                token_budget_enabled=bool(token_budget_enabled),
                initial_token_budget=int(initial_token_budget),
                token_upkeep_per_round=int(token_upkeep_per_round),
                initial_agent_token_budgets=resolved_token_budgets,
            )
            exp_id = created["experiment"]["id"]
            now = utc_now_iso()
            exp_state = self.db.update_experiment(exp_id, status="running", started_at=now, next_agent_index=0)
            tempo_info = []
            if turn_delay_seconds > 0:
                tempo_info.append(f"{turn_delay_seconds:.1f}s delay/turn")
            if pause_after_round:
                tempo_info.append("auto-pause after each round")
            tempo_suffix = f" Pacing: {', '.join(tempo_info)}." if tempo_info else ""
            sandbox_tools = get_allowed_tools(resolved_sandbox_env)
            if resolved_sandbox_env == "web_research":
                sandbox_suffix = (
                    f" Web research (read-only allowlist, max {self.settings.web_research_max_requests} requests; "
                    f"{'simulated demo' if mode == 'demo' else 'live'}): {', '.join(sandbox_tools)}."
                )
            elif sandbox_tools:
                sandbox_suffix = f" Virtual environment: {resolved_sandbox_env} (simulated pseudo-tools: {', '.join(sandbox_tools)})."
            else:
                sandbox_suffix = ""
            model_desc = display_model if len(unique_models) == 1 else ", ".join(f"A{i+1}:{m}" for i, m in enumerate(resolved_models))
            mode_label = (
                "OFFLINE DEMO — free"
                if mode == "demo"
                else ("LOCAL LLM — $0.00" if mode == "local" else "LIVE — OpenRouter")
            )
            survival_suffix = ""
            if token_budget_enabled:
                if resolved_token_budgets:
                    budget_desc = ", ".join(f"A{i+1}:{b}" for i, b in enumerate(resolved_token_budgets))
                else:
                    budget_desc = str(int(initial_token_budget))
                survival_suffix = f" Token Survival: ON (start={budget_desc}, upkeep={int(token_upkeep_per_round)}/turn)."
            sys_msg = self.db.add_message(
                experiment_id=exp_id,
                round_num=0,
                sender="System",
                recipient=None,
                kind="system",
                content=(
                    f"Experiment started ({mode_label}). "
                    f"Agents: {agent_count}, Model(s): {model_desc}, Limits: {max_calls} calls / {max_duration_seconds}s / ${max_cost_usd:.2f}.{tempo_suffix}{sandbox_suffix}{survival_suffix}"
                ),
            )

            briefing_msgs: list[dict[str, Any]] = []
            if initial_agent_briefings:
                for idx, raw_brief in enumerate(initial_agent_briefings[:agent_count]):
                    clean_brief = str(raw_brief or "").strip()[:4000]
                    if not clean_brief:
                        continue
                    b_msg = self.db.add_message(
                        experiment_id=exp_id,
                        round_num=0,
                        sender="Human",
                        recipient=f"Agent-{idx + 1}",
                        kind="human",
                        content=clean_brief,
                        event_type="briefing",
                    )
                    briefing_msgs.append(b_msg)

            stop_event = asyncio.Event()
            resume_event = asyncio.Event()
            if not start_paused:
                resume_event.set()
            self._stop_event = stop_event
            self._active_exp_id = exp_id

            provider = self._build_provider(mode)
            guard = BudgetGuard(exp_state or created["experiment"], stop_event, time.monotonic())
            ctx = RunContext(
                experiment_id=exp_id,
                db=self.db,
                event_bus=self.event_bus,
                provider=provider,
                guard=guard,
                stop_event=stop_event,
                resume_event=resume_event,
                is_paused=bool(start_paused),
                pause_reason=(
                    "Started paused — ready for human messages, \"+1 Turn\", or \"Resume\"."
                    if start_paused
                    else None
                ),
                turn_delay_seconds=max(0.0, min(30.0, float(turn_delay_seconds))),
                pause_after_round=bool(pause_after_round),
                execution_mode=resolved_exec_mode,
                catalog=self.catalog,
                web_research_enabled=self.settings.web_research_enabled,
                web_research_max_requests=self.settings.web_research_max_requests,
            )
            self._active_ctx = ctx
            self._active_task = asyncio.create_task(self._run_task(ctx))

            full = self.enrich_full(self.db.get_experiment_full(exp_id))
            assert full is not None
            self.event_bus.publish(exp_id, "experiment", full["experiment"])
            self.event_bus.publish(exp_id, "message", sys_msg)
            for b_msg in briefing_msgs:
                self.event_bus.publish(exp_id, "message", b_msg)
            return full

    async def continue_experiment(
        self,
        exp_id: str,
        *,
        extra_calls: Optional[int] = None,
        extra_rounds: Optional[int] = None,
        extra_duration_seconds: int = 180,
        human_message: Optional[str] = None,
        recipient: Optional[str] = None,
    ) -> dict[str, Any]:
        async with self._lock:
            if self.get_active_experiment_id() is not None:
                raise RuntimeError("An experiment is already running. Please stop it first.")

            exp = self.db.get_experiment(exp_id)
            if not exp:
                raise KeyError("Experiment not found.")
            if exp["status"] == "running":
                raise RuntimeError("This experiment is already running.")

            if exp["mode"] == "live":
                if bool(exp.get("cost_missing")):
                    raise ValueError("Cannot continue: previous call omitted usage.cost.")
                if float(exp["total_cost_usd"]) >= float(exp["max_cost_usd"]):
                    raise ValueError(
                        f"Cannot continue: local cost limit reached (${exp['total_cost_usd']:.4f} / ${exp['max_cost_usd']:.2f})."
                    )

            agents = self.db.get_agents(exp_id)
            if exp.get("token_budget_enabled"):
                alive_agents = [a for a in agents if a.get("status") != "eliminated"]
                if len(alive_agents) < 2:
                    raise ValueError("Cannot continue: fewer than 2 surviving agents remain.")
                agent_count = len(alive_agents)
            else:
                agent_count = max(1, len(agents) if agents else int(exp.get("agent_count", 4) or 4))
            next_idx = int(exp.get("next_agent_index", 0) or 0) % agent_count
            remaining_hard = max(0, self.settings.max_calls_hard_limit - int(exp["calls_made"]))

            if extra_rounds is not None:
                if remaining_hard <= 0:
                    raise ValueError(
                        f"Hard limit ({self.settings.max_calls_hard_limit} calls) has already been reached."
                    )
                needed_for_current = (agent_count - next_idx) if next_idx > 0 else agent_count
                requested_calls = needed_for_current + max(0, int(extra_rounds) - 1) * agent_count
                computed_extra_calls = min(requested_calls, remaining_hard)
                truncated_note = (
                    f" (capped by hard limit of {self.settings.max_calls_hard_limit} calls)"
                    if computed_extra_calls < requested_calls
                    else ""
                )
            else:
                computed_extra_calls = int(extra_calls) if extra_calls is not None else 4
                truncated_note = ""

            new_max_calls = int(exp["calls_made"]) + int(computed_extra_calls)
            if new_max_calls > self.settings.max_calls_hard_limit:
                raise ValueError(
                    f"Hard limit ({self.settings.max_calls_hard_limit} calls) would be exceeded. At most {remaining_hard} call(s) remaining."
                )

            bounded_duration = min(max(10, int(extra_duration_seconds)), self.settings.max_duration_seconds_hard_limit)

            # Track previous human messages so only new ones trigger DemoProvider reaction
            existing_human_ids = [
                m["id"] for m in self.db.get_messages(exp_id) if m["kind"] == "human"
            ]
            prev_last_human = max(existing_human_ids) if existing_human_ids else 0
            last_seen_map = {a["name"]: prev_last_human for a in agents}

            if human_message and human_message.strip():
                self.post_human_message(exp_id, human_message.strip(), recipient)

            exp_state = self.db.update_experiment(
                exp_id,
                status="running",
                stop_reason=None,
                error_message=None,
                ended_at=None,
                max_calls=new_max_calls,
                max_duration_seconds=bounded_duration,
                active_agent=None,
            )
            self.db.set_all_agents_status(exp_id, "waiting")
            round_label = f" (+{int(extra_rounds)} round{'s' if int(extra_rounds) != 1 else ''})" if extra_rounds is not None else ""
            sys_msg = self.db.add_message(
                experiment_id=exp_id,
                round_num=int(exp.get("current_round", 0)),
                sender="System",
                recipient=None,
                kind="system",
                content=(
                    f"Experiment continued{round_label} (+{computed_extra_calls} calls{truncated_note}, "
                    f"new limit: {new_max_calls} calls / {bounded_duration}s)."
                ),
            )

            stop_event = asyncio.Event()
            resume_event = asyncio.Event()
            resume_event.set()
            self._stop_event = stop_event
            self._active_exp_id = exp_id

            provider = self._build_provider(exp["mode"])
            guard = BudgetGuard(exp_state or exp, stop_event, time.monotonic())
            ctx = RunContext(
                experiment_id=exp_id,
                db=self.db,
                event_bus=self.event_bus,
                provider=provider,
                guard=guard,
                stop_event=stop_event,
                resume_event=resume_event,
                turn_delay_seconds=float(exp.get("turn_delay_seconds", 0.0) or 0.0),
                pause_after_round=bool(exp.get("pause_after_round", False)),
                execution_mode=str(exp.get("execution_mode") or "sequential"),
                catalog=self.catalog,
                start_round=int(exp.get("current_round", 0)),
                start_agent_index=next_idx,
                last_seen_human_msg_id=last_seen_map,
                web_research_enabled=self.settings.web_research_enabled,
                web_research_max_requests=self.settings.web_research_max_requests,
            )
            self._active_ctx = ctx
            self._active_task = asyncio.create_task(self._run_task(ctx))

            full = self.enrich_full(self.db.get_experiment_full(exp_id))
            assert full is not None
            self.event_bus.publish(exp_id, "experiment", full["experiment"])
            self.event_bus.publish(exp_id, "message", sys_msg)
            for ag in full["agents"]:
                self.event_bus.publish(exp_id, "agent", ag)
            return full

    async def step_experiment(
        self,
        exp_id: str,
        mode: str = "turn",
        agent_name: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        exp = self.db.get_experiment(exp_id)
        if not exp:
            return None
        if self._active_exp_id != exp_id or self._active_ctx is None:
            raise ValueError("Single-step is only available for a running/paused experiment.")
        ctx = self._active_ctx
        if agent_name:
            all_agents = self.db.get_agents(exp_id)
            target_agent = next((a for a in all_agents if a["name"] == agent_name), None)
            if target_agent is None:
                raise ValueError(f"Unknown agent: {agent_name}")
            if target_agent.get("status") == "eliminated":
                raise ValueError(f"{agent_name} has been eliminated (0 tokens remaining).")
            ctx.next_forced_agent = agent_name
        else:
            ctx.next_forced_agent = None
        if mode == "round":
            ctx.pause_after_turns = None
            ctx.pause_at_round_end = True
        else:
            ctx.pause_after_turns = 1
            ctx.pause_at_round_end = False
        ctx.is_paused = False
        ctx.pause_reason = None
        ctx.resume_event.set()
        enriched = self.enrich_experiment(exp)
        self.event_bus.publish(exp_id, "experiment", enriched)
        return self.enrich_full(self.db.get_experiment_full(exp_id))

    async def _run_task(self, ctx: RunContext) -> None:
        exp_id = ctx.experiment_id
        strategy: ExecutionStrategy = SequentialStrategy()
        final_status = "error"
        stop_reason: Optional[str] = "unexpected_error"
        error_message: Optional[str] = None
        try:
            final_status, stop_reason, error_message = await strategy.run(ctx)
        except asyncio.CancelledError:
            final_status = "stopped"
            stop_reason = "user_stopped"
            error_message = None
        except Exception as exc:
            final_status = "error"
            stop_reason = "unexpected_error"
            error_message = f"Unerwarteter Fehler: {exc.__class__.__name__}: {exc}"
        finally:
            now = utc_now_iso()
            pre_exp = self.db.get_experiment(exp_id)
            calls_made_now = int((pre_exp or {}).get("calls_made") or 0)
            auto_analysis: Optional[dict[str, Any]] = None
            if pre_exp and calls_made_now > 0:
                try:
                    self.db.update_experiment(exp_id, active_agent=None)
                    allow_live = (
                        bool(self.settings.auto_ai_analysis)
                        and pre_exp.get("mode") == "live"
                        and bool(self.settings.live_mode_allowed)
                        and final_status == "completed"
                        and not bool(pre_exp.get("cost_missing"))
                        and float(pre_exp.get("total_cost_usd") or 0.0) < float(pre_exp.get("max_cost_usd") or 0.0)
                    )
                    snap_for_eval = self.enrich_full(self.db.get_experiment_full(exp_id))
                    if snap_for_eval:
                        snap_for_eval["experiment"]["status"] = final_status
                        snap_for_eval["experiment"]["stop_reason"] = stop_reason
                        snap_for_eval["experiment"]["error_message"] = error_message
                        snap_for_eval["experiment"]["ended_at"] = now
                        eval_lang = _detect_prompt_language(
                            str(snap_for_eval["experiment"].get("title") or ""),
                            str(snap_for_eval["experiment"].get("prompt") or ""),
                        )
                        eval_report = build_experiment_report(snap_for_eval, lang=eval_lang)
                        eval_calls: list[dict[str, Any]] = []
                        auto_analysis = await generate_experiment_analysis(
                            full=snap_for_eval,
                            report=eval_report,
                            settings=self.settings,
                            language=eval_lang,
                            allow_live_llm=allow_live,
                            call_sink=eval_calls,
                        )
                        if eval_calls:
                            self._record_evaluator_calls(exp_id, eval_calls)
                        self.db.update_experiment(
                            exp_id,
                            ai_report_json=json.dumps(auto_analysis, ensure_ascii=False),
                        )
                except Exception:
                    auto_analysis = None

            exp_state = self.db.update_experiment(
                exp_id,
                status=final_status,
                stop_reason=stop_reason,
                error_message=error_message,
                active_agent=None,
                ended_at=now,
            )
            agent_final_status = "error" if final_status == "error" else ("stopped" if final_status == "stopped" else "completed")
            self.db.set_all_agents_status(exp_id, agent_final_status)
            agents = self.db.get_agents(exp_id)
            for agent in agents:
                self.event_bus.publish(exp_id, "agent", agent)

            summary = error_message or STOP_REASON_MESSAGES.get(stop_reason or "", f"Beendet ({stop_reason}).")
            sys_msg = self.db.add_message(
                experiment_id=exp_id,
                round_num=int((exp_state or {}).get("current_round", 0)),
                sender="System",
                recipient=None,
                kind="system",
                content=summary,
            )
            if self._active_exp_id == exp_id:
                self._active_exp_id = None
                self._stop_event = None
                self._active_ctx = None
            if exp_state:
                self.event_bus.publish(exp_id, "experiment", self.enrich_experiment(exp_state, agents=agents))
            self.event_bus.publish(exp_id, "message", sys_msg)
            if auto_analysis is not None:
                self.event_bus.publish(
                    exp_id,
                    "report_ready",
                    {"experiment_id": exp_id, "ai_analysis": auto_analysis},
                )
            self.event_bus.publish(exp_id, "done", {"status": final_status, "stop_reason": stop_reason})

    def _record_evaluator_calls(self, exp_id: str, call_records: list[dict[str, Any]]) -> None:
        """Persist evaluator model calls into model_calls and roll tokens/cost into experiment totals."""
        exp_state = self.db.get_experiment(exp_id)
        if not exp_state or not call_records:
            return
        cur_round = int(exp_state.get("current_round") or 0)
        add_prompt = 0
        add_completion = 0
        add_total = 0
        add_cost = 0.0
        saw_missing_cost = False
        for rec in call_records:
            pt = int(rec.get("prompt_tokens") or 0)
            ct = int(rec.get("completion_tokens") or 0)
            tt = int(rec.get("total_tokens") or (pt + ct))
            rc = rec.get("reported_cost_usd")
            st = str(rec.get("status") or "ok")
            if st == "missing_cost":
                saw_missing_cost = True
            call_row = self.db.log_model_call(
                experiment_id=exp_id,
                agent_name="Evaluator",
                round_num=cur_round,
                provider=str(rec.get("provider") or "openrouter"),
                model=str(rec.get("model") or ""),
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                reported_cost_usd=rc,
                latency_ms=int(rec.get("latency_ms") or 0),
                status=st,
                error_message=rec.get("error_message"),
            )
            self.event_bus.publish(exp_id, "call", call_row)
            add_prompt += pt
            add_completion += ct
            add_total += tt
            if rc is not None:
                add_cost += float(rc)
        updated = self.db.update_experiment(
            exp_id,
            prompt_tokens=int(exp_state.get("prompt_tokens") or 0) + add_prompt,
            completion_tokens=int(exp_state.get("completion_tokens") or 0) + add_completion,
            total_tokens=int(exp_state.get("total_tokens") or 0) + add_total,
            total_cost_usd=round(float(exp_state.get("total_cost_usd") or 0.0) + add_cost, 8),
            cost_missing=bool(exp_state.get("cost_missing")) or saw_missing_cost,
        )
        if updated:
            self.event_bus.publish(exp_id, "experiment", self.enrich_experiment(updated))

    async def run_experiment_analysis(
        self,
        exp_id: str,
        *,
        language: str = "en",
        model_override: Optional[str] = None,
        allow_live_llm: bool = True,
    ) -> dict[str, Any]:
        full = self.enrich_full(self.db.get_experiment_full(exp_id))
        if not full:
            raise KeyError("Experiment nicht gefunden.")
        exp = full["experiment"]
        effective_allow_live = bool(
            allow_live_llm
            and exp.get("mode") == "live"
            and bool(self.settings.live_mode_allowed)
            and not bool(exp.get("cost_missing"))
            and float(exp.get("total_cost_usd") or 0.0) < float(exp.get("max_cost_usd") or 0.0)
        )
        report = build_experiment_report(full)
        eval_calls: list[dict[str, Any]] = []
        analysis = await generate_experiment_analysis(
            full=full,
            report=report,
            settings=self.settings,
            language=language,
            model_override=model_override,
            allow_live_llm=effective_allow_live,
            call_sink=eval_calls,
        )
        if eval_calls:
            self._record_evaluator_calls(exp_id, eval_calls)
        self.db.update_experiment(
            exp_id,
            ai_report_json=json.dumps(analysis, ensure_ascii=False),
        )
        self.event_bus.publish(
            exp_id,
            "report_ready",
            {"experiment_id": exp_id, "ai_analysis": analysis},
        )
        return analysis

    async def pause_experiment(self, exp_id: str) -> Optional[dict[str, Any]]:
        exp = self.db.get_experiment(exp_id)
        if not exp:
            return None
        if self._active_exp_id == exp_id and self._active_ctx is not None:
            ctx = self._active_ctx
            if not ctx.is_paused:
                ctx.resume_event.clear()
                ctx.is_paused = True
                ctx.pause_after_turns = None
                ctx.pause_at_round_end = False
                ctx.pause_reason = (
                    "Paused — read calmly, send a human message, "
                    "or use \"+1 Turn\", \"+1 Round\", or \"Resume\"."
                )
                enriched = self.enrich_experiment(exp)
                sys_msg = self.db.add_message(
                    experiment_id=exp_id,
                    round_num=int(exp.get("current_round", 0)),
                    sender="System",
                    recipient=None,
                    kind="system",
                    content="Experiment paused. You can read, step turn-by-turn, or intervene as Human.",
                )
                self.event_bus.publish(exp_id, "experiment", enriched)
                self.event_bus.publish(exp_id, "message", sys_msg)
        return self.enrich_full(self.db.get_experiment_full(exp_id))

    async def resume_experiment(self, exp_id: str) -> Optional[dict[str, Any]]:
        exp = self.db.get_experiment(exp_id)
        if not exp:
            return None
        if self._active_exp_id == exp_id and self._active_ctx is not None:
            ctx = self._active_ctx
            if ctx.is_paused:
                ctx.is_paused = False
                ctx.pause_reason = None
                ctx.pause_after_turns = None
                ctx.pause_at_round_end = False
                ctx.resume_event.set()
                enriched = self.enrich_experiment(exp)
                sys_msg = self.db.add_message(
                    experiment_id=exp_id,
                    round_num=int(exp.get("current_round", 0)),
                    sender="System",
                    recipient=None,
                    kind="system",
                    content="Experiment resumed.",
                )
                self.event_bus.publish(exp_id, "experiment", enriched)
                self.event_bus.publish(exp_id, "message", sys_msg)
        return self.enrich_full(self.db.get_experiment_full(exp_id))

    async def stop_experiment(self, exp_id: str) -> Optional[dict[str, Any]]:
        exp = self.db.get_experiment(exp_id)
        if not exp:
            return None
        if self._active_exp_id == exp_id and self._stop_event is not None:
            if self._active_ctx is not None:
                self._active_ctx.is_paused = False
                self._active_ctx.pause_reason = None
                self._active_ctx.pause_after_turns = None
                self._active_ctx.pause_at_round_end = False
                self._active_ctx.resume_event.set()
            self._stop_event.set()
            if self._active_task and not self._active_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(self._active_task), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
        elif exp["status"] == "running":
            exp = self.db.update_experiment(
                exp_id,
                status="stopped",
                stop_reason="user_stopped",
                active_agent=None,
                ended_at=utc_now_iso(),
            )
            self.db.set_all_agents_status(exp_id, "stopped")
        return self.enrich_full(self.db.get_experiment_full(exp_id))

    def post_human_message(self, exp_id: str, content: str, recipient: Optional[str]) -> dict[str, Any]:
        exp = self.db.get_experiment(exp_id)
        if not exp:
            raise KeyError("Experiment not found.")
        clean_recipient = recipient.strip() if recipient and recipient.strip() else None
        if clean_recipient and clean_recipient.lower() in {"alle", "all", "board"}:
            clean_recipient = None
        if clean_recipient:
            valid_names = {a["name"] for a in self.db.get_agents(exp_id)}
            if clean_recipient not in valid_names:
                raise ValueError(f"Unknown recipient: {clean_recipient}")

        msg = self.db.add_message(
            experiment_id=exp_id,
            round_num=int(exp.get("current_round", 0)),
            sender="Human",
            recipient=clean_recipient,
            kind="human",
            content=content.strip(),
        )
        self.event_bus.publish(exp_id, "message", msg)
        return msg
