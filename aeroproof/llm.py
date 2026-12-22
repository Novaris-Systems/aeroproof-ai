"""LLM back-ends.

* ``ExtractiveLLM`` — no model at all. Returns the top retrieved passages
  verbatim with citations. Exists so the full pipeline (ingest → retrieve →
  answer → trace) can run and be tested with no credentials, and so the
  evaluation harness in M3 has a grounded baseline to compare against.
* ``AnthropicLLM`` — calls the Claude Messages API with a system prompt
  that restricts the answer to the supplied context and requires
  citations. Requires ANTHROPIC_API_KEY and the ``anthropic`` package,
  unless a client object is injected (tests pass a fake client, so the
  request shape and response parsing are verified offline). The live API
  call itself is NOT executed in CI; see README "Status" and the M5 note.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

from .store import Hit

SYSTEM_PROMPT = """You are AeroProof AI, a decision-support assistant for a simulated airline
operations team. You answer ONLY from the context passages provided. Rules:

1. Every factual statement must cite its passage as [S<n>] using the labels given.
2. If the context does not contain the answer, say exactly:
   "Not covered by the available policy documents." and stop. Do not guess.
3. Never invent policy numbers, amounts, time limits or entitlements.
4. You recommend; you do not decide. Phrase consequential actions
   (rebooking, compensation, notifications) as recommendations for human review.
5. Be concise. Use short paragraphs or a short list. No preamble.
"""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


def format_context(hits: list[Hit]) -> str:
    blocks = []
    for i, hit in enumerate(hits, start=1):
        c = hit.chunk
        blocks.append(f"[S{i}] {c.title} › {c.heading} (source: {c.source})\n{c.text}")
    return "\n\n".join(blocks)


class LLM(ABC):
    name: str = "base"

    @abstractmethod
    def answer(self, question: str, hits: list[Hit]) -> LLMResponse: ...


class ExtractiveLLM(LLM):
    name = "none"

    def answer(self, question: str, hits: list[Hit]) -> LLMResponse:
        if not hits:
            return LLMResponse("Not covered by the available policy documents.", model="extractive")
        lines = ["(No LLM configured — returning the most relevant policy passages verbatim.)", ""]
        for i, hit in enumerate(hits, start=1):
            c = hit.chunk
            lines.append(f"[S{i}] {c.title} › {c.heading}")
            lines.append(c.text.strip())
            lines.append("")
        return LLMResponse("\n".join(lines).strip(), model="extractive")


class AnthropicLLM(LLM):
    name = "anthropic"

    def __init__(self, model: str, max_tokens: int = 800, client=None) -> None:
        """``client`` is any object with ``messages.create(**kwargs)`` returning an
        object with ``.content`` (blocks with ``.type``/``.text``) and ``.usage``.
        ``None`` builds the real ``anthropic.Anthropic()`` client, which needs
        ANTHROPIC_API_KEY and the package."""
        if client is None:
            if not os.getenv("ANTHROPIC_API_KEY"):
                raise RuntimeError("ANTHROPIC_API_KEY is not set; cannot use the anthropic LLM.")
            try:
                import anthropic  # type: ignore
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("Install the 'anthropic' package to use the anthropic LLM.") from exc
            client = anthropic.Anthropic()
        self._client = client
        self._model = model
        self._max_tokens = max_tokens

    def build_request(self, question: str, hits: list[Hit]) -> dict:
        """The exact Messages API request; exposed so it can be asserted in tests."""
        user = f"Context passages:\n\n{format_context(hits)}\n\nQuestion: {question}"
        return {"model": self._model, "max_tokens": self._max_tokens, "system": SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": user}]}

    def answer(self, question: str, hits: list[Hit]) -> LLMResponse:
        if not hits:
            return LLMResponse("Not covered by the available policy documents.", model=self._model)
        msg = self._client.messages.create(**self.build_request(question, hits))
        text = "".join(block.text for block in msg.content if getattr(block, "type", "") == "text")
        return LLMResponse(
            text.strip(),
            model=self._model,
            input_tokens=getattr(msg.usage, "input_tokens", None),
            output_tokens=getattr(msg.usage, "output_tokens", None),
        )


def build_llm(kind: str, model: str, max_tokens: int, client=None) -> LLM:
    if kind == "none":
        return ExtractiveLLM()
    if kind == "anthropic":
        return AnthropicLLM(model=model, max_tokens=max_tokens, client=client)
    raise ValueError(f"Unknown LLM '{kind}'. Use 'none' or 'anthropic'.")
