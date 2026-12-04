"""Strands LiteLLM formatting with a narrow, public Gateway HTTP dispatcher."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any
from weakref import WeakKeyDictionary

from strands.models.litellm import LiteLLMModel
from strands.types.exceptions import ContextWindowOverflowException
from strands.types.streaming import StreamEvent


_LOOP_TRANSPORTS: WeakKeyDictionary[asyncio.AbstractEventLoop, Any] = WeakKeyDictionary()
_TRANSPORT_LOCK = threading.Lock()
_TRACE_CATEGORIES = ("tcp", "tls", "send_headers", "send_body", "receive_headers")
_TRACE_EVENTS = {
    "connection.connect_tcp": "tcp",
    "connection.start_tls": "tls",
    "proxy.start_tls": "tls",
    **{
        f"{protocol}.{event}": category
        for protocol in ("http11", "http2")
        for event, category in (
            ("send_request_headers", "send_headers"),
            ("send_request_body", "send_body"),
            ("receive_response_headers", "receive_headers"),
        )
    },
}
GATEWAY_PHASE_FIELDS = (
    "gateway_pool_begin_ms", "gateway_pool_end_ms",
    "gateway_sdk_view_begin_ms", "gateway_sdk_view_end_ms",
    "gateway_post_begin_ms", "gateway_post_end_ms",
    "gateway_http_request_hook_ms",
    *(
        f"trace_{category}_{suffix}"
        for category in _TRACE_CATEGORIES
        for suffix in ("first_started_ms", "last_complete_ms")
    ),
)
GATEWAY_COUNT_FIELDS = (
    "gateway_pool_created", "http_request_count", "sdk_retry_max",
    "gateway_attempt_count", "gateway_retry_max", "gateway_direct_dispatch_count",
    "trace_conflict_count", "trace_unknown_count",
    *(
        f"trace_{category}_{suffix}"
        for category in _TRACE_CATEGORIES
        for suffix in ("complete_count", "failed_count")
    ),
)


class _GatewayTrace:
    """Bounded numeric observations for one Gateway call and its attempts."""

    def __init__(self, phase: Callable[..., None], count: Callable[..., None]) -> None:
        self.phase = phase
        self.count = count
        self.retry_max = 0

    async def trace(self, event_name: str, _info: Any) -> None:
        # Never inspect trace info: it can contain hosts, headers and exceptions.
        event, separator, outcome = event_name.rpartition(".")
        category = _TRACE_EVENTS.get(event)
        if not separator or category is None:
            self.count("trace_unknown_count")
        elif outcome == "started":
            self.phase(f"trace_{category}_first_started_ms")
        elif outcome == "complete":
            self.phase(f"trace_{category}_last_complete_ms", last=True)
            self.count(f"trace_{category}_complete_count")
        elif outcome == "failed":
            self.count(f"trace_{category}_failed_count")
        else:
            self.count("trace_unknown_count")


_REQUEST_TRACE: ContextVar[_GatewayTrace | None] = ContextVar(
    "gateway_request_trace", default=None,
)


async def _observe_gateway_request(request: Any) -> None:
    observation = _REQUEST_TRACE.get()
    if observation is None:
        return
    observation.phase("gateway_http_request_hook_ms")
    observation.count("http_request_count")
    # This is the pinned SDK's numeric retry header, never an auth/header dump.
    retry = request.headers.get("x-stainless-retry-count")
    if retry in ("0", "1", "2"):
        observation.retry_max = max(observation.retry_max, int(retry))
        observation.count("sdk_retry_max", observation.retry_max)
    if "trace" in request.extensions:
        # Respect an existing observer rather than replacing another callback.
        observation.count("trace_conflict_count")
    else:
        request.extensions["trace"] = observation.trace


def _gateway_transport(
    phase: Callable[..., None], count: Callable[..., None],
) -> Any:
    """Create the credential-free HTTP pool only on its running owner loop."""
    phase("gateway_pool_begin_ms")
    loop = asyncio.get_running_loop()
    with _TRANSPORT_LOCK:
        transport = _LOOP_TRANSPORTS.get(loop)
        count("gateway_pool_created", int(transport is None))
        if transport is None:
            from http.cookiejar import CookieJar, DefaultCookiePolicy

            from openai import DefaultAsyncHttpxClient

            class NoGatewayCookies(DefaultCookiePolicy):
                # Gateway authentication is bearer-only. A shared pool must not
                # retain response cookies or attach one caller's cookies to another.
                def set_ok(self, cookie: Any, request: Any) -> bool:
                    return False

                def return_ok(self, cookie: Any, request: Any) -> bool:
                    return False

            transport = DefaultAsyncHttpxClient(
                cookies=CookieJar(policy=NoGatewayCookies()),
                event_hooks={"request": [_observe_gateway_request]},
            )
            _LOOP_TRANSPORTS[loop] = transport
    phase("gateway_pool_end_ms")
    return transport


async def close_gateway_transport() -> None:
    """Close only this loop's pool after its requests and streams have drained."""
    loop = asyncio.get_running_loop()
    with _TRANSPORT_LOCK:
        transport = _LOOP_TRANSPORTS.pop(loop, None)
    if transport is not None:
        await transport.aclose()


def _gateway_json_bytes(body: dict[str, Any]) -> bytes:
    """Keep the pinned SDK's JSON encoding through public model APIs."""
    import json
    from datetime import datetime

    import pydantic
    from openai import NotGiven

    def encode(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, pydantic.BaseModel):
            if hasattr(value, "model_dump"):
                return value.model_dump(exclude_unset=True, mode="json", by_alias=True)
            return value.dict(exclude_unset=True, by_alias=True)
        return json.JSONEncoder().default(value)

    # FinalRequestOptions removes only top-level NotGiven body values.
    payload = {key: value for key, value in body.items() if not isinstance(value, NotGiven)}
    return json.dumps(
        payload, default=encode, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode()


def _gateway_retry_after(headers: Any | None) -> float | None:
    """Match OpenAI 2.54's server-directed retry delay parsing."""
    import email.utils
    import time

    if headers is None:
        return None
    try:
        return float(headers.get("retry-after-ms")) / 1000
    except (TypeError, ValueError):
        pass
    retry_header = headers.get("retry-after")
    try:
        return float(retry_header)
    except (TypeError, ValueError):
        pass
    try:
        retry_date = email.utils.parsedate_tz(retry_header)
        if retry_date is None:
            return None
        return float(email.utils.mktime_tz(retry_date) - time.time())
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _gateway_should_retry(response: Any) -> bool:
    import math

    retry_after = _gateway_retry_after(response.headers)
    if retry_after is not None and math.isfinite(retry_after) and retry_after > 120:
        return False
    override = response.headers.get("x-should-retry")
    if override == "true":
        return True
    if override == "false":
        return False
    return response.status_code in (408, 409, 429) or response.status_code >= 500


def _gateway_retry_delay(retries_taken: int, headers: Any | None = None) -> float:
    import math
    import random

    retry_after = _gateway_retry_after(headers)
    if retry_after is not None and math.isfinite(retry_after) and 0 < retry_after <= 120:
        return retry_after
    delay = min(0.5 * pow(2.0, min(retries_taken, 1000)), 8.0)
    return max(0.0, delay * (1 - 0.25 * random.random()))


async def _sleep_gateway_retry(retries_taken: int, headers: Any | None = None) -> None:
    import anyio

    await anyio.sleep(_gateway_retry_delay(retries_taken, headers))


def _gateway_status_error(response: Any) -> Exception:
    """Use public SDK errors so Guardrail and context-overflow mapping survive."""
    import json

    from openai import (
        APIStatusError, AuthenticationError, BadRequestError, ConflictError,
        InternalServerError, NotFoundError, PermissionDeniedError, RateLimitError,
        UnprocessableEntityError,
    )

    if response.is_closed and not response.is_stream_consumed:
        body = None
        message = f"Error code: {response.status_code}"
    else:
        text = response.text.strip()
        body = text
        try:
            body = json.loads(text)
            message = f"Error code: {response.status_code} - {body}"
        except Exception:
            message = text or f"Error code: {response.status_code}"
    data = body.get("error", body) if isinstance(body, Mapping) else body
    error_type = {
        400: BadRequestError,
        401: AuthenticationError,
        403: PermissionDeniedError,
        404: NotFoundError,
        409: ConflictError,
        422: UnprocessableEntityError,
        429: RateLimitError,
    }.get(response.status_code, InternalServerError if response.status_code >= 500 else APIStatusError)
    return error_type(message, response=response, body=data)


def _gateway_completion(response: Any) -> Any:
    """Keep permissive SDK completion construction without private helpers."""
    import pydantic
    from openai import APIResponseValidationError
    from openai.types.chat import ChatCompletion

    content_type = response.headers.get("content-type", "*").split(";")[0]
    if not content_type.endswith("json"):
        try:
            data = response.json()
        except Exception:
            return response.text
    else:
        data = response.json()
    try:
        if isinstance(data, Mapping):
            completion = ChatCompletion.model_construct(**data)
            # Despite its spelling, the SDK documents this as a public property.
            completion._request_id = response.headers.get("x-request-id")
            return completion
        if isinstance(data, list):
            return [
                ChatCompletion.model_construct(**item) if isinstance(item, Mapping) else item
                for item in data
            ]
        return data
    except pydantic.ValidationError as error:
        raise APIResponseValidationError(response=response, body=data) from error


class GatewayLiteLLMModel(LiteLLMModel):
    """Keep Strands' LiteLLM protocol without generic provider routing.

    Only the configured OpenAI-compatible Gateway is supported. The OpenAI SDK
    client and response types are imported when inference starts, so required
    initialization remains inside the caller's existing inference timer.
    """

    timing_phase_fields = GATEWAY_PHASE_FIELDS
    timing_count_fields = GATEWAY_COUNT_FIELDS

    def _record_gateway_timing(self, name: str, *, last: bool = False) -> None:
        """Overridden by the caller's existing numeric timing collector."""

    def _record_gateway_count(self, name: str, value: int | None = None) -> None:
        """Overridden by the caller's existing numeric timing collector."""

    @asynccontextmanager
    async def _gateway_response(
        self, request: dict[str, Any], *, is_streaming: bool
    ) -> AsyncGenerator[Any, None]:
        import httpx
        from openai import (
            APIConnectionError, APITimeoutError, AsyncOpenAI, AsyncStream,
            BadRequestError, OpenAIError,
        )
        from openai.types.chat import ChatCompletionChunk

        api_base = self.client_args.get("api_base")
        api_key = self.client_args.get("api_key")
        if not isinstance(api_base, str) or not api_base.strip():
            raise ValueError("Gateway api_base must be nonempty")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Gateway api_key must be nonempty")

        body = dict(request)
        model = body.get("model")
        if not isinstance(model, str) or not model.startswith("openai/") or not model[7:]:
            raise ValueError("Gateway model must have a nonempty openai/ routing prefix")
        body["model"] = model[7:]
        body["stream"] = is_streaming
        if not is_streaming:
            # LiteLLM removes this before its non-streaming OpenAI dispatch.
            body.pop("stream_options", None)
        guardrail = body.get("guardrail_identifier")
        if not isinstance(guardrail, str) or not guardrail.strip():
            raise ValueError("Gateway guardrail_identifier must be nonempty")

        # Each decoder view has immutable request-local authentication and routing.
        # Only the loop owns/closes the credential-free HTTPX pool; closing this
        # SDK view would also close that shared pool. It never dispatches a request.
        transport = _gateway_transport(
            self._record_gateway_timing, self._record_gateway_count,
        )
        self._record_gateway_timing("gateway_sdk_view_begin_ms")
        client = AsyncOpenAI(
            api_key=api_key, base_url=api_base, timeout=600.0, max_retries=2,
            http_client=transport,
        )
        self._record_gateway_timing("gateway_sdk_view_end_ms")
        observation = _GatewayTrace(
            self._record_gateway_timing, self._record_gateway_count,
        )
        trace_token = _REQUEST_TRACE.set(observation)
        self._record_gateway_timing("gateway_post_begin_ms")
        response = None
        try:
            try:
                # Serialize once to replay an identical request body on retries.
                content = _gateway_json_bytes(body)
                base_url = client.base_url
                url = base_url.copy_with(raw_path=base_url.raw_path + b"chat/completions")
                self._record_gateway_count("gateway_direct_dispatch_count")
                for retries_taken in range(3):
                    headers = {
                        "Authorization": f"Bearer {api_key}",
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                        "x-blueprint-retry-count": str(retries_taken),
                    }
                    # Preserve the pinned SDK's HTTPX SNI workaround.
                    extensions = (
                        {"sni_hostname": url.host.replace("_", "-")} if "_" in url.host else {}
                    )
                    http_request = transport.build_request(
                        "POST", url, content=content, headers=headers,
                        timeout=600.0, extensions=extensions,
                    )
                    self._record_gateway_count("gateway_attempt_count")
                    self._record_gateway_count("gateway_retry_max", retries_taken)
                    try:
                        # Non-stream body reads remain inside the retry boundary.
                        response = await transport.send(http_request, stream=is_streaming)
                    except httpx.TimeoutException as error:
                        if retries_taken < 2:
                            await _sleep_gateway_retry(retries_taken)
                            continue
                        raise APITimeoutError(request=http_request) from error
                    except OpenAIError:
                        raise
                    except Exception as error:
                        if retries_taken < 2:
                            await _sleep_gateway_retry(retries_taken)
                            continue
                        raise APIConnectionError(request=http_request) from error
                    try:
                        response.raise_for_status()
                    except httpx.HTTPStatusError:
                        if retries_taken < 2 and _gateway_should_retry(response):
                            await response.aclose()
                            await _sleep_gateway_retry(retries_taken, response.headers)
                            response = None
                            continue
                        if not response.is_closed:
                            await response.aread()
                        raise _gateway_status_error(response) from None
                    break
                if response is None:
                    raise RuntimeError("Gateway dispatch returned no response")
                if is_streaming:
                    result = AsyncStream[ChatCompletionChunk](
                        cast_to=ChatCompletionChunk, response=response, client=client,
                    )
                else:
                    result = _gateway_completion(response)
                self._record_gateway_timing("gateway_post_end_ms")
            except BadRequestError as exc:
                if exc.status_code == 400 and exc.code == "context_length_exceeded":
                    raise ContextWindowOverflowException(exc) from exc
                raise
            finally:
                # Reset before yielding across generator/task boundaries. The
                # request's trace callback owns subsequent stream observations.
                _REQUEST_TRACE.reset(trace_token)
            if is_streaming:
                async with result:
                    yield result
            else:
                yield result
        finally:
            # Each attempt/stream owns its response; the owner loop owns the pool.
            if response is not None:
                await response.aclose()

    async def _process_choice_content(
        self,
        choice: Any,
        data_type: str | None,
        tool_calls: dict[int, list[Any]],
        is_streaming: bool = True,
    ) -> AsyncGenerator[tuple[str | None, StreamEvent], None]:
        # LiteLLM normally normalizes the Gateway's reasoning field. Preserve
        # that fallback on a local response copy before using Strands' parser.
        source_key = "delta" if is_streaming else "message"
        source = getattr(choice, source_key)
        reasoning = getattr(source, "reasoning", None)
        if not getattr(source, "reasoning_content", None) and isinstance(reasoning, str) and reasoning:
            source = source.model_copy(update={"reasoning_content": reasoning})
            choice = choice.model_copy(update={source_key: source})
        async for item in super()._process_choice_content(
            choice, data_type, tool_calls, is_streaming=is_streaming
        ):
            yield item

    async def _handle_non_streaming_response(
        self, litellm_request: dict[str, Any]
    ) -> AsyncGenerator[StreamEvent, None]:
        async with self._gateway_response(litellm_request, is_streaming=False) as response:
            yield self.format_chunk({"chunk_type": "message_start"})
            tool_calls: dict[int, list[Any]] = {}
            data_type: str | None = None
            finish_reason: str | None = None

            if getattr(response, "choices", None):
                choice = response.choices[0]
                if getattr(choice, "message", None):
                    async for updated_data_type, chunk in self._process_choice_content(
                        choice, data_type, tool_calls, is_streaming=False
                    ):
                        data_type = updated_data_type
                        yield chunk
                finish_reason = getattr(choice, "finish_reason", None)

            if data_type:
                yield self.format_chunk({"chunk_type": "content_stop", "data_type": data_type})
            async for chunk in self._process_tool_calls(tool_calls):
                yield chunk
            yield self.format_chunk({"chunk_type": "message_stop", "data": finish_reason})
            if usage := getattr(response, "usage", None):
                yield self.format_chunk({"chunk_type": "metadata", "data": usage})

    async def _handle_streaming_response(
        self, litellm_request: dict[str, Any]
    ) -> AsyncGenerator[StreamEvent, None]:
        async with self._gateway_response(litellm_request, is_streaming=True) as response:
            yield self.format_chunk({"chunk_type": "message_start"})
            tool_calls: dict[int, list[Any]] = {}
            data_type: str | None = None
            finish_reason: str | None = None

            async for event in response:
                if not getattr(event, "choices", None):
                    continue
                choice = event.choices[0]
                async for updated_data_type, chunk in self._process_choice_content(
                    choice, data_type, tool_calls, is_streaming=True
                ):
                    data_type = updated_data_type
                    yield chunk
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
                    if data_type:
                        yield self.format_chunk({"chunk_type": "content_stop", "data_type": data_type})
                    break

            async for chunk in self._process_tool_calls(tool_calls):
                yield chunk
            yield self.format_chunk({"chunk_type": "message_stop", "data": finish_reason})
            # Match Strands LiteLLM: emit every trailing usage payload.
            async for event in response:
                if usage := getattr(event, "usage", None):
                    yield self.format_chunk({"chunk_type": "metadata", "data": usage})
