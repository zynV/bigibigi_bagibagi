from __future__ import annotations

from html import escape
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FakeTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str = Field(min_length=1, max_length=70)
    priority: Literal["Highest", "High", "Medium", "Low"]
    status: Literal["To Do", "In Progress", "Done"]
    assignee: str = Field(min_length=1, max_length=32)
    sprint: str = Field(min_length=1, max_length=40)
    story_points: Literal[1, 2, 3, 5, 8, 13]
    done_when: str = Field(min_length=1, max_length=60)


def render_ticket(ticket: FakeTicket, message_id: int) -> tuple[str, str]:
    """Return visible text for history and escaped Telegram HTML for the card."""
    def line(value: str) -> str:
        return " ".join(value.split()) or "—"

    key = f"NY-{message_id:03d}"
    priority_icon = {"Highest": "🚨", "High": "🔴", "Medium": "🟡", "Low": "🟢"}[ticket.priority]
    lines = [
        f"🎭 Фейк-тикет · {key}",
        line(ticket.summary),
        f"{priority_icon} {ticket.priority} · {ticket.status}",
        f"👤 {line(ticket.assignee)} · {ticket.story_points} SP",
        f"🏃 Спринт: {line(ticket.sprint)}",
        f"✅ DoD: {line(ticket.done_when)}",
    ]
    formatted = [
        f"🎭 <b>Фейк-тикет</b> · <code>{key}</code>",
        f"<b>{escape(lines[1])}</b>",
        *(escape(value) for value in lines[2:]),
    ]
    return "\n".join(lines), "\n".join(formatted)
