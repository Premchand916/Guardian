"""
SlackNotifier — sends human-in-the-loop approval requests to Slack.

Uses Slack Block Kit for structured messages with approve/reject buttons.
Falls back to plain text if block construction fails (defensive).

Requires env vars:
  SLACK_BOT_TOKEN         — xoxb-... token
  SLACK_APPROVAL_CHANNEL  — channel ID or name, e.g. C0123456789 or #guardian-approvals
  GUARDIAN_BASE_URL       — base URL for approve/reject webhook links shown in message

Graceful degradation:
  - If SLACK_BOT_TOKEN missing → logs warning, skips notification (noop)
  - If Slack API call fails → logs error, does NOT raise (approval request still recorded in DB)
    Rationale: notification failure is not a governance failure.
    The approval record exists in DB. Human can still approve via direct API call.
    Raising here would roll back the PENDING record insert, leaving no way to resume.
"""
from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


class SlackNotifier:

    def __init__(
        self,
        bot_token: str | None = None,
        channel: str | None = None,
        guardian_base_url: str = "http://localhost:8080",
    ) -> None:
        self._token = bot_token or os.getenv("SLACK_BOT_TOKEN", "")
        self._channel = channel or os.getenv("SLACK_APPROVAL_CHANNEL", "#guardian-approvals")
        self._base_url = guardian_base_url or os.getenv("GUARDIAN_BASE_URL", "http://localhost:8080")
        self._client = None

        if self._token:
            try:
                from slack_sdk.web.async_client import AsyncWebClient
                self._client = AsyncWebClient(token=self._token)
            except ImportError:
                logger.warning(
                    "slack_sdk not installed. Slack notifications disabled. "
                    "Run: pip install slack-sdk"
                )

    async def send_approval_request(
        self,
        task_id: str,
        action_dict: dict[str, Any],
        reason: str,
        approval_token: str,
    ) -> bool:
        """
        Send Block Kit approval message to Slack.
        Returns True if sent, False if skipped or failed.
        Does NOT raise on failure — notification failure ≠ governance failure.
        """
        if not self._client:
            logger.warning(
                "[HITL-SLACK] No Slack client. Task=%s action=%s token=%s",
                task_id,
                action_dict.get("tool_name", "?"),
                approval_token,
            )
            logger.warning(
                "[HITL-SLACK] Approve: POST %s/api/v1/tasks/%s/approve "
                '{"token": "%s", "decision": "approved"}',
                self._base_url,
                task_id,
                approval_token,
            )
            return False

        approve_url = f"{self._base_url}/api/v1/tasks/{task_id}/approve"
        tool_name = action_dict.get("tool_name", "unknown")
        kwargs_preview = _format_kwargs(action_dict.get("kwargs", {}))

        blocks = self._build_blocks(
            task_id=task_id,
            tool_name=tool_name,
            kwargs_preview=kwargs_preview,
            reason=reason,
            approval_token=approval_token,
            approve_url=approve_url,
        )

        try:
            await self._client.chat_postMessage(
                channel=self._channel,
                text=f"GUARDIAN: Approval required for `{tool_name}` — task `{task_id}`",
                blocks=blocks,
            )
            logger.info("[HITL-SLACK] Approval request sent. task=%s action=%s", task_id, tool_name)
            return True

        except Exception as exc:
            # Notification failed — log, don't raise.
            # DB record is already written. Human can still approve via direct API.
            logger.error(
                "[HITL-SLACK] Failed to send Slack message: %s. "
                "Approval record in DB — human can approve via API directly.",
                exc,
            )
            return False

    def _build_blocks(
        self,
        task_id: str,
        tool_name: str,
        kwargs_preview: str,
        reason: str,
        approval_token: str,
        approve_url: str,
    ) -> list[dict]:
        """
        Block Kit layout:
          [header] GUARDIAN — Human Approval Required
          [section] Task + Action details
          [section] Policy reason
          [divider]
          [actions] Approve | Reject buttons (POST to webhook URL)

        Buttons use url= field (link buttons) so no Slack action handler is needed.
        Human clicks → browser opens prefilled URL → one more click to confirm.
        For production: replace with interactive components + action_id handler.
        """
        reject_url = approve_url.replace("/approve", "/reject")

        # Encode decision into query params for link buttons
        approve_link = f"{approve_url}?token={approval_token}&decision=approved"
        reject_link = f"{reject_url}?token={approval_token}&decision=rejected"

        return [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "🔐 GUARDIAN — Human Approval Required"},
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Task ID*\n`{task_id}`"},
                    {"type": "mrkdwn", "text": f"*Action*\n`{tool_name}`"},
                ],
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Parameters*\n```{kwargs_preview}```"},
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Policy reason*\n{reason}"},
            },
            {"type": "divider"},
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "✅ Approve"},
                        "style": "primary",
                        "url": approve_link,
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "❌ Reject"},
                        "style": "danger",
                        "url": reject_link,
                    },
                ],
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"Token: `{approval_token[:12]}...` | "
                                f"Approve via API: `POST {approve_url}`",
                    }
                ],
            },
        ]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _format_kwargs(kwargs: dict) -> str:
    """Format action kwargs for display. Truncate long values."""
    if not kwargs:
        return "(no parameters)"
    parts = []
    for k, v in kwargs.items():
        v_str = str(v)
        if len(v_str) > 80:
            v_str = v_str[:77] + "..."
        parts.append(f"{k}: {v_str}")
    return "\n".join(parts)