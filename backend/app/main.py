"""FastAPI application entrypoint for Twiggy Genie."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session, sessionmaker

from app.agent.router import router as chat_router
from app.auth.router import router as auth_router
from app.commerce.group_router import router as group_router
from app.commerce.router import router as commerce_router
from app.commerce.simulator import simulator_controller
from app.config import get_settings
from app.db import get_session_factory
from app.mcp_server.server import build_mcp_asgi_app, build_mcp_server
from app.ops.router import router as ops_router
from app.realtime.router import router as realtime_router


def create_app(
    *,
    start_background_tasks: bool = True,
    mount_mcp: bool = True,
    session_factory_getter: Callable[[], sessionmaker[Session]] = get_session_factory,
    mcp_allowed_hosts: list[str] | None = None,
    mcp_allowed_origins: list[str] | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    mcp_server = build_mcp_server() if mount_mcp else None
    mcp_app = (
        build_mcp_asgi_app(
            mcp_server,
            session_factory_getter=session_factory_getter,
            allowed_hosts=mcp_allowed_hosts,
            allowed_origins=mcp_allowed_origins,
            mcp_path="/mcp",
        )
        if mcp_server is not None
        else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sim_task: asyncio.Task[None] | None = None
        if start_background_tasks:
            sim_task = asyncio.create_task(
                simulator_controller.run_loop(session_factory_getter())
            )
        try:
            if mcp_server is not None:
                async with mcp_server.session_manager.run():
                    yield
            else:
                yield
        finally:
            if sim_task is not None:
                sim_task.cancel()
                try:
                    await sim_task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        lifespan=lifespan if (start_background_tasks or mcp_server is not None) else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router)
    app.include_router(commerce_router)
    app.include_router(group_router)
    app.include_router(chat_router)
    app.include_router(realtime_router)
    app.include_router(ops_router)

    # Mount MCP sub-app last at "/" so POST /mcp matches directly with no 307 redirect.
    if mcp_app is not None:
        app.mount("/", mcp_app)

    return app


app = create_app()
