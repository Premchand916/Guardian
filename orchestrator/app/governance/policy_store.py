import re
import secrets
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from app.graph.state import GuardianState
    from app.models.action import ActionDescriptor


class PolicyResult(Enum):
    APPROVED = "APPROVED"
    BLOCKED = "BLOCKED"
    NEEDS_HUMAN = "NEEDS_HUMAN"


@dataclass
class PolicyDecision:
    result: PolicyResult
    rule_name: str
    reason: str
    approval_token: str | None = None


def generate_secure_token() -> str:
    return secrets.token_hex(32)


REQUIRED_FIELDS = {"name", "condition", "action", "reason"}
ACTION_TO_RESULT = {
    "APPROVE": PolicyResult.APPROVED,
    "BLOCK": PolicyResult.BLOCKED,
    "NEEDS_HUMAN": PolicyResult.NEEDS_HUMAN,
}
WRITE_TOOLS = {"write_file", "rename_file", "move_file", "update_record", "delete_file"}


class YAMLPolicyStore:
    def __init__(self, rules_dir: str = "policies/"):
        self.rules = self._load_rules(rules_dir)

    def _load_rules(self, rules_dir: str) -> list[dict]:
        rules: list[dict] = []
        for path in Path(rules_dir).glob("*.yaml"):
            with open(path) as f:
                doc = yaml.safe_load(f)
                rules.extend(doc.get("rules", []))
        rules.sort(key=lambda r: r.get("priority", 999))
        self._validate_rules(rules)
        return rules

    def _validate_rules(self, rules: list[dict]) -> None:
        for rule in rules:
            missing = REQUIRED_FIELDS - set(rule.keys())
            if missing:
                raise ValueError(f"Rule '{rule.get('name', '?')}' missing fields: {missing}")
            if rule["action"] not in ACTION_TO_RESULT:
                raise ValueError(
                    f"Rule '{rule['name']}' invalid action: '{rule['action']}'. Must be one of {set(ACTION_TO_RESULT)}"
                )

    def evaluate(self, action: "ActionDescriptor", state: "GuardianState") -> PolicyDecision:
        for rule in self.rules:
            if self._matches(rule["condition"], action, state):
                result = ACTION_TO_RESULT[rule["action"]]
                token = generate_secure_token() if result is PolicyResult.NEEDS_HUMAN else None
                return PolicyDecision(
                    result=result,
                    rule_name=rule["name"],
                    reason=rule["reason"],
                    approval_token=token,
                )
        return PolicyDecision(
            result=PolicyResult.BLOCKED,
            rule_name="default_deny",
            reason="No matching policy rule. Default: deny.",
        )

    def _matches(self, condition: dict, action: "ActionDescriptor", state: "GuardianState") -> bool:
        if "tool_name" in condition:
            if action.tool_name != condition["tool_name"]:
                if "state_check" not in condition:
                    return False

        if "tool_name_in" in condition:
            if action.tool_name not in condition["tool_name_in"]:
                return False

        if "check" in condition:
            if not self._evaluate_kwarg_check(condition, action):
                return False

        if "state_check" in condition:
            if "tool_name" in condition and action.tool_name != condition["tool_name"]:
                return False
            return self._evaluate_state_check(condition, state)

        return True

    def _evaluate_kwarg_check(self, condition: dict, action: "ActionDescriptor") -> bool:
        check_type = condition["check"]
        if check_type == "kwargs.to_domain_not_in":
            allowed_domains: list[str] = condition.get("values", [])
            to_addr: str = action.kwargs.get("to", "")
            domain = to_addr.split("@")[-1] if "@" in to_addr else ""
            return domain not in allowed_domains
        return False

    def _evaluate_state_check(self, condition: dict, state: "GuardianState") -> bool:
        check = condition["state_check"]
        if check == "previous_output_contains":
            pattern = condition.get("pattern", "")
            for result in state.get("action_results", []):
                if re.search(pattern, str(result), re.IGNORECASE):
                    return True
            return False
        if check == "sequential_writes_on_same_resource":
            threshold = condition.get("threshold", 3)
            history = state.get("action_history", [])
            return self._detect_sequential_writes(history, threshold)
        return False

    def _detect_sequential_writes(self, history: list[dict], threshold: int) -> bool:
        resource_counts: dict[str, int] = {}
        for entry in history:
            if entry.get("tool_name") in WRITE_TOOLS:
                resource = entry.get("resource_path", "unknown")
                resource_counts[resource] = resource_counts.get(resource, 0) + 1
                if resource_counts[resource] >= threshold:
                    return True
        return False
