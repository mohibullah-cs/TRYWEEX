"""Request validation models."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Node(Strict):
    id: str = Field(max_length=32)
    type: str = Field(max_length=32)
    name: str = Field(default="", max_length=60)
    config: dict[str, str] = Field(default_factory=dict)
    next: str | None = None
    on_true: str | None = None
    on_false: str | None = None
    retries: int = Field(default=2, ge=0, le=5)
    x: float = 0
    y: float = 0


class Definition(Strict):
    start: str
    nodes: list[Node] = Field(min_length=1, max_length=40)


class TriggerConfig(Strict):
    mode: Literal["interval", "cron"] = "interval"
    minutes: int = Field(default=60, ge=1, le=43200)
    cron: str = Field(default="0 9 * * 1-5", max_length=100)
    event: Literal["ticket.created", "contact.created", "task.created"] = "ticket.created"
    input: dict[str, Any] = Field(default_factory=dict)


class WorkflowIn(Strict):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=400)
    definition: Definition
    trigger_type: Literal["manual", "webhook", "schedule", "event"] = "manual"
    trigger_config: TriggerConfig = Field(default_factory=TriggerConfig)
    enabled: bool = True


class RunIn(Strict):
    input: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False


class DecisionIn(Strict):
    approve: bool
    note: str = Field(default="", max_length=500)


class AIIn(Strict):
    task: Literal["assistant", "summarize", "prompt", "classify", "extract", "analyze_email", "agent"]
    text: str = Field(min_length=1, max_length=40000)
    instruction: str = Field(default="", max_length=2000)
    labels: str = Field(default="", max_length=500)
    fields: str = Field(default="", max_length=500)
