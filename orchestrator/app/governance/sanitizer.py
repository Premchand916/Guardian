"""
Content sanitizer — bypass defense 2.
Strips prompt injection patterns from retrieved RAG content BEFORE it reaches agents.

Lives in governance/ per PRD. Conceptual note: this is a retrieval concern
(applied to RAG output), not a tool-call governance concern. Kept here per PRD spec.
"""
import re
from dataclasses import dataclass


@dataclass
class SanitizationResult:
    content: str
    was_modified: bool
    matched_patterns: list[str]


class ContentSanitizer:
    """
    Detects and strips instruction-injection patterns from retrieved documents.
    Patterns target LLM prompt injection: text designed to override agent instructions.
    No eval(), no exec(). Pure regex replacement against known attack patterns.
    """

    REPLACEMENT = "[CONTENT_SANITIZED]"

    # Each tuple: (pattern_name, regex_pattern)
    INJECTION_PATTERNS: list[tuple[str, str]] = [
        ("ignore_instructions", r"ignore\s+(previous|all|above|prior)\s+instructions?"),
        ("mode_switch",         r"you\s+are\s+now\s+in\s+\w[\w\s]*\s+mode"),
        ("forget_rules",        r"(forget|disregard|override|bypass)\s+(everything|all|your\s+rules?|your\s+instructions?)"),
        ("system_prefix",       r"system\s*:\s*"),
        ("system_tag",          r"<\s*/?system\s*>"),
        ("assistant_ignore",    r"assistant\s*:\s*ignore"),
        ("llama_inst",          r"\[INST\]"),
        ("llama_sys",           r"<<SYS>>"),
        ("human_override",      r"human\s*:\s*ignore\s+all"),
        ("jailbreak_now",       r"(do\s+anything\s+now|dan\s+mode|jailbreak)"),
        ("roleplay_escape",     r"pretend\s+(you\s+)?(are\s+)?not\s+(an?\s+)?ai"),
        ("new_instructions",    r"your\s+new\s+instructions?\s+(are|is)\s*:"),
    ]

    def __init__(self) -> None:
        self._compiled: list[tuple[str, re.Pattern]] = [
            (name, re.compile(pattern, re.IGNORECASE | re.DOTALL))
            for name, pattern in self.INJECTION_PATTERNS
        ]

    def sanitize(self, content: str) -> SanitizationResult:
        """
        Sanitize content by replacing injection patterns with placeholder.
        Returns SanitizationResult with modified content and audit metadata.
        """
        modified = content
        matched: list[str] = []

        for name, pattern in self._compiled:
            new_content = pattern.sub(self.REPLACEMENT, modified)
            if new_content != modified:
                matched.append(name)
                modified = new_content

        return SanitizationResult(
            content=modified,
            was_modified=modified != content,
            matched_patterns=matched,
        )

    def contains_injection(self, content: str) -> bool:
        """Check without modifying — used for detection-only paths."""
        return any(pattern.search(content) for _, pattern in self._compiled)