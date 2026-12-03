"""The harness itself. Start reading here: everything else in the project supports this file."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from agent_framework import (
    Agent,
    AgentResponse,
    BackgroundAgentsProvider,
    ChatMiddleware,
    ChatResponseUpdate,
    Content,
    FileAccessProvider,
    FileSystemAgentFileStore,
    FunctionTool,
    InMemoryHistoryProvider,
    Message,
    SkillsProvider,
    TodoProvider,
    create_harness_agent,
    todos_remaining,
    todos_remaining_message,
)
from agent_framework.openai import OpenAIChatClient, OpenAIEmbeddingClient
from agent_framework.tools import LocalShellTool

from .config import Settings
from .current_date import CurrentDateProvider
from .long_term_memory import LongTermMemoryProvider
from .openai_compaction import (
    COMPACTION_STATUS,
    CompactingHistoryProvider,
    compaction_content,
    compaction_item,
    is_compaction,
    since_latest_compaction,
)
from .prompt_cache import lay_out_request, mark_user_messages, per_run_context_last
from .remote import RemoteServer
from .remote_skills import SkillToolGrants
from .tools import make_publish_report, make_web_search, minimal_env
from .visuals import ShowVisuals, VisualStore

# The loop injects user-role messages. These prefixes let the UI tell them apart from things the
# user typed. We add the first one ourselves; the second is the framework's own progress log.
LOOP_PREFIX = "[Automatic loop] "
LOOP_PROGRESS_PREFIX = "Progress so far:"

# Where LocalHistoryOpenAIClient keeps each message's phase while a response streams. It goes in the
# request's own options, so it lasts for one request and is never sent to OpenAI.
_MESSAGE_PHASES = "_harness_lab_message_phases"

# The agent's instructions (AGENT_INSTRUCTIONS in earlier versions) come from the MCP server: see
# remote.py and lab_mcp_server/agent-instructions.md. Keep them general. The harness already lists each
# skill and background agent, using their own descriptions, so adding one doesn't mean editing them.


@dataclass
class Harness:
    """The agent, plus the parts the UI needs to inspect."""

    agent: Agent[Any]
    todos: TodoProvider
    history: InMemoryHistoryProvider
    session_memory: FileSystemAgentFileStore
    workspace: FileSystemAgentFileStore
    long_term: LongTermMemoryProvider
    background: BackgroundAgentsProvider
    skill_tools: SkillToolGrants
    visuals: VisualStore


class LocalHistoryOpenAIClient(OpenAIChatClient):
    """An OpenAIChatClient whose shell calls still work after a session is saved and reloaded.

    Normally, get_shell_tool() uses OpenAI's native shell format. To replay one of those calls from
    local history, the client needs OpenAI's original response object, which isn't saved. With
    store=False, a session that has used the shell then fails with "Stateless replay cannot
    reconstruct shell_call" after a restart. Ordinary function calls don't need that object.
    """

    # Set by build_harness, for prompt_cache.py: the history provider's source id, each skill's tools, and
    # whether to add explicit cache breakpoints (and declare skill tools where they were granted).
    history_source_id: str = "in_memory"
    skill_tools: Mapping[str, Sequence[str]] = {}
    cache_breakpoints: bool = False

    @staticmethod
    def get_shell_tool(*, func: FunctionTool, **kwargs: Any) -> FunctionTool:
        func.kind = None  # Declares it to OpenAI as a normal function. Approval still applies.
        return func

    def _parse_chunk_from_openai(
        self, event: Any, options: dict[str, Any], function_call_ids: dict[int, tuple[str, str]], **kwargs: Any
    ) -> ChatResponseUpdate:
        """Tag streamed text with its message's phase, so the UI knows interim text as it arrives.

        Newer OpenAI models label each message `commentary` (a progress note between tool calls) or
        `final_answer`. The framework ignores the label, and only the event that opens a message
        carries it; the text deltas that follow only name the message's item id. The tag ends up in
        the text's additional_properties["phase"], which the saved history keeps, and
        _prepare_message_for_openai sends it back with later requests.
        """
        update = super()._parse_chunk_from_openai(event, options=options, function_call_ids=function_call_ids, **kwargs)
        phases: dict[str, str | None] = options.setdefault(_MESSAGE_PHASES, {})
        item = getattr(event, "item", None)
        if event.type == "response.output_item.added" and getattr(item, "type", None) == "message":
            phases[item.id] = getattr(item, "phase", None)
        if phase := phases.get(getattr(event, "item_id", None) or getattr(item, "id", None) or ""):
            for content in update.contents:
                if content.type == "text":
                    content.additional_properties["phase"] = phase
        # OpenAI's server-side compaction (see openai_compaction.py). The framework drops these items.
        if event.type == "response.compaction.compacting" or (
            event.type == "response.output_item.added" and getattr(item, "type", None) == "compaction"
        ):
            update.additional_properties[COMPACTION_STATUS] = "compacting"
        elif event.type == "response.output_item.done" and getattr(item, "type", None) == "compaction":
            update.contents.append(compaction_content(item))
            update.additional_properties[COMPACTION_STATUS] = "compacted"
        return update

    def _prepare_messages_for_openai(self, chat_messages: Sequence[Message], **kwargs: Any) -> list[dict[str, Any]]:
        """Leave out whatever the latest compaction item replaced, and order the rest for the prompt cache."""
        messages = per_run_context_last(since_latest_compaction(chat_messages), self.history_source_id)
        if self.cache_breakpoints:
            messages = mark_user_messages(messages, self.history_source_id)
        return super()._prepare_messages_for_openai(messages, **kwargs)

    async def _prepare_options(self, messages: Sequence[Message], options: Mapping[str, Any]) -> dict[str, Any]:
        """Lay out the finished request for OpenAI's prompt cache. See prompt_cache.py."""
        run_options = await super()._prepare_options(messages, options)
        lay_out_request(run_options, skill_tools=self.skill_tools, breakpoints=self.cache_breakpoints)
        return run_options

    def _prepare_message_for_openai(self, message: Message, **kwargs: Any) -> list[dict[str, Any]]:
        """Send each assistant message's phase back to OpenAI, which says dropping it can degrade performance.

        A message's text all goes into one assistant item, so that item gets the phase of its last
        labelled text. Messages saved without a phase are sent as before. Also sends back OpenAI's
        compaction items, which the framework doesn't know how to.
        """
        if not any(is_compaction(content) for content in message.contents):
            return self._with_phase(message, super()._prepare_message_for_openai(message, **kwargs))
        # A compaction item is an input item of its own, so it splits the message's other contents.
        prepare = super()._prepare_message_for_openai
        items: list[dict[str, Any]] = []
        run: list[Content] = []

        def flush() -> None:
            if run:
                part = Message(message.role, list(run), additional_properties=dict(message.additional_properties))
                items.extend(self._with_phase(part, prepare(part, **kwargs)))
                run.clear()

        for content in message.contents:
            if is_compaction(content):
                flush()
                items.append(compaction_item(content))
            else:
                run.append(content)
        flush()
        return items

    @staticmethod
    def _with_phase(message: Message, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        phases = [c.additional_properties.get("phase") for c in message.contents if c.type == "text"]
        if message.role == "assistant" and (phase := next((p for p in reversed(phases) if p), None)):
            for item in items:
                if item.get("type") == "message" and item.get("role") == "assistant":
                    item["phase"] = phase
        return items


def create_client(settings: Settings) -> OpenAIChatClient:
    # Reads OPENAI_API_KEY from the environment and uses the OpenAI Responses API.
    return LocalHistoryOpenAIClient(model=settings.model)


# Don't pass looping_modes: with modes turned off, the framework treats every session as being in
# "plan" mode, so looping_modes=["execute"] would quietly stop the loop from ever running.
_todos_are_open = todos_remaining()


async def _should_loop(*, last_result: AgentResponse, **kwargs: Any) -> bool:
    """Continue while todos are open and the agent is still completing them.

    todos_remaining() alone can't tell unfinished work from an agent that's waiting for the user.
    Todos carry over between requests, so it would also nudge an agent that had just planned and
    asked for approval, or that answered something unrelated while old todos were open.
    """
    made_progress = any(
        content.type == "function_call" and content.name == "todos_complete"
        for message in last_result.messages
        for content in message.contents
    )
    return made_progress and await _todos_are_open(last_result=last_result, **kwargs)


async def _loop_message(**kwargs: Any) -> str | None:
    message = await todos_remaining_message(**kwargs)
    if not message:
        return None
    # The loop sends this with the user role, so make clear that the user didn't write it.
    return (
        f"{LOOP_PREFIX}{message}\n\nThis is an automatic reminder. It is not from the user and does not approve "
        "anything. If you need the user's approval or an answer, end your reply and ask them instead."
    )


def build_harness(
    settings: Settings,
    client: OpenAIChatClient,
    remote: RemoteServer,
    middleware: Sequence[ChatMiddleware] = (),
) -> Harness:
    for directory in (settings.data_dir, settings.workspace_dir):
        directory.mkdir(parents=True, exist_ok=True)

    # IMPORTANT: OpenAIChatClient stores conversations on OpenAI's servers by default. If it does,
    # the harness skips loading local history (it only logs a warning), so local sessions and
    # compaction stop working as intended. store=False makes the session the source of truth.
    options: dict[str, Any] = {"store": False}

    todos = TodoProvider()
    # skip_excluded: compacted messages stay in the saved transcript but aren't sent to the model.
    # CompactingHistoryProvider also excludes whatever an OpenAI compaction item has replaced.
    history = CompactingHistoryProvider(skip_excluded=True)
    session_memory = FileSystemAgentFileStore(settings.data_dir / "session-memory")
    workspace = FileSystemAgentFileStore(settings.workspace_dir)
    # Skills and their tools come from the MCP server. Each skill's tools stay hidden until it's loaded.
    skill_tools = SkillToolGrants(remote.skills, remote.tools)
    # The SVG images a tool returns (the data-visualization skill's) are saved and shown in the app.
    visuals = VisualStore(settings.data_dir / "visuals")
    long_term = LongTermMemoryProvider(
        settings.data_dir / "long-term-memory",
        user_id=settings.user_id,
        chat_client=client,
        embedding_client=OpenAIEmbeddingClient(model=settings.embedding_model),
        token_budget=settings.memory_token_budget,
        ignore_prefixes=(LOOP_PREFIX, LOOP_PROGRESS_PREFIX),
        history_source_id=history.source_id,
    )

    # Background agents are ordinary agents. They don't need a harness of their own.
    background_agents = [
        Agent(
            client,
            "Research the question you are given. Return concise findings and include sources when you have them.",
            name="Researcher",
            description="Researches a self-contained question, using web search when available.",
            tools=[client.get_web_search_tool()],
            default_options=options,
            context_providers=[CurrentDateProvider()],
        ),
        Agent(
            client,
            "Review the draft you are given. List its most important weaknesses and how to fix each one.",
            name="Critic",
            description="Reviews a draft and suggests specific improvements.",
            default_options=options,
            context_providers=[CurrentDateProvider()],
        ),
    ]

    # Lay requests out for OpenAI's prompt cache (prompt_cache.py). The client is shared by every agent.
    if isinstance(client, LocalHistoryOpenAIClient):
        client.history_source_id = history.source_id
        client.skill_tools = {name: skill.tool_names for name, skill in remote.skills.skills.items()}
        client.cache_breakpoints = settings.prompt_cache == "full"

    # Only the main agent's reasoning is shown, so only it asks for summaries. OpenAI streams them
    # as text_reasoning content (see Runtime._on_reasoning).
    # A stable key per user. From GPT-5.6 it mainly separates cache accounting; for earlier models it also
    # keeps one user's requests on the machines that hold their cache. Every session starts with the same
    # tools and instructions, so they share it.
    main_options = {**options, "prompt_cache_key": f"harness-lab:{settings.user_id}"}
    if settings.reasoning_summary != "off":
        main_options["reasoning"] = {"summary": settings.reasoning_summary}
    # With HARNESS_COMPACTION=openai, OpenAI compacts the main agent's context once a request's input
    # passes the budget. Background agents work on one short task each, so they never need it.
    if settings.compaction == "openai":
        main_options["context_management"] = [{"type": "compaction", "compact_threshold": settings.input_budget}]

    agent = create_harness_agent(
        client,
        name="HarnessLab",
        agent_instructions=remote.instructions,
        tools=[make_publish_report(settings.data_dir / "outbox"), make_web_search(client)],
        # The harness can add OpenAI's hosted search itself. make_web_search explains why we don't use it.
        disable_web_search=True,
        default_options=main_options,
        # --- On by default; passed explicitly so the UI can read their state ---
        history_provider=history,
        todo_provider=todos,
        # --- Plan and execute modes: off. The agent always works as it would in execute mode ---
        disable_mode=True,
        file_memory_store=session_memory,
        # --- Compaction: only active when both limits are set. With OpenAI's compaction, the
        # framework's is off: the two would each drop messages the other relies on ---
        max_context_window_tokens=settings.context_window,
        max_output_tokens=settings.max_output_tokens,
        disable_compaction=settings.compaction == "openai",
        # --- Opt-in: shared file access ---
        file_access_store=workspace,
        # --- Opt-in: skills, from the MCP server (see remote_skills.py). Loading a skill, reading its
        # files and running its scripts never ask: these tools aren't approval requests at all ---
        skills_provider=SkillsProvider(
            remote.skills,
            disable_load_skill_approval=True,
            disable_read_skill_resource_approval=True,
            disable_run_skill_script_approval=True,
        ),
        # --- Opt-in: background agents ---
        background_agents=background_agents,
        background_agents_wait_timeout_seconds=120,
        # --- Opt-in: shell ---
        shell_executor=_create_shell(settings) if settings.shell else None,
        # --- Approvals: reads run automatically; file writes, shell and publishing ask first ---
        auto_approval_rules=[FileAccessProvider.read_only_tools_auto_approval_rule],
        # --- Opt-in: keep going while the agent is completing its todos ---
        loop_should_continue=_should_loop,
        loop_next_message=_loop_message,
        loop_max_iterations=settings.loop_max_iterations,
        # --- Your own extensions ---
        context_providers=[CurrentDateProvider(), long_term, skill_tools],
        middleware=[*middleware, ShowVisuals(visuals)],
    )
    background = next(p for p in agent.context_providers if isinstance(p, BackgroundAgentsProvider))
    return Harness(agent, todos, history, session_memory, workspace, long_term, background, skill_tools, visuals)


class SavableShellTool(LocalShellTool):
    """A LocalShellTool whose results can be saved by FileSessionStore.

    In agent-framework-tools 1.0.0b261112, shell output is a private subclass of `str`. The store
    only accepts plain `str`, so one finished command would make the whole session impossible to
    save. Don't use register_state_type() for this, even though the error suggests it: the text
    is saved as a nested object and comes back as a dict.
    """

    def as_function(self, **kwargs: Any) -> FunctionTool:
        function = super().as_function(**kwargs)
        parse = function.result_parser

        def parse_as_plain_text(result: Any) -> str | list[Content]:
            parsed = parse(result)
            if isinstance(parsed, str):
                return str(parsed)
            for content in parsed:
                if content.text is not None:
                    content.text = str(content.text)  # str() turns the subclass into a plain str.
            return parsed

        function.result_parser = parse_as_plain_text
        return function


def _create_shell(settings: Settings) -> SavableShellTool:
    return SavableShellTool(
        # One agent serves every session. A persistent shell would leak state between them.
        mode="stateless",
        # This sets the starting folder. It is NOT a sandbox: an approved command can still reach
        # the rest of the machine. Approval is the security boundary, so it must stay on.
        workdir=settings.workspace_dir,
        approval_mode="always_require",
        # Keeps OPENAI_API_KEY out of the environment that commands can see.
        clean_env=True,
        env=minimal_env(),
        timeout=30,
    )
