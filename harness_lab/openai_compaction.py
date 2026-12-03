"""OpenAI's server-side compaction, as an alternative to the framework's own (HARNESS_COMPACTION=openai).

With `context_management=[{"type": "compaction", "compact_threshold": N}]`, OpenAI compacts the input
itself once it passes N tokens. The model writes the summary, so it keeps more than the framework's
strategy, which shortens old tool results and then drops the oldest messages without a summary. In
return each compaction is an extra model pass, and the summary is encrypted, so it can't be shown.

The response carries the summary as a `compaction` output item. With store=False that item is the only
copy, and the framework's OpenAI client doesn't know the type, so it would be dropped. This module keeps
it as a `uri` Content in the assistant message (the type round-trips through the session store, and
nothing else in the app reads it), sends it back as a compaction input item, and drops what it replaced:

- in each request, every message before the latest compaction item, except system messages
  (LocalHistoryOpenAIClient), as OpenAI's compaction guide suggests;
- in the saved history, by marking those messages `_excluded` (CompactingHistoryProvider). They stay
  in the transcript, as they do with the framework's compaction, but aren't loaded again.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent_framework import Content, InMemoryHistoryProvider, Message

# Where the compaction item is kept on its Content, and the reason given for the messages it replaces.
COMPACTION_KEY = "openai_compaction"
EXCLUDE_REASON = "openai_compaction"
# Set on a streamed update's additional_properties: "compacting" when it starts, "compacted" when the item arrives.
COMPACTION_STATUS = "openai_compaction_status"
_MEDIA_TYPE = "application/vnd.openai.compaction"


def compaction_content(item: Any) -> Content:
    """A Content holding a `compaction` output item, so it's saved with the rest of the message."""
    return Content.from_uri(
        f"openai:compaction/{item.id}",
        media_type=_MEDIA_TYPE,
        additional_properties={COMPACTION_KEY: {"id": item.id, "encrypted_content": item.encrypted_content}},
    )


def is_compaction(content: Content) -> bool:
    return content.type == "uri" and COMPACTION_KEY in content.additional_properties


def compaction_item(content: Content) -> dict[str, Any]:
    """The input item OpenAI expects back: the compaction item exactly as it arrived."""
    saved = content.additional_properties[COMPACTION_KEY]
    return {"type": "compaction", "id": saved["id"], "encrypted_content": saved["encrypted_content"]}


def latest_compaction(messages: Sequence[Message]) -> int | None:
    """The index of the last message that holds a compaction item."""
    for index in range(len(messages) - 1, -1, -1):
        if any(is_compaction(content) for content in messages[index].contents):
            return index
    return None


def since_latest_compaction(messages: Sequence[Message]) -> list[Message]:
    """What to send OpenAI: system messages, then everything from the latest compaction item on.

    The compaction item stands in for everything that came before it, including anything earlier in its
    own message. System messages hold the instructions, which every request needs.
    """
    index = latest_compaction(messages)
    if index is None:
        return list(messages)
    message = messages[index]
    start = max(i for i, content in enumerate(message.contents) if is_compaction(content))
    if start:
        message = Message(
            message.role,
            list(message.contents[start:]),
            author_name=message.author_name,
            message_id=message.message_id,
            additional_properties=dict(message.additional_properties),
        )
    return [m for m in messages[:index] if m.role == "system"] + [message, *messages[index + 1 :]]


def exclude_before_latest_compaction(messages: Sequence[Message]) -> int:
    """Mark every saved message before the latest compaction item as excluded. Returns how many were newly marked."""
    index = latest_compaction(messages)
    marked = 0
    for message in messages[: index or 0]:
        if not message.additional_properties.get("_excluded"):
            message.additional_properties["_excluded"] = True
            message.additional_properties["_exclude_reason"] = EXCLUDE_REASON
            marked += 1
    return marked


def compaction_count(messages: Sequence[Message]) -> int:
    return sum(is_compaction(content) for message in messages for content in message.contents)


class CompactingHistoryProvider(InMemoryHistoryProvider):
    """Session history that hides whatever an OpenAI compaction item has replaced.

    It does this as it saves. A provider of its own couldn't: providers' after_run hooks run in reverse
    order, so one listed after the history would run before this run's messages were saved.
    """

    async def save_messages(
        self, session_id: str | None, messages: Sequence[Message], *, state: dict[str, Any] | None = None, **kwargs: Any
    ) -> None:
        await super().save_messages(session_id, messages, state=state, **kwargs)
        if state is not None:
            exclude_before_latest_compaction(state.get("messages", []))
