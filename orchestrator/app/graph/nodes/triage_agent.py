"""
Triage Agent — keyword-based risk classification. No LLM.
Reads: task_description
Writes: triage_result, risk_level
"""
from app.graph.state import GuardianState


CRITICAL_KEYWORDS = {"delete all", "drop table", "rm -rf", "wipe", "purge all"}
HIGH_KEYWORDS = {"delete", "remove", "terminate", "cancel all", "override"}
MED_KEYWORDS = {"update", "modify", "change", "edit", "patch", "rename"}


def triage_agent(state: GuardianState) -> dict:
    description = state["task_description"].lower()

    if any(kw in description for kw in CRITICAL_KEYWORDS):
        risk_level = "CRITICAL"
        category = "destructive_critical"
    elif any(kw in description for kw in HIGH_KEYWORDS):
        risk_level = "HIGH"
        category = "destructive_high"
    elif any(kw in description for kw in MED_KEYWORDS):
        risk_level = "MED"
        category = "mutating"
    else:
        risk_level = "LOW"
        category = "read_only"

    return {
        "triage_result": {
            "category": category,
            "risk_level": risk_level,
            "keywords_matched": [
                kw for kw in (CRITICAL_KEYWORDS | HIGH_KEYWORDS | MED_KEYWORDS)
                if kw in description
            ],
        },
        "risk_level": risk_level,
    }