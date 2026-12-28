from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from app.db import Database
from app.pricing import ModelCatalog
from app.providers.base import ModelProvider, ProviderResult


class EventBus:
    """In-memory per-experiment pub/sub bus for Server-Sent Events."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}

    def subscribe(self, exp_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.setdefault(exp_id, []).append(queue)
        return queue

    def unsubscribe(self, exp_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        queues = self._subscribers.get(exp_id)
        if not queues:
            return
        if queue in queues:
            queues.remove(queue)
        if not queues:
            self._subscribers.pop(exp_id, None)

    def publish(self, exp_id: str, event_type: str, payload: dict[str, Any]) -> None:
        queues = list(self._subscribers.get(exp_id, []))
        event = {"type": event_type, "data": payload}
        for q in queues:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Drop oldest item to keep live view responsive
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    pass


class BudgetGuard:
    """Enforces stop conditions before and after every model call."""

    def __init__(self, experiment: dict[str, Any], stop_event: asyncio.Event, start_monotonic: float) -> None:
        self.mode = experiment["mode"]
        self.max_calls = int(experiment["max_calls"])
        self.max_duration_seconds = float(experiment["max_duration_seconds"])
        self.max_cost_usd = float(experiment["max_cost_usd"])
        self.stop_event = stop_event
        self.start_monotonic = start_monotonic
        self.paused_seconds: float = 0.0

    def active_elapsed(self) -> float:
        return max(0.0, (time.monotonic() - self.start_monotonic) - self.paused_seconds)

    def remaining_seconds(self) -> float:
        return max(0.0, self.max_duration_seconds - self.active_elapsed())

    def check_before_call(self, exp_state: dict[str, Any]) -> Optional[str]:
        if self.stop_event.is_set():
            return "user_stopped"
        if self.active_elapsed() >= self.max_duration_seconds:
            return "duration_limit_reached"
        if int(exp_state["calls_made"]) >= self.max_calls:
            return "max_calls_reached"
        if self.mode == "live":
            if bool(exp_state.get("cost_missing")):
                return "missing_cost_report"
            if float(exp_state["total_cost_usd"]) >= self.max_cost_usd:
                return "cost_limit_reached"
        return None

    def check_after_call(self, exp_state: dict[str, Any], result: ProviderResult) -> Optional[str]:
        if self.mode == "live":
            if result.reported_cost_usd is None:
                return "missing_cost_report"
            if float(exp_state["total_cost_usd"]) >= self.max_cost_usd:
                return "cost_limit_reached"
        if int(exp_state["calls_made"]) >= self.max_calls:
            return "max_calls_reached"
        if self.stop_event.is_set():
            return "user_stopped"
        if self.active_elapsed() >= self.max_duration_seconds:
            return "duration_limit_reached"
        return None


def _make_set_event() -> asyncio.Event:
    ev = asyncio.Event()
    ev.set()
    return ev


@dataclass
class RunContext:
    experiment_id: str
    db: Database
    event_bus: EventBus
    provider: ModelProvider
    guard: BudgetGuard
    stop_event: asyncio.Event
    resume_event: asyncio.Event = field(default_factory=_make_set_event)
    is_paused: bool = False
    pause_reason: Optional[str] = None
    turn_delay_seconds: float = 0.0
    pause_after_round: bool = False
    execution_mode: str = "sequential"
    next_forced_agent: Optional[str] = None
    catalog: Optional[ModelCatalog] = None
    start_round: int = 0
    start_agent_index: int = 0
    pause_after_turns: Optional[int] = None
    pause_at_round_end: bool = False
    last_seen_human_msg_id: dict[str, int] = field(default_factory=dict)
    web_research_enabled: bool = False
    web_research_max_requests: int = 12


async def _wait_if_paused(ctx: RunContext) -> bool:
    """Wait while paused; returns True if stop_event was triggered while waiting."""
    if ctx.resume_event.is_set():
        return ctx.stop_event.is_set()
    pause_started = time.monotonic()
    while not ctx.resume_event.is_set() and not ctx.stop_event.is_set():
        try:
            await asyncio.wait_for(ctx.resume_event.wait(), timeout=0.25)
        except asyncio.TimeoutError:
            pass
    ctx.guard.paused_seconds += max(0.0, time.monotonic() - pause_started)
    return ctx.stop_event.is_set()


async def _sleep_between_turns(ctx: RunContext) -> None:
    """Sleep configured delay between turns, immediately interruptible by stop or pause."""
    delay = max(0.0, float(ctx.turn_delay_seconds or 0.0))
    if delay <= 0.0:
        return
    deadline = time.monotonic() + delay
    while time.monotonic() < deadline:
        if ctx.stop_event.is_set() or not ctx.resume_event.is_set():
            return
        step = min(0.2, deadline - time.monotonic())
        if step > 0:
            await asyncio.sleep(step)
