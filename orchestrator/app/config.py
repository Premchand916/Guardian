from pydantic import BaseModel, Field
from typing import Literal
import uuid


class OrchestrationRequest(BaseModel):
    task_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    description: str
    tenant_id: str = "default"
    priority: Literal["low", "normal", "high"] = "normal"


class OrchestrationResponse(BaseModel):
    task_id: str
    status: str
    state: dict  # full GuardianState returned for now; scope down later


class ResumeRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: str = ""