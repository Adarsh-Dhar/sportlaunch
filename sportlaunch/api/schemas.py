"""Pydantic request/response schemas for /api/v1.

Record payloads are schemaless JSONB in the store, so response models are
intentionally permissive (``extra="allow"``): they pin the envelope and the
fields the frontend relies on without rejecting new backend fields.
"""
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    created: Optional[str] = None
    programme_id: Optional[str] = None


class UserOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    email: str
    display_name: Optional[str] = None
    tenant_id: Optional[str] = None
    role: str


class ProgrammeOut(Record):
    goal: Optional[str] = None
    budget: Optional[float] = None
    mode: Optional[str] = None
    status: Optional[str] = None
    tenant_id: Optional[str] = None


class TaskOut(Record):
    agent: Optional[str] = None
    objective: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[Any] = None
    depends_on: list[str] = []
    soft_depends_on: list[str] = []
    attempts: int = 0
    summary: Optional[str] = None
    notes: list[Any] = []
    dep_blocked: bool = False


class ApprovalOut(Record):
    scope: Optional[str] = None
    tool: Optional[str] = None
    args: dict[str, Any] = {}
    tier: Optional[int] = None
    agent: Optional[str] = None
    task: Optional[str] = None
    decision: Optional[str] = None
    decided: Optional[str] = None
    decided_by: Optional[str] = None
    campaign: Optional[dict[str, Any]] = None
    expires_at: Optional[str] = None
    context: dict[str, Any] = {}


class QuestionOut(Record):
    text: Optional[str] = None
    task: Optional[str] = None
    answer: Optional[str] = None


class AgentStatus(BaseModel):
    name: str
    role: str
    status: str                      # idle | running | waiting | blocked | done | failed | mixed
    task_count: int
    running_tasks: int
    pending_approvals: int
    open_questions: int
    last_activity: Optional[str] = None
    last_error: Optional[str] = None
    current_task: Optional[str] = None
    current_objective: Optional[str] = None
    paused: bool = False


class OverviewOut(BaseModel):
    programme: ProgrammeOut
    running: bool
    tasks: dict[str, int]
    agents: dict[str, int]
    pending_approvals: int
    pending_questions: int
    teams: int
    matches: int
    budget: dict[str, Any]
    safety: dict[str, Any]
    recent_activity: list[dict[str, Any]]


class ActivityItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: str                        # interaction | audit | event
    at: Optional[str] = None
    source: Optional[str] = None
    agent: Optional[str] = None
    task: Optional[str] = None
    text: Optional[str] = None
    direction: Optional[str] = None
    tool: Optional[str] = None
    status: Optional[str] = None


class TaskDetail(TaskOut):
    questions: list[QuestionOut] = []
    approvals: list[ApprovalOut] = []
    audit: list[dict[str, Any]] = []
    interactions: list[dict[str, Any]] = []
    blockers: list[str] = []


# -- requests ---------------------------------------------------------------

class LoginIn(BaseModel):
    email: str
    password: str


class MfaCodeIn(BaseModel):
    code: str


class ProgrammeCreateIn(BaseModel):
    goal: str
    budget: float = 1_000_000
    live: bool = False


class DecideIn(BaseModel):
    programme: str
    approve: bool


class AnswerIn(BaseModel):
    programme: str
    text: str


class ResumeIn(BaseModel):
    programme: str


class ProgrammeSettingsIn(BaseModel):
    """Only explicitly permitted programme fields may be updated here.
    tenant_id and the programme id are immutable through this endpoint."""
    goal: Optional[str] = None
    budget: Optional[float] = None
    mode: Optional[str] = None
    confirm_live: bool = False
