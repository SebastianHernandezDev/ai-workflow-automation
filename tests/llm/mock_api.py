"""A mock Messages API for the Anthropic adapter, over httpx2.MockTransport."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2

from app.llm.anthropic_provider import AnthropicProvider


def message_body(
    text: str,
    *,
    model: str = "claude-opus-5-6",
    stop_reason: str = "end_turn",
    input_tokens: int = 100,
    output_tokens: int = 50,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        **extra,
    }


def error_body(status: int) -> dict[str, Any]:
    kinds = {400: "invalid_request_error", 401: "authentication_error", 429: "rate_limit_error"}
    return {"type": "error", "error": {"type": kinds.get(status, "api_error"), "message": "x"}}


Handler = Callable[[httpx2.Request], httpx2.Response]


@dataclass
class MockAPI:
    """Records every HTTP request; answers with ``handler``."""

    handler: Handler
    requests: list[httpx2.Request] = field(default_factory=list)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.handler(request)

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    def provider(self, **overrides: Any) -> AnthropicProvider:
        options: dict[str, Any] = {
            "api_key": None,
            "model": "claude-opus-5-6",
            "effort": "medium",
            "max_tokens": 16_000,
            "timeout_seconds": 5.0,
            "max_retries": 0,
            "fallbacks": True,
        }
        options.update(overrides)
        if options["api_key"] is None:
            from pydantic import SecretStr

            options["api_key"] = SecretStr("sk-ant-test-not-a-real-key")
        return AnthropicProvider(
            **options,
            client_options={
                "base_url": "http://anthropic.test",
                "http_client": httpx2.AsyncClient(transport=httpx2.MockTransport(self)),
            },
        )


def json_response(status: int, body: dict[str, Any], **headers: str) -> httpx2.Response:
    return httpx2.Response(status, json=body, headers={"request-id": "req_test", **headers})
