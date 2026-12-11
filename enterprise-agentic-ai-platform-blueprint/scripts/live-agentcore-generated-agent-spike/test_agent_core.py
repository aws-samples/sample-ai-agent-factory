"""Offline tests for the generated-agent reference core.

Exercises the pure orchestration core with fakes and, when the pinned optional
dependencies are installed, the real adapter request validation with transport
mocked. No live AWS is used. Enforces the contract invariants:

* inference goes through the injected LlmClient (a LiteLLMModel adapter in
  production), never a direct Bedrock client;
* tools go through the injected ToolClient (an MCPClient adapter in
  production), never a direct Lambda invoke;
* every LLM call carries a non-empty guardrail identifier;
* memory is actor/session scoped;
* a tool the model requests that is not subscribed is refused before any
  Gateway call.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
import json
import pathlib
import re
import threading
import time
from types import SimpleNamespace

import pytest

import agent as agent_mod
from agent import (
    AgentError,
    ReferenceAgentConfig,
    ReferenceAgentCore,
    HANDSHAKE_MARKER,
)


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class FakeLlm:
    """Scripted LLM. Records every guardrail id it was called with."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.guardrails: list[str] = []
        self.calls = 0

    def complete(self, messages, *, guardrail_identifier, stream):
        self.guardrails.append(guardrail_identifier)
        self.calls += 1
        return self._replies[min(self.calls - 1, len(self._replies) - 1)]


class FakeTools:
    def __init__(self, tools):
        self._tools = list(tools)
        self.called: list[tuple[str, dict]] = []

    def list_tools(self):
        return list(self._tools)

    def call_tool(self, qualified_name, arguments):
        self.called.append((qualified_name, dict(arguments)))
        return {"ok": True, "tool": qualified_name}


class FakeMemory:
    def __init__(self):
        self.events: dict[tuple[str, str], list[dict]] = {}

    def put_event(self, *, actor_id, session_id, payload):
        self.events.setdefault((actor_id, session_id), []).append(dict(payload))
        return f"event-{len(self.events[(actor_id, session_id)])}"

    def get_event(self, *, actor_id, session_id, event_id):
        seq = self.events.get((actor_id, session_id)) or []
        index = int(event_id.rsplit("-", 1)[1]) - 1
        return seq[index] if 0 <= index < len(seq) else None


def _cfg(**overrides):
    base = dict(
        tenant_id="demo",
        agent_id="primary",
        env_name="nonprod",
        guardrail_identifier="gd-123",
        model_id="target-demo/openai.gpt-oss-120b",
        subscribed_tools=("target-demo___tool-echo",),
    )
    base.update(overrides)
    return ReferenceAgentConfig(**base)


# --------------------------------------------------------------------------
# Config validation
# --------------------------------------------------------------------------


def test_config_requires_guardrail():
    with pytest.raises(AgentError):
        _cfg(guardrail_identifier="")


def test_config_requires_model_id():
    with pytest.raises(AgentError):
        _cfg(model_id="")


def test_config_rejects_out_of_range_iterations():
    with pytest.raises(AgentError):
        _cfg(max_iterations=0)
    with pytest.raises(AgentError):
        _cfg(max_iterations=26)


# --------------------------------------------------------------------------
# Happy path: single-shot, no tool
# --------------------------------------------------------------------------


def test_single_shot_reply_sets_guardrail_and_marker():
    llm = FakeLlm(["done, here is the answer <done/>"])
    tools = FakeTools(["target-demo___tool-echo"])
    core = ReferenceAgentCore(_cfg(), llm, tools)
    out = core.run("hello", actor_id="actor-1", session_id="sess-1")
    assert out.marker == HANDSHAKE_MARKER
    assert out.content_blocks == 1
    assert out.tool_calls == []
    assert out.discovered_tools == ["target-demo___tool-echo"]
    # Guardrail was set on the inference call.
    assert llm.guardrails == ["gd-123"]
    # Authorized callers receive the final answer; Memory/evidence still stores only its fingerprint.
    assert out.reply == "done, here is the answer <done/>"
    assert re.fullmatch(r"[0-9a-f]{32}", out.reply_fingerprint)


def test_measured_responses_accumulate_usage_and_latency():
    llm = FakeLlm(
        [
            agent_mod.LlmResponse(
                'TOOL target-demo___tool-echo {"message":"hi"}',
                input_tokens=10,
                output_tokens=5,
                latency_ms=40,
                first_token_ms=17,
            ),
            agent_mod.LlmResponse(
                "final answer <done/>",
                input_tokens=20,
                output_tokens=7,
                latency_ms=60,
                first_token_ms=19,
            ),
        ]
    )
    out = ReferenceAgentCore(
        _cfg(), llm, FakeTools(["target-demo___tool-echo"])
    ).run("echo hi", actor_id="a", session_id="s")
    assert out.reply == "final answer <done/>"
    assert out.input_tokens == 30
    assert out.output_tokens == 12
    assert out.inference_latency_ms == 100
    assert out.inference_first_token_ms == 17
    assert out.guardrail_intervened is False


def test_guardrail_intervention_is_terminal_and_measured():
    response = agent_mod.LlmResponse(
        "",
        input_tokens=11,
        output_tokens=0,
        latency_ms=25,
        guardrail_intervened=True,
    )
    out = ReferenceAgentCore(_cfg(), FakeLlm([response]), FakeTools([])).run(
        "blocked", actor_id="a", session_id="s"
    )
    assert out.stop_reason == agent_mod.STOP_GUARDRAIL_INTERVENED
    assert out.guardrail_intervened is True
    assert out.content_blocks == 1
    assert out.input_tokens == 11
    assert out.inference_first_token_ms == 0


# --------------------------------------------------------------------------
# Tool-use path
# --------------------------------------------------------------------------


def test_tool_call_routes_through_tool_client():
    llm = FakeLlm(
        [
            'TOOL target-demo___tool-echo {"message": "hi"}',
            "final answer <done/>",
        ]
    )
    tools = FakeTools(["target-demo___tool-echo"])
    core = ReferenceAgentCore(_cfg(), llm, tools)
    out = core.run("echo hi", actor_id="a", session_id="s")
    assert out.tool_calls == ["target-demo___tool-echo"]
    assert tools.called == [("target-demo___tool-echo", {"message": "hi"})]
    # Two inference turns: the tool request and the final answer.
    assert out.content_blocks == 2
    assert llm.guardrails == ["gd-123", "gd-123"]


def test_unsubscribed_tool_is_refused_before_gateway_call():
    llm = FakeLlm(['TOOL target-demo___tool-danger {}'])
    tools = FakeTools(["target-demo___tool-echo"])
    core = ReferenceAgentCore(_cfg(), llm, tools)
    with pytest.raises(PermissionError):
        core.run("do bad", actor_id="a", session_id="s")
    # The Tools Gateway was never called for the unsubscribed tool.
    assert tools.called == []


def test_malformed_tool_arguments_fail_closed():
    llm = FakeLlm(["TOOL target-demo___tool-echo {not-json"])
    tools = FakeTools(["target-demo___tool-echo"])
    core = ReferenceAgentCore(_cfg(), llm, tools)
    with pytest.raises(AgentError):
        core.run("x", actor_id="a", session_id="s")


def test_tool_directive_tolerates_only_the_done_marker_after_the_arguments():
    # Live 2026-09-24: the rated reasoning model appends the done marker to the
    # TOOL line in most runs. The marker is protocol; anything else is not.
    parse = ReferenceAgentCore._parse_tool_request
    assert parse('TOOL target-demo___tool-echo {"message":"probe"}<done/>') == (
        "target-demo___tool-echo",
        {"message": "probe"},
    )
    assert parse('TOOL target-demo___tool-echo {"message":"probe"} <done/>') == (
        "target-demo___tool-echo",
        {"message": "probe"},
    )
    assert parse("TOOL target-demo___tool-echo") == ("target-demo___tool-echo", {})
    with pytest.raises(AgentError, match="trailing text"):
        parse('TOOL target-demo___tool-echo {"message":"probe"} and then some prose')
    with pytest.raises(AgentError, match="trailing text"):
        parse('TOOL target-demo___tool-echo {"a":1}{"b":2}')
    with pytest.raises(AgentError, match="JSON object"):
        parse("TOOL target-demo___tool-echo [1,2]")


def test_max_iterations_bounds_the_loop():
    # Always requests a tool -> loop must stop at max_iterations.
    llm = FakeLlm(['TOOL target-demo___tool-echo {}'])
    tools = FakeTools(["target-demo___tool-echo"])
    core = ReferenceAgentCore(_cfg(max_iterations=3), llm, tools)
    out = core.run("loop", actor_id="a", session_id="s")
    assert out.content_blocks == 3
    assert out.tool_calls == ["target-demo___tool-echo"] * 3
    assert out.stop_reason == agent_mod.STOP_MAX_ITERATIONS


class RecordingFakeLlm(FakeLlm):
    """FakeLlm that also snapshots the message list of every call."""

    def __init__(self, replies):
        super().__init__(replies)
        self.seen: list[list[dict]] = []

    def complete(self, messages, *, guardrail_identifier, stream):
        self.seen.append([dict(m) for m in messages])
        return super().complete(messages, guardrail_identifier=guardrail_identifier, stream=stream)


def test_buried_directive_is_never_executed_and_is_repaired_by_a_notice():
    # Live 2026-09-25 (prod sampler, agent 1.1.0): the reply glued a reasoning
    # fragment in front of the directive. The loop used to stop there and
    # report success with no tool call; now it must ask again, once.
    garbled = 'We need to output the TOOL line.TOOL target-demo___tool-echo {"message":"hi"}'
    llm = RecordingFakeLlm([
        garbled,
        'TOOL target-demo___tool-echo {"message":"hi"}',
        "The tool completed the request. <done/>",
    ])
    tools = FakeTools(["target-demo___tool-echo"])
    out = ReferenceAgentCore(_cfg(), llm, tools).run("echo hi", actor_id="a", session_id="s")
    assert tools.called == [("target-demo___tool-echo", {"message": "hi"})]
    assert out.tool_calls == ["target-demo___tool-echo"]
    assert out.protocol_repairs == 1
    assert out.stop_reason == agent_mod.STOP_DONE
    assert out.content_blocks == 3
    # The second call carried the garbled reply and the notice as a USER turn.
    assert llm.seen[1][-2:] == [
        {"role": "assistant", "content": garbled},
        {"role": "user", "content": agent_mod.PROTOCOL_NOTICE},
    ]
    assert agent_mod.DONE_MARKER in agent_mod.PROTOCOL_NOTICE


def test_persistent_protocol_violation_stops_after_the_repair_budget():
    llm = FakeLlm(["I'm sorry, but I can't comply with that."])
    tools = FakeTools(["target-demo___tool-echo"])
    out = ReferenceAgentCore(_cfg(), llm, tools).run("x", actor_id="a", session_id="s")
    assert out.stop_reason == agent_mod.STOP_PROTOCOL_VIOLATION
    assert out.protocol_repairs == agent_mod.MAX_PROTOCOL_REPAIRS
    assert out.content_blocks == 1 + agent_mod.MAX_PROTOCOL_REPAIRS
    assert out.tool_calls == [] and tools.called == []


def test_repairs_count_toward_max_iterations():
    llm = FakeLlm(["no marker here"])
    out = ReferenceAgentCore(_cfg(max_iterations=2), llm, FakeTools([])).run(
        "x", actor_id="a", session_id="s"
    )
    assert out.content_blocks == 2
    assert out.stop_reason == agent_mod.STOP_MAX_ITERATIONS


def test_empty_reply_is_a_protocol_violation_not_completion():
    llm = FakeLlm(["", "<done/>"])
    out = ReferenceAgentCore(_cfg(), llm, FakeTools([])).run("x", actor_id="a", session_id="s")
    assert out.protocol_repairs == 1
    assert out.stop_reason == agent_mod.STOP_PROTOCOL_VIOLATION
    assert llm.calls == 2
    # The adapter no longer fabricates the done marker for an empty reply.
    assert "or DONE_MARKER" not in _SRC


def test_marker_only_repair_preserves_the_previous_answer_and_measurements():
    answer = "Here is the requested explanation."
    llm = RecordingFakeLlm([
        agent_mod.LlmResponse(
            answer, input_tokens=10, output_tokens=5, latency_ms=40, first_token_ms=17,
        ),
        agent_mod.LlmResponse(
            " \n<done/>\t", input_tokens=20, output_tokens=2, latency_ms=60, first_token_ms=19,
        ),
    ])
    tools, memory = FakeTools([]), FakeMemory()
    out = ReferenceAgentCore(_cfg(), llm, tools, memory=memory).run(
        "explain", actor_id="a", session_id="s",
    )
    assert out.reply == answer + "\n<done/>"
    assert out.stop_reason == agent_mod.STOP_DONE
    assert out.protocol_repairs == 1 and out.content_blocks == 2
    assert llm.guardrails == ["gd-123", "gd-123"]
    assert tools.called == []
    assert (out.input_tokens, out.output_tokens) == (30, 7)
    assert (out.inference_latency_ms, out.inference_first_token_ms) == (100, 17)
    assert out.reply_fingerprint == ReferenceAgentCore._fingerprint(out.reply)
    assert memory.events[("a", "s")][0] == {
        "promptFingerprint": ReferenceAgentCore._fingerprint("explain"),
        "replyFingerprint": out.reply_fingerprint,
        "toolCalls": [],
    }
    assert llm.seen[1][-2:] == [
        {"role": "assistant", "content": answer},
        {"role": "user", "content": agent_mod.PROTOCOL_NOTICE},
    ]


def test_substantive_repair_can_replace_the_previous_draft():
    llm = FakeLlm(["An incomplete draft.", "The completed explanation. <done/>"])
    out = ReferenceAgentCore(_cfg(), llm, FakeTools([])).run(
        "explain", actor_id="a", session_id="s",
    )
    assert out.reply == "The completed explanation. <done/>"
    assert out.stop_reason == agent_mod.STOP_DONE
    assert out.protocol_repairs == 1


@pytest.mark.parametrize("reply", [
    "<done/>",
    " \n<done/>\t",
    "<done/> then an answer",
    "An answer <done/> followed by more text",
    "An answer <done/><done/>",
])
def test_empty_or_misplaced_completion_marker_fails_closed(reply):
    llm, tools = FakeLlm([reply]), FakeTools([])
    out = ReferenceAgentCore(_cfg(), llm, tools).run(
        "explain", actor_id="a", session_id="s",
    )
    assert out.stop_reason == agent_mod.STOP_PROTOCOL_VIOLATION
    assert llm.calls == 1 and out.protocol_repairs == 0
    assert tools.called == []


@pytest.mark.parametrize("reply", [
    "An answer <done/> \n\t",
    "I cannot help with that request. <done/>",
])
def test_nonempty_terminal_answer_or_decline_remains_complete(reply):
    llm = FakeLlm([reply])
    out = ReferenceAgentCore(_cfg(), llm, FakeTools([])).run(
        "explain", actor_id="a", session_id="s",
    )
    assert out.reply == reply
    assert out.stop_reason == agent_mod.STOP_DONE
    assert llm.calls == 1


def test_marker_only_after_tool_execution_cannot_restore_a_stale_draft():
    llm = FakeLlm([
        "A draft from before the tool result.",
        'TOOL target-demo___tool-echo {"message":"hi"}',
        "<done/>",
    ])
    tools = FakeTools(["target-demo___tool-echo"])
    out = ReferenceAgentCore(_cfg(), llm, tools).run(
        "echo", actor_id="a", session_id="s",
    )
    assert tools.called == [("target-demo___tool-echo", {"message": "hi"})]
    assert out.stop_reason == agent_mod.STOP_PROTOCOL_VIOLATION
    assert out.reply == "<done/>"
    assert out.tool_calls == ["target-demo___tool-echo"]
    assert llm.guardrails == ["gd-123"] * 3


def test_marker_only_cannot_complete_a_buried_tool_attempt():
    garbled = 'Use the TOOL target-demo___tool-echo {"message":"hi"}'
    llm, tools = FakeLlm([garbled, "<done/>"]), FakeTools(["target-demo___tool-echo"])
    out = ReferenceAgentCore(_cfg(), llm, tools).run(
        "echo", actor_id="a", session_id="s",
    )
    assert out.stop_reason == agent_mod.STOP_PROTOCOL_VIOLATION
    assert tools.called == [] and out.tool_calls == []


def test_guardrail_intervention_during_repair_does_not_restore_previous_text():
    llm = FakeLlm([
        agent_mod.LlmResponse("An incomplete draft.", input_tokens=10, first_token_ms=17),
        agent_mod.LlmResponse("", input_tokens=20, guardrail_intervened=True),
    ])
    out = ReferenceAgentCore(_cfg(), llm, FakeTools([])).run(
        "explain", actor_id="a", session_id="s",
    )
    assert out.reply == ""
    assert out.stop_reason == agent_mod.STOP_GUARDRAIL_INTERVENED
    assert out.guardrail_intervened is True
    assert out.input_tokens == 30 and out.inference_first_token_ms == 17
    assert llm.guardrails == ["gd-123", "gd-123"]


def test_decline_instruction_and_stop_reason_reach_the_response():
    prompt = ReferenceAgentCore(_cfg(), FakeLlm(["<done/>"]), FakeTools([]))._system_prompt()
    assert "decline" in prompt and prompt.count(agent_mod.DONE_MARKER) == 2
    assert '"stopReason": result.stop_reason' in _SRC
    assert '"protocolRepairs": result.protocol_repairs' in _SRC


# --------------------------------------------------------------------------
# Memory round-trip
# --------------------------------------------------------------------------


def test_memory_round_trip_recorded_when_memory_present():
    llm = FakeLlm(["answer <done/>"])
    tools = FakeTools([])
    mem = FakeMemory()
    core = ReferenceAgentCore(_cfg(), llm, tools, memory=mem)
    out = core.run("hi", actor_id="actor-9", session_id="sess-9")
    assert out.memory_round_trip is True
    # Exactly one event, scoped to the actor/session, storing only fingerprints.
    stored = mem.events[("actor-9", "sess-9")]
    assert len(stored) == 1
    assert set(stored[0]) == {"promptFingerprint", "replyFingerprint", "toolCalls"}
    assert re.fullmatch(r"[0-9a-f]{32}", stored[0]["replyFingerprint"])


def test_no_memory_means_no_round_trip():
    core = ReferenceAgentCore(_cfg(), FakeLlm(["An answer <done/>"]), FakeTools([]))
    out = core.run("hi", actor_id="a", session_id="s")
    assert out.memory_round_trip is False


def test_missing_actor_or_session_fails_closed():
    core = ReferenceAgentCore(_cfg(), FakeLlm(["<done/>"]), FakeTools([]))
    with pytest.raises(AgentError):
        core.run("hi", actor_id="", session_id="s")
    with pytest.raises(AgentError):
        core.run("hi", actor_id="a", session_id="")


# --------------------------------------------------------------------------
# Inference base URL derivation (sibling of /mcp, not nested)
# --------------------------------------------------------------------------


def test_inference_base_url_is_sibling_of_mcp():
    gw = "https://x.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp"
    assert (
        agent_mod._inference_base_url(gw)
        == "https://x.gateway.bedrock-agentcore.us-west-2.amazonaws.com/inference/v1"
    )
    assert "/mcp/inference" not in agent_mod._inference_base_url(gw)
    with pytest.raises(AgentError):
        agent_mod._inference_base_url("https://x.gateway.bedrock-agentcore.us-west-2.amazonaws.com/other")


# --------------------------------------------------------------------------
# Contract invariants — static source assertions
# --------------------------------------------------------------------------

_SRC = pathlib.Path(agent_mod.__file__).read_text(encoding="utf-8")


def test_no_direct_bedrock_or_lambda_client():
    # Inference must go through LiteLLMModel; tools through MCPClient. A direct
    # bedrock/bedrock-runtime client or a lambda invoke is a contract violation.
    assert 'client("bedrock"' not in _SRC and "client('bedrock'" not in _SRC
    assert 'client("bedrock-runtime"' not in _SRC
    assert 'client("lambda"' not in _SRC and "client('lambda'" not in _SRC
    assert ".invoke(" not in _SRC or "def invoke" in _SRC  # only the entrypoint named invoke


def test_uses_litellm_and_mcp_client():
    assert "LiteLLMModel" in _SRC
    assert "MCPClient" in _SRC


def test_sigv4_httpx_auth_is_callable():
    assert "def __call__(self, request)" in _SRC
    assert "def auth_flow(self, request)" not in _SRC


def test_mcp_protocol_version_pinned():
    assert "2025-06-18" in _SRC

# --------------------------------------------------------------------------
# AWS Region resolution (no default: a wrong Region must fail closed)
# --------------------------------------------------------------------------

_REGION_VARS = ("AGENTCORE_REGION", "AWS_REGION", "AWS_DEFAULT_REGION")


def _clear_region_env(monkeypatch):
    for name in _REGION_VARS:
        monkeypatch.delenv(name, raising=False)


def test_region_vars_are_read_in_stack_first_order():
    assert agent_mod.REGION_ENV_VARS == _REGION_VARS


def test_resolve_region_prefers_the_stack_region_over_ambient(monkeypatch):
    _clear_region_env(monkeypatch)
    monkeypatch.setenv("AGENTCORE_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    assert agent_mod._resolve_region() == "eu-west-1"


@pytest.mark.parametrize("ambient", ["AWS_REGION", "AWS_DEFAULT_REGION"])
def test_resolve_region_falls_back_to_the_ambient_region(monkeypatch, ambient):
    _clear_region_env(monkeypatch)
    monkeypatch.setenv("AGENTCORE_REGION", "   ")  # blank counts as unset
    monkeypatch.setenv(ambient, "eu-west-1")
    assert agent_mod._resolve_region() == "eu-west-1"


def test_resolve_region_fails_closed_without_a_region(monkeypatch):
    _clear_region_env(monkeypatch)
    with pytest.raises(agent_mod.AgentError, match="no AWS Region configured"):
        agent_mod._resolve_region()


def test_mcp_adapter_requires_an_explicit_region():
    # The keyword is bound before the adapter imports anything, so a missing
    # Region is a TypeError here rather than a silently defaulted endpoint.
    with pytest.raises(TypeError, match="region"):
        agent_mod._McpToolAdapter(gateway_url="https://example.invalid/mcp")


def test_agent_source_hard_codes_no_aws_region():
    # Region-neutral image: every Region comes from the environment. A literal
    # such as us-west-2 would silently misroute every call made elsewhere.
    literals = re.findall(r"\b(?:us|eu|ap|ca|sa|me|af|il|mx)-[a-z]+-\d\b", _SRC)
    assert literals == []


def test_inference_bearer_uses_the_stack_region(monkeypatch):
    seen = []

    class FakeIdentity:
        def get_workload_access_token(self, **kwargs):
            return {"workloadAccessToken": "workload-token"}

        def get_resource_oauth2_token(self, **kwargs):
            return {"accessToken": "resource-token"}

    class FakeBoto3:
        @staticmethod
        def client(service, region_name=None):
            seen.append((service, region_name))
            return FakeIdentity()

    import sys

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3())
    _clear_region_env(monkeypatch)
    monkeypatch.delenv("AGENTCORE_INFERENCE_BEARER", raising=False)
    monkeypatch.setenv("AGENTCORE_INFERENCE_CREDENTIAL_PROVIDER", "provider-nonprod")
    monkeypatch.setenv("AGENTCORE_WORKLOAD_IDENTITY_NAME", "workload-nonprod")
    monkeypatch.setenv("AGENTCORE_INFERENCE_SCOPE", "inference/invoke")
    monkeypatch.setenv("AGENTCORE_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_REGION", "us-west-2")

    assert agent_mod._fetch_inference_bearer() == "resource-token"
    assert seen == [("bedrock-agentcore", "eu-west-1")]


def test_inference_bearer_fails_closed_without_a_region(monkeypatch):
    class FailBoto3:
        @staticmethod
        def client(*_args, **_kwargs):
            raise AssertionError("no AWS client may be built without a Region")

    import sys

    monkeypatch.setitem(sys.modules, "boto3", FailBoto3())
    _clear_region_env(monkeypatch)
    monkeypatch.delenv("AGENTCORE_INFERENCE_BEARER", raising=False)
    monkeypatch.setenv("AGENTCORE_INFERENCE_CREDENTIAL_PROVIDER", "provider-nonprod")
    monkeypatch.setenv("AGENTCORE_WORKLOAD_IDENTITY_NAME", "workload-nonprod")
    monkeypatch.setenv("AGENTCORE_INFERENCE_SCOPE", "inference/invoke")

    with pytest.raises(agent_mod.AgentError, match="no AWS Region configured"):
        agent_mod._fetch_inference_bearer()

# --------------------------------------------------------------------------
# AgentCore Identity M2M bearer exchange
# --------------------------------------------------------------------------


def test_inference_bearer_mints_workload_token_then_resource_token(monkeypatch):
    calls = []

    class FakeIdentity:
        def get_workload_access_token(self, **kwargs):
            calls.append(("workload", kwargs))
            return {"workloadAccessToken": "workload-token"}

        def get_resource_oauth2_token(self, **kwargs):
            calls.append(("resource", kwargs))
            return {"accessToken": "resource-token"}

    identity = FakeIdentity()

    class FakeBoto3:
        @staticmethod
        def client(service, region_name=None):
            assert service == "bedrock-agentcore"
            assert region_name == "us-west-2"
            return identity

    import sys

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3())
    monkeypatch.delenv("AGENTCORE_INFERENCE_BEARER", raising=False)
    monkeypatch.setenv(
        "AGENTCORE_INFERENCE_CREDENTIAL_PROVIDER", "provider-nonprod"
    )
    monkeypatch.setenv("AGENTCORE_WORKLOAD_IDENTITY_NAME", "workload-nonprod")
    monkeypatch.setenv("AGENTCORE_INFERENCE_SCOPE", "inference/invoke")
    monkeypatch.delenv("AGENTCORE_REGION", raising=False)
    monkeypatch.setenv("AWS_REGION", "us-west-2")

    assert agent_mod._fetch_inference_bearer() == "resource-token"
    assert calls == [
        ("workload", {"workloadName": "workload-nonprod"}),
        (
            "resource",
            {
                "workloadIdentityToken": "workload-token",
                "resourceCredentialProviderName": "provider-nonprod",
                "scopes": ["inference/invoke"],
                "oauth2Flow": "M2M",
            },
        ),
    ]


@pytest.mark.parametrize("service_tier", ["standard", "priority"])
def test_inference_token_bound_leaves_reasoning_headroom_and_stays_bounded(
    monkeypatch, service_tier, inference_loop_runner,
):
    """Regression pin for the live 2026-09-23 ``MaxTokensReachedException``.

    The rated ``openai.gpt-oss-120b`` is a reasoning model whose hidden
    reasoning counts toward ``max_tokens``; a 256 cap starved the tool-selection
    turn before any visible output. The bound must (a) leave reasoning headroom,
    (b) stay a hard, small per-turn cap so cost is bounded together with the
    iteration cap, and (c) actually reach the model params.
    """
    assert 1024 <= agent_mod.INFERENCE_MAX_TOKENS <= 4096
    assert agent_mod.MAX_TOOL_ITERATIONS_DEFAULT <= 8

    captured: dict = {}

    class FakeModel:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    class FakeResult:
        message = {"content": [{"text": "verified"}]}

    class FakeAgent:
        def __init__(self, *, model, callback_handler, system_prompt=None, messages=None):
            self.model = model
            self.callback_handler = callback_handler
            captured["system_prompt"] = system_prompt
            captured["history"] = messages

        async def invoke_async(self, prompt):
            captured["prompt"] = prompt
            self.callback_handler(event={"contentBlockStart": {"start": {}}})
            return FakeResult()

    monotonic = iter([100.0, 100.123, 200.0, 200.125])
    monkeypatch.setattr(
        agent_mod, "time",
        SimpleNamespace(monotonic=lambda: next(monotonic), perf_counter=time.perf_counter),
    )

    adapter = agent_mod._LiteLlmAdapter.__new__(agent_mod._LiteLlmAdapter)
    adapter._Agent = FakeAgent
    adapter._LiteLLMModel = FakeModel
    adapter._base = "https://example.test/inference/v1"
    adapter._model_id = "target/openai.gpt-oss-120b"
    adapter._bearer = "token"
    adapter._service_tier = service_tier

    response = adapter.complete(
        [
            {"role": "system", "content": "protocol: TOOL <name> <json>"},
            {"role": "user", "content": "hi"},
        ],
        guardrail_identifier="gr-1",
        stream=False,
    )

    assert response.text == "verified"
    assert response.input_tokens == 0
    assert response.output_tokens == 0
    assert response.latency_ms == 0
    assert response.first_token_ms == 123
    # Live-proven gap (fourth invoke, toolCalls=[]): the system turn used to be
    # dropped, so the model never saw the TOOL protocol.
    assert captured["system_prompt"] == "protocol: TOOL <name> <json>"
    assert captured["params"]["max_tokens"] == agent_mod.INFERENCE_MAX_TOKENS
    assert captured["params"]["guardrail_identifier"] == "gr-1"
    assert captured["params"]["temperature"] == 0
    assert captured["params"]["reasoning_effort"] == "low"
    assert captured["client_args"]["allowed_openai_params"] == (
        ["reasoning_effort", "service_tier"]
        if service_tier == "priority" else ["reasoning_effort"]
    )
    if service_tier == "priority":
        assert captured["params"]["service_tier"] == "priority"
    else:
        assert "service_tier" not in captured["params"]
    # The system turn is the Strands system prompt; the single user turn is the
    # prompt with no collapsed history.
    assert captured["system_prompt"] == "protocol: TOOL <name> <json>"
    assert captured["history"] == []
    assert captured["prompt"] == "hi"

    # Follow-up iteration: earlier turns travel as separate history messages
    # and the tool result is the prompt on its own -- never joined with the
    # user prompt (the Gateway guardrail scores each untrusted turn alone).
    adapter.complete(
        [
            {"role": "system", "content": "protocol: TOOL <name> <json>"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": 'TOOL echo {"message":"probe"}'},
            {"role": "tool", "content": '{"content":[{"text":"probe","type":"text"}]}'},
        ],
        guardrail_identifier="gr-1",
        stream=False,
    )
    assert captured["history"] == [
        {"role": "user", "content": [{"text": "hi"}]},
        {"role": "assistant", "content": [{"text": 'TOOL echo {"message":"probe"}'}]},
    ]
    assert captured["prompt"] == '{"content":[{"text":"probe","type":"text"}]}'


_GATEWAY_ALIAS = "agenticai-workload-test-nonprod-bedrock/openai.gpt-oss-120b"


@pytest.fixture
def gateway_http_mock(monkeypatch):
    """Real HTTPX and SDK decoding with public, socket-free transport."""
    import socket
    from importlib.metadata import version
    from inspect import isawaitable

    def refuse_network(*_args, **_kwargs):
        pytest.fail("Gateway compatibility tests must not connect or resolve DNS")

    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    monkeypatch.setattr(socket, "create_connection", refuse_network)
    monkeypatch.setattr(socket, "getaddrinfo", refuse_network)
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    pytest.importorskip("litellm")
    pytest.importorskip("strands")
    openai = pytest.importorskip("openai")
    httpx = pytest.importorskip("httpx")
    if version("litellm") != "1.100.4" or version("strands-agents") != "1.48.0":
        pytest.skip("requires the generated-agent container's exact dependency pins")
    assert openai.__version__ == "2.54.0"
    import gateway_model
    from gateway_model import GatewayLiteLLMModel

    real_client = openai.AsyncOpenAI
    real_transport = openai.DefaultAsyncHttpxClient
    state = SimpleNamespace(
        handler=None, requests=[], responses=[], clients=[], transports=[],
        created_loops=[], closed_loops=[], transport_options=[], close_events=[],
        model_class=GatewayLiteLLMModel, httpx=httpx, openai=openai,
        module=gateway_model, retry_waits=[], retry_observer=None,
    )

    async def handle(request):
        state.requests.append(request)
        assert state.handler is not None
        response = state.handler(request)
        response = await response if isawaitable(response) else response
        state.responses.append(response)
        return response

    class OwnedTransport(real_transport):
        async def aclose(self):
            state.close_events.append("pool-close")
            state.closed_loops.append(asyncio.get_running_loop())
            await super().aclose()

    def transport_factory(**kwargs):
        state.transport_options.append(kwargs)
        # Preserve the SDK's actual HTTPX defaults and CookieJar handling.
        # Only the final transport is replaced by a socket-free public mock.
        transport = OwnedTransport(transport=httpx.MockTransport(handle), **kwargs)
        state.transports.append(transport)
        state.created_loops.append(asyncio.get_running_loop())
        return transport

    def client_factory(**kwargs):
        # Retain the real request-local SDK view and public response decoders.
        client = real_client(**kwargs)
        state.clients.append(client)
        return client

    async def refuse_sdk_dispatch(self, *_args, **_kwargs):
        pytest.fail("Gateway must dispatch through public HTTPX, not SDK post()")

    async def record_retry_wait(retries_taken, headers=None):
        state.retry_waits.append({
            "retry": retries_taken,
            "seconds": gateway_model._gateway_retry_delay(retries_taken, headers),
        })
        if state.retry_observer is not None:
            state.retry_observer()

    monkeypatch.setattr(real_client, "post", refuse_sdk_dispatch)
    monkeypatch.setattr(openai, "DefaultAsyncHttpxClient", transport_factory)
    monkeypatch.setattr(openai, "AsyncOpenAI", client_factory)
    monkeypatch.setattr(gateway_model, "_sleep_gateway_retry", record_retry_wait)
    yield state
    assert all(response.is_closed for response in state.responses)
    assert all(transport.is_closed for transport in state.transports)
    assert state.closed_loops == state.created_loops


def _gateway_adapter(service_tier="standard"):
    return agent_mod._LiteLlmAdapter(
        gateway_url="https://example.test/mcp", bearer_token="offline-token",
        model_id=_GATEWAY_ALIAS, service_tier=service_tier,
    )


async def _gateway_dispatch_response(state, *, stream=True):
    """Observe Gateway errors before the Agent's own context-repair policy."""
    model = state.model_class(
        model_id=f"openai/{_GATEWAY_ALIAS}",
        client_args={"api_base": "https://example.test/inference/v1",
                     "api_key": "offline-token"},
        params={"stream": stream, "guardrail_identifier": "gr-1"},
    )
    async with model._gateway_response(
        {"model": f"openai/{_GATEWAY_ALIAS}", "guardrail_identifier": "gr-1",
         "messages": [{"role": "user", "content": "owned prompt"}]},
        is_streaming=stream,
    ) as response:
        if stream:
            return [event async for event in response]
        return response


def _gateway_completion(*, content="verified <done/>", reasoning_field=None):
    message = {"role": "assistant", "content": content}
    if reasoning_field:
        message[reasoning_field] = "owned reasoning"
    return {
        "id": "owned-completion", "object": "chat.completion", "created": 1,
        "model": _GATEWAY_ALIAS,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


def _gateway_sse(*, delta=None, finish_reason=None, usage=None):
    event = {
        "id": "owned-completion", "object": "chat.completion.chunk",
        "created": 1, "model": _GATEWAY_ALIAS,
        "choices": [] if usage else [{
            "index": 0, "delta": delta or {}, "finish_reason": finish_reason,
        }],
    }
    if usage:
        event["usage"] = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    return ("data: " + json.dumps(event) + "\n\n").encode()


def _gateway_sse_reply():
    return b"".join([
        _gateway_sse(delta={"role": "assistant", "content": "verified <done/>"}),
        _gateway_sse(finish_reason="stop"),
        _gateway_sse(usage=True), b"data: [DONE]\n\n",
    ])


@pytest.mark.parametrize("service_tier", ["standard", "priority"])
@pytest.mark.parametrize("stream", [False, True])
def test_gateway_public_transport_preserves_request_and_usage(
    gateway_http_mock, inference_loop_runner, monkeypatch, service_tier, stream,
):
    state = gateway_http_mock
    monkeypatch.setenv("OPENAI_ORG_ID", "ambient-org-must-not-route")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "ambient-project-must-not-route")
    state.handler = lambda _request: (
        state.httpx.Response(200, content=_gateway_sse_reply(),
                             headers={"content-type": "text/event-stream"})
        if stream else state.httpx.Response(200, json=_gateway_completion())
    )
    response = _gateway_adapter(service_tier).complete(
        [
            {"role": "system", "content": "protocol: TOOL <name> <json>"},
            {"role": "user", "content": "first turn"},
            {"role": "assistant", "content": 'TOOL echo {"message":"hi"}'},
            {"role": "tool", "content": '{"result":"hi"}'},
        ],
        guardrail_identifier="gr-1", stream=stream,
    )
    assert len(state.requests) == 1
    request = state.requests[0]
    assert request.method == "POST"
    assert str(request.url) == "https://example.test/inference/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer offline-token"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["accept"] == "application/json"
    assert request.headers["x-blueprint-retry-count"] == "0"
    assert not any(name.startswith("x-stainless-") for name in request.headers)
    assert "openai-organization" not in request.headers
    assert "openai-project" not in request.headers
    assert request.extensions["timeout"] == {
        "connect": 600.0, "read": 600.0, "write": 600.0, "pool": 600.0,
    }
    body = json.loads(request.content)
    expected = {
        "model": _GATEWAY_ALIAS,
        "messages": [
            {"role": "system", "content": [{"type": "text", "text": "protocol: TOOL <name> <json>"}]},
            {"role": "user", "content": [{"type": "text", "text": "first turn"}]},
            {"role": "assistant", "content": [{"type": "text", "text": 'TOOL echo {"message":"hi"}'}]},
            {"role": "user", "content": [{"type": "text", "text": '{"result":"hi"}'}]},
        ],
        "max_tokens": 2048, "temperature": 0, "reasoning_effort": "low",
        "guardrail_identifier": "gr-1", "stream": stream,
        "tools": [],
    }
    if stream:
        expected["stream_options"] = {"include_usage": True}
    if service_tier == "priority":
        expected["service_tier"] = "priority"
    assert body == expected
    assert response.text == "verified <done/>"
    assert (response.input_tokens, response.output_tokens) == (11, 7)
    assert response.first_token_ms >= 1
    assert not response.guardrail_intervened


@pytest.mark.parametrize("reasoning_field", ["reasoning_content", "reasoning"])
def test_gateway_reasoning_first_chunk_sets_first_content_before_visible_text(
    monkeypatch, gateway_http_mock, inference_loop_runner, reasoning_field,
):
    state = gateway_http_mock
    clock = {"now": 100.0}
    monkeypatch.setattr(agent_mod, "time", SimpleNamespace(
        monotonic=lambda: clock["now"], perf_counter=time.perf_counter,
    ))

    class ReasoningStream(state.httpx.AsyncByteStream):
        async def __aiter__(self):
            yield _gateway_sse(delta={"role": "assistant"})
            clock["now"] = 100.125
            yield _gateway_sse(delta={reasoning_field: "owned reasoning"})
            clock["now"] = 100.5
            yield _gateway_sse(delta={"content": "verified <done/>"})
            yield _gateway_sse(finish_reason="stop")
            yield _gateway_sse(usage=True)
            yield b"data: [DONE]\n\n"

    state.handler = lambda _request: state.httpx.Response(
        200, stream=ReasoningStream(), headers={"content-type": "text/event-stream"},
    )
    result = _gateway_adapter().complete(
        [{"role": "user", "content": "owned prompt"}],
        guardrail_identifier="gr-1", stream=True,
    )
    assert result.first_token_ms == 125
    assert result.text == "verified <done/>"
    assert (result.input_tokens, result.output_tokens) == (11, 7)


@pytest.mark.parametrize("reasoning_field", ["reasoning_content", "reasoning"])
def test_gateway_nonstream_reasoning_only_reply_is_retained_as_content(
    gateway_http_mock, inference_loop_runner, reasoning_field,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        200, json=_gateway_completion(content=None, reasoning_field=reasoning_field),
    )
    response = _gateway_adapter().complete(
        [{"role": "user", "content": "owned prompt"}],
        guardrail_identifier="gr-1", stream=False,
    )
    # Reasoning is a real Strands block but never fabricated into visible text.
    assert response.text == ""
    assert response.first_token_ms >= 1
    assert (response.input_tokens, response.output_tokens) == (11, 7)


@pytest.mark.parametrize("guardrail_intervention", [False, True])
def test_gateway_direct_403_keeps_exact_guardrail_classification(
    gateway_http_mock, inference_loop_runner, guardrail_intervention,
):
    state = gateway_http_mock
    message = (agent_mod.GUARDRAIL_INTERVENTION_MESSAGE
               if guardrail_intervention else "Authentication failed")
    state.handler = lambda _request: state.httpx.Response(
        403, json={"error": {"message": message, "type": "permission_error"}},
    )
    if guardrail_intervention:
        response = _gateway_adapter().complete(
            [{"role": "user", "content": "owned prompt"}],
            guardrail_identifier="gr-1", stream=True,
        )
        assert response == agent_mod.LlmResponse(text="", guardrail_intervened=True)
    else:
        with pytest.raises(state.openai.PermissionDeniedError):
            _gateway_adapter().complete(
                [{"role": "user", "content": "owned prompt"}],
                guardrail_identifier="gr-1", stream=True,
            )
    assert len(state.requests) == 1


def test_gateway_429_uses_only_the_existing_two_retry_budget(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        429, headers={"retry-after-ms": "1"},
        json={"error": {"message": "owned rate limit", "type": "rate_limit_error"}},
    )
    with pytest.raises(state.openai.RateLimitError):
        _gateway_adapter().complete(
            [{"role": "user", "content": "owned prompt"}],
            guardrail_identifier="gr-1", stream=True,
        )
    # The real Agent path must not multiply the preserved two retries.
    assert len(state.clients) == 1
    assert len(state.requests) == 3
    assert [request.headers["x-blueprint-retry-count"] for request in state.requests] == [
        "0", "1", "2",
    ]
    assert len({request.content for request in state.requests}) == 1
    assert {request.headers["authorization"] for request in state.requests} == {
        "Bearer offline-token",
    }
    assert all("idempotency-key" not in request.headers for request in state.requests)


@pytest.mark.parametrize(
    ("status", "headers", "attempts"),
    [
        (408, {}, 3), (409, {}, 3), (500, {}, 3),
        (429, {"x-should-retry": "false"}, 1),
        (500, {"x-should-retry": "false"}, 1),
        (400, {"x-should-retry": "true"}, 3),
        (500, {"x-should-retry": "true", "retry-after": "121"}, 1),
        (500, {"x-should-retry": "true", "retry-after-ms": "121000",
               "retry-after": "1"}, 1),
    ],
)
def test_gateway_status_retry_precedence_and_response_close(
    gateway_http_mock, inference_loop_runner, status, headers, attempts,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        status, headers=headers, json={"error": {"message": "owned status failure"}},
    )
    def all_closed():
        assert all(response.is_closed for response in state.responses)

    state.retry_observer = all_closed
    with pytest.raises(state.openai.APIStatusError):
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert len(state.requests) == attempts
    assert len(state.retry_waits) == attempts - 1
    assert [request.headers["x-blueprint-retry-count"] for request in state.requests] == [
        str(index) for index in range(attempts)
    ]
    assert len({request.content for request in state.requests}) == 1


@pytest.mark.parametrize(
    ("headers", "delay"),
    [
        ({"retry-after-ms": "25", "retry-after": "30"}, 0.025),
        ({"retry-after": "1.25"}, 1.25),
        ({"retry-after": "120"}, 120.0),
        ({"retry-after": "0"}, 0.5),
        ({"retry-after": "-1"}, 0.5),
        ({"retry-after": "NaN"}, 0.5),
        ({"retry-after-ms": "invalid", "retry-after": "invalid"}, 0.5),
    ],
)
def test_gateway_retry_after_delays_recover_without_body_or_auth_changes(
    gateway_http_mock, inference_loop_runner, monkeypatch, headers, delay,
):
    import random

    state = gateway_http_mock
    monkeypatch.setattr(random, "random", lambda: 0.0)

    def handle(_request):
        if len(state.requests) == 1:
            return state.httpx.Response(
                429, headers=headers, json={"error": {"message": "retry this response"}},
            )
        return state.httpx.Response(200, json=_gateway_completion())

    state.handler = handle
    result = _gateway_adapter("priority").complete(
        [{"role": "user", "content": "non-ASCII café"}],
        guardrail_identifier="gr-1", stream=False,
    )
    assert result.text == "verified <done/>"
    assert state.retry_waits == [{"retry": 0, "seconds": pytest.approx(delay)}]
    assert len(state.requests) == 2
    assert state.requests[0].content == state.requests[1].content
    assert b"caf\xc3\xa9" in state.requests[0].content
    assert all(request.headers["authorization"] == "Bearer offline-token"
               for request in state.requests)
    assert state.responses[0].is_closed


def test_gateway_retry_http_date_and_jitter_match_the_existing_budget(
    gateway_http_mock, inference_loop_runner, monkeypatch,
):
    import email.utils
    import random

    state = gateway_http_mock
    frozen = 1_800_000_000.0
    monkeypatch.setattr(time, "time", lambda: frozen)
    monkeypatch.setattr(random, "random", lambda: 0.5)
    retry_date = email.utils.formatdate(frozen + 5, usegmt=True)

    def handle(_request):
        headers = {"retry-after": retry_date} if len(state.requests) == 1 else {}
        return state.httpx.Response(
            429, headers=headers, json={"error": {"message": "owned rate limit"}},
        )

    state.handler = handle
    with pytest.raises(state.openai.RateLimitError):
        _gateway_adapter().complete(
            [{"role": "user", "content": "owned prompt"}],
            guardrail_identifier="gr-1", stream=True,
        )
    assert state.retry_waits == [
        {"retry": 0, "seconds": 5.0},
        {"retry": 1, "seconds": 0.875},
    ]
    assert len(state.requests) == 3
    assert state.module._gateway_retry_delay(0) == 0.4375


@pytest.mark.parametrize(
    ("failure", "expected", "attempts"),
    [
        ("timeout", "APITimeoutError", 3),
        ("connection", "APIConnectionError", 3),
        ("sdk", "APIError", 1),
    ],
)
def test_gateway_send_failures_keep_public_error_types_and_retry_boundary(
    gateway_http_mock, inference_loop_runner, failure, expected, attempts,
):
    state = gateway_http_mock
    raised_by_transport = []

    def handle(request):
        if failure == "timeout":
            error = state.httpx.ReadTimeout("owned timeout", request=request)
        elif failure == "connection":
            error = RuntimeError("owned connection failure")
        else:
            error = state.openai.APIError("owned SDK error", request, body=None)
        raised_by_transport.append(error)
        raise error

    state.handler = handle
    with pytest.raises(getattr(state.openai, expected)) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert len(state.requests) == attempts
    assert len(state.retry_waits) == attempts - 1
    if failure == "sdk":
        assert raised.value is raised_by_transport[0]
    else:
        assert raised.value.__cause__ is raised_by_transport[-1]
        assert raised.value.request is state.requests[-1]
    assert not state.transports[0].is_closed


@pytest.mark.parametrize(
    ("status", "error_class"),
    [
        (400, "BadRequestError"), (401, "AuthenticationError"),
        (403, "PermissionDeniedError"), (404, "NotFoundError"),
        (409, "ConflictError"), (422, "UnprocessableEntityError"),
        (429, "RateLimitError"), (500, "InternalServerError"),
        (418, "APIStatusError"),
    ],
)
def test_gateway_terminal_status_errors_retain_body_code_and_request_identity(
    gateway_http_mock, inference_loop_runner, status, error_class,
):
    state = gateway_http_mock
    error = {"message": "owned failure", "code": "owned_code",
             "param": "owned_param", "type": "owned_type"}
    state.handler = lambda _request: state.httpx.Response(
        status, headers={"x-should-retry": "false", "x-request-id": "owned-request"},
        json={"error": error},
    )
    with pytest.raises(getattr(state.openai, error_class)) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    value = raised.value
    assert value.status_code == status
    assert value.request is state.requests[0]
    assert value.response is state.responses[0]
    assert value.request_id == "owned-request"
    assert value.body == error
    assert (value.code, value.param, value.type) == ("owned_code", "owned_param", "owned_type")
    assert len(state.requests) == 1
    assert state.responses[0].is_closed
    assert not state.transports[0].is_closed


@pytest.mark.parametrize("content", [b"", b"  owned plain failure\n", b"{invalid-json"])
def test_gateway_terminal_status_text_fallback_is_not_a_completion(
    gateway_http_mock, inference_loop_runner, content,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        403, content=content, headers={"content-type": "application/json"},
    )
    with pytest.raises(state.openai.PermissionDeniedError) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert raised.value.body == content.decode().strip()
    assert len(state.requests) == 1
    assert state.responses[0].is_closed


def test_gateway_context_length_code_keeps_the_strands_overflow_exception(
    gateway_http_mock, inference_loop_runner,
):
    from strands.types.exceptions import ContextWindowOverflowException

    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        400, json={"error": {
            "message": "owned context limit", "code": "context_length_exceeded",
            "type": "invalid_request_error",
        }},
    )
    with pytest.raises(ContextWindowOverflowException) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert isinstance(raised.value.__cause__, state.openai.BadRequestError)
    assert raised.value.__cause__.code == "context_length_exceeded"
    assert len(state.requests) == 1
    assert state.responses[0].is_closed


def test_gateway_nonstream_body_read_failure_retries_inside_send(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    streams = []

    class FailedBody(state.httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'{"choices":'
            raise state.httpx.ReadError("owned nonstream read failure")

        async def aclose(self):
            self.closed = True

    def handle(_request):
        if len(state.requests) < 3:
            stream = FailedBody()
            streams.append(stream)
            return state.httpx.Response(200, stream=stream)
        return state.httpx.Response(200, json=_gateway_completion())

    state.handler = handle
    result = _gateway_adapter().complete(
        [{"role": "user", "content": "owned prompt"}],
        guardrail_identifier="gr-1", stream=False,
    )
    assert result.text == "verified <done/>"
    assert len(state.requests) == 3
    assert len(state.retry_waits) == 2
    assert all(stream.closed for stream in streams)


def test_gateway_request_build_failure_does_not_enter_the_retry_loop(
    gateway_http_mock, inference_loop_runner, monkeypatch,
):
    state = gateway_http_mock
    failure = ValueError("owned request build failure")

    def fail_build(*_args, **_kwargs):
        raise failure

    real_factory = state.openai.DefaultAsyncHttpxClient

    def factory(**kwargs):
        transport = real_factory(**kwargs)
        monkeypatch.setattr(transport, "build_request", fail_build)
        return transport

    monkeypatch.setattr(state.openai, "DefaultAsyncHttpxClient", factory)
    with pytest.raises(ValueError) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert raised.value is failure
    assert state.requests == state.retry_waits == []


def test_gateway_invalid_json_body_fails_before_any_send_or_retry(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock

    async def exercise():
        model = _gateway_observed_model(state, {})
        with pytest.raises(ValueError):
            async with model._gateway_response(
                {"model": f"openai/{_GATEWAY_ALIAS}", "guardrail_identifier": "gr-1",
                 "temperature": float("nan")},
                is_streaming=True,
            ):
                pytest.fail("Non-JSON request values must fail before sending")

    inference_loop_runner.run(exercise)
    assert state.requests == state.retry_waits == []


@pytest.mark.parametrize("failure", ["read", "cancel", "sse-error"])
def test_gateway_partial_stream_failure_is_not_replayed_and_pool_survives(
    gateway_http_mock, failure,
):
    state = gateway_http_mock

    async def exercise():
        entered = asyncio.Event()
        events = []
        owned_error = state.httpx.ReadError("owned partial stream failure")

        class PartialStream(state.httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield _gateway_sse(delta={"role": "assistant", "content": "partial"})
                entered.set()
                if failure == "cancel":
                    await asyncio.Event().wait()
                elif failure == "sse-error":
                    yield b'data: {"error":{"message":"owned stream error","code":"owned"}}\n\n'
                else:
                    raise owned_error

            async def aclose(self):
                self.closed = True

        stream = PartialStream()
        state.handler = lambda _request: state.httpx.Response(
            200, stream=stream, headers={"content-type": "text/event-stream"},
        )
        model = state.model_class(
            model_id=f"openai/{_GATEWAY_ALIAS}",
            client_args={"api_base": "https://example.test/inference/v1",
                         "api_key": "offline-token"},
            params={"stream": True, "guardrail_identifier": "gr-1"},
        )

        async def consume():
            async for event in model.stream(
                [{"role": "user", "content": [{"text": "owned prompt"}]}],
            ):
                events.append(event)

        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            if failure == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif failure == "sse-error":
                with pytest.raises(state.openai.APIError, match="owned stream error"):
                    await task
            else:
                with pytest.raises(state.httpx.ReadError) as raised:
                    await task
                assert raised.value is owned_error
            assert [event["contentBlockDelta"]["delta"]["text"] for event in events
                    if "text" in event.get("contentBlockDelta", {}).get("delta", {})] == ["partial"]
            assert not any("messageStop" in event for event in events)
            assert len(state.requests) == 1
            assert state.retry_waits == []
            assert stream.closed and state.responses[0].is_closed
            assert not state.transports[0].is_closed
            state.handler = lambda _request: state.httpx.Response(200, json=_gateway_completion())
            next_model = _gateway_observed_model(state, {})
            assert [event async for event in next_model.stream(
                [{"role": "user", "content": [{"text": "independent request"}]}],
            )]
            assert len(state.requests) == 2
            assert len(state.transports) == 1
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            from gateway_model import close_gateway_transport
            await close_gateway_transport()

    asyncio.run(exercise())


def test_gateway_terminal_error_body_failure_closes_without_replaying(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    owned_error = state.httpx.ReadError("owned error-body read failure")

    class FailedErrorBody(state.httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            raise owned_error
            yield b""

        async def aclose(self):
            self.closed = True

    stream = FailedErrorBody()
    state.handler = lambda _request: state.httpx.Response(403, stream=stream)
    with pytest.raises(state.httpx.ReadError) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert raised.value is owned_error
    assert len(state.requests) == 1
    assert state.retry_waits == []
    assert stream.closed and state.responses[0].is_closed
    assert not state.transports[0].is_closed


def test_gateway_decoder_construction_failure_closes_raw_response_only(
    gateway_http_mock, inference_loop_runner, monkeypatch,
):
    state = gateway_http_mock
    owned_error = RuntimeError("owned decoder construction failure")

    class FailedDecoder:
        def __class_getitem__(cls, _item):
            return cls

        def __init__(self, **_kwargs):
            raise owned_error

    monkeypatch.setattr(state.openai, "AsyncStream", FailedDecoder)
    state.handler = lambda _request: state.httpx.Response(
        200, content=_gateway_sse_reply(), headers={"content-type": "text/event-stream"},
    )
    with pytest.raises(RuntimeError) as raised:
        inference_loop_runner.run(lambda: _gateway_dispatch_response(state))
    assert raised.value is owned_error
    assert len(state.requests) == 1
    assert state.retry_waits == []
    assert state.responses[0].is_closed
    assert not state.transports[0].is_closed


def test_gateway_nonstream_recursively_preserves_tools_usage_reasoning_and_request_id(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    completion = _gateway_completion(content=None, reasoning_field="reasoning")
    completion["choices"][0]["finish_reason"] = "tool_calls"
    completion["choices"][0]["message"]["tool_calls"] = [{
        "id": "owned-tool-id", "type": "function",
        "function": {"name": "owned_echo", "arguments": '{"message":"hi"}'},
    }]
    completion["usage"]["completion_tokens_details"] = {"reasoning_tokens": 3}
    completion["owned_extra"] = {"preserved": True}
    state.handler = lambda _request: state.httpx.Response(
        200, json=completion, headers={"x-request-id": "owned-completion-request"},
    )

    async def exercise():
        model = _gateway_observed_model(state, {})
        request = {"model": f"openai/{_GATEWAY_ALIAS}", "messages": [],
                   "guardrail_identifier": "gr-1"}
        async with model._gateway_response(request, is_streaming=False) as response:
            assert isinstance(response, state.openai.types.chat.ChatCompletion)
            assert response._request_id == "owned-completion-request"
            assert response.choices[0].message.tool_calls[0].function.name == "owned_echo"
            assert response.choices[0].message.tool_calls[0].function.arguments == '{"message":"hi"}'
            assert response.usage.completion_tokens_details.reasoning_tokens == 3
            assert response.owned_extra == {"preserved": True}
            assert response.choices[0].message.model_copy().reasoning == "owned reasoning"
        events = [event async for event in model.stream(
            [{"role": "user", "content": [{"text": "owned prompt"}]}],
        )]
        assert any(event.get("contentBlockStart", {}).get("start", {}).get(
            "toolUse", {}).get("name") == "owned_echo" for event in events)
        assert any(event.get("contentBlockDelta", {}).get("delta", {}).get(
            "toolUse", {}).get("input") == '{"message":"hi"}' for event in events)
        assert any(event.get("metadata", {}).get("usage", {}).get(
            "inputTokens") == 11 for event in events)

    inference_loop_runner.run(exercise)
    assert len(state.requests) == 2
    assert state.retry_waits == []


@pytest.mark.parametrize("payload", [None, "owned JSON string", 7, ["owned value"]])
def test_gateway_nonstream_nonmapping_json_keeps_permissive_shape_without_retries(
    gateway_http_mock, inference_loop_runner, payload,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        200, content=json.dumps(payload).encode(), headers={"content-type": "application/json"},
    )

    async def exercise():
        model = _gateway_observed_model(state, {})
        async with model._gateway_response(
            {"model": f"openai/{_GATEWAY_ALIAS}", "guardrail_identifier": "gr-1"},
            is_streaming=False,
        ) as response:
            assert response == payload

    inference_loop_runner.run(exercise)
    assert len(state.requests) == 1
    assert state.retry_waits == []


def test_gateway_nonstream_content_type_fallback_and_bad_json_do_not_retry(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    replies = [
        state.httpx.Response(200, content=json.dumps(_gateway_completion()).encode(),
                             headers={"content-type": "text/plain"}),
        state.httpx.Response(200, text="owned non-JSON text"),
        state.httpx.Response(200, content=b"{invalid-json",
                             headers={"content-type": "application/json"}),
    ]
    state.handler = lambda _request: replies[len(state.requests) - 1]

    async def exercise():
        model = _gateway_observed_model(state, {})
        request = {"model": f"openai/{_GATEWAY_ALIAS}", "guardrail_identifier": "gr-1"}
        async with model._gateway_response(request, is_streaming=False) as response:
            assert response.choices[0].message.content == "verified <done/>"
        async with model._gateway_response(request, is_streaming=False) as response:
            assert response == "owned non-JSON text"
        with pytest.raises(json.JSONDecodeError):
            async with model._gateway_response(request, is_streaming=False):
                pytest.fail("Malformed JSON must not become a successful completion")

    inference_loop_runner.run(exercise)
    assert len(state.requests) == 3
    assert state.retry_waits == []


@pytest.mark.parametrize("cancel", [False, True])
def test_gateway_stream_cancellation_and_read_failure_close_only_owned_stream(
    gateway_http_mock, cancel,
):
    state = gateway_http_mock

    async def exercise():
        entered = asyncio.Event()
        read_error = RuntimeError("owned mocked read failure")

        class OwnedStream(state.httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                entered.set()
                if cancel:
                    await asyncio.Event().wait()
                else:
                    raise read_error
                yield b""  # Keep this a public async byte-stream generator.

            async def aclose(self):
                self.closed = True

        owned_stream = OwnedStream()
        state.handler = lambda _request: state.httpx.Response(
            200, stream=owned_stream, headers={"content-type": "text/event-stream"},
        )
        model = state.model_class(
            model_id=f"openai/{_GATEWAY_ALIAS}",
            client_args={"api_base": "https://example.test/inference/v1", "api_key": "offline-token"},
            params={"stream": True, "max_tokens": 2048, "temperature": 0,
                    "reasoning_effort": "low", "guardrail_identifier": "gr-1"},
        )

        async def consume():
            async for _event in model.stream(
                [{"role": "user", "content": [{"text": "owned prompt"}]}]
            ):
                pass

        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            if cancel:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(RuntimeError) as raised:
                    await task
                assert raised.value is read_error
            assert owned_stream.closed
            assert not any(client.is_closed() for client in state.clients)
            assert len(state.requests) == 1
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            from gateway_model import close_gateway_transport
            await close_gateway_transport()
            await close_gateway_transport()
        assert all(client.is_closed() for client in state.clients)

    asyncio.run(exercise())


def test_gateway_pool_reuses_loop_with_request_local_auth_routes_and_no_cookies(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        200, json=_gateway_completion(), headers={"set-cookie": "session=caller-one; Path=/"},
    )
    calls = [
        ("https://first.test/mcp", "first-token", "first prompt"),
        ("https://first.test/mcp", "second-token", "second prompt"),
        ("https://second.test/mcp", "third-token", "third prompt"),
    ]
    for url, bearer, prompt in calls:
        result = agent_mod._LiteLlmAdapter(
            gateway_url=url, bearer_token=bearer, model_id=_GATEWAY_ALIAS,
            service_tier="priority",
        ).complete(
            [{"role": "user", "content": prompt}],
            guardrail_identifier="gr-1", stream=False,
        )
        assert result.text == "verified <done/>"

    assert len(state.clients) == 3
    assert len(state.transports) == 1
    assert not state.transports[0].is_closed
    assert state.transports[0].auth is None
    assert "authorization" not in state.transports[0].headers
    assert str(state.transports[0].base_url) == ""
    assert list(state.transports[0].cookies.jar) == []
    # Production passes no custom TLS/proxy/transport configuration, retaining
    # DefaultAsyncHttpxClient's normal verified TLS and environment proxy handling.
    assert set(state.transport_options[0]) == {"cookies", "event_hooks"}
    for request, (url, bearer, prompt) in zip(state.requests, calls):
        assert str(request.url) == url.replace("/mcp", "/inference/v1/chat/completions")
        assert request.headers["authorization"] == f"Bearer {bearer}"
        assert "cookie" not in request.headers
        assert json.loads(request.content)["messages"][-1]["content"] == [
            {"type": "text", "text": prompt},
        ]
    assert [client.api_key for client in state.clients] == [
        bearer for _url, bearer, _prompt in calls
    ]
    assert state.closed_loops == []
    inference_loop_runner.close()
    inference_loop_runner.close()
    assert all(client.is_closed() for client in state.clients)
    assert len(state.closed_loops) == 1


def test_gateway_concurrent_sdk_views_do_not_exchange_auth_or_base_url(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock

    async def exercise():
        entered = 0
        both_entered = asyncio.Event()

        async def handle(_request):
            nonlocal entered
            entered += 1
            if entered == 2:
                both_entered.set()
            await both_entered.wait()
            return state.httpx.Response(200, json=_gateway_completion())

        state.handler = handle

        async def call(base, token):
            model = state.model_class(
                model_id=f"openai/{_GATEWAY_ALIAS}",
                client_args={"api_base": base, "api_key": token},
                params={"stream": False, "guardrail_identifier": "gr-1"},
            )
            return [event async for event in model.stream(
                [{"role": "user", "content": [{"text": token}]}],
            )]

        results = await asyncio.gather(
            call("https://first.test/inference/v1", "first-token"),
            call("https://second.test/inference/v1", "second-token"),
        )
        assert all(result for result in results)

    inference_loop_runner.run(exercise)
    assert len(state.transports) == 1
    assert len(state.clients) == 2
    observed = {
        (request.url.host, request.headers["authorization"],
         json.loads(request.content)["messages"][-1]["content"][0]["text"])
        for request in state.requests
    }
    assert observed == {
        ("first.test", "Bearer first-token", "first-token"),
        ("second.test", "Bearer second-token", "second-token"),
    }
    assert state.closed_loops == []


def test_gateway_retry_does_not_exchange_auth_or_close_another_callers_stream(
    gateway_http_mock, inference_loop_runner, monkeypatch,
):
    state = gateway_http_mock

    async def exercise():
        other_stream_started = asyncio.Event()
        release_other_stream = asyncio.Event()
        attempts = {"first-token": 0, "second-token": 0}
        original_retry_wait = state.module._sleep_gateway_retry

        class OtherStream(state.httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield _gateway_sse(delta={"role": "assistant", "content": "other <done/>"})
                other_stream_started.set()
                await release_other_stream.wait()
                yield _gateway_sse(finish_reason="stop")
                yield _gateway_sse(usage=True)
                yield b"data: [DONE]\n\n"

            async def aclose(self):
                self.closed = True

        other_stream = OtherStream()

        async def wait_while_other_stream_is_active(retries_taken, headers=None):
            await original_retry_wait(retries_taken, headers)
            assert state.responses[0].is_closed
            await asyncio.wait_for(other_stream_started.wait(), timeout=5)
            assert not other_stream.closed

        monkeypatch.setattr(state.module, "_sleep_gateway_retry",
                            wait_while_other_stream_is_active)

        def handle(request):
            token = request.headers["authorization"].removeprefix("Bearer ")
            attempts[token] += 1
            if token == "second-token":
                return state.httpx.Response(
                    200, stream=other_stream, headers={"content-type": "text/event-stream"},
                )
            if attempts[token] == 1:
                return state.httpx.Response(
                    429, headers={"set-cookie": "session=caller-one; Path=/"},
                    json={"error": {"message": "owned retry"}},
                )
            assert other_stream_started.is_set() and not other_stream.closed
            return state.httpx.Response(200, json=_gateway_completion())

        state.handler = handle

        async def call(base, token, streaming):
            model = state.model_class(
                model_id=f"openai/{_GATEWAY_ALIAS}",
                client_args={"api_base": base, "api_key": token},
                params={"stream": streaming, "guardrail_identifier": "gr-1"},
            )
            try:
                return [event async for event in model.stream(
                    [{"role": "user", "content": [{"text": token}]}],
                )]
            finally:
                if token == "first-token":
                    release_other_stream.set()

        results = await asyncio.wait_for(asyncio.gather(
            call("https://first.test/inference/v1", "first-token", False),
            call("https://second.test/inference/v1", "second-token", True),
        ), timeout=5)
        assert all(results)
        assert other_stream.closed
        assert not state.transports[0].is_closed

    inference_loop_runner.run(exercise)
    assert len(state.transports) == 1
    assert len(state.clients) == 2
    assert len(state.requests) == 3
    assert len(state.retry_waits) == 1
    assert list(state.transports[0].cookies.jar) == []
    for request in state.requests:
        token = request.headers["authorization"].removeprefix("Bearer ")
        assert request.url.host == ("first.test" if token == "first-token" else "second.test")
        assert json.loads(request.content)["messages"][-1]["content"][0]["text"] == token
        assert "cookie" not in request.headers
    assert [request.headers["x-blueprint-retry-count"] for request in state.requests
            if request.url.host == "first.test"] == ["0", "1"]
    assert [request.headers["x-blueprint-retry-count"] for request in state.requests
            if request.url.host == "second.test"] == ["0"]


def test_gateway_http_error_does_not_close_the_loop_pool(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    state.handler = lambda _request: state.httpx.Response(
        403, json={"error": {"message": "Authentication failed", "type": "permission_error"}},
    )
    with pytest.raises(state.openai.PermissionDeniedError):
        _gateway_adapter().complete(
            [{"role": "user", "content": "owned prompt"}],
            guardrail_identifier="gr-1", stream=False,
        )
    assert len(state.transports) == 1
    assert not state.transports[0].is_closed
    state.handler = lambda _request: state.httpx.Response(200, json=_gateway_completion())
    assert _gateway_adapter().complete(
        [{"role": "user", "content": "next independent request"}],
        guardrail_identifier="gr-1", stream=False,
    ).text == "verified <done/>"
    assert len(state.transports) == 1
    assert len(state.requests) == 2


def test_gateway_transport_belongs_to_its_loop_and_unused_shutdown_is_inert(
    gateway_http_mock,
):
    from gateway_model import close_gateway_transport

    state = gateway_http_mock
    asyncio.run(close_gateway_transport())
    assert state.transports == []
    state.handler = lambda _request: state.httpx.Response(200, json=_gateway_completion())

    async def call():
        model = state.model_class(
            model_id=f"openai/{_GATEWAY_ALIAS}",
            client_args={"api_base": "https://example.test/inference/v1",
                         "api_key": "offline-token"},
            params={"stream": False, "guardrail_identifier": "gr-1"},
        )
        return [event async for event in model.stream(
            [{"role": "user", "content": [{"text": "owned prompt"}]}],
        )]

    first, second = agent_mod._InferenceLoopRunner(), agent_mod._InferenceLoopRunner()
    try:
        assert first.run(call) and second.run(call)
        assert len(state.transports) == 2
        assert state.created_loops[0] is not state.created_loops[1]
        first.close()
        assert state.transports[0].is_closed
        assert not state.transports[1].is_closed
        assert second.run(call)
        assert len(state.transports) == 2
    finally:
        first.close()
        second.close()


def test_gateway_runner_shutdown_drains_request_stream_before_closing_pool(
    gateway_http_mock,
):
    state = gateway_http_mock
    entered = threading.Event()

    class OwnedStream(state.httpx.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            await asyncio.Event().wait()
            yield b""

        async def aclose(self):
            state.close_events.append("stream-close")

    state.handler = lambda _request: state.httpx.Response(
        200, stream=OwnedStream(), headers={"content-type": "text/event-stream"},
    )

    async def consume():
        model = state.model_class(
            model_id=f"openai/{_GATEWAY_ALIAS}",
            client_args={"api_base": "https://example.test/inference/v1",
                         "api_key": "offline-token"},
            params={"stream": True, "guardrail_identifier": "gr-1"},
        )
        async for _event in model.stream(
            [{"role": "user", "content": [{"text": "owned prompt"}]}],
        ):
            pass

    runner = agent_mod._InferenceLoopRunner()
    callers = ThreadPoolExecutor(max_workers=1)
    try:
        pending = callers.submit(runner.run, consume)
        assert entered.wait(timeout=5)
        runner.close()
        with pytest.raises(asyncio.CancelledError):
            pending.result(timeout=5)
        assert state.close_events == ["stream-close", "pool-close"]
    finally:
        runner.close()
        callers.shutdown(wait=True)


def _gateway_numeric_timing_events(captured):
    events = []
    for line in captured.out.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and value.get("event") == "agent_inference_timing":
            events.append(value)
    return events


class _GatewayTraceInfoMustStayPrivate:
    def __repr__(self):
        raise AssertionError("Trace info must never be inspected or formatted")

    __str__ = __repr__


def _gateway_observed_model(state, observed, bearer="offline-token"):
    class ObservedGateway(state.model_class):
        def _record_gateway_timing(self, name, *, last=False):
            if last or name not in observed:
                observed[name] = 0

        def _record_gateway_count(self, name, value=None):
            observed[name] = (
                observed.get(name, 0) + 1 if value is None
                else max(observed.get(name, 0), value)
            )

    return ObservedGateway(
        model_id=f"openai/{_GATEWAY_ALIAS}",
        client_args={"api_base": "https://example.test/inference/v1", "api_key": bearer},
        params={"stream": False, "guardrail_identifier": "gr-1"},
    )


def test_gateway_trace_numeric_event_keeps_info_private_and_stream_callback_owned(
    gateway_http_mock, inference_loop_runner, capsys,
):
    from gateway_model import GATEWAY_COUNT_FIELDS, GATEWAY_PHASE_FIELDS

    categories = ("tcp", "tls", "send_headers", "send_body", "receive_headers")
    assert set(GATEWAY_PHASE_FIELDS) == {
        "gateway_pool_begin_ms", "gateway_pool_end_ms",
        "gateway_sdk_view_begin_ms", "gateway_sdk_view_end_ms",
        "gateway_post_begin_ms", "gateway_post_end_ms",
        "gateway_http_request_hook_ms",
        *(f"trace_{category}_{suffix}" for category in categories
          for suffix in ("first_started_ms", "last_complete_ms")),
    }
    assert set(GATEWAY_COUNT_FIELDS) == {
        "gateway_pool_created", "http_request_count", "sdk_retry_max",
        "gateway_attempt_count", "gateway_retry_max", "gateway_direct_dispatch_count",
        "trace_conflict_count", "trace_unknown_count",
        *(f"trace_{category}_{suffix}" for category in categories
          for suffix in ("complete_count", "failed_count")),
    }
    state = gateway_http_mock
    info = {"request": _GatewayTraceInfoMustStayPrivate(),
            "return_value": _GatewayTraceInfoMustStayPrivate(),
            "exception": _GatewayTraceInfoMustStayPrivate(),
            "host": "trace-host-must-stay-private"}
    callbacks = []

    class OwnedTraceStream(state.httpx.AsyncByteStream):
        def __init__(self, callback):
            self.callback = callback
            self.closed = False

        async def __aiter__(self):
            # Dispatch has returned. Its ContextVar must already be reset, while
            # the callback attached to this stream still owns its observation.
            probe = state.httpx.Request("POST", "https://outside.test/")
            for hook in state.transport_options[0]["event_hooks"]["request"]:
                await hook(probe)
            assert "trace" not in probe.extensions
            await self.callback("http11.receive_response_headers.started", info)
            await self.callback("http11.receive_response_headers.complete", info)
            yield _gateway_sse_reply()

        async def aclose(self):
            self.closed = True

    owned_streams = []

    async def handle(request):
        callback = request.extensions["trace"]
        callbacks.append(callback)
        for event in (
            "connection.connect_tcp", "connection.start_tls",
            "http11.send_request_headers", "http11.send_request_body",
            "http11.receive_response_headers",
        ):
            await callback(event + ".started", info)
            await callback(event + ".complete", info)
        await callback("unknown-private-event-must-not-be-logged.started", info)
        if json.loads(request.content)["stream"]:
            stream = OwnedTraceStream(callback)
            owned_streams.append(stream)
            return state.httpx.Response(
                200, stream=stream, headers={"content-type": "text/event-stream"},
            )
        return state.httpx.Response(200, json=_gateway_completion())

    state.handler = handle
    for stream in (True, False):
        result = _gateway_adapter().complete(
            [{"role": "user", "content": "prompt-must-stay-private"}],
            guardrail_identifier="gr-1", stream=stream,
        )
        assert result.text == "verified <done/>"

    captured = capsys.readouterr()
    events = _gateway_numeric_timing_events(captured)
    assert len(events) == 2
    assert len(callbacks) == 2 and callbacks[0] is not callbacks[1]
    assert all(stream.closed for stream in owned_streams)
    assert len(state.transports) == 1
    assert [event["gateway_pool_created"] for event in events] == [1, 0]
    for index, event in enumerate(events):
        assert all(type(event[name]) is int for name in (
            *GATEWAY_PHASE_FIELDS, *GATEWAY_COUNT_FIELDS,
        ))
        assert all(type(value) is int for name, value in event.items() if name != "event")
        assert event["http_request_count"] == 1
        assert event["sdk_retry_max"] == -1
        assert event["gateway_attempt_count"] == 1
        assert event["gateway_retry_max"] == 0
        assert event["gateway_direct_dispatch_count"] == 1
        assert event["trace_unknown_count"] == 1
        assert event["trace_conflict_count"] == 0
        assert event["trace_receive_headers_complete_count"] == (2 if index == 0 else 1)
        assert event["trace_receive_headers_first_started_ms"] <= event[
            "trace_receive_headers_last_complete_ms"
        ]
        assert (
            0 <= event["gateway_pool_begin_ms"] <= event["gateway_pool_end_ms"]
            <= event["gateway_sdk_view_begin_ms"] <= event["gateway_sdk_view_end_ms"]
            <= event["gateway_post_begin_ms"] <= event["gateway_http_request_hook_ms"]
            <= event["trace_tcp_first_started_ms"] <= event["gateway_post_end_ms"]
            <= event["total_ms"]
        )
    for private in (
        "trace-host-must-stay-private", "unknown-private-event-must-not-be-logged",
        "prompt-must-stay-private", "offline-token",
    ):
        assert private not in captured.out + captured.err


def test_gateway_trace_concurrent_requests_keep_separate_observations(
    gateway_http_mock, inference_loop_runner,
):
    state = gateway_http_mock
    observed = {"first": {}, "second": {}}

    async def exercise():
        entered = 0
        both_entered = asyncio.Event()
        callbacks = {}

        async def handle(request):
            nonlocal entered
            token = request.headers["authorization"].removeprefix("Bearer ")
            callback = request.extensions["trace"]
            callbacks[token] = callback
            entered += 1
            if entered == 2:
                both_entered.set()
            await both_entered.wait()
            for _ in range(1 if token == "first" else 3):
                await callback("connection.connect_tcp.started", {})
                await asyncio.sleep(0)
                await callback("connection.connect_tcp.complete", {})
            return state.httpx.Response(200, json=_gateway_completion())

        state.handler = handle

        async def call(token):
            model = _gateway_observed_model(state, observed[token], bearer=token)
            result = [event async for event in model.stream(
                [{"role": "user", "content": [{"text": token}]}],
            )]
            probe = state.httpx.Request("POST", "https://outside.test/")
            for hook in state.transport_options[0]["event_hooks"]["request"]:
                await hook(probe)
            assert "trace" not in probe.extensions
            return result

        results = await asyncio.gather(call("first"), call("second"))
        assert all(results)
        assert callbacks["first"] is not callbacks["second"]

    inference_loop_runner.run(exercise)
    assert len(state.transports) == 1
    assert observed["first"]["trace_tcp_complete_count"] == 1
    assert observed["second"]["trace_tcp_complete_count"] == 3
    for record in observed.values():
        assert record["http_request_count"] == 1
        assert record.get("sdk_retry_max", -1) == -1
        assert record["gateway_attempt_count"] == 1
        assert record["gateway_retry_max"] == 0
        assert record["gateway_direct_dispatch_count"] == 1
        assert record.get("trace_conflict_count", 0) == 0
    assert {request.headers["authorization"] for request in state.requests} == {
        "Bearer first", "Bearer second",
    }


def test_gateway_trace_reports_direct_retry_budget_without_extra_requests(
    gateway_http_mock, inference_loop_runner, capsys,
):
    state = gateway_http_mock

    async def handle(request):
        callback = request.extensions["trace"]
        await callback("http11.receive_response_headers.started", {})
        await callback("http11.receive_response_headers.complete", {})
        return state.httpx.Response(
            429, headers={"retry-after-ms": "1"},
            json={"error": {"message": "owned rate limit", "type": "rate_limit_error"}},
        )

    state.handler = handle
    with pytest.raises(state.openai.RateLimitError):
        _gateway_adapter().complete(
            [{"role": "user", "content": "owned prompt"}],
            guardrail_identifier="gr-1", stream=True,
        )
    events = _gateway_numeric_timing_events(capsys.readouterr())
    assert len(events) == 1
    assert len(state.clients) == len(state.transports) == 1
    assert len(state.requests) == 3
    assert events[0]["http_request_count"] == 3
    assert events[0]["sdk_retry_max"] == -1
    assert events[0]["gateway_attempt_count"] == 3
    assert events[0]["gateway_retry_max"] == 2
    assert events[0]["gateway_direct_dispatch_count"] == 1
    assert events[0]["trace_receive_headers_complete_count"] == 3
    assert events[0]["gateway_post_end_ms"] == -1


def test_gateway_trace_preserves_existing_redirect_observer_and_absent_stages(
    gateway_http_mock, inference_loop_runner, capsys,
):
    state = gateway_http_mock
    foreign_events = []

    async def foreign_trace(name, info):
        foreign_events.append(name)

    async def handle(request):
        if len(state.requests) == 1:
            # HTTPX carries request extensions into redirects. Its next request
            # hook must preserve an observer already attached to that request.
            request.extensions["trace"] = foreign_trace
            return state.httpx.Response(
                307, headers={"location": "/inference/v1/redirected-completion"},
            )
        assert request.extensions["trace"] is foreign_trace
        await request.extensions["trace"](
            "connection.connect_tcp.started",
            {"request": _GatewayTraceInfoMustStayPrivate()},
        )
        return state.httpx.Response(200, json=_gateway_completion())

    state.handler = handle
    result = _gateway_adapter().complete(
        [{"role": "user", "content": "owned prompt"}],
        guardrail_identifier="gr-1", stream=False,
    )
    assert result.text == "verified <done/>"
    events = _gateway_numeric_timing_events(capsys.readouterr())
    assert len(events) == 1
    event = events[0]
    assert event["http_request_count"] == 2
    assert event["sdk_retry_max"] == -1
    assert event["gateway_attempt_count"] == 1
    assert event["gateway_retry_max"] == 0
    assert event["gateway_direct_dispatch_count"] == 1
    assert event["trace_conflict_count"] == 1
    assert event["trace_tcp_first_started_ms"] == -1
    assert event["trace_tcp_last_complete_ms"] == -1
    assert event["trace_tcp_complete_count"] == 0
    assert event["trace_tcp_failed_count"] == 0
    assert foreign_events == ["connection.connect_tcp.started"]


@pytest.mark.parametrize("cancel", [False, True])
def test_gateway_trace_failure_or_cancel_resets_context_and_keeps_pool_owned(
    gateway_http_mock, inference_loop_runner, cancel,
):
    state = gateway_http_mock
    failed, subsequent = {}, {}
    info = {"exception": _GatewayTraceInfoMustStayPrivate()}

    async def exercise():
        entered = asyncio.Event()

        async def handle(request):
            callback = request.extensions["trace"]
            await callback("connection.connect_tcp.started", info)
            if cancel:
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    await callback("connection.connect_tcp.failed", info)
                    raise
            await callback("connection.connect_tcp.failed", info)
            raise state.httpx.ConnectError("owned mocked connection failure", request=request)

        state.handler = handle
        model = _gateway_observed_model(state, failed)

        async def consume():
            try:
                return [event async for event in model.stream(
                    [{"role": "user", "content": [{"text": "owned prompt"}]}],
                )]
            finally:
                probe = state.httpx.Request("POST", "https://outside.test/")
                for hook in state.transport_options[0]["event_hooks"]["request"]:
                    await hook(probe)
                assert "trace" not in probe.extensions

        if cancel:
            task = asyncio.create_task(consume())
            try:
                await asyncio.wait_for(entered.wait(), timeout=5)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        else:
            with pytest.raises(state.openai.APIConnectionError):
                await consume()
        assert failed["http_request_count"] == (1 if cancel else 3)
        assert failed.get("sdk_retry_max", -1) == -1
        assert failed["gateway_attempt_count"] == (1 if cancel else 3)
        assert failed["gateway_retry_max"] == (0 if cancel else 2)
        assert failed["gateway_direct_dispatch_count"] == 1
        assert failed["trace_tcp_failed_count"] == (1 if cancel else 3)
        assert not state.transports[0].is_closed

        async def succeed(request):
            callback = request.extensions["trace"]
            await callback("connection.connect_tcp.started", {})
            await callback("connection.connect_tcp.complete", {})
            return state.httpx.Response(200, json=_gateway_completion())

        state.handler = succeed
        next_model = _gateway_observed_model(state, subsequent)
        assert [event async for event in next_model.stream(
            [{"role": "user", "content": [{"text": "next owned prompt"}]}],
        )]
        assert subsequent["gateway_pool_created"] == 0
        assert subsequent["http_request_count"] == 1
        assert subsequent.get("sdk_retry_max", -1) == -1
        assert subsequent["gateway_attempt_count"] == 1
        assert subsequent["gateway_retry_max"] == 0
        assert subsequent["gateway_direct_dispatch_count"] == 1
        assert subsequent["trace_tcp_complete_count"] == 1
        assert subsequent.get("trace_tcp_failed_count", 0) == 0

    inference_loop_runner.run(exercise)
    assert len(state.transports) == 1


@pytest.mark.parametrize("service_tier", ["", "default", "flex", "PRIORITY", None, True])
def test_inference_service_tier_rejects_unreviewed_values(service_tier):
    with pytest.raises(AgentError, match="inference_service_tier"):
        _cfg(inference_service_tier=service_tier)
    with pytest.raises(AgentError, match="service_tier"):
        agent_mod._LiteLlmAdapter(
            gateway_url="https://example.test/mcp", bearer_token="test",
            model_id="target/openai.gpt-oss-120b", service_tier=service_tier,
        )



def test_memory_adapter_writes_timestamped_text_and_reads_back_by_id():
    """Regression pin for two live 2026-09-23 Memory defects.

    CreateEvent REQUIRES ``eventTimestamp`` (pinned botocore model). The
    ``blob`` document member is returned by the service as a lossy
    ``{k=v, ...}`` rendering and cannot round-trip structured data, so the
    record travels as canonical JSON text in a ``conversational`` turn (the
    member that round-trips byte-exact live). The round trip must read back
    the exact ``eventId`` it wrote because ListEvents ordering is unspecified.
    """
    import json
    from datetime import datetime

    calls: list[tuple[str, dict]] = []
    record = {"replyFingerprint": "abc", "toolCalls": []}

    class FakeDataPlane:
        def create_event(self, **kwargs):
            calls.append(("create_event", kwargs))
            return {"event": {"eventId": "evt-123", "payload": kwargs["payload"]}}

        def get_event(self, **kwargs):
            calls.append(("get_event", kwargs))
            return {
                "event": {
                    "eventId": kwargs["eventId"],
                    "payload": [
                        {
                            "conversational": {
                                "role": "ASSISTANT",
                                "content": {"text": json.dumps(record, sort_keys=True)},
                            }
                        }
                    ],
                }
            }

    adapter = agent_mod._AgentCoreMemoryAdapter.__new__(agent_mod._AgentCoreMemoryAdapter)
    adapter._memory_id = "mem-1"
    adapter._client = FakeDataPlane()

    event_id = adapter.put_event(actor_id="actor-1", session_id="sess-1", payload=record)
    assert event_id == "evt-123"
    name, kwargs = calls[0]
    assert name == "create_event"
    assert kwargs["memoryId"] == "mem-1"
    assert isinstance(kwargs["eventTimestamp"], datetime)
    assert kwargs["eventTimestamp"].tzinfo is not None
    assert kwargs["payload"] == [
        {
            "conversational": {
                "role": "ASSISTANT",
                "content": {"text": '{"replyFingerprint": "abc", "toolCalls": []}'},
            }
        }
    ]
    assert "blob" not in json.dumps(kwargs["payload"])

    got = adapter.get_event(actor_id="actor-1", session_id="sess-1", event_id=event_id)
    assert got == record
    assert calls[1] == (
        "get_event",
        {"memoryId": "mem-1", "actorId": "actor-1", "sessionId": "sess-1", "eventId": "evt-123"},
    )


def test_system_prompt_states_tool_protocol_and_subscribed_names():
    """Regression pin for the live toolCalls=[] gap (fourth invoke).

    The model complied 4/4 once the system turn actually reached it
    (inference_prompt_probe.py); the prompt must carry the exact TOOL protocol
    and the subscribed names, and the core must send it as the system role.
    """
    seen: list[list[dict]] = []

    class RecordingLlm:
        def complete(self, messages, *, guardrail_identifier, stream):
            seen.append([dict(m) for m in messages])
            return "<done/>"

    core = ReferenceAgentCore(_cfg(), RecordingLlm(), FakeTools(["target-demo___tool-echo"]))
    core.run("hi", actor_id="a", session_id="s")

    system = [m for m in seen[0] if m["role"] == "system"]
    assert len(system) == 1
    text = system[0]["content"]
    assert "TOOL <qualified_tool_name> <json_object_arguments>" in text
    assert "target-demo___tool-echo" in text
    assert "<done/>" in text


def test_agent_version_is_semantic_and_reported_by_the_entrypoint():
    """The upgrade campaign gates on the ``agentVersion`` the running
    revision reports, so the constant must be a semantic version and the
    entrypoint must place it in the response next to the marker."""
    assert re.fullmatch(r"\d+\.\d+\.\d+", agent_mod.AGENT_VERSION)
    assert '"agentVersion": AGENT_VERSION' in _SRC
    # The version travels in the response body only, never in the Memory event
    # payload (which stays fingerprints + tool names).
    event_block = _SRC[_SRC.index("event_payload = {") : _SRC.index("event_id = self.memory.put_event")]
    assert "AGENT_VERSION" not in event_block


# ---------------------------------------------------------------------------
# Turn structure handed to Strands (each untrusted turn is guardrail-scored
# on its own at the Gateway, so turns must never be collapsed together)
# ---------------------------------------------------------------------------
def test_split_history_first_iteration_has_no_history() -> None:
    from agent import _split_history

    history, prompt = _split_history(
        [{"role": "system", "content": "protocol"}, {"role": "user", "content": "please echo"}]
    )
    assert history == []
    assert prompt == "please echo"


def test_split_history_keeps_prior_turns_separate_and_tool_result_as_prompt() -> None:
    from agent import _split_history

    history, prompt = _split_history(
        [
            {"role": "system", "content": "protocol"},
            {"role": "user", "content": "please echo"},
            {"role": "assistant", "content": 'TOOL echo {"message":"probe"}'},
            {"role": "tool", "content": '{"content":[{"text":"probe","type":"text"}]}'},
        ]
    )
    assert history == [
        {"role": "user", "content": [{"text": "please echo"}]},
        {"role": "assistant", "content": [{"text": 'TOOL echo {"message":"probe"}'}]},
    ]
    assert prompt == '{"content":[{"text":"probe","type":"text"}]}'
    # No turn text is ever joined with another turn's text.
    assert "please echo" not in prompt


def test_split_history_never_starts_with_an_assistant_prompt() -> None:
    from agent import _split_history

    history, prompt = _split_history(
        [{"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}]
    )
    assert prompt == ""
    assert [h["role"] for h in history] == ["user", "assistant"]


def _adapter_raising(error: Exception) -> agent_mod._LiteLlmAdapter:
    class FakeModel:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def __init__(self, **_kwargs):
            pass

        async def invoke_async(self, _prompt):
            raise error

    adapter = agent_mod._LiteLlmAdapter.__new__(agent_mod._LiteLlmAdapter)
    adapter._Agent = FakeAgent
    adapter._LiteLLMModel = FakeModel
    adapter._base = "https://example.test/inference/v1"
    adapter._model_id = "target/openai.gpt-oss-120b"
    adapter._bearer = "token"
    adapter._service_tier = "standard"
    return adapter


class FakeGatewayError(RuntimeError):
    def __init__(self, *, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def test_exact_gateway_guardrail_error_becomes_terminal_response(inference_loop_runner):
    error = FakeGatewayError(
        status_code=403,
        message=agent_mod.GUARDRAIL_INTERVENTION_MESSAGE,
    )
    response = _adapter_raising(error).complete(
        [{"role": "user", "content": "adversarial"}],
        guardrail_identifier="gr-1",
        stream=True,
    )
    assert response == agent_mod.LlmResponse(
        text="",
        guardrail_intervened=True,
    )


@pytest.mark.parametrize(
    ("status_code", "message"),
    [
        (401, agent_mod.GUARDRAIL_INTERVENTION_MESSAGE),
        (403, "Authentication failed"),
        (500, "Service failure"),
    ],
)
def test_non_guardrail_gateway_errors_propagate(
    status_code: int,
    message: str,
    inference_loop_runner,
):
    error = FakeGatewayError(status_code=status_code, message=message)
    with pytest.raises(FakeGatewayError) as raised:
        _adapter_raising(error).complete(
            [{"role": "user", "content": "request"}],
            guardrail_identifier="gr-1",
            stream=True,
        )
    assert raised.value is error


# ---------------------------------------------------------------------------
# Process-scoped inference loop: lifecycle and caller isolation, offline only
# ---------------------------------------------------------------------------


@pytest.fixture
def inference_loop_runner(monkeypatch):
    runner = agent_mod._InferenceLoopRunner()
    monkeypatch.setattr(agent_mod, "_INFERENCE_LOOP_RUNNER", runner)
    try:
        yield runner
    finally:
        runner.close()


def test_inference_loop_constructor_and_unused_close_start_no_thread(monkeypatch):
    def refuse_start(_thread):
        pytest.fail("constructing or closing an unused runner must not start a thread")

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", refuse_start)
        runner = agent_mod._InferenceLoopRunner()
        runner.close()
        runner.close()


def test_inference_loop_reuses_running_loop_and_closes_it(inference_loop_runner):
    async def identify():
        return asyncio.get_running_loop(), threading.get_ident()

    first_loop, first_thread = inference_loop_runner.run(identify)
    second_loop, second_thread = inference_loop_runner.run(identify)
    assert first_loop is second_loop and first_loop.is_running()
    assert first_thread == second_thread != threading.get_ident()
    inference_loop_runner.close()
    inference_loop_runner.close()
    assert first_loop.is_closed()


def test_concurrent_inference_calls_share_loop_and_isolate_caller_context(
    inference_loop_runner,
):
    request_context = ContextVar("inference-test-request", default="unset")
    state = {}

    async def observe(expected):
        loop = asyncio.get_running_loop()
        assert request_context.get() == expected
        request_context.set(expected + "-task")
        if not state:
            state.update(gate=asyncio.Event(), entered=0)
        state["entered"] += 1
        if state["entered"] == 2:
            state["gate"].set()
        await state["gate"].wait()
        await asyncio.sleep(0)
        return loop, request_context.get()

    def caller(value):
        token = request_context.set(value)
        try:
            result = inference_loop_runner.run(lambda: observe(value))
            assert request_context.get() == value
            return result
        finally:
            request_context.reset(token)

    pool = ThreadPoolExecutor(max_workers=2)
    try:
        first = pool.submit(caller, "first")
        second = pool.submit(caller, "second")
        first_loop, first_value = first.result(timeout=5)
        second_loop, second_value = second.result(timeout=5)
        assert first_loop is second_loop
        assert (first_value, second_value) == ("first-task", "second-task")
        assert request_context.get() == "unset"

        async def fresh_context():
            return request_context.get()

        assert inference_loop_runner.run(fresh_context) == "unset"
    finally:
        inference_loop_runner.close()
        pool.shutdown(wait=True, cancel_futures=True)


def test_inference_loop_preserves_exception_identity_and_remains_usable(
    inference_loop_runner,
):
    error = RuntimeError("owned offline failure")

    async def fail():
        raise error

    with pytest.raises(RuntimeError) as raised:
        inference_loop_runner.run(fail)
    assert raised.value is error

    async def succeed():
        return "still usable"

    assert inference_loop_runner.run(succeed) == "still usable"


def test_inference_loop_propagates_coroutine_cancellation(inference_loop_runner):
    async def cancel():
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        inference_loop_runner.run(cancel)

    async def succeed():
        return "after cancellation"

    assert inference_loop_runner.run(succeed) == "after cancellation"


def test_inference_loop_close_cancels_and_awaits_inflight_cleanup(
    inference_loop_runner,
):
    started, cleaned = threading.Event(), threading.Event()

    async def wait_until_cancelled():
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        result = pool.submit(inference_loop_runner.run, wait_until_cancelled)
        assert started.wait(timeout=5)
        inference_loop_runner.close()
        assert cleaned.is_set()
        with pytest.raises(asyncio.CancelledError):
            result.result(timeout=5)
        inference_loop_runner.close()
    finally:
        inference_loop_runner.close()
        pool.shutdown(wait=True, cancel_futures=True)


def test_inference_loop_rejects_owner_thread_run_and_close(
    inference_loop_runner,
):
    factory_called = False

    def forbidden_factory():
        nonlocal factory_called
        factory_called = True
        raise AssertionError("owner-thread rejection must precede factory creation")

    async def nested():
        with pytest.raises(AgentError, match="owner"):
            inference_loop_runner.run(forbidden_factory)
        with pytest.raises(AgentError, match="owner"):
            inference_loop_runner.close()
        return "owner remained usable"

    assert inference_loop_runner.run(nested) == "owner remained usable"
    assert not factory_called


def test_inference_loop_rejects_work_after_close_without_calling_factory(
    inference_loop_runner,
):
    factory_called = False

    def forbidden_factory():
        nonlocal factory_called
        factory_called = True
        raise AssertionError("closed runner must not create a coroutine")

    inference_loop_runner.close()
    with pytest.raises(AgentError, match="closed"):
        inference_loop_runner.run(forbidden_factory)
    assert not factory_called


def test_real_strands_async_adapter_preserves_result_callback_usage_and_loop_cache(
    monkeypatch, inference_loop_runner,
):
    """Use real pinned Agent/model APIs with an entirely local model stream."""
    import socket
    from importlib.metadata import version

    def refuse_network(*args, **kwargs):
        pytest.fail("real SDK lifecycle test must not open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    monkeypatch.setattr(socket, "create_connection", refuse_network)
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    pytest.importorskip("litellm")
    pytest.importorskip("strands")
    if version("litellm") != "1.100.4" or version("strands-agents") != "1.48.0":
        pytest.skip("requires the generated-agent container's exact dependency pins")

    from litellm.caching.llm_caching_handler import LLMClientCache
    from strands import Agent
    from strands.models.litellm import LiteLLMModel

    cache, marker = LLMClientCache(), object()
    loops, agents, models = [], [], []

    class LocalStreamModel(LiteLLMModel):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            models.append(self)

        async def stream(self, *args, **kwargs):
            loops.append(asyncio.get_running_loop())
            if len(loops) == 1:
                assert cache.get_cache("owned-marker") is None
                cache.set_cache("owned-marker", marker)
            else:
                assert cache.get_cache("owned-marker") is marker
            yield {"messageStart": {"role": "assistant"}}
            yield {"contentBlockStart": {"start": {}, "contentBlockIndex": 0}}
            yield {"contentBlockDelta": {
                "delta": {"text": "verified <done/>"}, "contentBlockIndex": 0,
            }}
            yield {"contentBlockStop": {"contentBlockIndex": 0}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            yield {"metadata": {
                "usage": {"inputTokens": 11, "outputTokens": 7, "totalTokens": 18},
                "metrics": {"latencyMs": 3},
            }}

    class RecordingAgent(Agent):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            agents.append(self)

        def __call__(self, *args, **kwargs):
            pytest.fail("production adapter must use the supported async entrypoint")

    adapter = agent_mod._LiteLlmAdapter.__new__(agent_mod._LiteLlmAdapter)
    adapter._Agent = RecordingAgent
    adapter._LiteLLMModel = LocalStreamModel
    adapter._base = "https://example.test/inference/v1"
    adapter._model_id = "target/openai.gpt-oss-120b"
    adapter._bearer = "offline-token"
    adapter._service_tier = "priority"
    responses = [
        adapter.complete(
            [{"role": "user", "content": prompt}],
            guardrail_identifier="gr-1", stream=True,
        )
        for prompt in ("first independent request", "second independent request")
    ]
    assert len(agents) == len(models) == 2
    assert agents[0] is not agents[1] and models[0] is not models[1]
    assert loops[0] is loops[1]
    for response in responses:
        assert response.text == "verified <done/>"
        assert (response.input_tokens, response.output_tokens) == (11, 7)
        assert response.latency_ms == 3
        assert response.first_token_ms >= 1
        assert response.guardrail_intervened is False
