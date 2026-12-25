import asyncio
import json

import httpx
import pytest

from app.core.config import Settings
from app.core.llm import LLMError, OpenAICompatibleClient
from app.core.retries import InterfaceRetryTracker, reset_tracker, set_tracker


def make_settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "llm_base_url": "https://llm.example/v1",
        "llm_api_key": "sk-test",
        "llm_model": "test-model",
    }
    values.update(overrides)
    return Settings(**values)


def test_complete_json_parses_fenced_json_and_sends_json_mode():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '```json\n{"ok": true}\n```'}}
                ]
            },
        )

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )

    result = asyncio.run(client.complete_json(system="system", user="user"))

    assert result == {"ok": True}
    body = json.loads(requests[0].content)
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "test-model"
    assert requests[0].headers["authorization"] == "Bearer sk-test"


def test_complete_json_does_not_retry_auth_error():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "bad key"})

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )

    with pytest.raises(LLMError) as exc_info:
        asyncio.run(client.complete_json(system="system", user="user"))

    assert exc_info.value.code == "LLM_REQUEST_FAILED"
    assert exc_info.value.retryable is False
    assert calls == 1


def test_complete_json_retries_server_error_once():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={"error": "temporary"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": true}'}}]}
        )

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )

    result = asyncio.run(client.complete_json(system="system", user="user"))

    assert result == {"ok": True}
    assert calls == 2


def test_complete_json_rejects_non_json_content():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "not json"}}]}
        )

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )

    with pytest.raises(LLMError) as exc_info:
        asyncio.run(client.complete_json(system="system", user="user"))

    assert exc_info.value.code == "LLM_INVALID_JSON"
    assert exc_info.value.retryable is True


def test_complete_json_rejects_incomplete_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )

    with pytest.raises(LLMError) as exc_info:
        asyncio.run(client.complete_json(system="system", user="user"))

    assert exc_info.value.code == "LLM_INVALID_RESPONSE"


def test_complete_json_requires_api_key():
    client = OpenAICompatibleClient(make_settings(llm_api_key=""))

    with pytest.raises(LLMError) as exc_info:
        asyncio.run(client.complete_json(system="system", user="user"))

    assert exc_info.value.code == "LLM_NOT_CONFIGURED"
    assert exc_info.value.retryable is False


def test_retry_budget_records_consumed_retries():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"error": "temporary"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": true}'}}]}
        )

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )
    tracker = InterfaceRetryTracker(limit=2)
    token = set_tracker(tracker)
    try:
        result = asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert result == {"ok": True}
    assert calls == 2
    assert tracker.snapshot() == {"llm": 1}


def test_retry_budget_blocks_retry_when_exhausted():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={"error": "down"})

    client = OpenAICompatibleClient(
        make_settings(), transport=httpx.MockTransport(handler)
    )
    tracker = InterfaceRetryTracker(limit=2, counts={"llm": 2})
    token = set_tracker(tracker)
    try:
        with pytest.raises(LLMError) as exc_info:
            asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert exc_info.value.code == "INTERFACE_RETRY_EXCEEDED"
    assert exc_info.value.retryable is False
    assert calls == 1
    assert tracker.snapshot() == {"llm": 2}


@pytest.mark.parametrize("empty_content", [None, "", " \n\t"])
def test_empty_response_retries_once_and_uses_task_budget(empty_content):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        content = empty_content if calls == 1 else '{"ok": true}'
        return httpx.Response(200, json={"choices": [{
            "message": {"content": content}, "finish_reason": "stop",
        }]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    tracker = InterfaceRetryTracker(limit=2)
    token = set_tracker(tracker)
    try:
        result = asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert result == {"ok": True}
    assert calls == 2
    assert tracker.snapshot() == {"llm": 1}


def test_continuous_empty_response_stops_after_two_attempts():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    tracker = InterfaceRetryTracker(limit=2)
    token = set_tracker(tracker)
    try:
        with pytest.raises(LLMError) as exc_info:
            asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert exc_info.value.code == "LLM_INVALID_RESPONSE"
    assert exc_info.value.retryable is True
    assert calls == 2
    assert tracker.snapshot() == {"llm": 1}


def test_empty_response_respects_exhausted_task_budget():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": None}}]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    tracker = InterfaceRetryTracker(limit=2, counts={"llm": 2})
    token = set_tracker(tracker)
    try:
        with pytest.raises(LLMError) as exc_info:
            asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert exc_info.value.code == "INTERFACE_RETRY_EXCEEDED"
    assert exc_info.value.retryable is False
    assert calls == 1
    assert tracker.snapshot() == {"llm": 2}


def test_http_failure_and_empty_response_share_the_attempt_limit():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {"content": " "}}]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    tracker = InterfaceRetryTracker(limit=2)
    token = set_tracker(tracker)
    try:
        with pytest.raises(LLMError) as exc_info:
            asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert exc_info.value.code == "LLM_INVALID_RESPONSE"
    assert calls == 2
    assert tracker.snapshot() == {"llm": 1}


@pytest.mark.parametrize("message, finish_reason", [
    ({"content": None, "refusal": "private refusal text"}, "stop"),
    ({"content": ""}, "content_filter"),
])
def test_explicit_refusal_or_filter_is_not_retried(message, finish_reason):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{
            "message": message, "finish_reason": finish_reason,
        }]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    tracker = InterfaceRetryTracker(limit=2)
    token = set_tracker(tracker)
    try:
        with pytest.raises(LLMError) as exc_info:
            asyncio.run(client.complete_json(system="system", user="user"))
    finally:
        reset_tracker(token)

    assert exc_info.value.code == "LLM_INVALID_RESPONSE"
    assert exc_info.value.retryable is False
    assert calls == 1 and not tracker.snapshot()


def test_non_text_content_is_not_misclassified_as_transient_empty_response():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": {"unexpected": True}}}]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError) as exc_info:
        asyncio.run(client.complete_json(system="system", user="user"))
    assert exc_info.value.code == "LLM_INVALID_RESPONSE"
    assert exc_info.value.retryable is False
    assert calls == 1


def test_empty_response_logs_only_allowlisted_diagnostics(caplog):
    secret = "sk-private-test-key"
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        content = " \n" if calls == 1 else '{"ok": true}'
        return httpx.Response(200, headers={"x-request-id": "private-header"}, json={
            "choices": [{
                "finish_reason": "length" if calls == 1 else "stop",
                "message": {"content": content, "reasoning_content": "private model reasoning"},
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 4000, "total_tokens": 4100,
                      "completion_tokens_details": {"reasoning_tokens": 3999}},
            "private_extra": secret,
        })

    caplog.set_level("INFO", logger="app.core.llm")
    client = OpenAICompatibleClient(make_settings(llm_api_key=secret), transport=httpx.MockTransport(handler))
    assert asyncio.run(client.complete_json(system="private system prompt", user="private user text")) == {"ok": True}
    records = [r.getMessage() for r in caplog.records if r.name == "app.core.llm"]
    metadata = [json.loads(message.split(": ", 1)[1]) for message in records]
    assert metadata[0]["attempt"] == 1 and metadata[1]["attempt"] == 2
    assert metadata[0]["finish_reason"] == "length"
    assert metadata[0]["max_tokens"] == 4000
    assert metadata[0]["content_chars"] == 2
    assert metadata[0]["completion_tokens"] == 4000
    assert metadata[0]["reasoning_tokens"] == 3999
    assert metadata[0]["reasoning_chars"] == len("private model reasoning")
    for private in (secret, "private system prompt", "private user text", "private model reasoning", "private-header", '{"ok": true}'):
        assert private not in "\n".join(records)


def test_unexpected_metadata_cannot_echo_arbitrary_provider_text(caplog):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "sk-secret-in-finish-reason", "message": {"content": ""}}],
            "usage": {"prompt_tokens": "sk-secret-in-usage", "completion_tokens": True,
                      "total_tokens": -1, "completion_tokens_details": {"reasoning_tokens": "private"}},
        })

    caplog.set_level("INFO", logger="app.core.llm")
    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError):
        asyncio.run(client.complete_json(system="system", user="user"))
    records = [r.getMessage() for r in caplog.records if r.name == "app.core.llm"]
    assert len(records) == 2 and calls == 2
    for record in records:
        metadata = json.loads(record.split(": ", 1)[1])
        assert metadata["finish_reason"] == "unknown"
        assert all(name not in metadata for name in ("prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens"))
        assert "sk-secret" not in record and "private" not in record


def test_malformed_optional_diagnostics_do_not_break_valid_response(caplog):
    def handler(request):
        return httpx.Response(200, json={
            "choices": [{"finish_reason": {"unexpected": "object"}, "message": {"content": '{"ok": true}'}}],
            "usage": ["unexpected"],
        })

    caplog.set_level("INFO", logger="app.core.llm")
    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))
    assert asyncio.run(client.complete_json(system="system", user="user")) == {"ok": True}
    assert '"finish_reason": "unknown"' in caplog.text


def test_empty_response_retry_is_persisted_by_existing_workflow_node_wrapper():
    from app.graph.state import NewsTaskState
    from app.graph.workflow import _tracked_node

    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        content = None if calls == 1 else '{"ok": true}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = OpenAICompatibleClient(make_settings(), transport=httpx.MockTransport(handler))

    async def node(state):
        assert await client.complete_json(system="system", user="user") == {"ok": True}
        return {}

    state = NewsTaskState(task_id="TASK_EMPTY_RETRY", topic="Retry test", revision_round=1)
    updated = asyncio.run(_tracked_node(node, 2)(state))
    assert updated == {"interface_retry_counts": {"llm": 1}}
    assert state.revision_round == 1
