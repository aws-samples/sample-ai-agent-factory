"""Offline SDK-shaped ToolResult delivery tests. No SDK clients or network."""
from __future__ import annotations

import copy
import json
from types import MappingProxyType, SimpleNamespace

import pytest

import agent

PING = "target-tool-ping___tool-ping"
ECHO = "target-tool-echo___tool-echo"


class FakeMcpClient:
    def __init__(self, result, name):
        self.result = result
        self.name = name
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def list_tools_sync(self):
        return [SimpleNamespace(tool_name=self.name)]

    def call_tool_sync(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


def adapter(result, name=PING):
    value = agent._McpToolAdapter.__new__(agent._McpToolAdapter)
    value._client = FakeMcpClient(result, name)
    return value


def sdk_result(name=PING, *, status="success", text="pong", **extra):
    # Pinned strands-agents1.44.0 constructs this plain TypedDict shape.
    return {"status": status, "content": [{"text": text}], "toolUseId": name, **extra}


def config(name):
    return agent.ReferenceAgentConfig(
        tenant_id="offline-tenant", agent_id="offline-agent", env_name="nonprod",
        guardrail_identifier="offline-required-guardrail", model_id="offline-model",
        subscribed_tools=(name,),
    )


class FakeMemory:
    def put_event(self, **kwargs):
        self.saved = copy.deepcopy(kwargs)
        return "offline-event"

    def get_event(self, **kwargs):
        assert kwargs["actor_id"] == self.saved["actor_id"]
        assert kwargs["session_id"] == self.saved["session_id"]
        return self.saved["payload"]


class MessageCheckingLlm:
    def __init__(self, name, arguments, expected):
        self.name, self.arguments, self.expected = name, arguments, expected
        self.calls = []

    def complete(self, messages, *, guardrail_identifier, stream):
        self.calls.append(copy.deepcopy(messages))
        assert guardrail_identifier == "offline-required-guardrail"
        assert stream is True
        if len(self.calls) == 1:
            return "TOOL " + self.name + " " + json.dumps(self.arguments)
        assert messages[-1]["role"] == "tool"
        assert json.loads(messages[-1]["content"]) == self.expected
        # The follow-up model can now see the actual content and error fields.
        return "Reviewed the returned tool content. <done/>"


@pytest.mark.parametrize("name,arguments,text,structured", [
    (PING, {}, "pong", {"reply": "pong"}),
    (ECHO, {"message": "Operator workflow client check"},
     "Operator workflow client check", {"echo": "Operator workflow client check"}),
])
def test_sdk144_success_dictionary_content_reaches_next_core_tool_message(
    name, arguments, text, structured,
):
    returned = sdk_result(name, text=text, structuredContent=structured, isError=False)
    tools = adapter(returned, name)
    llm = MessageCheckingLlm(name, arguments, returned)
    memory = FakeMemory()
    result = agent.ReferenceAgentCore(config(name), llm, tools, memory).run(
        "Offline synthetic task", actor_id="offline_actor", session_id="offline_session")
    assert len(llm.calls) == 2
    assert result.tool_calls == [name]
    assert result.stop_reason == "done" and result.memory_round_trip is True
    assert tools._client.calls == [
        {"tool_use_id": name, "name": name, "arguments": arguments}]
    assert returned["content"][0]["text"] == text


@pytest.mark.parametrize("extra", [
    {"isError": True, "structuredContent": {"error": "offline tool rejected input"}},
    {},  # SDK protocol/client-exception results have error status/content without isError.
])
def test_sdk144_error_dictionary_reaches_next_core_message_without_unknown_status(extra):
    returned = sdk_result(status="error", text="Tool execution failed: offline fixture", **extra)
    tools = adapter(returned)
    llm = MessageCheckingLlm(PING, {}, returned)
    result = agent.ReferenceAgentCore(config(PING), llm, tools).run(
        "Offline synthetic task", actor_id="offline_actor", session_id="offline_session")
    assert result.stop_reason == "done"
    actual = json.loads(llm.calls[1][-1]["content"])
    assert actual["status"] == "error"
    assert actual["content"] == returned["content"]
    assert "unknown" not in actual.values()


def test_documented_fields_preserved_private_transport_metadata_excluded_without_input_mutation():
    returned = sdk_result(
        structuredContent={"nested": [None, True, 1, 1.5, {"key": "value"}]}, isError=False)
    returned.update({
        "metadata": {"private_trace": object()},
        "_meta": {"headers": {"authorization": "offline-sensitive-sentinel"}},
        "headers": {"private_header": "offline-sensitive-sentinel"},
        "traces": ["offline-sensitive-sentinel"],
    })
    result = adapter(returned).call_tool(PING, {})
    assert set(result) == {"status", "content", "structuredContent", "isError", "toolUseId"}
    assert result["content"] == returned["content"]
    assert result["structuredContent"] == returned["structuredContent"]
    assert result["isError"] is False and result["toolUseId"] == PING
    assert "_meta" in returned and "metadata" in returned
    assert "offline-sensitive-sentinel" not in json.dumps(result)
    result["content"][0]["text"] = "independent-copy"
    assert returned["content"][0]["text"] == "pong"


def test_json_safe_mapping_objects_and_json_content_are_preserved():
    returned = MappingProxyType({
        "status": "success", "toolUseId": PING,
        "content": [MappingProxyType({"json": MappingProxyType({"count": 180, "ok": True})})],
        "structuredContent": MappingProxyType({"nested": [1, None]}),
    })
    assert adapter(returned).call_tool(PING, {}) == {
        "status": "success", "toolUseId": PING,
        "content": [{"json": {"count": 180, "ok": True}}],
        "structuredContent": {"nested": [1, None]},
    }


@pytest.mark.parametrize("returned", [
    None,
    SimpleNamespace(status="success", content=[{"text": "pong"}], toolUseId=PING),
    {"status": "unknown", "content": [{"text": "pong"}], "toolUseId": PING},
    {"status": "success", "toolUseId": PING},
    {"status": "success", "content": {}, "toolUseId": PING},
    {"status": "success", "content": ["not-a-content-block"], "toolUseId": PING},
    {"status": "success", "content": [], "toolUseId": ""},
    {"status": "success", "content": []},
    sdk_result(structuredContent=[]),
    sdk_result(isError="false"),
    sdk_result(text=b"not-json-text"),
    sdk_result(structuredContent={"not_finite": float("nan")}),
    sdk_result(structuredContent={"not_finite": float("inf")}),
    sdk_result(structuredContent={1: "non-string-key"}),
    sdk_result(structuredContent={"unsupported": {"set"}}),
    {"status": "success", "toolUseId": PING,
     "content": [{"image": {"source": {"bytes": b"unsupported-binary"}}}]},
])
def test_invalid_or_non_json_result_fails_before_followup_model_answer(returned):
    tools = adapter(returned)
    llm = MessageCheckingLlm(PING, {}, {})
    with pytest.raises(agent.AgentError, match="MCP tool result"):
        agent.ReferenceAgentCore(config(PING), llm, tools).run(
            "Offline synthetic task", actor_id="offline_actor", session_id="offline_session")
    assert len(llm.calls) == 1
    assert len(tools._client.calls) == 1


def test_recursive_content_fails_with_fixed_error_without_content():
    circular = {}
    circular["loop"] = circular
    with pytest.raises(agent.AgentError, match="^MCP tool result is not JSON-safe$") as error:
        adapter(sdk_result(structuredContent=circular)).call_tool(PING, {})
    assert "loop" not in str(error.value)
