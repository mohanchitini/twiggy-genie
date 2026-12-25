"""Thin MCP Streamable HTTP client used by Genie to act strictly over /mcp."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.agent.providers import LLMToolDef
from app.mcp_server.server import parse_tool_result

# The model MUST NEVER see or invoke place_order directly.
MODEL_FORBIDDEN_TOOLS: frozenset[str] = frozenset({"place_order"})


class TwiggyMCPClient:
    """Per-user MCP client wrapper connected to /mcp with the user's bearer token."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session

    async def list_llm_tools(self) -> list[LLMToolDef]:
        """List tools from /mcp and explicitly filter out place_order."""
        resp = await self._session.list_tools()
        tools: list[LLMToolDef] = []
        for tool in resp.tools:
            if tool.name in MODEL_FORBIDDEN_TOOLS:
                continue
            schema = tool.input_schema or {"type": "object", "properties": {}}
            tools.append(
                LLMToolDef(
                    name=tool.name,
                    description=tool.description or "",
                    parameters=schema,
                )
            )
        return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        allow_place_order: bool = False,
    ) -> dict[str, Any]:
        """Invoke an MCP tool; blocks place_order unless called by Python confirm gate."""
        if name in MODEL_FORBIDDEN_TOOLS and not allow_place_order:
            return {
                "ok": False,
                "error": {
                    "code": "TOOL_NOT_ALLOWED",
                    "message": "place_order cannot be called directly by the model.",
                    "suggested_next_step": (
                        "Call preview_order and ask the user for explicit confirmation."
                    ),
                },
            }
        result = await self._session.call_tool(name, arguments or {})
        return parse_tool_result(result)


@asynccontextmanager
async def connect_twiggy_mcp(
    mcp_url: str,
    bearer_token: str,
) -> AsyncIterator[TwiggyMCPClient]:
    """Open a real Streamable HTTP MCP client session authenticated as the user."""
    headers = {"Authorization": f"Bearer {bearer_token}"}
    async with httpx2.AsyncClient(headers=headers, timeout=30.0) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield TwiggyMCPClient(session)
