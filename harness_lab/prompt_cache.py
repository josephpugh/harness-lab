"""Lays out each request so OpenAI's prompt cache can reuse as much of it as possible.

OpenAI caches a request's *prefix*: tool definitions, then the input items in order. A later request
reuses the cache up to the first token that differs, and pays the full input price from there on. An
agent sends the whole conversation again on every model call, so anything that changes early in a
request makes it pay again for everything after it. This module keeps each request an extension of
the one before it, which is what OpenAI's prompt caching guide recommends:

1. **Instructions go in a developer message at the start of `input`, not in `instructions`.** From
   GPT-6.2, OpenAI puts top-level `instructions` after the input and bills them at the uncached rate
   on every request. The harness's instructions are about 2,000 tokens, all of them stable.
2. **Per-run context goes last.** The todo list and remembered facts are added fresh for each run and
   aren't saved, so they were sent before the user's newest message once, then never again. Moved after
   it, the next model call can still reuse the cache up to and including that message.
3. **A skill's tools are declared where the skill was loaded.** Granting them added definitions to
   `tools`, which comes first, so loading a skill made the rest of the request miss the cache. Instead
   they go in an `additional_tools` input item, placed after the `load_skill` result: OpenAI's guide
   gives this as the way to add tools mid-conversation.
4. **Explicit cache breakpoints**, on the instructions, on what the user writes and on every tool result,
   like the multi-turn agent example in the guide. OpenAI only writes the cache at breakpoints. Its one
   automatic breakpoint goes at the end of the request, which is per-run context once item 2 has moved
   it there, so these make sure the stable parts are written too. The breakpoint on the instructions also
   lets a new session reuse them.

Items 3 and 4 need GPT-5.6 or later. With `HARNESS_PROMPT_CACHE=basic`, only items 1 and 2 apply.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from typing import Any

from agent_framework import Message

BREAKPOINT: dict[str, str] = {"mode": "explicit"}
_BREAKPOINT_KEY = "prompt_cache_breakpoint"  # Read by the framework when it serializes text content.


def per_run_context_last(messages: Sequence[Message], history_source_id: str) -> list[Message]:
    """Move context messages added for this run only (todo list, remembered facts) after everything else.

    Context providers mark the messages they add with `_attribution`. The history provider's are the saved
    conversation and keep their place; the rest are rebuilt on every run.
    """

    def per_run(message: Message) -> bool:
        source = (message.additional_properties.get("_attribution") or {}).get("source_id")
        return source is not None and source != history_source_id

    return [m for m in messages if not per_run(m)] + [m for m in messages if per_run(m)]


def mark_user_messages(messages: Sequence[Message], history_source_id: str) -> list[Message]:
    """Put a breakpoint on the last text of each user message, except per-run context.

    Works on copies: the messages passed in are the saved history, which shouldn't change.
    """
    marked = []
    for message in messages:
        source = (message.additional_properties.get("_attribution") or {}).get("source_id")
        texts = [i for i, c in enumerate(message.contents) if c.type == "text" and c.text]
        if message.role != "user" or not texts or source not in (None, history_source_id):
            marked.append(message)
            continue
        message = copy.copy(message)
        message.contents = list(message.contents)
        content = copy.copy(message.contents[texts[-1]])
        content.additional_properties = {**content.additional_properties, _BREAKPOINT_KEY: BREAKPOINT}
        message.contents[texts[-1]] = content
        marked.append(message)
    return marked


def lay_out_request(
    run_options: dict[str, Any], *, skill_tools: Mapping[str, Sequence[str]], breakpoints: bool
) -> None:
    """Rearrange a prepared Responses API request in place. See the module docstring for why."""
    items: list[dict[str, Any]] = run_options.get("input") or []
    if instructions := run_options.pop("instructions", None):
        text: dict[str, Any] = {"type": "input_text", "text": instructions}
        if breakpoints:
            text[_BREAKPOINT_KEY] = BREAKPOINT
        items.insert(0, {"type": "message", "role": "developer", "content": [text]})
    if not breakpoints:
        return
    for item in items:
        if item.get("type") == "function_call_output":
            _mark_tool_output(item)
    _declare_skill_tools_in_place(run_options, items, skill_tools)


def _mark_tool_output(item: dict[str, Any]) -> None:
    output = item.get("output")
    if isinstance(output, str):
        item["output"] = [{"type": "input_text", "text": output, _BREAKPOINT_KEY: BREAKPOINT}]
    elif isinstance(output, list):
        texts = [part for part in output if isinstance(part, dict) and part.get("type") == "input_text"]
        if texts:
            texts[-1][_BREAKPOINT_KEY] = BREAKPOINT


def _declare_skill_tools_in_place(
    run_options: dict[str, Any], items: list[dict[str, Any]], skill_tools: Mapping[str, Sequence[str]]
) -> None:
    """Move granted skill tools out of `tools` into `additional_tools` items after each skill's load_skill result."""
    tools: list[dict[str, Any]] = run_options.get("tools") or []
    by_name = {tool.get("name"): tool for tool in tools if tool.get("type") == "function"}
    granted = {
        skill: [by_name[name] for name in names if name in by_name]
        for skill, names in skill_tools.items()
        if any(name in by_name for name in names)
    }
    if not granted:
        return
    moved = {tool["name"] for definitions in granted.values() for tool in definitions}
    run_options["tools"] = [tool for tool in tools if tool.get("name") not in moved]

    loaded_by_call = {
        item["call_id"]: _skill_name(item)
        for item in items
        if item.get("type") == "function_call" and item.get("name") == "load_skill"
    }
    anchors: dict[str, int] = {}  # Skill name -> index of its first load_skill result.
    for index, item in enumerate(items):
        if item.get("type") == "function_call_output" and (skill := loaded_by_call.get(item.get("call_id"))):
            anchors.setdefault(skill, index)
    compacted_by_openai = any(item.get("type") == "compaction" for item in items)
    # Insert from the end, so earlier indexes stay valid.
    placements: list[tuple[int, str]] = []
    for skill in granted:
        if skill in anchors:
            placements.append((anchors[skill] + 1, skill))
        elif not compacted_by_openai:
            # The load_skill call was compacted away by the framework. Declare the tools right after the
            # instructions, where they'll stay put from now on.
            placements.append((1 if items and items[0].get("role") == "developer" else 0, skill))
        # Otherwise OpenAI's compaction item already carries the declaration (its guide says automatic
        # compaction keeps additional_tools declarations), so declaring it again would duplicate it.
    for index, skill in sorted(placements, key=lambda p: (p[0], p[1]), reverse=True):
        items.insert(index, {"type": "additional_tools", "role": "developer", "tools": granted[skill]})


def _skill_name(call: dict[str, Any]) -> str | None:
    try:
        arguments = json.loads(call.get("arguments") or "{}")
    except json.JSONDecodeError:
        return None
    return arguments.get("skill_name") if isinstance(arguments, dict) else None
