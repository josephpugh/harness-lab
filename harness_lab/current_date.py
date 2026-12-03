"""Tells every agent today's date, worked out fresh on each run.

Models only know the date their training data ends, so without this they guess, for example searching
for "the latest release as of August 2026". A saved fact would go out of date, so this is a tiny
ContextProvider instead: it adds one line to the instructions before every run.

It adds the date but not the time. Instructions come first in the prompt, so text that changed on every
run would stop OpenAI caching the rest of the prompt. The date only changes once a day.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from agent_framework import AgentSession, ContextProvider, SessionContext


class CurrentDateProvider(ContextProvider):
    def __init__(self) -> None:
        super().__init__("current_date")

    async def before_run(
        self, *, agent: Any, session: AgentSession, context: SessionContext, state: dict[str, Any]
    ) -> None:
        context.extend_instructions(self.source_id, [today()])


def today() -> str:
    """For example: "Today's date is Tuesday 1 December 2026 (2026-12-01), time zone GMT (UTC+00:00)."."""
    now = datetime.now().astimezone()  # The local time zone of the machine running the app.
    offset = now.strftime("%z")
    return (
        f"Today's date is {now:%A} {now.day} {now:%B %Y} ({now:%Y-%m-%d}), "
        f"time zone {now:%Z} (UTC{offset[:3]}:{offset[3:]})."
    )
