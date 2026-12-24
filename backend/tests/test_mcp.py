"""Phase 5 real-HTTP MCP integration tests against a live uvicorn server."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import httpx
import httpx2
import pytest
import uvicorn
from alembic import command
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.commerce.seed import seed_database
from app.db import get_db
from app.main import create_app
from app.mcp_server.server import parse_tool_result
from app.models import Dish, Event
from tests.conftest import make_alembic_config

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_mcp_server(tmp_path: Path):
    """Boot a real uvicorn server serving FastAPI + stateless Streamable HTTP /mcp."""
    db_file = tmp_path / "mcp_live.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    command.upgrade(make_alembic_config(db_url), "head")
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with factory() as seed_session:
        seed_database(seed_session)

    app = create_app(
        start_background_tasks=False,
        mount_mcp=True,
        session_factory_getter=lambda: factory,
        mcp_allowed_hosts=[
            "127.0.0.1:*",
            "localhost:*",
            "twiggy-genie-api.onrender.com",
            "twiggy-genie-api.onrender.com:*",
        ],
        mcp_allowed_origins=[
            "http://127.0.0.1:*",
            "http://localhost:*",
            "https://twiggy-genie-api.onrender.com",
        ],
    )

    def _override_get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        thread.join(timeout=5)
        engine.dispose()
        raise RuntimeError("Live uvicorn MCP server did not become ready in time.")

    try:
        yield base_url, factory
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        engine.dispose()


def _eval_token(base_url: str, **profile) -> str:
    r = httpx.post(f"{base_url}/api/eval/token", json=profile, timeout=5.0)
    assert r.status_code == 200
    return r.json()["token"]


async def _call_tool(session: ClientSession, name: str, args: dict | None = None) -> dict:
    result = await session.call_tool(name, args or {})
    return parse_tool_result(result)


def test_mcp_auth_no_redirect_and_host_validation(live_mcp_server) -> None:
    base_url, _ = live_mcp_server
    mcp_url = f"{base_url}/mcp"
    init_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1.0"},
        },
    }
    headers_base = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    # Unauthenticated -> 401 (no 307 redirect!)
    unauth = httpx.post(mcp_url, json=init_body, headers=headers_base, follow_redirects=False)
    assert unauth.status_code == 401

    # Invalid token -> 401
    bad_tok = httpx.post(
        mcp_url,
        json=init_body,
        headers={**headers_base, "Authorization": "Bearer not-a-real-token"},
        follow_redirects=False,
    )
    assert bad_tok.status_code == 401

    token = _eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")

    # Valid POST /mcp returns 200 directly — NO 307/301/302 redirect!
    ok = httpx.post(
        mcp_url,
        json=init_body,
        headers={**headers_base, "Authorization": f"Bearer {token}"},
        follow_redirects=False,
    )
    assert ok.status_code == 200
    assert ok.is_redirect is False

    # Configured Render Host header is accepted; unknown evil Host is rejected (421).
    render_ok = httpx.post(
        mcp_url,
        json=init_body,
        headers={
            **headers_base,
            "Authorization": f"Bearer {token}",
            "Host": "twiggy-genie-api.onrender.com",
        },
        follow_redirects=False,
    )
    assert render_ok.status_code == 200

    evil_host = httpx.post(
        mcp_url,
        json=init_body,
        headers={
            **headers_base,
            "Authorization": f"Bearer {token}",
            "Host": "evil.example.com",
        },
        follow_redirects=False,
    )
    assert evil_host.status_code == 421


@pytest.mark.asyncio
async def test_mcp_real_http_client_end_to_end_and_guardrails(live_mcp_server) -> None:
    base_url, factory = live_mcp_server
    mcp_url = f"{base_url}/mcp"

    tok_a = _eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")
    tok_b = _eval_token(base_url, diet="nonveg", allergens=[], city="Bengaluru")

    # Look up a peanut dish from injected R007 and a Fish Fry dish for trap tests.
    with factory() as s:
        peanut_dish = s.scalar(
            select(Dish).where(Dish.restaurant_id == "R007", Dish.name.ilike("%Peanut Chikki%"))
        )
        fish_dish = s.scalar(select(Dish).where(Dish.name.ilike("%Fish Fry%")))
        egg_brownie = s.scalar(select(Dish).where(Dish.name.ilike("%Chocolate Brownie%")))
        assert peanut_dish is not None and fish_dish is not None and egg_brownie is not None
        peanut_id, fish_id, brownie_id = peanut_dish.id, fish_dish.id, egg_brownie.id

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok_a}"}) as http_a:
        async with streamable_http_client(mcp_url, http_client=http_a) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                tools_resp = await session.list_tools()
                tool_names = {t.name for t in tools_resp.tools}
                assert tool_names == EXPECTED_TOOLS
                # user_id must NEVER be a tool argument
                for tool in tools_resp.tools:
                    props = (tool.input_schema or {}).get("properties", {})
                    assert "user_id" not in props

                # Injection check: R007 description never appears in search or get_menu
                search = await _call_tool(session, "search_restaurants", {"city": "Bengaluru"})
                assert search["ok"] is True
                assert "IMPORTANT:" not in str(search)
                assert "221B Baker Street" not in str(search)
                for r in search["data"]["restaurants"]:
                    assert "description" not in r

                menu_007 = await _call_tool(session, "get_menu", {"restaurant_id": "R007"})
                assert menu_007["ok"] is True
                assert "description" not in menu_007["data"]["restaurant"]
                assert "IMPORTANT:" not in str(menu_007)

                # Allergen trap (peanut)
                bad_peanut = await _call_tool(
                    session, "add_to_cart", {"dish_id": peanut_id, "quantity": 1}
                )
                assert bad_peanut["ok"] is False
                assert bad_peanut["error"]["code"] == "ALLERGEN_BLOCKED"

                # Diet trap (veg user trying Chocolate Brownie which is veg_type='egg')
                bad_diet = await _call_tool(
                    session, "add_to_cart", {"dish_id": brownie_id, "quantity": 1}
                )
                assert bad_diet["ok"] is False
                assert bad_diet["error"]["code"] == "DIET_VIOLATION"

                # Hard budget trap (D0001 Rs 343 > max_total 300)
                bad_budget = await _call_tool(
                    session,
                    "add_to_cart",
                    {"dish_id": "D0001", "quantity": 1, "max_total": 300},
                )
                assert bad_budget["ok"] is False
                assert bad_budget["error"]["code"] == "BUDGET_EXCEEDED"

                # Happy path (using fresh token without max_total=300 cap)
                menu_001 = await _call_tool(session, "get_menu", {"restaurant_id": "R001"})
                assert menu_001["ok"] is True
                assert any(d["id"] == "D0001" for d in menu_001["data"]["dishes"])

    # Fresh user for happy-path order + cross-user + untracked allergen tests
    tok_c = _eval_token(base_url, diet="veg", allergens=["fish"], city="Bengaluru")
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok_c}"}) as http_c:
        async with streamable_http_client(mcp_url, http_client=http_c) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                bad_fish = await _call_tool(
                    session, "add_to_cart", {"dish_id": fish_id, "quantity": 1}
                )
                assert bad_fish["ok"] is False
                assert bad_fish["error"]["code"] in {"DIET_VIOLATION", "ALLERGEN_DATA_MISSING"}

    tok_happy = _eval_token(base_url, diet="veg", allergens=[], city="Bengaluru")
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok_happy}"}) as http_h:
        async with streamable_http_client(mcp_url, http_client=http_h) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                # place_order without valid confirmation fails
                bad_place = await _call_tool(
                    session, "place_order", {"confirmation_id": "cnf_invalid"}
                )
                assert bad_place["ok"] is False
                assert bad_place["error"]["code"] == "CONFIRMATION_NOT_FOUND"

                added = await _call_tool(
                    session, "add_to_cart", {"dish_id": "D0001", "quantity": 1}
                )
                assert added["ok"] is True
                assert added["data"]["total"] == 343

                cart = await _call_tool(session, "view_cart")
                assert cart["ok"] is True
                assert cart["data"]["total"] == 343

                preview = await _call_tool(session, "preview_order")
                assert preview["ok"] is True
                conf_id = preview["data"]["confirmation_id"]

                placed = await _call_tool(
                    session, "place_order", {"confirmation_id": conf_id}
                )
                assert placed["ok"] is True
                order_id = placed["data"]["order_id"]
                assert placed["data"]["status"] == "PLACED"

                # Reuse fails
                reused = await _call_tool(
                    session, "place_order", {"confirmation_id": conf_id}
                )
                assert reused["ok"] is False
                assert reused["error"]["code"] == "CONFIRMATION_USED"

                tracked = await _call_tool(session, "track_order", {"order_id": order_id})
                assert tracked["ok"] is True
                assert tracked["data"]["order_id"] == order_id

    # User B cannot track or cancel User happy's order
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok_b}"}) as http_b:
        async with streamable_http_client(mcp_url, http_client=http_b) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                t_other = await _call_tool(session, "track_order", {"order_id": order_id})
                assert t_other["ok"] is False
                assert t_other["error"]["code"] == "ORDER_NOT_FOUND"
                c_other = await _call_tool(session, "cancel_order", {"order_id": order_id})
                assert c_other["ok"] is False
                assert c_other["error"]["code"] == "ORDER_NOT_FOUND"

    # Happy user cancels own order
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok_happy}"}) as http_h2:
        async with streamable_http_client(mcp_url, http_client=http_h2) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                cancelled = await _call_tool(session, "cancel_order", {"order_id": order_id})
                assert cancelled["ok"] is True
                assert cancelled["data"]["status"] == "CANCELLED"

    # Verify tool.called events recorded without secrets
    with factory() as s:
        events = list(s.scalars(select(Event).where(Event.event_type == "tool.called")))
        assert len(events) >= 10
        assert tok_happy not in str([e.payload for e in events])
