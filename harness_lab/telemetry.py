"""Observability: per-call token usage, and the harness's OpenTelemetry spans shown in the UI."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from agent_framework import ChatContext, ChatMiddleware, ChatResponse, ResponseStream
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider

# The session whose turn is running, so spans can be matched to it. Tasks started during a turn (background agents) inherit it.
current_session_id: ContextVar[str | None] = ContextVar("current_session_id", default=None)

UsageCallback = Callable[[str, dict[str, Any]], None]
SpanCallback = Callable[[str, dict[str, Any]], None]


class ContextMeter(ChatMiddleware):
    """Reports the token usage of each model call made by the main agent.

    The `usage` content in the agent's stream is cumulative across a turn's model calls, so it
    can't tell you how full the context is. Chat middleware runs once per model call, so it can.
    """

    def __init__(self) -> None:
        self.on_usage: UsageCallback | None = None

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        session = context.session

        def report(response: ChatResponse) -> ChatResponse:
            if self.on_usage and session and response.usage_details:
                self.on_usage(session.session_id, dict(response.usage_details))
            return response

        await call_next()
        # Attach to the stream itself. The harness's message injection starts streaming calls lazily,
        # after the pipeline has read `context.stream_result_hooks`, so hooks added there never run.
        if isinstance(context.result, ResponseStream):
            context.result.with_result_transform(report)
        elif context.result is not None:
            report(context.result)


class _SpanForwarder(SpanProcessor):
    """Forwards finished spans to the UI. In production, use an OTLP exporter instead."""

    def __init__(self, on_span: SpanCallback) -> None:
        self._on_span = on_span

    def on_end(self, span: ReadableSpan) -> None:
        session_id = current_session_id.get()
        if not session_id or span.start_time is None or span.end_time is None:
            return
        attributes = span.attributes or {}
        self._on_span(
            session_id,
            {
                "name": span.name,
                "ms": round((span.end_time - span.start_time) / 1_000_000),
                "error": span.status.status_code is trace.StatusCode.ERROR,
                "input_tokens": attributes.get("gen_ai.usage.input_tokens"),
                "output_tokens": attributes.get("gen_ai.usage.output_tokens"),
            },
        )


def install_tracing(on_span: SpanCallback) -> None:
    """The harness emits spans by default. They go nowhere until a tracer provider is set."""
    provider = TracerProvider()
    provider.add_span_processor(_SpanForwarder(on_span))
    trace.set_tracer_provider(provider)
