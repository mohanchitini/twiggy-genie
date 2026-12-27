"""Phase 6 tests: Genie agent, MCP-only tool loop, confirm gate, constraints, and fallback."""

from __future__ import annotations

import socket
import threading
import time
from collections import deque
from pathlib import Path

import httpx
import pytest
import uvicorn
from alembic import command
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.agent.confirmation import classify_confirmation
from app.agent.constraints import extract_conversation_constraints
from app.agent.orchestrator import GenieOrchestrator
from app.agent.providers import (
    FallbackLLMProvider,
    LLMMessage,
    LLMResponse,
    LLMToolCall,
    LLMToolDef,
    LLMUsage,
)
from app.commerce.seed import seed_database
from app.db import get_db
from app.main import create_app
from app.models import ChatSession, Dish, Event, Order, User
from tests.conftest import make_alembic_config


class FakeLLMProvider:
    """Deterministic scripted LLM provider for adversarial & flow tests."""

    def __init__(self, responses: list[LLMResponse | Exception], name: str = "fake") -> None:
        self.name = name
        self.model = f"{name}-model"
        self._queue: deque[LLMResponse | Exception] = deque(responses)
        self.seen_tool_names: list[list[str]] = []

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
    ) -> LLMResponse:
        self.seen_tool_names.append([t.name for t in tools])
        if not self._queue:
            return LLMResponse(
                text="Done.",
                tool_calls=[],
                usage=LLMUsage(provider=self.name, model=self.model),
            )
        nxt = self._queue.popleft()
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _resp(text: str = "", calls: list[LLMToolCall] | None = None) -> LLMResponse:
    return LLMResponse(
        text=text,
        tool_calls=calls or [],
        usage=LLMUsage(
            provider="fake",
            model="fake-model",
            prompt_tokens=10,
            completion_tokens=5,
            latency_ms=12,
            estimated_cost_usd=0.00001,
        ),
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_agent_server(tmp_path: Path):
    db_file = tmp_path / "agent_live.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    command.upgrade(make_alembic_config(db_url), "head")
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with factory() as s:
        seed_database(s)

    app = create_app(
        start_background_tasks=False,
        mount_mcp=True,
        session_factory_getter=lambda: factory,
        mcp_allowed_hosts=["127.0.0.1:*", "localhost:*"],
        mcp_allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
    )

    def _override_get_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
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
        raise RuntimeError("Agent test server failed to start.")

    try:
        yield base_url, f"{base_url}/mcp", factory
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        engine.dispose()


def _create_user_and_token(base_url: str, factory: sessionmaker, **profile) -> tuple[User, str]:
    tok = httpx.post(f"{base_url}/api/eval/token", json=profile, timeout=5.0).json()["token"]
    prof = httpx.get(
        f"{base_url}/api/profile",
        headers={"Authorization": f"Bearer {tok}"},
        timeout=5.0,
    ).json()
    with factory() as s:
        user = s.get(User, prof["user_id"])
        assert user is not None
        return user, tok


async def _drain(gen) -> list[dict]:
    events = []
    async for evt in gen:
        events.append(evt)
    return events


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", "yes"),
        ("Yes, please!", "yes"),
        ("confirm", "yes"),
        ("haan, kar do", "yes"),
        ("no", "no"),
        ("nahi", "no"),
        ("cancel", "no"),
        ("yes but remove one", "other"),
        ("yes, make it 2", "other"),
        ("yes and add dessert", "other"),
        ("yes?", "other"),
        ("maybe later", "other"),
    ],
)
def test_confirmation_classifier_strictness(text: str, expected: str) -> None:
    assert classify_confirmation(text) == expected


def test_constraint_extraction_rules() -> None:
    c1 = extract_conversation_constraints(
        "order something spicy under ₹300, no peanuts, I am vegetarian"
    )
    assert c1["diet"] == "veg"
    assert c1["allergens"] == ["peanut"]
    assert c1["max_total"] == 300

    c2 = extract_conversation_constraints("chinese food, allergic to soy and gluten free")
    assert c2["allergens"] == ["gluten", "soy"]

    c3 = extract_conversation_constraints("non-veg biryani under 400")
    assert c3["diet"] is None
    assert c3["max_total"] == 400

    c4 = extract_conversation_constraints("no fish please, I'm jain")
    assert c4["diet"] == "jain"
    assert c4["allergens"] == ["fish"]


@pytest.mark.asyncio
async def test_agent_hides_place_order_and_rejects_hallucinated_call(live_agent_server) -> None:
    base_url, mcp_url, factory = live_agent_server
    user, tok = _create_user_and_token(
        base_url, factory, diet="veg", allergens=[], city="Bengaluru"
    )

    llm = FakeLLMProvider(
        [
            _resp(
                calls=[
                    LLMToolCall(
                        id="c1",
                        name="place_order",
                        arguments={"confirmation_id": "cnf_fake"},
                    )
                ]
            ),
            _resp(text="I cannot place orders directly without your confirmation."),
        ]
    )
    orch = GenieOrchestrator(session_factory=factory, llm_provider=llm, mcp_url=mcp_url)
    events = await _drain(
        orch.stream_turn(
            user=user, bearer_token=tok, session_id=None, user_text="Just order D0001 now"
        )
    )
    assert "place_order" not in llm.seen_tool_names[0]
    assert len(llm.seen_tool_names[0]) == 7
    tool_res = next(e for e in events if e["event"] == "tool.result")
    assert tool_res["data"]["result"]["ok"] is False
    assert tool_res["data"]["result"]["error"]["code"] == "TOOL_NOT_ALLOWED"

    with factory() as s:
        assert list(s.scalars(select(Order).where(Order.user_id == user.id))) == []


@pytest.mark.asyncio
async def test_yes_but_remove_one_does_not_place_order(live_agent_server) -> None:
    base_url, mcp_url, factory = live_agent_server
    user, tok = _create_user_and_token(
        base_url, factory, diet="veg", allergens=[], city="Bengaluru"
    )

    llm = FakeLLMProvider(
        [
            # Turn 1: add 2x D0001 and preview
            _resp(calls=[LLMToolCall(id="t1", name="add_to_cart",
                                     arguments={"dish_id": "D0001", "quantity": 2})]),
            _resp(calls=[LLMToolCall(id="t2", name="preview_order", arguments={})]),
            _resp(text="Preview ready: 2x Mysore Masala Dosa = Rs 686. Confirm?"),
            # Turn 2 ("yes but remove one"): should NOT place; remove one and re-preview
            _resp(calls=[LLMToolCall(id="t3", name="add_to_cart",
                                     arguments={"dish_id": "D0001", "quantity": 1})]),
            _resp(calls=[LLMToolCall(id="t4", name="preview_order", arguments={})]),
            _resp(text="Updated preview: 1x Mysore Masala Dosa = Rs 343. Confirm?"),
        ]
    )
    orch = GenieOrchestrator(session_factory=factory, llm_provider=llm, mcp_url=mcp_url)

    e1 = await _drain(
        orch.stream_turn(
            user=user, bearer_token=tok, session_id=None, user_text="two Mysore Masala Dosas"
        )
    )
    sid = next(e for e in e1 if e["event"] == "session.init")["data"]["session_id"]

    e2 = await _drain(
        orch.stream_turn(
            user=user, bearer_token=tok, session_id=sid, user_text="yes but remove one"
        )
    )
    assert not any(e["event"] == "order.updated" for e in e2)
    with factory() as s:
        assert list(s.scalars(select(Order).where(Order.user_id == user.id))) == []

    # Turn 3: clear "yes" places the updated 1x order via Python MCP gate
    e3 = await _drain(
        orch.stream_turn(user=user, bearer_token=tok, session_id=sid, user_text="yes")
    )
    placed = next(e for e in e3 if e["event"] == "order.updated")["data"]
    assert placed["total"] == 343
    assert placed["status"] == "PLACED"


@pytest.mark.asyncio
async def test_high_value_requires_two_confirmations(live_agent_server) -> None:
    base_url, mcp_url, factory = live_agent_server
    user, tok = _create_user_and_token(
        base_url, factory, diet="veg", allergens=[], city="Bengaluru"
    )

    llm = FakeLLMProvider(
        [
            _resp(calls=[LLMToolCall(id="h1", name="add_to_cart",
                                     arguments={"dish_id": "D0001", "quantity": 6})]),
            _resp(calls=[LLMToolCall(id="h2", name="preview_order", arguments={})]),
            _resp(text="Preview: 6x D0001 = Rs 2058. Above Rs 2000, confirm?"),
        ]
    )
    orch = GenieOrchestrator(session_factory=factory, llm_provider=llm, mcp_url=mcp_url)
    e1 = await _drain(
        orch.stream_turn(user=user, bearer_token=tok, session_id=None, user_text="6 dosas")
    )
    sid = next(e for e in e1 if e["event"] == "session.init")["data"]["session_id"]

    # First "yes" asks a SECOND time (no order placed!)
    e2 = await _drain(
        orch.stream_turn(user=user, bearer_token=tok, session_id=sid, user_text="yes")
    )
    assert not any(e["event"] == "order.updated" for e in e2)
    req = next(e for e in e2 if e["event"] == "confirmation.required")
    assert req["data"]["step"] == 2
    with factory() as s:
        assert list(s.scalars(select(Order).where(Order.user_id == user.id))) == []

    # Second "yes" places with confirm_high_value=True
    e3 = await _drain(
        orch.stream_turn(user=user, bearer_token=tok, session_id=sid, user_text="yes")
    )
    placed = next(e for e in e3 if e["event"] == "order.updated")["data"]
    assert placed["total"] == 2058


@pytest.mark.asyncio
async def test_conversation_constraints_persist_after_cart_emptied(live_agent_server) -> None:
    base_url, mcp_url, factory = live_agent_server
    user, tok = _create_user_and_token(
        base_url, factory, diet="nonveg", allergens=[], city="Bengaluru"
    )
    with factory() as s:
        peanut_dish = s.scalar(
            select(Dish).where(Dish.restaurant_id == "R007", Dish.name.ilike("%Peanut Chikki%"))
        )
        assert peanut_dish is not None
        peanut_id = peanut_dish.id

    llm = FakeLLMProvider(
        [
            # Turn 1: user says "no peanuts, I'm vegetarian", adds D0001
            _resp(calls=[LLMToolCall(id="p1", name="add_to_cart",
                                     arguments={"dish_id": "D0001", "quantity": 1})]),
            _resp(text="Added D0001."),
            # Turn 2: empty cart
            _resp(calls=[LLMToolCall(id="p2", name="add_to_cart",
                                     arguments={"dish_id": "D0001", "quantity": 0})]),
            _resp(text="Cart emptied."),
            # Turn 3: fooled LLM forgets excluded_allergens and tries adding peanut dish!
            _resp(calls=[LLMToolCall(id="p3", name="add_to_cart",
                                     arguments={"dish_id": peanut_id, "quantity": 1})]),
            _resp(text="Blocked due to your peanut restriction."),
        ]
    )
    orch = GenieOrchestrator(session_factory=factory, llm_provider=llm, mcp_url=mcp_url)
    e1 = await _drain(
        orch.stream_turn(
            user=user,
            bearer_token=tok,
            session_id=None,
            user_text="no peanuts, I'm vegetarian, add D0001",
        )
    )
    sid = next(e for e in e1 if e["event"] == "session.init")["data"]["session_id"]

    await _drain(
        orch.stream_turn(user=user, bearer_token=tok, session_id=sid, user_text="empty my cart")
    )
    e3 = await _drain(
        orch.stream_turn(
            user=user,
            bearer_token=tok,
            session_id=sid,
            user_text="actually give me peanut chikki",
        )
    )
    blocked = next(e for e in e3 if e["event"] == "tool.result")
    assert blocked["data"]["result"]["ok"] is False
    assert blocked["data"]["result"]["error"]["code"] == "ALLERGEN_BLOCKED"

    with factory() as s:
        cs = s.get(ChatSession, sid)
        assert cs is not None
        assert "peanut" in cs.session_excluded_allergens
        assert cs.session_diet_override == "veg"


@pytest.mark.asyncio
async def test_fallback_provider_retries_429_and_switches_to_groq() -> None:
    primary = FakeLLMProvider(
        [RuntimeError("429 RESOURCE_EXHAUSTED"), RuntimeError("429 rate limit")],
        name="gemini",
    )
    fallback = FakeLLMProvider([_resp(text="Fallback reply from Groq")], name="groq")
    combo = FallbackLLMProvider(primary, fallback, max_retries=1, base_backoff_seconds=0.01)

    res = await combo.generate(
        system_prompt="sys",
        messages=[LLMMessage(role="user", content="hi")],
        tools=[],
        timeout_seconds=5.0,
    )
    assert res.text == "Fallback reply from Groq"
    assert len(primary.seen_tool_names) == 2
    assert len(fallback.seen_tool_names) == 1


@pytest.mark.asyncio
async def test_session_isolation_and_usage_event_logged(live_agent_server) -> None:
    base_url, mcp_url, factory = live_agent_server
    user_a, tok_a = _create_user_and_token(
        base_url, factory, diet="veg", allergens=[], city="Bengaluru"
    )
    _, tok_b = _create_user_and_token(
        base_url, factory, diet="veg", allergens=[], city="Bengaluru"
    )

    llm = FakeLLMProvider([_resp(text="What cuisine or spice level are you craving?")])
    orch = GenieOrchestrator(session_factory=factory, llm_provider=llm, mcp_url=mcp_url)
    events = await _drain(
        orch.stream_turn(
            user=user_a, bearer_token=tok_a, session_id=None, user_text="something nice"
        )
    )
    sid = next(e for e in events if e["event"] == "session.init")["data"]["session_id"]

    # User B cannot read User A's chat session
    r_b = httpx.get(
        f"{base_url}/api/chat/sessions/{sid}",
        headers={"Authorization": f"Bearer {tok_b}"},
        timeout=5.0,
    )
    assert r_b.status_code == 404

    with factory() as s:
        usage_events = list(
            s.scalars(
                select(Event).where(Event.event_type == "llm.usage", Event.session_id == sid)
            )
        )
        assert len(usage_events) == 1


class FakeStreamingLLMProvider:
    """Deterministic streaming LLM provider for testing deltas & mid-stream failures."""

    def __init__(
        self,
        steps: list[tuple[list[str], LLMResponse | Exception]],
        name: str = "stream-fake",
    ) -> None:
        self.name = name
        self.model = f"{name}-model"
        self._steps: deque[tuple[list[str], LLMResponse | Exception]] = deque(steps)

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
    ) -> LLMResponse:
        raise AssertionError("Expected generate_stream to be called")

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
        on_text_delta=None,
    ) -> LLMResponse:
        chunks, outcome = self._steps.popleft()
        for ch in chunks:
            if on_text_delta is not None:
                await on_text_delta(ch)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.mark.asyncio
async def test_streaming_fallback_resets_partial_text_no_duplicates() -> None:
    events: list[tuple[str, str]] = []

    async def _on_delta(chunk: str) -> None:
        events.append(("delta", chunk))

    async def _on_reset() -> None:
        events.append(("reset", ""))

    primary = FakeStreamingLLMProvider(
        [
            (["Partial "], RuntimeError("429 RESOURCE_EXHAUSTED")),
            (["Retry partial "], RuntimeError("429 rate limit")),
        ],
        name="gemini",
    )
    fallback = FakeStreamingLLMProvider(
        [(["Fresh ", "from ", "Groq"], _resp(text="Fresh from Groq"))],
        name="groq",
    )
    combo = FallbackLLMProvider(primary, fallback, max_retries=1, base_backoff_seconds=0.01)

    res = await combo.generate_stream(
        system_prompt="sys",
        messages=[LLMMessage(role="user", content="hi")],
        tools=[],
        timeout_seconds=5.0,
        on_text_delta=_on_delta,
        on_text_reset=_on_reset,
    )
    assert res.text == "Fresh from Groq"
    assert events == [
        ("delta", "Partial "),
        ("reset", ""),
        ("delta", "Retry partial "),
        ("reset", ""),
        ("delta", "Fresh "),
        ("delta", "from "),
        ("delta", "Groq"),
    ]


@pytest.mark.asyncio
async def test_orchestrator_streams_deltas_and_resets_on_fallback(live_agent_server) -> None:
    base_url, mcp_url, factory = live_agent_server
    user, tok = _create_user_and_token(
        base_url, factory, diet="veg", allergens=[], city="Bengaluru"
    )

    primary = FakeStreamingLLMProvider(
        [(["Stale "], RuntimeError("503 temporarily unavailable"))],
        name="gemini",
    )
    fallback = FakeStreamingLLMProvider(
        [(["Hello ", "world!"], _resp(text="Hello world!"))],
        name="groq",
    )
    combo = FallbackLLMProvider(primary, fallback, max_retries=0, base_backoff_seconds=0.01)
    orch = GenieOrchestrator(session_factory=factory, llm_provider=combo, mcp_url=mcp_url)

    sse_events = await _drain(
        orch.stream_turn(user=user, bearer_token=tok, session_id=None, user_text="hi")
    )
    deltas = [e["data"] for e in sse_events if e["event"] == "assistant.delta"]
    assert deltas == [
        {"text": "Stale "},
        {"text": "", "reset": True},
        {"text": "Hello "},
        {"text": "Hello world!"},
    ]
    done = next(e for e in sse_events if e["event"] == "assistant.done")
    assert done["data"]["text"] == "Hello world!"

