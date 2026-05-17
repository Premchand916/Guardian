import uuid
from typing import Literal

from pydantic import BaseModel, Field


class OrchestrationRequest(BaseModel):
    task_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    description: str
    tenant_id: str = "default"
    priority: Literal["low", "normal", "high"] = "normal"


class OrchestrationResponse(BaseModel):
    task_id: str
    status: str
    state: dict


class ResumeRequest(BaseModel):
    token: str = ""
    decision: Literal["approved", "rejected"]
    comment: str = ""
