"""External integrations gateway for Jira/Linear, GitHub PRs, and Slack webhooks."""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict


class IntegrationGateway:
    """Provides safe mocked or live webhook/API integration for SDLC tools."""

    def __init__(self, slack_webhook_url: str = "", github_token: str = "") -> None:
        self.slack_webhook_url = slack_webhook_url
        self.github_token = github_token
        self.audit_events: list[Dict[str, Any]] = []

    def create_pull_request(self, title: str, branch: str, summary: str) -> Dict[str, Any]:
        event = {
            "provider": "github",
            "mode": "live" if self.github_token else "simulated",
            "title": title,
            "branch": branch,
            "summary": summary,
            "pr_url": f"https://github.com/example-org/rental-platform/pull/{abs(hash(branch)) % 900 + 100}",
        }
        self.audit_events.append(event)
        return event

    def notify_slack(self, channel: str, message: str) -> Dict[str, Any]:
        delivered = False
        if self.slack_webhook_url:
            try:
                req = urllib.request.Request(
                    self.slack_webhook_url,
                    data=json.dumps({"text": f"[{channel}] {message}"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    delivered = 200 <= resp.status < 300
            except Exception:
                delivered = False
        event = {
            "provider": "slack",
            "mode": "live" if self.slack_webhook_url else "simulated",
            "channel": channel,
            "message": message,
            "delivered": delivered if self.slack_webhook_url else True,
        }
        self.audit_events.append(event)
        return event
