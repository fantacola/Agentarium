from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


ExecutionMode = Literal["sequential", "rotating", "random", "simultaneous", "manual"]


class CreateExperimentRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    prompt: str = Field(..., min_length=5, max_length=6000)
    mode: Literal["demo", "live", "local"] = "demo"
    model: str = Field(default="deepseek/deepseek-v4.1-flash-1214", min_length=1, max_length=150)
    agent_count: int = Field(default=4, ge=2, le=8)
    agent_models: Optional[list[str]] = None
    execution_mode: ExecutionMode = "sequential"
    max_calls: int = Field(default=12, ge=1)
    max_duration_seconds: int = Field(default=180, ge=10)
    max_output_tokens: int = Field(default=2800, ge=100)
    max_cost_usd: float = Field(default=2.0, gt=0.0)
    acknowledge_live_cost_limit: bool = False
    turn_delay_seconds: float = Field(default=0.0, ge=0.0, le=30.0)
    pause_after_round: bool = False
    start_paused: bool = False
    initial_agent_briefings: Optional[list[str]] = None
    sandbox_env: Literal["none", "escape_room", "krimi", "spiel_mathe", "web_research"] = "none"
    neutral_prompt: bool = False
    token_budget_enabled: bool = False
    initial_token_budget: int = Field(default=2400, ge=200, le=50000)
    token_upkeep_per_round: int = Field(default=350, ge=0, le=10000)
    initial_agent_token_budgets: Optional[list[int]] = None


class EstimateCostRequest(BaseModel):
    agent_models: list[str] = Field(..., min_length=1, max_length=8)
    max_calls: int = Field(default=12, ge=1, le=200)
    max_output_tokens: int = Field(default=2800, ge=100, le=10000)
    max_cost_usd: float = Field(default=2.0, gt=0.0, le=100.0)


class ContinueExperimentRequest(BaseModel):
    extra_calls: Optional[int] = Field(default=None, ge=1, le=40)
    extra_rounds: Optional[int] = Field(default=None, ge=1, le=20)
    extra_duration_seconds: int = Field(default=180, ge=10)
    human_message: Optional[str] = Field(default=None, max_length=4000)
    recipient: Optional[str] = Field(default=None, max_length=64)
    acknowledge_live_cost_limit: bool = False


class StepExperimentRequest(BaseModel):
    mode: Literal["turn", "round"] = "turn"
    agent_name: Optional[str] = Field(default=None, max_length=64)


class UpdateExperimentRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    is_favorite: Optional[bool] = None
    is_archived: Optional[bool] = None


class HumanMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    recipient: Optional[str] = Field(default=None, max_length=64)


class GenerateAnalysisRequest(BaseModel):
    language: Literal["en", "de"] = "en"
    model: Optional[str] = Field(default=None, max_length=150)
    force: bool = True


class ForkExperimentRequest(BaseModel):
    round: int = Field(..., ge=0, le=500)
    title: Optional[str] = Field(default=None, max_length=200)
    prompt: Optional[str] = Field(default=None, max_length=6000)
    model: Optional[str] = Field(default=None, max_length=150)
    agent_models: Optional[list[str]] = None


class DirectMessageItem(BaseModel):
    to: str
    content: str


class DocumentUpdateItem(BaseModel):
    section_key: str
    title: str = ""
    order_index: Optional[int] = None
    mode: Literal["replace", "append", "patch", "delete"] = "replace"
    content: str = ""
    find: str = ""
    replace_with: str = ""


class ToolCallItem(BaseModel):
    tool: str
    arg: str = ""


class TokenTransferItem(BaseModel):
    to: str
    amount: int = Field(..., ge=1)
    reason: str = ""


class ParsedAgentTurn(BaseModel):
    board_message: str = ""
    direct_messages: list[DirectMessageItem] = Field(default_factory=list)
    document_updates: list[DocumentUpdateItem] = Field(default_factory=list)
    tool_calls: list[ToolCallItem] = Field(default_factory=list)
    token_transfers: list[TokenTransferItem] = Field(default_factory=list)
    working_notes: str = ""
    status_note: str = ""
    wants_to_continue: bool = True
    pass_turn: bool = False
