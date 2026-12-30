from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import Any, Optional

from app.db import utc_now_iso
from app.orchestration.budget import RunContext, _sleep_between_turns, _wait_if_paused
from app.orchestration.context import build_agent_messages
from app.orchestration.parser import parse_agent_output
from app.providers.base import ProviderError
from app.sandbox import (
    deserialize_sandbox_state,
    execute_pseudo_tool,
    get_allowed_tools,
    serialize_sandbox_state,
)
from app.web_research import execute_web_research_tool


def _enrich_runtime_exp(exp_state: dict[str, Any], ctx: RunContext, agents: list[dict[str, Any]]) -> dict[str, Any]:
    out = dict(exp_state)
    out["is_paused"] = bool(ctx.is_paused)
    out["pause_reason"] = ctx.pause_reason
    total = len(agents)
    if out.get("token_budget_enabled") and agents:
        active_pool = [a for a in agents if a.get("status") != "eliminated"]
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
        out["next_agent"] = agents[next_idx]["name"]
        done = next_idx
        if next_idx == 0 and int(out.get("calls_made", 0) or 0) > 0 and out.get("status") != "running":
            done = total
        out["round_progress"] = {"done": done, "total": total}
    else:
        out["alive_agent_count"] = 0
        out["next_agent"] = None
        out["round_progress"] = {"done": 0, "total": 0}
    return out


class ExecutionStrategy(ABC):
    """Interface for agent scheduling strategies."""

    name: str = "abstract"

    @abstractmethod
    async def run(self, ctx: RunContext) -> tuple[str, Optional[str], Optional[str]]:
        """Execute experiment and return (final_status, stop_reason, error_message)."""


class SequentialStrategy(ExecutionStrategy):
    """Activates agents according to ctx.execution_mode (sequential, rotating, random, simultaneous, manual)."""

    name: str = "sequential"

    async def _commit_turn_outputs(
        self,
        *,
        ctx: RunContext,
        exp_id: str,
        round_num: int,
        agent_name: str,
        parsed: Any,
        cur_sandbox_env: str,
        exp_state: dict[str, Any],
        all_agents: list[dict[str, Any]],
        turn_spent: int = 0,
    ) -> tuple[bool, bool, bool, dict[str, Any]]:
        """Persist & publish one turn's board/DM/transfer/tool/doc/pass outputs. Returns (doc_changed, tool_used, economy_event, exp_state)."""
        doc_changed = False
        tool_used = False
        economy_event = False
        token_budget_enabled = bool(exp_state.get("token_budget_enabled", False))

        has_any_action = bool(
            parsed.board_message
            or parsed.direct_messages
            or parsed.document_updates
            or parsed.tool_calls
            or getattr(parsed, "token_transfers", None)
        )
        if getattr(parsed, "pass_turn", False) and not has_any_action:
            pass_msg = ctx.db.add_message(
                experiment_id=exp_id,
                round_num=round_num,
                sender="System",
                recipient=agent_name,
                kind="system",
                content=f"{agent_name} passed turn in Round {round_num}.",
                event_type="pass_turn",
            )
            ctx.event_bus.publish(exp_id, "message", pass_msg)
            if token_budget_enabled:
                agents_now = ctx.db.get_agents(exp_id)
                agent_now = next((a for a in agents_now if a["name"] == agent_name), None)
                if (
                    agent_now
                    and agent_now.get("token_balance") is not None
                    and int(agent_now["token_balance"]) <= 0
                    and agent_now.get("status") != "eliminated"
                ):
                    elim_agent = ctx.db.update_agent(
                        exp_id,
                        agent_name,
                        status="eliminated",
                        status_note=f"Eliminated in Round {round_num} (0 tokens)",
                        eliminated_round=round_num,
                    )
                    if elim_agent:
                        ctx.event_bus.publish(exp_id, "agent", elim_agent)
                    elim_msg = ctx.db.add_message(
                        experiment_id=exp_id,
                        round_num=round_num,
                        sender="System",
                        recipient=agent_name,
                        kind="system",
                        content=f"{agent_name} ran out of tokens (spent {turn_spent} in Round {round_num}) and was eliminated.",
                        event_type="agent_eliminated",
                    )
                    ctx.event_bus.publish(exp_id, "message", elim_msg)
                    economy_event = True
                    latest_agents = ctx.db.get_agents(exp_id)
                    ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(exp_state, ctx, latest_agents))
            return doc_changed, tool_used, economy_event, exp_state

        if parsed.board_message:
            msg = ctx.db.add_message(
                experiment_id=exp_id,
                round_num=round_num,
                sender=agent_name,
                recipient=None,
                kind="board",
                content=parsed.board_message,
            )
            ctx.event_bus.publish(exp_id, "message", msg)
        for dm in parsed.direct_messages:
            msg = ctx.db.add_message(
                experiment_id=exp_id,
                round_num=round_num,
                sender=agent_name,
                recipient=dm.to,
                kind="direct",
                content=dm.content,
            )
            ctx.event_bus.publish(exp_id, "message", msg)

        if cur_sandbox_env != "none" and parsed.tool_calls:
            cur_state_obj = deserialize_sandbox_state(
                str((ctx.db.get_experiment(exp_id) or {}).get("sandbox_state") or ""),
                cur_sandbox_env,
            )
            for tc in parsed.tool_calls:
                if cur_sandbox_env == "web_research":
                    out_text, cur_state_obj = await execute_web_research_tool(
                        state=cur_state_obj,
                        tool=tc.tool,
                        arg=tc.arg,
                        is_demo=(exp_state.get("mode") == "demo"),
                        live_enabled=ctx.web_research_enabled,
                        max_requests=ctx.web_research_max_requests,
                    )
                    tool_prefix = "WEB-TOOL"
                else:
                    out_text, cur_state_obj = execute_pseudo_tool(
                        cur_sandbox_env,
                        cur_state_obj,
                        tc.tool,
                        tc.arg,
                        agent_name=agent_name,
                    )
                    tool_prefix = "PSEUDO-TOOL"
                tool_used = True
                tool_msg = ctx.db.add_message(
                    experiment_id=exp_id,
                    round_num=round_num,
                    sender="Tool",
                    recipient=agent_name,
                    kind="system",
                    content=f"[{tool_prefix} · {tc.tool}] {tc.arg}\n{out_text}",
                    event_type="tool_call",
                )
                ctx.event_bus.publish(exp_id, "message", tool_msg)
            updated_exp = ctx.db.update_experiment(
                exp_id,
                sandbox_state=serialize_sandbox_state(cur_state_obj),
            )
            if updated_exp:
                exp_state = updated_exp
                ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(updated_exp, ctx, all_agents))

        if parsed.document_updates:
            any_doc_event = False
            for doc_upd in parsed.document_updates:
                if doc_upd.mode == "delete":
                    deleted_sec = ctx.db.delete_document_section(exp_id, doc_upd.section_key, round_num=round_num)
                    if deleted_sec:
                        doc_changed = True
                        any_doc_event = True
                        sys_doc_msg = ctx.db.add_message(
                            experiment_id=exp_id,
                            round_num=round_num,
                            sender="System",
                            recipient=agent_name,
                            kind="system",
                            content=f"{agent_name} removed section \"{deleted_sec['title']}\" from the shared document.",
                            event_type="doc_delete",
                        )
                        ctx.event_bus.publish(exp_id, "message", sys_doc_msg)
                    continue

                saved_sec = ctx.db.upsert_document_section(
                    experiment_id=exp_id,
                    section_key=doc_upd.section_key,
                    title=doc_upd.title,
                    content=doc_upd.content,
                    author=agent_name,
                    order_index=doc_upd.order_index,
                    mode=doc_upd.mode,
                    find=doc_upd.find,
                    replace_with=doc_upd.replace_with,
                    round_num=round_num,
                )
                if saved_sec.get("unchanged"):
                    continue
                if saved_sec.get("patch_not_found"):
                    sys_doc_msg = ctx.db.add_message(
                        experiment_id=exp_id,
                        round_num=round_num,
                        sender="System",
                        recipient=None,
                        kind="system",
                        content=f"{agent_name}: Patch for \"{saved_sec['title']}\" did not match target text (section unchanged).",
                    )
                    ctx.event_bus.publish(exp_id, "message", sys_doc_msg)
                    continue

                doc_changed = True
                any_doc_event = True
                word_count = len(saved_sec["content"].split())
                if doc_upd.mode == "patch" and saved_sec["version"] > 1:
                    action_label = "patched"
                elif doc_upd.mode == "append" and saved_sec["version"] > 1:
                    action_label = "appended"
                else:
                    action_label = "saved"
                sys_doc_msg = ctx.db.add_message(
                    experiment_id=exp_id,
                    round_num=round_num,
                    sender="System",
                    recipient=agent_name,
                    kind="system",
                    content=(
                        f"{agent_name} {action_label} section \"{saved_sec['title']}\" "
                        f"(v{saved_sec['version']}, {word_count} words) in the shared document."
                    ),
                    event_type="doc_update",
                )
                ctx.event_bus.publish(exp_id, "message", sys_doc_msg)
            if any_doc_event:
                ctx.event_bus.publish(
                    exp_id,
                    "document",
                    {"sections": ctx.db.get_document_sections(exp_id)},
                )

        if token_budget_enabled:
            for tf in (getattr(parsed, "token_transfers", None) or []):
                ok, reason, u_sender, u_rec = ctx.db.transfer_agent_tokens(exp_id, agent_name, tf.to, tf.amount)
                if ok and u_sender and u_rec:
                    economy_event = True
                    ctx.event_bus.publish(exp_id, "agent", u_sender)
                    ctx.event_bus.publish(exp_id, "agent", u_rec)
                    reason_part = f" ({tf.reason})" if tf.reason else ""
                    tf_msg = ctx.db.add_message(
                        experiment_id=exp_id,
                        round_num=round_num,
                        sender=agent_name,
                        recipient=tf.to,
                        kind="system",
                        content=(
                            f"{agent_name} transferred {tf.amount} tokens → {tf.to}{reason_part} "
                            f"[Balances: {agent_name}={u_sender['token_balance']}, {tf.to}={u_rec['token_balance']}]"
                        ),
                        event_type="token_transfer",
                    )
                    ctx.event_bus.publish(exp_id, "message", tf_msg)
                else:
                    fail_msg = ctx.db.add_message(
                        experiment_id=exp_id,
                        round_num=round_num,
                        sender="System",
                        recipient=agent_name,
                        kind="system",
                        content=f"Transfer rejected: {agent_name} → {tf.to} ({tf.amount} tok) — {reason}",
                        event_type="token_transfer_failed",
                    )
                    ctx.event_bus.publish(exp_id, "message", fail_msg)

            agents_now = ctx.db.get_agents(exp_id)
            agent_now = next((a for a in agents_now if a["name"] == agent_name), None)
            if (
                agent_now
                and agent_now.get("token_balance") is not None
                and int(agent_now["token_balance"]) <= 0
                and agent_now.get("status") != "eliminated"
            ):
                elim_agent = ctx.db.update_agent(
                    exp_id,
                    agent_name,
                    status="eliminated",
                    status_note=f"Eliminated in Round {round_num} (0 tokens)",
                    eliminated_round=round_num,
                )
                if elim_agent:
                    ctx.event_bus.publish(exp_id, "agent", elim_agent)
                elim_msg = ctx.db.add_message(
                    experiment_id=exp_id,
                    round_num=round_num,
                    sender="System",
                    recipient=agent_name,
                    kind="system",
                    content=f"{agent_name} ran out of tokens (spent {turn_spent} in Round {round_num}) and was eliminated.",
                    event_type="agent_eliminated",
                )
                ctx.event_bus.publish(exp_id, "message", elim_msg)
                economy_event = True
                latest_agents = ctx.db.get_agents(exp_id)
                ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(exp_state, ctx, latest_agents))

        return doc_changed, tool_used, economy_event, exp_state

    async def _flush_simultaneous_buffer(
        self,
        *,
        ctx: RunContext,
        exp_id: str,
        round_num: int,
        buffered: list[dict[str, Any]],
        all_agents: list[dict[str, Any]],
        exp_state: dict[str, Any],
    ) -> tuple[bool, bool, bool, dict[str, Any]]:
        if not buffered:
            return False, False, False, exp_state
        any_doc = False
        any_tool = False
        any_economy = False
        for item in buffered:
            dc, tu, ec, exp_state = await self._commit_turn_outputs(
                ctx=ctx,
                exp_id=exp_id,
                round_num=round_num,
                agent_name=item["agent_name"],
                parsed=item["parsed"],
                cur_sandbox_env=item["cur_sandbox_env"],
                exp_state=exp_state,
                all_agents=all_agents,
                turn_spent=int(item.get("turn_spent", 0)),
            )
            any_doc = any_doc or dc
            any_tool = any_tool or tu
            any_economy = any_economy or ec
        sim_msg = ctx.db.add_message(
            experiment_id=exp_id,
            round_num=round_num,
            sender="System",
            recipient=None,
            kind="system",
            content=f"Round {round_num} (Simultaneous): {len(buffered)} concurrent decisions published.",
            event_type="simultaneous_flush",
        )
        ctx.event_bus.publish(exp_id, "message", sim_msg)
        return any_doc, any_tool, any_economy, exp_state

    async def run(self, ctx: RunContext) -> tuple[str, Optional[str], Optional[str]]:
        exp_id = ctx.experiment_id
        round_num = int(ctx.start_round or 0)
        pending_start_idx = max(0, int(ctx.start_agent_index or 0))
        rounds_without_doc_change = 0
        final_status = "completed"
        stop_reason: Optional[str] = None
        error_message: Optional[str] = None
        exec_mode = str(ctx.execution_mode or "sequential")
        is_simultaneous = exec_mode == "simultaneous"
        token_budget_enabled = bool((ctx.db.get_experiment(exp_id) or {}).get("token_budget_enabled", False))

        while True:
            agents = ctx.db.get_agents(exp_id)
            if not agents:
                return "error", "no_agents", "Keine Agenten im Experiment vorhanden."

            round_pool = [a for a in agents if a.get("status") != "eliminated"] if token_budget_enabled else agents
            if token_budget_enabled:
                if len(round_pool) == 0:
                    return "completed", "all_agents_eliminated", None
                if len(round_pool) == 1:
                    return "completed", "last_agent_standing", None

            if round_num > 0 and 0 < pending_start_idx < len(round_pool):
                # Resume mid-round at the exact agent index that was next
                start_idx = pending_start_idx
            else:
                round_num += 1
                start_idx = 0
            pending_start_idx = 0

            # Compute turn order for this round
            if exec_mode == "rotating":
                shift = (round_num - 1) % len(round_pool)
                ordered_agents = round_pool[shift:] + round_pool[:shift]
            elif exec_mode == "random":
                ordered_agents = random.sample(round_pool, len(round_pool))
            else:
                ordered_agents = list(round_pool)

            if start_idx == 0 and exec_mode in {"rotating", "random"} and round_num >= 1:
                mode_label = "Rotating" if exec_mode == "rotating" else "Random"
                order_names = " → ".join(a["name"] for a in ordered_agents)
                order_msg = ctx.db.add_message(
                    experiment_id=exp_id,
                    round_num=round_num,
                    sender="System",
                    recipient=None,
                    kind="system",
                    content=f"Round {round_num} · Order ({mode_label}): {order_names}",
                )
                ctx.event_bus.publish(exp_id, "message", order_msg)

            exp_state = ctx.db.update_experiment(exp_id, current_round=round_num, next_agent_index=start_idx)
            if not exp_state:
                return "error", "not_found", "Experiment wurde nicht gefunden."
            ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(exp_state, ctx, agents))

            # Freeze round-start state for simultaneous mode
            frozen_messages = list(ctx.db.get_messages(exp_id)) if is_simultaneous else []
            frozen_docs = list(ctx.db.get_document_sections(exp_id)) if is_simultaneous else []
            frozen_agents = list(agents) if is_simultaneous else []
            buffered_outputs: list[dict[str, Any]] = []

            round_wants_continue = False
            doc_changed_in_round = False
            human_msg_in_round = False
            tool_used_in_round = False
            economy_event_in_round = False

            agent_index = start_idx
            while agent_index < len(ordered_agents):
                if await _wait_if_paused(ctx):
                    return "stopped", "user_stopped", None

                # Support manually choosing which agent goes next by reordering the remaining round queue
                if ctx.next_forced_agent:
                    forced_name = ctx.next_forced_agent
                    ctx.next_forced_agent = None
                    forced_db = next((a for a in ctx.db.get_agents(exp_id) if a["name"] == forced_name), None)
                    if forced_db is not None and forced_db.get("status") != "eliminated":
                        rem_idx = next(
                            (i for i in range(agent_index, len(ordered_agents)) if ordered_agents[i]["name"] == forced_name),
                            None,
                        )
                        if rem_idx is not None:
                            if rem_idx != agent_index:
                                chosen = ordered_agents.pop(rem_idx)
                                ordered_agents.insert(agent_index, chosen)
                        else:
                            ordered_agents.insert(agent_index, forced_db)

                agent_snapshot = ordered_agents[agent_index]

                exp_state = ctx.db.get_experiment(exp_id)
                if not exp_state:
                    return "error", "not_found", "Experiment wurde nicht gefunden."

                reason = ctx.guard.check_before_call(exp_state)
                if reason is not None:
                    if is_simultaneous and buffered_outputs and reason != "user_stopped":
                        await self._flush_simultaneous_buffer(
                            ctx=ctx,
                            exp_id=exp_id,
                            round_num=round_num,
                            buffered=buffered_outputs,
                            all_agents=ctx.db.get_agents(exp_id),
                            exp_state=exp_state,
                        )
                    stop_reason = reason
                    final_status = "stopped" if reason == "user_stopped" else "completed"
                    if reason == "missing_cost_report":
                        final_status = "error"
                        error_message = "Missing or invalid cost report from provider — stopped for safety."
                    elif reason == "cost_limit_reached":
                        final_status = "stopped"
                        error_message = f"Local cost limit reached (${exp_state['total_cost_usd']:.4f} / ${exp_state['max_cost_usd']:.4f})."
                    return final_status, stop_reason, error_message

                agent_name = agent_snapshot["name"]
                all_agents = ctx.db.get_agents(exp_id)
                current_agent = next(a for a in all_agents if a["name"] == agent_name)
                if token_budget_enabled and current_agent.get("status") == "eliminated":
                    agent_index += 1
                    continue
                peer_names = [a["name"] for a in all_agents if a["name"] != agent_name]
                living_peer_names = [
                    a["name"]
                    for a in all_agents
                    if a["name"] != agent_name and (not token_budget_enabled or a.get("status") != "eliminated")
                ]
                pre_turn_balances = (
                    {a["name"]: a.get("token_balance") for a in all_agents}
                    if token_budget_enabled
                    else None
                )
                next_idx = (agent_index + 1) % len(ordered_agents)

                # Mark agent active
                updated_agent = ctx.db.update_agent(
                    exp_id,
                    agent_name,
                    status="thinking",
                    status_note=f"Thinking in Round {round_num}…",
                    last_active_at=utc_now_iso(),
                )
                exp_state = ctx.db.update_experiment(exp_id, active_agent=agent_name, next_agent_index=agent_index)
                if updated_agent:
                    ctx.event_bus.publish(exp_id, "agent", updated_agent)
                if exp_state:
                    ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(exp_state, ctx, all_agents))

                source_messages = frozen_messages if is_simultaneous else ctx.db.get_messages(exp_id)
                source_agents = frozen_agents if is_simultaneous else all_agents
                visible_messages = [
                    m
                    for m in source_messages
                    if m["kind"] in {"board", "system"}
                    or (m["kind"] == "human" and (m.get("recipient") is None or m.get("recipient") == agent_name))
                    or (m["kind"] == "direct" and (m["sender"] == agent_name or m["recipient"] == agent_name))
                ]

                human_msgs = [
                    m
                    for m in visible_messages
                    if m["kind"] == "human" and (m.get("recipient") is None or m.get("recipient") == agent_name)
                ]
                latest_human_text: Optional[str] = None
                if human_msgs:
                    last_h = human_msgs[-1]
                    if last_h["id"] > ctx.last_seen_human_msg_id.get(agent_name, 0):
                        latest_human_text = last_h["content"]
                        ctx.last_seen_human_msg_id[agent_name] = last_h["id"]
                        human_msg_in_round = True

                doc_sections = frozen_docs if is_simultaneous else ctx.db.get_document_sections(exp_id)
                prompt_messages = build_agent_messages(
                    experiment=exp_state or {},
                    agent=current_agent,
                    all_agents=source_agents,
                    visible_messages=visible_messages,
                    round_num=round_num,
                    document_sections=doc_sections,
                )

                agent_model = (current_agent.get("model") or "").strip() or (
                    exp_state["model"] if exp_state else "deepseek/deepseek-v4.1-flash-1214"
                )
                reasoning_mandatory = (
                    bool(ctx.catalog.get_model_info(agent_model).get("reasoning_mandatory", False))
                    if ctx.catalog is not None
                    else False
                )

                timeout_s = max(2.0, min(60.0, ctx.guard.remaining_seconds()))
                cur_sandbox_env = str((exp_state or {}).get("sandbox_env") or "none")
                cur_allowed_tools = set(get_allowed_tools(cur_sandbox_env))
                call_max_tokens = int(exp_state["max_output_tokens"]) if exp_state else 600
                if token_budget_enabled and current_agent.get("token_balance") is not None:
                    call_max_tokens = max(32, min(call_max_tokens, max(400, int(current_agent["token_balance"]))))
                provider_context = {
                    "agent_name": agent_name,
                    "agent_index": agent_index,
                    "round_num": round_num,
                    "peer_names": living_peer_names if token_budget_enabled else peer_names,
                    "title": exp_state["title"] if exp_state else "",
                    "prompt": exp_state["prompt"] if exp_state else "",
                    "latest_human_message": latest_human_text,
                    "stop_event": ctx.stop_event,
                    "reasoning_mandatory": reasoning_mandatory,
                    "sandbox_env": cur_sandbox_env,
                    "token_budget_enabled": token_budget_enabled,
                    "agent_token_balance": current_agent.get("token_balance"),
                    "token_upkeep_per_round": int((exp_state or {}).get("token_upkeep_per_round") or 0),
                    "all_agents": source_agents,
                }

                try:
                    result = await ctx.provider.generate(
                        messages=prompt_messages,
                        model=agent_model,
                        max_output_tokens=call_max_tokens,
                        timeout_seconds=timeout_s,
                        context=provider_context,
                    )
                except ProviderError as exc:
                    err_text = str(exc)
                    exp_state = ctx.db.get_experiment(exp_id) or {}
                    calls_made = int(exp_state.get("calls_made", 0)) + 1
                    err_prompt_tokens = int(getattr(exc, "prompt_tokens", 0) or 0)
                    err_completion_tokens = int(getattr(exc, "completion_tokens", 0) or 0)
                    err_total_tokens = int(getattr(exc, "total_tokens", 0) or (err_prompt_tokens + err_completion_tokens))
                    err_cost = getattr(exc, "reported_cost_usd", None)
                    err_latency = int(getattr(exc, "latency_ms", 0) or 0)
                    added_err_cost = float(err_cost or 0.0)
                    call_row = ctx.db.log_model_call(
                        experiment_id=exp_id,
                        agent_name=agent_name,
                        round_num=round_num,
                        provider=exp_state.get("provider", "openrouter"),
                        model=agent_model,
                        prompt_tokens=err_prompt_tokens,
                        completion_tokens=err_completion_tokens,
                        total_tokens=err_total_tokens,
                        reported_cost_usd=err_cost,
                        latency_ms=err_latency,
                        status="error",
                        error_message=err_text,
                    )
                    ctx.event_bus.publish(exp_id, "call", call_row)
                    updated_agent = ctx.db.update_agent(
                        exp_id,
                        agent_name,
                        status="error",
                        status_note=err_text[:150],
                        prompt_tokens=int(current_agent.get("prompt_tokens", 0)) + err_prompt_tokens,
                        completion_tokens=int(current_agent.get("completion_tokens", 0)) + err_completion_tokens,
                        total_cost_usd=round(float(current_agent.get("total_cost_usd", 0.0)) + added_err_cost, 8),
                        last_active_at=utc_now_iso(),
                    )
                    if updated_agent:
                        ctx.event_bus.publish(exp_id, "agent", updated_agent)
                    exp_state = ctx.db.update_experiment(
                        exp_id,
                        calls_made=calls_made,
                        prompt_tokens=int(exp_state.get("prompt_tokens", 0)) + err_prompt_tokens,
                        completion_tokens=int(exp_state.get("completion_tokens", 0)) + err_completion_tokens,
                        total_tokens=int(exp_state.get("total_tokens", 0)) + err_total_tokens,
                        total_cost_usd=round(float(exp_state.get("total_cost_usd", 0.0)) + added_err_cost, 8),
                        active_agent=None,
                        next_agent_index=agent_index,
                    )
                    if is_simultaneous and buffered_outputs:
                        await self._flush_simultaneous_buffer(
                            ctx=ctx,
                            exp_id=exp_id,
                            round_num=round_num,
                            buffered=buffered_outputs,
                            all_agents=all_agents,
                            exp_state=exp_state or {},
                        )
                    if exp_state:
                        ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(exp_state, ctx, all_agents))
                    return "error", "provider_error", err_text

                # Persist usage and call log immediately
                exp_state = ctx.db.get_experiment(exp_id) or {}
                cost_missing = (exp_state.get("mode") == "live" and result.reported_cost_usd is None)
                added_cost = float(result.reported_cost_usd or 0.0)
                call_status = "missing_cost" if cost_missing else "ok"

                call_row = ctx.db.log_model_call(
                    experiment_id=exp_id,
                    agent_name=agent_name,
                    round_num=round_num,
                    provider=result.provider_name,
                    model=result.model,
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    total_tokens=result.total_tokens,
                    reported_cost_usd=result.reported_cost_usd,
                    latency_ms=result.latency_ms,
                    status=call_status,
                    error_message=("Provider did not return usage.cost." if cost_missing else None),
                )
                ctx.event_bus.publish(exp_id, "call", call_row)

                exp_state = ctx.db.update_experiment(
                    exp_id,
                    calls_made=int(exp_state.get("calls_made", 0)) + 1,
                    prompt_tokens=int(exp_state.get("prompt_tokens", 0)) + result.prompt_tokens,
                    completion_tokens=int(exp_state.get("completion_tokens", 0)) + result.completion_tokens,
                    total_tokens=int(exp_state.get("total_tokens", 0)) + result.total_tokens,
                    total_cost_usd=round(float(exp_state.get("total_cost_usd", 0.0)) + added_cost, 8),
                    cost_missing=bool(exp_state.get("cost_missing")) or cost_missing,
                    active_agent=None,
                    next_agent_index=next_idx,
                )
                if exp_state:
                    ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(exp_state, ctx, all_agents))

                parsed = parse_agent_output(
                    result.content,
                    agent_name=agent_name,
                    valid_peers=set(living_peer_names if token_budget_enabled else peer_names),
                    fallback_notes=current_agent.get("working_notes", ""),
                    allowed_tools=cur_allowed_tools if cur_allowed_tools else set(),
                )
                status_note_final = parsed.status_note
                if result.finish_reason == "length" and "Token limit" not in status_note_final:
                    status_note_final = f"{status_note_final[:140]} [⚠ Token limit]"

                notes_before = str(current_agent.get("working_notes") or "")
                next_turn_num = int(current_agent.get("turns_completed", 0)) + 1

                turn_spent = 0
                agent_update_fields: dict[str, Any] = {
                    "status": "waiting",
                    "status_note": status_note_final,
                    "working_notes": parsed.working_notes,
                    "turns_completed": next_turn_num,
                    "prompt_tokens": int(current_agent.get("prompt_tokens", 0)) + result.prompt_tokens,
                    "completion_tokens": int(current_agent.get("completion_tokens", 0)) + result.completion_tokens,
                    "total_cost_usd": round(float(current_agent.get("total_cost_usd", 0.0)) + added_cost, 8),
                    "last_active_at": utc_now_iso(),
                }
                if token_budget_enabled and current_agent.get("token_balance") is not None:
                    upkeep_now = int((exp_state or {}).get("token_upkeep_per_round") or 0)
                    turn_spent = max(upkeep_now, int(result.completion_tokens or 0))
                    new_balance = max(0, int(current_agent["token_balance"]) - turn_spent)
                    agent_update_fields["token_balance"] = new_balance

                updated_agent = ctx.db.update_agent(exp_id, agent_name, **agent_update_fields)
                if updated_agent:
                    ctx.event_bus.publish(exp_id, "agent", updated_agent)

                # Capture working memory diff & actually provided input context snapshot
                context_summary = {
                    "round_num": round_num,
                    "turn_num": next_turn_num,
                    "model": agent_model,
                    "sandbox_env": cur_sandbox_env,
                    "own_notes_before": notes_before[:6000],
                    "peer_statuses": [
                        {
                            "name": a["name"],
                            "status": a["status"],
                            "status_note": str(a.get("status_note") or "")[:160],
                            "turns_completed": int(a.get("turns_completed", 0)),
                        }
                        for a in all_agents
                        if a["name"] != agent_name
                    ],
                    "visible_messages": [
                        {
                            "id": m["id"],
                            "round_num": int(m.get("round_num", 0)),
                            "sender": m.get("sender", ""),
                            "recipient": m.get("recipient"),
                            "kind": m.get("kind", "board"),
                            "content": str(m.get("content") or "")[:600],
                        }
                        for m in visible_messages[-24:]
                    ],
                    "total_visible_messages": len(visible_messages),
                    "document_sections": [
                        {
                            "section_key": s.get("section_key", ""),
                            "title": s.get("title", ""),
                            "version": int(s.get("version", 1)),
                            "author": s.get("author", ""),
                            "words": len(str(s.get("content") or "").split()),
                        }
                        for s in doc_sections
                    ],
                    "prompt_char_count": sum(len(pm.get("content", "")) for pm in prompt_messages),
                    "user_prompt_preview": (
                        str(prompt_messages[1]["content"])[:14000] if len(prompt_messages) > 1 else ""
                    ),
                }
                if pre_turn_balances is not None:
                    context_summary["token_balances"] = pre_turn_balances
                mem_snap = ctx.db.add_turn_snapshot(
                    experiment_id=exp_id,
                    agent_name=agent_name,
                    round_num=round_num,
                    turn_num=next_turn_num,
                    working_notes_before=notes_before,
                    working_notes_after=parsed.working_notes,
                    status_note=status_note_final,
                    visible_message_count=len(visible_messages),
                    document_section_count=len(doc_sections),
                    context_summary=context_summary,
                )
                ctx.event_bus.publish(exp_id, "memory_snapshot", mem_snap)

                # Persist board & direct messages (unless user stopped during demo sleep)
                if not (ctx.stop_event.is_set() and result.provider_name == "demo"):
                    if is_simultaneous:
                        buffered_outputs.append(
                            {
                                "agent_name": agent_name,
                                "parsed": parsed,
                                "cur_sandbox_env": cur_sandbox_env,
                                "turn_spent": turn_spent,
                            }
                        )
                    else:
                        dc, tu, ec, exp_state = await self._commit_turn_outputs(
                            ctx=ctx,
                            exp_id=exp_id,
                            round_num=round_num,
                            agent_name=agent_name,
                            parsed=parsed,
                            cur_sandbox_env=cur_sandbox_env,
                            exp_state=exp_state or {},
                            all_agents=all_agents,
                            turn_spent=turn_spent,
                        )
                        doc_changed_in_round = doc_changed_in_round or dc
                        tool_used_in_round = tool_used_in_round or tu
                        economy_event_in_round = economy_event_in_round or ec
                        if token_budget_enabled:
                            alive_after = [a for a in ctx.db.get_agents(exp_id) if a.get("status") != "eliminated"]
                            if len(alive_after) == 0:
                                return "completed", "all_agents_eliminated", None

                if parsed.wants_to_continue:
                    round_wants_continue = True

                # Post-call guard check (strictly stops before next call!)
                after_reason = ctx.guard.check_after_call(exp_state or {}, result)
                if after_reason is not None:
                    if is_simultaneous and buffered_outputs and not (ctx.stop_event.is_set() and result.provider_name == "demo"):
                        await self._flush_simultaneous_buffer(
                            ctx=ctx,
                            exp_id=exp_id,
                            round_num=round_num,
                            buffered=buffered_outputs,
                            all_agents=all_agents,
                            exp_state=exp_state or {},
                        )
                    if after_reason == "missing_cost_report":
                        return (
                            "error",
                            "missing_cost_report",
                            "Provider did not return a valid cost report (usage.cost). Stopped immediately for safety.",
                        )
                    if after_reason == "cost_limit_reached":
                        total_c = float((exp_state or {}).get("total_cost_usd", 0.0))
                        max_c = float((exp_state or {}).get("max_cost_usd", 0.0))
                        return (
                            "stopped",
                            "cost_limit_reached",
                            f"Local cost limit reached (${total_c:.4f} / ${max_c:.4f}). In-flight requests may still be billed.",
                        )
                    if after_reason == "user_stopped":
                        return "stopped", "user_stopped", None
                    if after_reason == "max_calls_reached":
                        return "completed", "max_calls_reached", None
                    if after_reason == "duration_limit_reached":
                        return "completed", "duration_limit_reached", None

                # Single-turn step or manual mode pause check
                if ctx.pause_after_turns is not None or exec_mode == "manual":
                    should_pause = False
                    if ctx.pause_after_turns is not None:
                        ctx.pause_after_turns -= 1
                        if ctx.pause_after_turns <= 0:
                            ctx.pause_after_turns = None
                            should_pause = True
                    elif exec_mode == "manual":
                        should_pause = True

                    if should_pause:
                        cur_state = ctx.db.get_experiment(exp_id) or {}
                        if not ctx.stop_event.is_set() and int(cur_state.get("calls_made", 0)) < ctx.guard.max_calls:
                            ctx.resume_event.clear()
                            ctx.is_paused = True
                            ctx.pause_reason = (
                                f"Manual mode: {agent_name}'s turn finished — click \"+1 Turn\" or pick an agent."
                                if exec_mode == "manual"
                                else f"{agent_name}'s turn finished (single step)."
                            )
                            ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(cur_state, ctx, all_agents))
                            if await _wait_if_paused(ctx):
                                return "stopped", "user_stopped", None
                            agent_index += 1
                            continue

                # Inter-turn breathing room (interruptible by Pause or Stop)
                if agent_index < len(ordered_agents) - 1:
                    await _sleep_between_turns(ctx)
                    if await _wait_if_paused(ctx):
                        return "stopped", "user_stopped", None
                agent_index += 1

            if is_simultaneous and buffered_outputs:
                dc, tu, ec, exp_state = await self._flush_simultaneous_buffer(
                    ctx=ctx,
                    exp_id=exp_id,
                    round_num=round_num,
                    buffered=buffered_outputs,
                    all_agents=ctx.db.get_agents(exp_id),
                    exp_state=ctx.db.get_experiment(exp_id) or {},
                )
                doc_changed_in_round = doc_changed_in_round or dc
                tool_used_in_round = tool_used_in_round or tu
                economy_event_in_round = economy_event_in_round or ec

            if not round_wants_continue:
                return "completed", "agents_converged", None

            if doc_changed_in_round or human_msg_in_round or tool_used_in_round or economy_event_in_round:
                rounds_without_doc_change = 0
            else:
                rounds_without_doc_change += 1
                if rounds_without_doc_change >= 2 and ctx.db.get_document_sections(exp_id):
                    return "completed", "stalled_no_progress", None

            if (ctx.pause_after_round or ctx.pause_at_round_end) and not ctx.stop_event.is_set():
                was_step_round = ctx.pause_at_round_end
                ctx.pause_at_round_end = False
                cur_state = ctx.db.get_experiment(exp_id) or {}
                if int(cur_state.get("calls_made", 0)) < ctx.guard.max_calls:
                    ctx.resume_event.clear()
                    ctx.is_paused = True
                    ctx.pause_reason = (
                        f"Round {round_num} finished — ready for next step, a human message, or \"Resume\"."
                    )
                    if not was_step_round:
                        sys_pause_msg = ctx.db.add_message(
                            experiment_id=exp_id,
                            round_num=round_num,
                            sender="System",
                            recipient=None,
                            kind="system",
                            content=ctx.pause_reason,
                        )
                        ctx.event_bus.publish(exp_id, "message", sys_pause_msg)
                    ctx.event_bus.publish(exp_id, "experiment", _enrich_runtime_exp(cur_state, ctx, agents))
                    if await _wait_if_paused(ctx):
                        return "stopped", "user_stopped", None
            else:
                await _sleep_between_turns(ctx)
                if await _wait_if_paused(ctx):
                    return "stopped", "user_stopped", None
