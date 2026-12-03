"""The HTTP API: thin routes over Runtime, plus a server-sent event stream for live updates."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import Settings
from .remote import INSTRUCTIONS_URI, RemoteServerError
from .runtime import ConflictError, Decision, LiveSession, Runtime

STATIC = Path(__file__).parent / "static"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class MessageBody(BaseModel):
    text: Text


class TitleBody(BaseModel):
    title: Title


class ApprovalBody(BaseModel):
    id: str
    decision: Decision


def create_app(settings: Settings, mcp_server: Any = None) -> FastAPI:
    """`mcp_server` overrides settings.mcp_url, for example with an in-process server in tests."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            app.state.runtime = await Runtime.start(settings, mcp_server)
        except RemoteServerError as exc:
            print(f"\n  {exc}\n", file=sys.stderr)
            raise SystemExit(1) from None
        yield
        await app.state.runtime.shutdown()

    app = FastAPI(title="Harness Lab", lifespan=lifespan)

    # This API can approve shell commands, and any website you visit can send requests to localhost.
    # The host check blocks DNS rebinding; the origin check blocks cross-site requests.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next: Any) -> Any:
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and origin != f"http://{request.headers.get('host')}":
            return JSONResponse({"detail": "Cross-origin requests are not allowed."}, status_code=403)
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            # Check for a newer page and script on every load, so an open tab never runs an old app.js.
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(ConflictError)
    async def conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def not_found(_: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse({"detail": "Not found."}, status_code=404)

    def runtime() -> Runtime:
        return app.state.runtime

    async def view(live: LiveSession) -> dict[str, Any]:
        return {"state": await runtime().snapshot(live), "transcript": runtime().transcript(live)}

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        return {
            "model": settings.model,
            "shell": settings.shell,
            "user_id": settings.user_id,
            # For the welcome screen: what the MCP server offers before any of it is loaded.
            "mcp_url": settings.mcp_url if mcp_server is None else "in-process",
            "instructions_uri": INSTRUCTIONS_URI,
            "skills": [
                {
                    "name": name,
                    "description": skill.frontmatter.description,
                    "tools": skill.tool_names,
                    "files": sorted(skill.files),
                }
                for name, skill in sorted(runtime().remote.skills.skills.items())
            ],
        }

    @app.get("/api/sessions")
    async def list_sessions() -> list[dict[str, Any]]:
        return runtime().list_sessions()

    @app.post("/api/sessions")
    async def create_session() -> dict[str, str]:
        return {"id": await runtime().create_session()}

    @app.get("/api/sessions/{sid}")
    async def get_session(sid: str) -> dict[str, Any]:
        return await view(await runtime().get(sid))

    @app.patch("/api/sessions/{sid}", status_code=204)
    async def rename_session(sid: str, body: TitleBody) -> None:
        await runtime().rename_session(sid, body.title)

    @app.delete("/api/sessions/{sid}", status_code=204)
    async def delete_session(sid: str) -> None:
        await runtime().delete_session(sid)

    @app.get("/api/sessions/{sid}/raw")
    async def raw_session(sid: str) -> dict[str, Any]:
        """Exactly what is saved: the simplest way to see where each feature keeps its state."""
        return (await runtime().get(sid)).session.to_dict()

    @app.get("/api/sessions/{sid}/file")
    async def read_file(sid: str, area: Literal["workspace", "memory"], name: str) -> dict[str, str]:
        await runtime().get(sid)
        try:
            content = await runtime().read_file(sid, area, name)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, "That file can't be read.") from exc
        if content is None:
            raise HTTPException(404, "File not found.")
        return {"content": content}

    @app.post("/api/sessions/{sid}/messages", status_code=202)
    async def send_message(sid: str, body: MessageBody) -> dict[str, str]:
        return {"status": await runtime().send(sid, body.text)}

    @app.post("/api/sessions/{sid}/approvals", status_code=204)
    async def answer_approval(sid: str, body: ApprovalBody) -> None:
        await runtime().answer_approval(sid, body.id, body.decision)

    @app.post("/api/sessions/{sid}/stop", status_code=204)
    async def stop(sid: str) -> None:
        await runtime().stop(sid)

    @app.delete("/api/sessions/{sid}/rules/{index}", status_code=204)
    async def revoke_rule(sid: str, index: int) -> None:
        await runtime().revoke_rule(sid, index)

    @app.delete("/api/facts/{fact_id}", status_code=204)
    async def forget_fact(fact_id: str) -> None:
        if not runtime().harness.long_term.forget(fact_id):
            raise KeyError(fact_id)

    @app.get("/api/sessions/{sid}/visuals/{name}")
    async def visual(sid: str, name: str) -> FileResponse:
        """A visual the agent made (see visuals.py), as an SVG the browser can show, save or turn into a PNG."""
        await runtime().get(sid)
        path = runtime().harness.visuals.path(sid, name)
        if path is None:
            raise HTTPException(404, "Visual not found.")
        return FileResponse(
            path,
            media_type="image/svg+xml",
            filename=name.split("-", 1)[1],  # "Save as" suggests the title, without the number.
            content_disposition_type="inline",
            headers={
                # Opened on its own, an SVG is a document. The SVG is sanitized; this makes sure nothing in it runs.
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/api/sessions/{sid}/events")
    async def events(sid: str) -> StreamingResponse:
        live = await runtime().get(sid)

        async def stream() -> AsyncIterator[str]:
            queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            live.subscribers.add(queue)
            try:
                # Start with the full view, so reconnecting always gets back in sync.
                yield _sse({"kind": "view", **await view(live)})
                while True:
                    try:
                        yield _sse(await asyncio.wait_for(queue.get(), timeout=15))
                    except TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                live.subscribers.discard(queue)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"
