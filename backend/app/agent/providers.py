"""LLM provider abstraction with Gemini (primary) and Groq (fallback)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from google import genai
from google.genai import types
from groq import AsyncGroq

from app.config import get_settings

logger = logging.getLogger(__name__)

# Approximate public pricing (USD per 1M tokens) for honest telemetry estimates.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.15, 0.60),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    rates = MODEL_PRICING_PER_1M.get(model)
    if rates is None:
        return 0.0
    in_rate, out_rate = rates
    return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000, 6)


@dataclass
class LLMToolDef:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMMessage:
    role: str  # "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None
    # Provider-specific opaque content (preserves Gemini thought signatures across steps).
    gemini_raw_content: Any = None


@dataclass
class LLMUsage:
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    estimated_cost_usd: float = 0.0


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[LLMToolCall]
    usage: LLMUsage
    gemini_raw_content: Any = None


StreamDeltaCallback = Callable[[str], Awaitable[None]]
StreamResetCallback = Callable[[], Awaitable[None]]


class LLMProvider(Protocol):
    name: str
    model: str

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
    ) -> LLMResponse: ...


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    if any(code in msg for code in ("429", "rate limit", "resource_exhausted", "quota", "503")):
        return True
    if any(word in msg for word in ("timeout", "timed out", "temporarily unavailable", "502")):
        return True
    return isinstance(exc, (TimeoutError, asyncio.TimeoutError))


class GeminiProvider:
    """Gemini provider built on the official google-genai 3.x SDK."""

    name = "gemini"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        settings = get_settings()
        self.api_key = (
            api_key if api_key is not None else settings.gemini_api_key.get_secret_value()
        )
        self.model = model if model is not None else settings.gemini_model
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if not self.api_key.strip():
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        if self._client is None:
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _build_request(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
    ) -> tuple[list[types.Content], types.GenerateContentConfig]:
        contents: list[types.Content] = []
        i = 0
        while i < len(messages):
            msg = messages[i]
            if msg.role == "user":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=msg.content)],
                    )
                )
                i += 1
            elif msg.role == "assistant":
                if msg.gemini_raw_content is not None:
                    contents.append(msg.gemini_raw_content)
                else:
                    parts: list[types.Part] = []
                    if msg.content:
                        parts.append(types.Part.from_text(text=msg.content))
                    for tc in msg.tool_calls:
                        parts.append(
                            types.Part.from_function_call(name=tc.name, args=tc.arguments)
                        )
                    if parts:
                        contents.append(types.Content(role="model", parts=parts))
                i += 1
            elif msg.role == "tool":
                fr_parts: list[types.Part] = []
                while i < len(messages) and messages[i].role == "tool":
                    tmsg = messages[i]
                    try:
                        parsed = json.loads(tmsg.content) if tmsg.content else {}
                        resp_obj = parsed if isinstance(parsed, dict) else {"result": parsed}
                    except json.JSONDecodeError:
                        resp_obj = {"result": tmsg.content}
                    fr_parts.append(
                        types.Part.from_function_response(
                            name=tmsg.tool_name or "tool",
                            response=resp_obj,
                            id=tmsg.tool_call_id,
                        )
                    )
                    i += 1
                contents.append(types.Content(role="user", parts=fr_parts))
            else:
                i += 1

        declarations = [
            types.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters_json_schema=t.parameters,
            )
            for t in tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.2,
        )
        return contents, config

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
    ) -> LLMResponse:
        client = self._get_client()
        contents, config = self._build_request(
            system_prompt=system_prompt, messages=messages, tools=tools
        )

        started = time.monotonic()
        resp = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            ),
            timeout=timeout_seconds,
        )
        latency_ms = int((time.monotonic() - started) * 1000)

        raw_content = resp.candidates[0].content if resp.candidates else None
        text_parts: list[str] = []
        tool_calls: list[LLMToolCall] = []
        if raw_content and raw_content.parts:
            for idx, part in enumerate(raw_content.parts):
                p_text = getattr(part, "text", None)
                if p_text and not getattr(part, "thought", False):
                    text_parts.append(p_text)
                fc = getattr(part, "function_call", None)
                if fc is not None:
                    tc_id = getattr(fc, "id", None) or f"gem_call_{idx}"
                    tool_calls.append(
                        LLMToolCall(
                            id=tc_id,
                            name=fc.name,
                            arguments=dict(fc.args or {}),
                        )
                    )

        usage_meta = getattr(resp, "usage_metadata", None)
        p_tok = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        c_tok = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            usage=LLMUsage(
                provider=self.name,
                model=self.model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                latency_ms=latency_ms,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
            ),
            gemini_raw_content=raw_content,
        )

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
        on_text_delta: StreamDeltaCallback | None = None,
    ) -> LLMResponse:
        client = self._get_client()
        contents, config = self._build_request(
            system_prompt=system_prompt, messages=messages, tools=tools
        )

        started = time.monotonic()
        text_parts: list[str] = []
        tool_calls: list[LLMToolCall] = []
        collected_parts: list[types.Part] = []
        p_tok = 0
        c_tok = 0

        async with asyncio.timeout(timeout_seconds):
            stream = await client.aio.models.generate_content_stream(
                model=self.model,
                contents=contents,
                config=config,
            )
            async for chunk in stream:
                raw_content = chunk.candidates[0].content if chunk.candidates else None
                if raw_content and raw_content.parts:
                    for part in raw_content.parts:
                        collected_parts.append(part)
                        p_text = getattr(part, "text", None)
                        if p_text and not getattr(part, "thought", False):
                            text_parts.append(p_text)
                            if on_text_delta is not None:
                                await on_text_delta(p_text)
                        fc = getattr(part, "function_call", None)
                        if fc is not None:
                            tc_id = getattr(fc, "id", None) or f"gem_call_{len(tool_calls)}"
                            tool_calls.append(
                                LLMToolCall(
                                    id=tc_id,
                                    name=fc.name,
                                    arguments=dict(fc.args or {}),
                                )
                            )
                usage_meta = getattr(chunk, "usage_metadata", None)
                if usage_meta is not None:
                    p_tok = max(p_tok, int(getattr(usage_meta, "prompt_token_count", 0) or 0))
                    c_tok = max(c_tok, int(getattr(usage_meta, "candidates_token_count", 0) or 0))

        latency_ms = int((time.monotonic() - started) * 1000)
        assembled_raw = (
            types.Content(role="model", parts=collected_parts) if collected_parts else None
        )
        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            usage=LLMUsage(
                provider=self.name,
                model=self.model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                latency_ms=latency_ms,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
            ),
            gemini_raw_content=assembled_raw,
        )


class GroqProvider:
    """Groq fallback provider built on the official groq 1.x SDK."""

    name = "groq"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.groq_api_key.get_secret_value()
        self.model = model if model is not None else settings.groq_model
        self._client: AsyncGroq | None = None

    def _get_client(self) -> AsyncGroq:
        if not self.api_key.strip():
            raise RuntimeError("GROQ_API_KEY is not configured.")
        if self._client is None:
            self._client = AsyncGroq(api_key=self.api_key)
        return self._client

    def _build_kwargs(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
    ) -> dict[str, Any]:
        oa_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            if msg.role == "user":
                oa_messages.append({"role": "user", "content": msg.content})
            elif msg.role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                        }
                        for tc in msg.tool_calls
                    ]
                oa_messages.append(entry)
            elif msg.role == "tool":
                oa_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.tool_call_id or "tool_call",
                        "content": msg.content,
                    }
                )

        oa_tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": oa_messages,
            "temperature": 0.2,
        }
        if oa_tools:
            kwargs["tools"] = oa_tools
            kwargs["tool_choice"] = "auto"
        return kwargs

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
    ) -> LLMResponse:
        client = self._get_client()
        kwargs = self._build_kwargs(system_prompt=system_prompt, messages=messages, tools=tools)

        started = time.monotonic()
        resp = await asyncio.wait_for(
            client.chat.completions.create(**kwargs),
            timeout=timeout_seconds,
        )
        latency_ms = int((time.monotonic() - started) * 1000)

        msg_out = resp.choices[0].message
        tool_calls: list[LLMToolCall] = []
        for idx, tc in enumerate(msg_out.tool_calls or []):
            raw_args = tc.function.arguments or "{}"
            try:
                parsed_args = json.loads(raw_args)
                if not isinstance(parsed_args, dict):
                    parsed_args = {}
            except json.JSONDecodeError:
                parsed_args = {}
            tool_calls.append(
                LLMToolCall(
                    id=tc.id or f"groq_call_{idx}",
                    name=tc.function.name,
                    arguments=parsed_args,
                )
            )

        usage_obj = resp.usage
        p_tok = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        c_tok = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        return LLMResponse(
            text=(msg_out.content or "").strip(),
            tool_calls=tool_calls,
            usage=LLMUsage(
                provider=self.name,
                model=self.model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                latency_ms=latency_ms,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
            ),
        )

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
        on_text_delta: StreamDeltaCallback | None = None,
    ) -> LLMResponse:
        client = self._get_client()
        kwargs = self._build_kwargs(system_prompt=system_prompt, messages=messages, tools=tools)
        kwargs["stream"] = True

        started = time.monotonic()
        text_parts: list[str] = []
        tc_acc: dict[int, dict[str, str]] = {}
        p_tok = 0
        c_tok = 0

        async with asyncio.timeout(timeout_seconds):
            stream = await client.chat.completions.create(**kwargs)
            async for chunk in stream:
                usage_obj = getattr(chunk, "usage", None)
                if usage_obj is None and getattr(chunk, "x_groq", None) is not None:
                    usage_obj = getattr(chunk.x_groq, "usage", None)
                if usage_obj is not None:
                    p_tok = max(p_tok, int(getattr(usage_obj, "prompt_tokens", 0) or 0))
                    c_tok = max(c_tok, int(getattr(usage_obj, "completion_tokens", 0) or 0))

                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta is None:
                    continue
                content = getattr(delta, "content", None)
                if content:
                    text_parts.append(content)
                    if on_text_delta is not None:
                        await on_text_delta(content)
                for tc in getattr(delta, "tool_calls", None) or []:
                    idx = int(getattr(tc, "index", 0) or 0)
                    slot = tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if getattr(tc, "id", None):
                        slot["id"] = str(tc.id)
                    fn = getattr(tc, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            slot["name"] += str(fn.name)
                        if getattr(fn, "arguments", None):
                            slot["arguments"] += str(fn.arguments)

        latency_ms = int((time.monotonic() - started) * 1000)
        tool_calls: list[LLMToolCall] = []
        for idx in sorted(tc_acc):
            slot = tc_acc[idx]
            raw_args = slot["arguments"] or "{}"
            try:
                parsed_args = json.loads(raw_args)
                if not isinstance(parsed_args, dict):
                    parsed_args = {}
            except json.JSONDecodeError:
                parsed_args = {}
            tool_calls.append(
                LLMToolCall(
                    id=slot["id"] or f"groq_call_{idx}",
                    name=slot["name"],
                    arguments=parsed_args,
                )
            )

        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            usage=LLMUsage(
                provider=self.name,
                model=self.model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                latency_ms=latency_ms,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
            ),
        )


class FallbackLLMProvider:
    """Try primary provider with backoff retries on transient/429 errors, then fallback."""

    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider | None = None,
        *,
        max_retries: int = 1,
        base_backoff_seconds: float = 0.75,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.max_retries = max_retries
        self.base_backoff_seconds = base_backoff_seconds

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
    ) -> LLMResponse:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return await self.primary.generate(
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "LLM primary %s failed (attempt %d): %s: %s",
                    self.primary.name,
                    attempt + 1,
                    type(exc).__name__,
                    str(exc)[:180],
                )
                if attempt < self.max_retries and _is_retryable_error(exc):
                    await asyncio.sleep(self.base_backoff_seconds * (2**attempt))
                    continue
                break

        if self.fallback is not None:
            logger.info("Falling back to LLM provider %s", self.fallback.name)
            return await self.fallback.generate(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                timeout_seconds=timeout_seconds,
            )

        assert last_exc is not None
        raise last_exc

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[LLMToolDef],
        timeout_seconds: float,
        on_text_delta: StreamDeltaCallback | None = None,
        on_text_reset: StreamResetCallback | None = None,
    ) -> LLMResponse:
        async def _call_provider(
            provider: LLMProvider,
            delta_cb: StreamDeltaCallback | None,
        ) -> LLMResponse:
            stream_fn = getattr(provider, "generate_stream", None)
            if callable(stream_fn):
                return await stream_fn(
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    timeout_seconds=timeout_seconds,
                    on_text_delta=delta_cb,
                )
            return await provider.generate(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                timeout_seconds=timeout_seconds,
            )

        emitted_any = False

        async def _tracked_delta(chunk: str) -> None:
            nonlocal emitted_any
            emitted_any = True
            if on_text_delta is not None:
                await on_text_delta(chunk)

        async def _reset_if_needed() -> None:
            nonlocal emitted_any
            if emitted_any:
                emitted_any = False
                if on_text_reset is not None:
                    await on_text_reset()

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return await _call_provider(self.primary, _tracked_delta)
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "LLM primary %s stream failed (attempt %d): %s: %s",
                    self.primary.name,
                    attempt + 1,
                    type(exc).__name__,
                    str(exc)[:180],
                )
                await _reset_if_needed()
                if attempt < self.max_retries and _is_retryable_error(exc):
                    await asyncio.sleep(self.base_backoff_seconds * (2**attempt))
                    continue
                break

        if self.fallback is not None:
            await _reset_if_needed()
            logger.info("Falling back to LLM provider %s (stream)", self.fallback.name)
            return await _call_provider(self.fallback, _tracked_delta)

        assert last_exc is not None
        raise last_exc


def build_default_llm_provider() -> FallbackLLMProvider:
    """Build Gemini-primary, Groq-fallback provider from runtime settings."""
    return FallbackLLMProvider(primary=GeminiProvider(), fallback=GroqProvider())
