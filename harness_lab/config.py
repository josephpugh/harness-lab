"""Settings, resolved once at startup from environment variables and CLI flags."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name) or default)


@dataclass(frozen=True)
class Settings:
    model: str = field(default_factory=lambda: os.environ.get("OPENAI_MODEL") or "gpt-6-luna")
    # Long-term memory is shared by every session that has the same user id.
    user_id: str = field(default_factory=lambda: os.environ.get("HARNESS_USER_ID") or "local-user")
    # This is the *compaction budget*, not the model's real limit. A low value keeps costs down and
    # makes compaction easy to see; try 24000 to trigger it quickly.
    context_window: int = field(default_factory=lambda: _env_int("HARNESS_CONTEXT_WINDOW", 128_000))
    max_output_tokens: int = field(default_factory=lambda: _env_int("HARNESS_MAX_OUTPUT_TOKENS", 16_000))
    # Who compacts: "local" (the framework, on this machine, without a model call) or "openai" (OpenAI
    # summarizes the conversation itself, see openai_compaction.py). Both work towards the same budget:
    # context_window - max_output_tokens tokens of input.
    compaction: str = field(default_factory=lambda: os.environ.get("HARNESS_COMPACTION") or "local")
    # How requests are laid out for OpenAI's prompt cache (see prompt_cache.py): "full" adds explicit cache
    # breakpoints and declares skill tools where the skill was loaded, which need GPT-5.6 or later. "basic"
    # only keeps the order of a request cache-friendly.
    prompt_cache: str = field(default_factory=lambda: os.environ.get("HARNESS_PROMPT_CACHE") or "full")
    # Long-term memory: roughly how many tokens of facts each run gets (about 13 per fact), and the model
    # the agent's recall_facts searches use to rank the rest.
    memory_token_budget: int = field(default_factory=lambda: _env_int("HARNESS_MEMORY_TOKENS", 1500))
    embedding_model: str = field(
        default_factory=lambda: os.environ.get("OPENAI_EMBEDDING_MODEL") or "text-embedding-3-small"
    )
    # Ask OpenAI for summaries of the model's reasoning, so the UI can show its thinking as it works.
    # "auto", "concise" or "detailed"; "off" asks for none (needed for models that don't reason).
    reasoning_summary: str = field(default_factory=lambda: os.environ.get("HARNESS_REASONING_SUMMARY") or "auto")
    loop_max_iterations: int = 5
    shell: bool = False
    data_dir: Path = ROOT / "data"
    workspace_dir: Path = ROOT / "workspace"
    # The MCP server that supplies the agent's instructions, skills and skill tools (lab_mcp_server).
    mcp_url: str = field(default_factory=lambda: os.environ.get("HARNESS_MCP_URL") or "http://127.0.0.1:8001/mcp")

    @property
    def input_budget(self) -> int:
        """The most input tokens a request should carry. Compaction works to stay below it."""
        return self.context_window - self.max_output_tokens
