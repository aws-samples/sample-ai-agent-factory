"""Provider failures must remain distinguishable from an absent article."""

from __future__ import annotations

import io
import json
import types
import urllib.error
from unittest.mock import Mock

import pytest
from app.services import codegen_templates
from app.services.codegen_templates import dynamic_tools_impl as web

URL = "https://en.wikipedia.org/api/rest_v1/page/summary/Python%20%28programming%20language%29"


@pytest.mark.parametrize("status", [429, 503])
def test_wikipedia_http_provider_failure_is_unavailable_not_missing(monkeypatch, status):
    provider_error = urllib.error.HTTPError(URL, status, "provider unavailable", {"Retry-After": "60"}, None)
    opener = Mock(side_effect=provider_error)
    monkeypatch.setattr(web._HTTP_OPENER, "open", opener)
    monkeypatch.setattr(web.time, "sleep", lambda _seconds: None)

    with pytest.raises(web.ToolUnavailable) as caught:
        web._do_wikipedia_search("Python (programming language)")

    assert caught.value.__cause__ is provider_error
    assert str(status) in str(caught.value)
    assert opener.call_count == 1, "A provider retry deadline must not trigger a shorter retry burst"


def test_wikipedia_transport_failure_is_unavailable_not_missing(monkeypatch):
    failure = urllib.error.URLError("transport unavailable")
    monkeypatch.setattr(web._HTTP_OPENER, "open", Mock(side_effect=failure))
    monkeypatch.setattr(web.time, "sleep", lambda _seconds: None)

    with pytest.raises(web.ToolUnavailable) as caught:
        web._do_wikipedia_search("Python (programming language)")

    assert caught.value.__cause__ is failure


def test_wikipedia_404_alone_reports_missing_article(monkeypatch):
    failure = urllib.error.HTTPError(URL, 404, "not found", {}, None)
    monkeypatch.setattr(web._HTTP_OPENER, "open", Mock(side_effect=failure))
    monkeypatch.setattr(web.time, "sleep", lambda _seconds: None)

    assert json.loads(web._do_wikipedia_search("nonexistent title")) == {
        "error": "No Wikipedia article found for: nonexistent title"
    }


def test_wikipedia_exact_title_returns_real_provider_payload(monkeypatch):
    body = {
        "title": "Python (programming language)",
        "extract": "Python is a programming language.",
        "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Python_(programming_language)"}},
    }
    response = io.BytesIO(json.dumps(body).encode())
    opener = Mock(return_value=response)
    monkeypatch.setattr(web._HTTP_OPENER, "open", opener)

    result = json.loads(web._do_wikipedia_search("Python (programming language)"))

    assert opener.call_args.args[0].full_url == URL
    assert opener.call_args.args[0].get_header("User-agent") == (
        "SampleAIAgentFactoryBot/1.0 (https://github.com/aws-samples/sample-ai-agent-factory)"
    )
    assert result == {
        "title": body["title"],
        "summary": body["extract"],
        "url": body["content_urls"]["desktop"]["page"],
    }


def test_non_wikipedia_http_calls_keep_their_existing_user_agent(monkeypatch):
    opener = Mock(return_value=io.BytesIO(b"provider body"))
    monkeypatch.setattr(web._HTTP_OPENER, "open", opener)

    assert web._http_get("https://public.example/", retries=0) == b"provider body"

    assert opener.call_args.args[0].get_header("User-agent") == web.UA


@pytest.mark.parametrize("status", [404, 429])
def test_composed_gateway_lambda_keeps_missing_and_unavailable_distinct(monkeypatch, status):
    namespace = {}
    exec(compile(codegen_templates.dynamic_tools_lambda_source(), "<dynamic_tools>", "exec"), namespace)
    failure = urllib.error.HTTPError(URL, status, "provider failure", {}, None)
    monkeypatch.setattr(namespace["_HTTP_OPENER"], "open", Mock(side_effect=failure))
    monkeypatch.setattr(namespace["time"], "sleep", lambda _seconds: None)
    context = types.SimpleNamespace(
        client_context=types.SimpleNamespace(custom={"bedrockAgentCoreToolName": "wikipedia_search"})
    )

    result = namespace["lambda_handler"]({"query": "Python (programming language)"}, context)
    body = json.loads(result["body"])

    assert result["statusCode"] == 200
    if status == 404:
        assert body == {"error": "No Wikipedia article found for: Python (programming language)"}
    else:
        assert body["error"] == "tool_unavailable"
        assert body["tool"] == "wikipedia_search"
        assert "429" in body["detail"]
