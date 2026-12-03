"""Sessions and turns: everything between the harness and the web server."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from collections import deque
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agent_framework import (
    AgentResponseUpdate,
    AgentSession,
    Content,
    ContextWindowCompactionStrategy,
    FileSessionStore,
    Message,
    MessageInjectionMiddleware,
    create_always_approve_tool_response,
    create_always_approve_tool_with_arguments_response,
    enqueue_messages,
)
from openai import AuthenticationError

from .agent import LOOP_PREFIX, LOOP_PROGRESS_PREFIX, build_harness, create_client
from .config import Settings
from .openai_compaction import COMPACTION_STATUS, compaction_count, is_compaction
from .remote import RemoteServer, connect
from .telemetry import ContextMeter, current_session_id, install_tracing
from .tools import make_script_runner

logger = logging.getLogger(__name__)

# The app's own key in session.state. It is saved alongside the state of the harness providers.
APP_STATE = "harness_lab"

# Any shell command at all, so "always allow this tool" would approve commands nobody has read yet.
# Skill tools never ask at all (see agent.py).
NO_BLANKET_APPROVAL = {"run_shell"}

# Which feature each tool demonstrates, by tool-name prefix. Drives the checklist in the UI.
TOOL_FEATURES = {
    "todos_": "todos",
    "file_memory_": "session_memory",
    "recall_facts": "long_term_memory",
    "file_access_": "file_access",
    "load_skill": "skills",
    "read_skill_resource": "skills",
    "run_skill_script": "skills",
    "background_agents_": "background_agents",
    "run_shell": "shell",
    "web_search": "web_search",
    "render_chart": "visuals",
    "show_svg": "visuals",
}
# Tools from the MCP server, which only appear once a loaded skill grants them.
SKILL_TOOL_FEATURE = "skill_tools"
# Two or more skills loaded in the same session, to answer a question that spans their domains.
COMBINED_SKILLS_FEATURE = "skills_combined"
# The tax skill's script worked out a household's return from a file in the workspace.
HOUSEHOLD_SCRIPT, HOUSEHOLD_SCRIPT_FEATURE = "household_tax.py", "household_tax"

Decision = Literal["once", "always_tool", "always_args", "deny"]


class ConflictError(Exception):
    """The request isn't valid in the session's current state."""


@dataclass
class LiveSession:
    """A loaded session, plus the state that only exists while the server is running."""

    session: AgentSession
    task: asyncio.Task[None] | None = None
    error: str | None = None
    answers: dict[str, Content] = field(default_factory=dict)
    subscribers: set[asyncio.Queue[dict[str, Any]]] = field(default_factory=set)
    spans: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=60))
    # Reasoning items streaming in this run, by id: when each started and which summary part it's on.
    thinking: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    @property
    def app_state(self) -> dict[str, Any]:
        return self.session.state.setdefault(APP_STATE, {"pending": [], "usage": {}})

    def publish(self, kind: str, **data: Any) -> None:
        for queue in self.subscribers:
            queue.put_nowait({"kind": kind, **data})


class Catalog:
    """Session titles and feature progress. FileSessionStore can't list sessions, so we keep an index."""

    def __init__(self, path: Path) -> None:
        self._path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.sessions: dict[str, dict[str, str]] = data.get("sessions", {})
        self.features: set[str] = set(data.get("features", []))

    def save(self) -> None:
        temp = self._path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"sessions": self.sessions, "features": sorted(self.features)}, indent=2), encoding="utf-8"
        )
        os.replace(temp, self._path)


class Runtime:
    def __init__(self, settings: Settings, remote: RemoteServer, stack: AsyncExitStack) -> None:
        """Use `await Runtime.start(settings)`, which connects to the MCP server first."""
        self.settings = settings
        self.remote = remote
        self._stack = stack
        self.meter = ContextMeter()
        self.meter.on_usage = self._on_usage
        self.harness = build_harness(settings, create_client(settings), remote, middleware=[self.meter])
        self.store = FileSessionStore(settings.data_dir / "sessions")
        self.catalog = Catalog(settings.data_dir / "catalog.json")
        self.live: dict[str, LiveSession] = {}
        self._load_lock = asyncio.Lock()
        self._injector = next(m for m in self.harness.agent.middleware if isinstance(m, MessageInjectionMiddleware))
        install_tracing(self._on_span)

    @classmethod
    async def start(cls, settings: Settings, mcp_server: Any = None) -> Runtime:
        """Connect to the MCP server, then build the harness. `mcp_server` overrides settings.mcp_url."""
        stack = AsyncExitStack()
        try:
            run_script = make_script_runner(settings.workspace_dir)
            remote = await connect(mcp_server if mcp_server is not None else settings.mcp_url, stack, run_script)
            return cls(settings, remote, stack)
        except BaseException:
            await stack.aclose()
            raise

    # --- Sessions -------------------------------------------------------------------------------

    def list_sessions(self) -> list[dict[str, Any]]:
        rows = [
            {"id": sid, **meta, "running": sid in self.live and self.live[sid].running}
            for sid, meta in self.catalog.sessions.items()
        ]
        return sorted(rows, key=lambda row: row["updated"], reverse=True)

    async def create_session(self) -> str:
        session_id = uuid.uuid4().hex
        live = LiveSession(self.harness.agent.create_session(session_id=session_id))
        self.live[session_id] = live
        self.catalog.sessions[session_id] = {"title": "New session", "updated": _now()}
        await self._save(live)
        return session_id

    async def get(self, session_id: str) -> LiveSession:
        """Return a session, loading it from disk if this server hasn't used it yet."""
        async with self._load_lock:
            if session_id in self.live:
                return self.live[session_id]
            if session_id not in self.catalog.sessions:
                raise KeyError(session_id)
            session = await self.store.get(session_id)
            if session is None:
                raise KeyError(session_id)
            live = self.live[session_id] = LiveSession(session)
            self._convert_native_shell_calls(live)
            live.session.state.pop("agent_mode", None)  # Saved by older versions, which had modes.
            # The server may have stopped mid-turn. A pending approval is a valid place to resume
            # from; any other tool call without a result is not.
            if not live.app_state["pending"]:
                self._repair_history(live)
            if self._stored_messages(live):
                self._mark_feature(live, "sessions")
            return live

    async def rename_session(self, session_id: str, title: str) -> None:
        self.catalog.sessions[session_id]["title"] = title
        self.catalog.save()

    async def delete_session(self, session_id: str) -> None:
        live = await self.get(session_id)
        await self.stop(session_id)
        await self.harness.background.release_session(live.session)
        await self.store.delete(session_id)
        # delete_directory only removes empty folders, so delete the files first.
        for entry in await self.harness.session_memory.list_children(session_id):
            await self.harness.session_memory.delete(f"{session_id}/{entry.name}")
        await self.harness.session_memory.delete_directory(session_id)
        self.harness.visuals.delete_session(session_id)
        self.live.pop(session_id, None)
        self.catalog.sessions.pop(session_id, None)
        self.catalog.save()
        live.publish("deleted")

    async def _save(self, live: LiveSession) -> None:
        session_id = live.session.session_id
        if session_id not in self.catalog.sessions:
            return  # Deleted while its turn was finishing.
        await self.store.set(session_id, live.session)
        self.catalog.sessions[session_id]["updated"] = _now()
        self.catalog.save()

    async def _save_during_turn(self, live: LiveSession) -> None:
        """Save without ending the turn if it fails. The UI shows the error instead."""
        try:
            await self._save(live)
        except Exception as exc:
            logger.exception("Could not save session %s", live.session.session_id)
            live.error = f"This session couldn't be saved, so recent changes may be lost on restart. {exc}"

    # --- Turns ----------------------------------------------------------------------------------

    async def send(self, session_id: str, text: str) -> str:
        """Start a turn or, if one is already running, inject the message into it."""
        live = await self.get(session_id)
        if live.app_state["pending"] and not live.running:
            raise ConflictError("Answer the pending approval first.")
        if live.running:
            # Message injection: the agent sees this before its next model call in the same turn.
            enqueue_messages(live.session, Message(role="user", contents=[text]))
            self._mark_feature(live, "injection")
            live.publish("user", text=text, injected=True)
            return "injected"
        if self.catalog.sessions[session_id]["title"] == "New session":
            self.catalog.sessions[session_id]["title"] = text[:60]
        live.publish("user", text=text, injected=False)
        self._start(live, [Message(role="user", contents=[text])])
        return "started"

    async def answer_approval(self, session_id: str, request_id: str, decision: Decision) -> None:
        live = await self.get(session_id)
        if live.running:
            raise ConflictError("The agent is still running.")
        pending = {item["id"]: Content.from_dict(item) for item in live.app_state["pending"]}
        request = pending.get(request_id)
        if request is None or request_id in live.answers:
            raise ConflictError("That approval is no longer pending.")
        if decision == "always_tool" and request.function_call.name in NO_BLANKET_APPROVAL:
            raise ConflictError("Shell commands can't be approved for every future call.")

        if decision == "always_tool":
            response = create_always_approve_tool_response(request)
        elif decision == "always_args":
            response = create_always_approve_tool_with_arguments_response(request)
        else:
            response = request.to_function_approval_response(approved=decision == "once")
        live.answers[request_id] = response

        if live.answers.keys() >= pending.keys():  # The turn resumes once everything is answered.
            answers = list(live.answers.values())
            live.answers.clear()
            live.app_state["pending"] = []
            self._start(live, [Message(role="user", contents=answers)])
        else:
            await self._publish_state(live)

    async def stop(self, session_id: str) -> None:
        live = await self.get(session_id)
        if live.task and live.running:
            live.task.cancel()
            await asyncio.wait([live.task])

    async def revoke_rule(self, session_id: str, index: int) -> None:
        live = await self.get(session_id)
        if live.running:
            raise ConflictError("Wait for the agent to finish first.")
        rules = live.session.state.get("tool_approval", {}).get("rules", [])
        if not 0 <= index < len(rules):
            raise KeyError(index)
        del rules[index]
        await self._save(live)
        await self._publish_state(live)

    async def shutdown(self) -> None:
        for session_id, live in list(self.live.items()):
            await self.stop(session_id)
            await self.harness.background.release_session(live.session)
        await self._stack.aclose()  # Closes the MCP connection.

    def _start(self, live: LiveSession, messages: list[Message]) -> None:
        live.error = None
        live.thinking.clear()
        live.task = asyncio.create_task(self._run_turn(live, messages))

    async def _run_turn(self, live: LiveSession, messages: list[Message]) -> None:
        current_session_id.set(live.session.session_id)
        live.publish("running", running=True)
        facts_before = self.harness.long_term.facts()
        try:
            while True:
                stream = self.harness.agent.run(messages, stream=True, session=live.session)
                async for update in stream:
                    await self._on_update(live, update)
                response = await stream.get_final_response()
                pending = [c for c in response.user_input_requests if c.type == "function_approval_request"]
                if pending:
                    self._mark_feature(live, "approvals")
                live.app_state["pending"] = [request.to_dict() for request in pending]
                # A message can arrive just after the last model call. Run again so it isn't stranded.
                if pending or not self._injector.get_pending_messages(live.session):
                    break
                messages = []
        except asyncio.CancelledError:
            live.error = "Stopped."
            self._repair_history(live)
        except Exception as exc:
            if _is_auth_error(exc):
                live.error = (
                    "OpenAI rejected the API key (401). If you changed OPENAI_API_KEY recently, "
                    "restart the server from a new terminal so it picks up the new key."
                )
            else:
                logger.exception("Turn failed")
                live.error = f"{type(exc).__name__}: {exc}"
            self._repair_history(live)
        finally:
            live.task = None
            stored = self._stored_messages(live)
            if compaction_count(stored) or any(m.additional_properties.get("_excluded") for m in stored):
                self._mark_feature(live, "compaction")
            if self._ran_household_script(live):
                self._mark_feature(live, HOUSEHOLD_SCRIPT_FEATURE)
            # Long-term memory mostly works without tool calls: facts are saved after a message and sent before a run.
            memory_state = live.session.state.get(self.harness.long_term.source_id, {})
            if memory_state.get("used") or self.harness.long_term.facts() != facts_before:
                self._mark_feature(live, "long_term_memory")
            await self._save_during_turn(live)
            await self._publish_state(live)
            live.publish("done")

    async def _on_update(self, live: LiveSession, update: AgentResponseUpdate) -> None:
        if status := (update.additional_properties or {}).get(COMPACTION_STATUS):
            live.publish("compaction", status=status)  # OpenAI's server-side compaction: see openai_compaction.py.
            if status == "compacted":
                self._mark_feature(live, "compaction")
        for content in update.contents:
            # Streamed pieces normally add to what came before. "replace" means this is the full value.
            replace = content.merge_mode == "replace"
            if content.type == "text" and content.text:
                if update.role != "user":
                    phase = content.additional_properties.get("phase")  # "commentary": a progress note.
                    live.publish("text", text=content.text, replace=replace, phase=phase)
                elif content.text.startswith(LOOP_PREFIX):
                    self._mark_feature(live, "loop")
                    live.publish("loop", text=content.text.removeprefix(LOOP_PREFIX))
            elif content.type == "text_reasoning" and update.role != "user":
                self._on_reasoning(live, content)
            elif content.type == "function_call":
                if content.name:
                    self._mark_tool(live, content.name)
                args = _as_text(content.arguments)
                live.publish("tool_call", id=content.call_id, name=content.name, args=args, replace=replace)
            elif content.type == "function_result":
                live.publish("tool_result", id=content.call_id, result=_as_text(content.result))
                if len(live.session.state.get(self.harness.skill_tools.source_id, {}).get("granted", {})) > 1:
                    self._mark_feature(live, COMBINED_SKILLS_FEATURE)
                await self._save_during_turn(live)  # A crash loses at most the current step.
                await self._publish_state(live)

    def _on_reasoning(self, live: LiveSession, content: Content) -> None:
        """Keep the model's reasoning summary, one block per reasoning item, and stream it to the UI.

        The app keeps its own copy in session state because the saved history can't be used for this.
        OpenAI ends each paragraph of a summary by sending that paragraph's full text as a "replace",
        and the framework applies it to the whole item, so the history keeps only the last paragraph.
        The deltas already carry every word, so the replaces are ignored here.
        """
        if not content.id:
            return
        record = live.app_state.setdefault("reasoning", {}).setdefault(content.id, {"text": "", "seconds": 0})
        timing = live.thinking.setdefault(content.id, {"started": time.monotonic(), "part": None})
        text = ""
        if content.text and content.merge_mode != "replace":
            part = getattr(content.raw_representation, "summary_index", None)
            if record["text"] and part != timing["part"]:
                text = "\n\n"  # A new paragraph of the summary.
            timing["part"] = part
            text += content.text
        elif content.text and not record["text"]:
            text = content.text  # A provider that sends only the full text.
        record["text"] += text
        # From the reasoning item's first event to its last: about how long the model thought.
        record["seconds"] = round(time.monotonic() - timing["started"])
        live.publish("reasoning", id=content.id, text=text, seconds=record["seconds"])

    def _repair_history(self, live: LiveSession) -> None:
        """Give every unanswered tool call a result.

        Stopping mid-tool leaves a function_call with no matching result in the saved history.
        OpenAI rejects that on every later request, so without this the session is unusable.
        """
        live.app_state["pending"] = []
        live.answers.clear()
        messages = self._stored_messages(live)
        answered = {c.call_id for m in messages for c in m.contents if c.type == "function_result"}
        repaired: list[Message] = []
        for message in messages:
            repaired.append(message)
            missing = [c for c in message.contents if c.type == "function_call" and c.call_id not in answered]
            if missing:
                note = "Interrupted before a result was received. It may or may not have taken effect."
                repaired.append(
                    Message(role="tool", contents=[Content.from_function_result(c.call_id, result=note) for c in missing])
                )
        if len(repaired) != len(messages):
            live.session.state[self.harness.history.source_id]["messages"] = repaired

    def _convert_native_shell_calls(self, live: LiveSession) -> None:
        """Let sessions saved by the first version of this app continue.

        They contain shell calls in OpenAI's native format, which can't be replayed after a reload
        (see LocalHistoryOpenAIClient). Without this metadata, they're sent as normal function calls.
        """
        contents = [content for message in self._stored_messages(live) for content in message.contents]
        shell_ids = {c.call_id for c in contents if c.type == "function_call" and c.name == "run_shell"}
        for content in contents:
            if content.type in ("function_call", "function_result") and content.call_id in shell_ids:
                content.additional_properties = {
                    key: value for key, value in content.additional_properties.items() if not key.startswith("openai")
                }

    # --- Observability --------------------------------------------------------------------------

    def _on_usage(self, session_id: str, usage: dict[str, Any]) -> None:
        if live := self.live.get(session_id):
            totals = live.app_state["usage"]
            totals["context"] = usage.get("input_token_count") or 0
            totals["context_cached"] = usage.get("cache_read_input_token_count") or 0  # Of the last call.
            for key in ("input", "output"):
                totals[key] = totals.get(key, 0) + (usage.get(f"{key}_token_count") or 0)
            totals["cached"] = totals.get("cached", 0) + (usage.get("cache_read_input_token_count") or 0)
            # Writes cost more than ordinary input (1.25x for the default 30 minutes), reads much less.
            totals["written"] = totals.get("written", 0) + (usage.get("cache_creation_input_token_count") or 0)
            live.publish("usage", usage=dict(totals))

    def _on_span(self, session_id: str, span: dict[str, Any]) -> None:
        if live := self.live.get(session_id):
            live.spans.append(span)
            self._mark_feature(live, "telemetry")
            live.publish("span", span=span)

    def _ran_household_script(self, live: LiveSession) -> bool:
        """Whether the tax skill's household script ran successfully in this session."""
        contents = [c for m in self._stored_messages(live) for c in m.contents]
        calls = {
            c.call_id
            for c in contents
            if c.type == "function_call" and c.name == "run_skill_script" and HOUSEHOLD_SCRIPT in _as_text(c.arguments)
        }
        return any(
            c.type == "function_result" and c.call_id in calls and '"error"' not in _as_text(c.result)[:40]
            for c in contents
        )

    def _mark_tool(self, live: LiveSession, name: str) -> None:
        if self.harness.skill_tools.is_skill_tool(name):
            self._mark_feature(live, SKILL_TOOL_FEATURE)
        for prefix, feature in TOOL_FEATURES.items():
            if name.startswith(prefix):
                self._mark_feature(live, feature)

    def _mark_feature(self, live: LiveSession, feature: str) -> None:
        if feature not in self.catalog.features:
            self.catalog.features.add(feature)
            self.catalog.save()
            live.publish("features", features=sorted(self.catalog.features))

    # --- What the UI shows ----------------------------------------------------------------------

    def _stored_messages(self, live: LiveSession) -> list[Message]:
        return live.session.state.get(self.harness.history.source_id, {}).get("messages", [])

    async def _publish_state(self, live: LiveSession) -> None:
        if live.subscribers:
            live.publish("state", state=await self.snapshot(live))

    async def snapshot(self, live: LiveSession) -> dict[str, Any]:
        harness, session = self.harness, live.session
        todos = await harness.todos.store.load_items(session, source_id=harness.todos.source_id)
        stored = self._stored_messages(live)
        pending = []
        for item in live.app_state["pending"]:
            request = Content.from_dict(item)
            if request.id not in live.answers:
                call = request.function_call
                item = {
                    "id": request.id,
                    "tool": call.name,
                    "args": _as_text(call.arguments),
                    "allow_always_tool": call.name not in NO_BLANKET_APPROVAL,
                }
                pending.append(item)
        return {
            "running": live.running,
            "error": live.error,
            "todos": [todo.to_dict(exclude_none=False) for todo in todos],
            "pending": pending,
            "rules": session.state.get("tool_approval", {}).get("rules", []),
            "memory_files": await self._memory_files(session.session_id),
            "facts": harness.long_term.facts(),
            "facts_used": session.state.get(harness.long_term.source_id, {}).get("used", []),
            "workspace_files": await self._workspace_files(),
            "background": session.state.get(harness.background.source_id, {}).get("tasks", []),
            "skill_grants": {
                skill: grant["tools"]
                for skill, grant in session.state.get(harness.skill_tools.source_id, {}).get("granted", {}).items()
            },
            "skills": self._skills_view(live),
            "usage": live.app_state["usage"],
            "context_window": self.settings.context_window,
            "reply_tokens": self.settings.max_output_tokens,
            "input_budget": self.settings.input_budget,
            "compaction": self.settings.compaction,
            "compaction_thresholds": self._compaction_thresholds(),
            "messages": len(stored),
            "compacted": sum(bool(m.additional_properties.get("_excluded")) for m in stored),
            "openai_compactions": compaction_count(stored),
            "spans": list(live.spans),
            "features": sorted(self.catalog.features),
        }

    def _compaction_thresholds(self) -> list[dict[str, Any]]:
        """Where compaction acts, in input tokens, for the Context panel's meter."""
        budget = self.settings.input_budget
        if self.settings.compaction == "openai":
            return [{"tokens": budget, "action": "OpenAI compacts the conversation"}]
        # The framework's defaults, from ContextWindowCompactionStrategy.
        strategy = ContextWindowCompactionStrategy
        return [
            {"tokens": int(budget * strategy.DEFAULT_TOOL_EVICTION_THRESHOLD), "action": "older tool results are shortened"},
            {"tokens": int(budget * strategy.DEFAULT_TRUNCATION_THRESHOLD), "action": "the oldest messages are dropped"},
        ]

    def _skills_view(self, live: LiveSession) -> list[dict[str, Any]]:
        """How far each MCP skill has been loaded into this session's context, for the Skills panel.

        Progressive disclosure has three levels: every skill's name and description is always in the
        instructions; SKILL.md enters the conversation when the agent loads it; and its files enter only
        when the agent reads or runs one. Loading a skill also adds the tools it grants. Compaction can
        later drop a tool result from what the model sees, so each item says whether it's still there.
        """
        calls: dict[str, Content] = {}
        results: dict[str, tuple[str, bool]] = {}  # call id -> (result text, still sent to the model)
        tool_uses: dict[str, int] = {}
        for message in self._stored_messages(live):
            in_context = not message.additional_properties.get("_excluded")
            for content in message.contents:
                if content.type == "function_call" and content.call_id:
                    calls[content.call_id] = content
                    tool_uses[content.name or ""] = tool_uses.get(content.name or "", 0) + 1
                elif content.type == "function_result" and content.call_id:
                    results[content.call_id] = (_as_text(content.result), in_context)
        waiting = {Content.from_dict(item).function_call.call_id for item in live.app_state["pending"]}

        # What happened to each skill and file: "waiting" (for approval), "in_context" or "compacted".
        events: dict[tuple[str, str], str] = {}
        for call_id, call in calls.items():
            if call.name not in ("load_skill", "read_skill_resource", "run_skill_script"):
                continue
            arguments = call.parse_arguments() or {}
            skill = self.remote.skills.find(arguments.get("skill_name"))
            if skill is None:
                continue
            file = arguments.get("resource_name") or arguments.get("script_name") or "SKILL.md"
            key = (skill.frontmatter.name, str(file).strip())
            if call_id in waiting:
                events.setdefault(key, "waiting")
            elif call_id in results and not results[call_id][0].startswith("Error"):
                # The latest successful use wins, so a re-read after compaction shows as in context again.
                events[key] = "in_context" if results[call_id][1] else "compacted"

        granted = live.session.state.get(self.harness.skill_tools.source_id, {}).get("granted", {})
        view = []
        for name, skill in sorted(self.remote.skills.skills.items()):
            grant = granted.get(name)
            granted_now = bool(grant and grant.get("digest") == skill.digest)
            files = [
                {
                    "name": file,
                    "kind": _skill_file_kind(file),
                    "tokens": ref.size // 4,  # A rough estimate: about 4 bytes per token.
                    "state": events.get((name, file), "available"),
                }
                for file, ref in sorted(skill.files.items(), key=lambda item: (item[0] != "SKILL.md", item[0]))
            ]
            view.append({
                "name": name,
                "description": skill.frontmatter.description,
                "advertised_tokens": (len(name) + len(skill.frontmatter.description)) // 4 + 10,
                "files": files,
                "tools": [
                    {"name": tool, "uses": tool_uses.get(tool, 0), "state": "in_context" if granted_now else "hidden"}
                    for tool in skill.tool_names
                ],
            })
        return view

    async def _memory_files(self, session_id: str) -> list[str]:
        entries = await self.harness.session_memory.list_children(session_id)
        return sorted(
            e.name
            for e in entries
            if e.type == "file" and e.name != "memories.md" and not e.name.endswith("_description.md")
        )

    async def _workspace_files(self, directory: str = "", depth: int = 0) -> list[str]:
        files: list[str] = []
        for entry in await self.harness.workspace.list_children(directory):
            path = f"{directory}/{entry.name}" if directory else entry.name
            if entry.type == "file":
                files.append(path)
            elif depth < 3:
                files.extend(await self._workspace_files(path, depth + 1))
        return sorted(files)[:200]

    async def read_file(self, session_id: str, area: str, name: str) -> str | None:
        # The stores reject path traversal and symlinks, so `name` can't escape its folder.
        if area == "workspace":
            return await self.harness.workspace.read(name)
        return await self.harness.session_memory.read(f"{session_id}/{name}")

    def transcript(self, live: LiveSession) -> list[dict[str, Any]]:
        """Rebuild the conversation from saved history. Used when a session opens or a turn ends."""
        items: list[dict[str, Any]] = []
        calls: dict[str, dict[str, Any]] = {}
        reasoning = live.app_state.get("reasoning", {})
        shown_reasoning: set[str] = set()
        for message in self._stored_messages(live):
            for content in message.contents:
                if content.type == "text_reasoning" and message.role != "user":
                    # Reasoning without a summary (encrypted only) has nothing to show.
                    record = reasoning.get(content.id or "")
                    if record and content.id not in shown_reasoning:
                        shown_reasoning.add(content.id)
                        items.append({"kind": "thinking", "text": record["text"], "seconds": record["seconds"]})
                elif content.type == "text" and content.text:
                    if message.role != "user":
                        phase = content.additional_properties.get("phase")
                        items.append({"kind": "assistant", "text": content.text, "phase": phase})
                    elif content.text.startswith(LOOP_PREFIX):
                        items.append({"kind": "loop", "text": content.text.removeprefix(LOOP_PREFIX)})
                    elif not content.text.startswith(LOOP_PROGRESS_PREFIX):
                        items.append({"kind": "user", "text": content.text})
                elif content.type == "function_call" and content.call_id not in calls:
                    item = {
                        "kind": "tool",
                        "id": content.call_id,  # A turn resumed after an approval sends the result by this id.
                        "name": content.name,
                        "args": _as_text(content.arguments),
                        "result": None,
                    }
                    calls[content.call_id] = item
                    items.append(item)
                elif content.type == "function_result" and content.call_id in calls:
                    calls[content.call_id]["result"] = _as_text(content.result)
                elif is_compaction(content):
                    items.append({"kind": "compaction"})
                elif content.type == "search_tool_call":  # Only in sessions from earlier versions.
                    items.append({"kind": "search"})
        return items


def _skill_file_kind(file: str) -> str:
    if file == "SKILL.md":
        return "instructions"
    return "script" if file.startswith("scripts/") else "resource"


def _is_auth_error(exc: BaseException | None) -> bool:
    """Look through the causes too: the framework wraps the OpenAI SDK's exceptions in its own."""
    while exc is not None:
        if isinstance(exc, AuthenticationError):
            return True
        exc = exc.__cause__
    return False


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _now() -> str:
    return datetime.now(UTC).isoformat()
