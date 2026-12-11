"""The Anthropic path, verified offline against a fake client.

What this pins: the request the code sends (model, max_tokens, system prompt,
one user message holding the labelled context and the question), how the
response is parsed (text blocks concatenated, usage read), and that no call
is made when there is nothing to cite. What it does not pin: the live API,
which is M5 (needs a key; see docs/architecture/m5-anthropic-verification.md).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from aeroproof.llm import SYSTEM_PROMPT, AnthropicLLM, ExtractiveLLM, build_llm, format_context
from aeroproof.store import Chunk, Hit


def _hits(n=2):
    return [Hit(Chunk(f"doc#00{i}", "MX-CS-003", "03-compensation-policy.md", "Compensation", i, f"Section {i}",
                      f"Passage {i} says 400 credits."), score=0.5 - i / 10) for i in range(1, n + 1)]


class FakeMessages:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply[:7]),
                     SimpleNamespace(type="tool_use", text="IGNORED"),
                     SimpleNamespace(type="text", text=self.reply[7:])],
            usage=SimpleNamespace(input_tokens=321, output_tokens=42),
        )


class FakeClient:
    def __init__(self, reply="Band D: 400 credits per passenger [S1]."):
        self.messages = FakeMessages(reply)


def test_anthropic_request_shape_and_response_parsing(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # injected client needs no key
    client = FakeClient()
    llm = build_llm("anthropic", "claude-test-1", 123, client=client)
    assert isinstance(llm, AnthropicLLM) and llm.name == "anthropic"

    resp = llm.answer("How much compensation for a Medium flight?", _hits())
    assert resp.text == "Band D: 400 credits per passenger [S1]."  # text blocks joined, non-text dropped
    assert resp.model == "claude-test-1" and (resp.input_tokens, resp.output_tokens) == (321, 42)

    (req,) = client.messages.calls
    assert req["model"] == "claude-test-1" and req["max_tokens"] == 123
    assert req["system"] == SYSTEM_PROMPT and "Not covered by the available policy documents." in req["system"]
    assert [m["role"] for m in req["messages"]] == ["user"]
    body = req["messages"][0]["content"]
    assert body.startswith("Context passages:") and body.endswith("Question: How much compensation for a Medium flight?")
    assert "[S1] Compensation › Section 1 (source: 03-compensation-policy.md)" in body and "[S2]" in body
    assert body.count("Passage ") == 2 and format_context(_hits()) in body


def test_anthropic_declines_without_hits_and_makes_no_call():
    client = FakeClient()
    resp = AnthropicLLM("m", 10, client=client).answer("anything", [])
    assert resp.text.startswith("Not covered") and client.messages.calls == []


def test_anthropic_without_client_needs_a_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        AnthropicLLM("m", 10)


def test_extractive_echoes_passages_with_labels():
    resp = ExtractiveLLM().answer("q", _hits())
    assert "[S1]" in resp.text and "[S2]" in resp.text and "400 credits" in resp.text
    assert build_llm("none", "x", 1).name == "none"
    with pytest.raises(ValueError):
        build_llm("other", "x", 1)
