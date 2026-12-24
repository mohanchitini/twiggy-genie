"""FastAPI application entrypoint for Twiggy Genie."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth.router import router as auth_router
from app.commerce.router import router as commerce_router
from app.commerce.simulator import simulator_controller
from app.config import get_settings
from app.db import get_session_factory


def create_app(*, start_background_tasks: bool = True) -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sim_task: asyncio.Task[None] | None = None
        if start_background_tasks:
            sim_task = asyncio.create_task(
                simulator_controller.run_loop(get_session_factory())
            )
        try:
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
        lifespan=lifespan if start_background_tasks else None,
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
    return app


app = create_app()
