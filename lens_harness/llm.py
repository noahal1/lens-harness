"""LLM boundary — the seam that keeps traces reproducible.

Two rules:

1. A node never talks to a provider SDK directly; it calls :class:`LLM`.
2. Every LLM call is *recorded* into the trace as a ``node_token`` stream plus
   its final text, so a run can be replayed without the network.

That is what makes ``MockLLM`` useful beyond testing: a recorded real run and a
mock run produce the same trace shape, so the lens cannot tell them apart.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Protocol

from .tool_protocol import parse_tool_calls


#: Chat-template control tokens some local servers (llama.cpp, vLLM, SGLang)
#: leave at the head of a completion. They are markup, never content: a learner
#: reading the Lens must not see them, and they must not reach tools or the
#: next prompt. ``<｜...｜>`` is the full-width-bar family (DeepSeek);
#: ``<|...|>`` is the ASCII one (Qwen, ChatML, Llama, Gemma).
_SPECIAL_TOKEN_RE = re.compile(r"<\s*[|｜][^|｜<>]{1,40}[|｜]\s*>")


def clean_model_text(text: str) -> str:
    """Drop chat-template control tokens (``<｜begin▁of▁sentence｜>`` …).

    Called at the provider boundary, for both the streamed tokens and the
    final ``LLMResponse.text``, so traces, node channels and the Lens all see
    the same clean text. A token may be split across two streaming chunks, so
    the streaming helpers below buffer an unmatched ``<``.
    """
    if not text:
        return text
    return _SPECIAL_TOKEN_RE.sub("", text)


class _CleanStream:
    """Feed raw streamed chunks through :func:`clean_model_text` incrementally.

    A control token can arrive split over several ``node_token`` chunks, so
    text after a ``<`` is held back while it still looks like a half-typed
    ``<|token|>`` (opening bar seen, or the characters right after ``<`` are
    token-name characters). "a < b" is released immediately because the space
    after ``<`` cannot be part of a token name.
    """

    _MAX_OPEN = 48

    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._buf = ""

    def feed(self, chunk: str) -> None:
        if chunk:
            self._buf += chunk
        if not self._buf:
            return
        out = clean_model_text(self._buf)
        idx = out.rfind("<")
        if idx != -1:
            tail = out[idx:]
            if (len(tail) <= self._MAX_OPEN
                    and re.fullmatch(r"<[|｜]?[^<>\s]*", tail)):
                # Maybe the start of "<|...|>" — wait for the closing ">".
                if idx:
                    self._emit(out[:idx])
                self._buf = tail
                return
        self._emit(out)
        self._buf = ""

    def flush(self) -> None:
        rest = clean_model_text(self._buf)
        self._buf = ""
        if rest:
            self._emit(rest)


@dataclass(slots=True)
class Message:
    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            out["tool_calls"] = [
                {
                    "id": tc.get("id") or f"call_{i}",
                    "type": "function",
                    "function": {
                        "name": tc.get("name", ""),
                        "arguments": (
                            tc["arguments"]
                            if isinstance(tc.get("arguments"), str)
                            else json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
                        ),
                    },
                }
                for i, tc in enumerate(self.tool_calls)
            ]
        if self.tool_call_id:
            out["tool_call_id"] = self.tool_call_id
        if self.name:
            out["name"] = self.name
        return out


@dataclass(slots=True)
class LLMResponse:
    text: str
    model: str
    #: True when this came from a mock — the lens badges these differently.
    mocked: bool = False
    usage: dict[str, int] = field(default_factory=dict)
    #: Structured tool calls when invoked in native OpenAI tool_mode.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str | None = None


class LLM(Protocol):
    name: str

    def complete(
        self,
        messages: list[Message],
        *,
        on_token: Callable[[str], None] | None = None,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse: ...


# --------------------------------------------------------------------------
# Mock LLM — deterministic, offline, and scriptable
# --------------------------------------------------------------------------
@dataclass(slots=True)
class ScriptedRule:
    """If any message contains ``contains``, reply with ``reply``."""

    contains: str
    reply: str


class MockLLM:
    """Deterministic stand-in with three modes, checked in this order:

    1. explicit ``script`` rules (substring match on the joined prompt)
    2. ``replies`` FIFO (pop one per call) — lets a script drive a multi-turn loop
    3. ``default`` reply

    Token streaming is simulated by chunking the reply, so ``node_token``
    events appear exactly as they would with a real provider.
    """

    def __init__(
        self,
        *,
        name: str = "mock-llm",
        script: list[ScriptedRule] | None = None,
        replies: list[str] | None = None,
        default: str = "ok",
        chunk_size: int = 12,
        delay_s: float = 0.0,
    ) -> None:
        self.name = name
        self.script = script or []
        self.replies = list(replies or [])
        self.default = default
        self.chunk_size = max(1, chunk_size)
        self.delay_s = delay_s
        self.calls: list[list[Message]] = []

    def _pick(self, prompt: str) -> str:
        for rule in self.script:
            if rule.contains in prompt:
                return rule.reply
        if self.replies:
            return self.replies.pop(0)
        return self.default

    def complete(
        self,
        messages: list[Message],
        *,
        on_token: Callable[[str], None] | None = None,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        prompt = "\n".join(m.content for m in messages)
        text = self._pick(prompt)
        parsed_calls: list[dict[str, Any]] = []
        if tools:
            for idx, (name, arg) in enumerate(parse_tool_calls(text)):
                parsed_calls.append({
                    "id": f"call_mock_{len(self.calls)}_{idx}",
                    "name": name,
                    "arguments": {"arg": arg},
                })
        if on_token is not None:
            stream = _CleanStream(on_token)
            for i in range(0, len(text), self.chunk_size):
                if self.delay_s:
                    time.sleep(self.delay_s)
                stream.feed(text[i : i + self.chunk_size])
            stream.flush()
        return LLMResponse(text=clean_model_text(text), model=self.name, mocked=True,
                           tool_calls=parsed_calls)


class RecordingLLM:
    """Wrap any LLM and cache responses by prompt hash under ``cache_dir``.

    Ship a cache file with the repo and your examples replay offline at zero
    cost — while still being *real* model output.
    """

    def __init__(self, inner: LLM, cache_dir: str = "llm_cache") -> None:
        self.inner = inner
        self.name = getattr(inner, "name", "llm")
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)

    @staticmethod
    def _key(messages: list[Message], model: str,
             tools: list[dict[str, Any]] | None = None,
             max_tokens: int | None = None) -> str:
        body: dict[str, Any] = {"model": model, "messages": [m.to_dict() for m in messages]}
        if tools:
            body["tools"] = tools
        if max_tokens is not None:
            # A capped request is a different request: the replay cache must
            # not return an uncapped (long) reply for it.
            body["max_tokens"] = int(max_tokens)
        payload = json.dumps(body, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    def complete(
        self,
        messages: list[Message],
        *,
        on_token: Callable[[str], None] | None = None,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        key = self._key(messages, self.name, tools=tools, max_tokens=max_tokens)
        path = os.path.join(self.cache_dir, f"{key}.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            text = raw["text"]
            if on_token:
                stream = _CleanStream(on_token)
                for i in range(0, len(text), 12):
                    stream.feed(text[i : i + 12])
                stream.flush()
            return LLMResponse(
                text=clean_model_text(text),
                model=raw.get("model", self.name),
                # Not mocked: this is a real model response being replayed. Only
                # the words "no model was called *this time*" differ, and the
                # lens badges a mocked response as "not a real model" — which
                # would be a lie here.
                mocked=False,
                usage={"cached": 1},
                tool_calls=list(raw.get("tool_calls") or []),
                finish_reason=raw.get("finish_reason"),
            )
        kwargs: dict[str, Any] = {"on_token": on_token}
        if tools:
            kwargs["tools"] = tools
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        response = self.inner.complete(messages, **kwargs)
        with open(path, "w", encoding="utf-8") as fh:
            out: dict[str, Any] = {"text": response.text, "model": response.model}
            if response.finish_reason is not None:
                out["finish_reason"] = response.finish_reason
            if response.tool_calls:
                out["tool_calls"] = response.tool_calls
            json.dump(out, fh, ensure_ascii=False)
        return response


class OpenAICompatibleLLM:
    """Adapter for any OpenAI-compatible ``/chat/completions`` endpoint.

    Uses only the standard library so the kernel has zero dependencies —
    which matters for a project whose point is to be readable.
    """

    def __init__(
        self,
        *,
        model: str,
        base_url: str | None = None,
        api_key: str | None = None,
        name: str | None = None,
        temperature: float = 0.0,
        timeout_s: float = 60.0,
    ) -> None:
        self.model = model
        self.name = name or model
        self.base_url = (base_url or os.environ.get("LENS_LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key or os.environ.get("LENS_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.temperature = temperature
        self.timeout_s = timeout_s
        if not self.api_key:
            raise RuntimeError(
                "no API key: set LENS_LLM_API_KEY (or OPENAI_API_KEY), "
                "or use MockLLM instead"
            )

    def complete(
        self,
        messages: list[Message],
        *,
        on_token: Callable[[str], None] | None = None,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        import urllib.request

        req_payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": self.temperature,
        }
        if max_tokens is not None:
            # Hard output cap: a prompt-only "80 字以内" is advice a chatty
            # model ignores; the API's max_tokens is the actual guarantee.
            req_payload["max_tokens"] = int(max_tokens)
        if tools:
            req_payload["tools"] = tools
            req_payload["tool_choice"] = "auto"
        body = json.dumps(req_payload).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout_s) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        msg = raw["choices"][0]["message"]
        text = clean_model_text(msg.get("content") or "")
        parsed_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", "")
            if isinstance(raw_args, str):
                try:
                    args_val: Any = json.loads(raw_args) if raw_args.strip() else {}
                except json.JSONDecodeError:
                    args_val = {"arg": raw_args}
            else:
                args_val = raw_args
            parsed_calls.append({
                "id": tc.get("id") or f"call_{idx}",
                "name": fn.get("name", ""),
                "arguments": args_val,
            })
        if on_token and text:
            stream = _CleanStream(on_token)
            for i in range(0, len(text), 24):
                stream.feed(text[i : i + 24])
            stream.flush()
        text = text.strip()
        usage = raw.get("usage") or {}
        return LLMResponse(
            text=text,
            model=raw.get("model", self.model),
            mocked=False,
            usage={k: v for k, v in usage.items() if isinstance(v, int)},
            tool_calls=parsed_calls,
            finish_reason=raw["choices"][0].get("finish_reason"),
        )


#: Mainstream providers, all speaking the OpenAI-compatible /chat/completions
#: dialect. ``load_llm("deepseek:deepseek-chat")`` resolves the endpoint here;
#: the API key falls back to ``<PROVIDER>_API_KEY`` (e.g. ``DEEPSEEK_API_KEY``)
#: before the generic ``LENS_LLM_API_KEY`` / ``OPENAI_API_KEY``.
PROVIDERS: dict[str, dict[str, str]] = {
    "openai": {"base_url": "https://api.openai.com/v1"},
    "anthropic": {"base_url": "https://api.anthropic.com/v1"},
    "deepseek": {"base_url": "https://api.deepseek.com/v1"},
    "moonshot": {"base_url": "https://api.moonshot.cn/v1"},
    "qwen": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "zhipu": {"base_url": "https://open.bigmodel.cn/api/paas/v4"},
    "mistral": {"base_url": "https://api.mistral.ai/v1"},
    "xai": {"base_url": "https://api.x.ai/v1"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1"},
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "api_key": "ollama"},
}


#: Custom providers registered at runtime (studio settings), name -> base_url.
#: Session-scoped by design; not persisted to disk.
CUSTOM_PROVIDERS: dict[str, dict[str, str]] = {}


def register_provider(name: str, base_url: str, api_key: str | None = None) -> None:
    """Register a custom OpenAI-compatible provider at runtime."""
    name = name.strip().lower().replace(" ", "-")
    if not name or not base_url:
        raise ValueError("register_provider 需要 name 和 base_url")
    CUSTOM_PROVIDERS[name] = {"base_url": base_url.rstrip("/"), **({"api_key": api_key} if api_key else {})}


def all_providers() -> dict[str, dict[str, str]]:
    return dict(PROVIDERS, **CUSTOM_PROVIDERS)


def load_llm(spec: str | None = None, **kwargs: Any) -> LLM:
    """Build an LLM from a short spec.

    Forms::

        mock                    deterministic offline mock
        auto                    real provider if a key exists, else mock
        openai:<model>          OpenAI-compatible endpoint (base URL from
                                LENS_LLM_BASE_URL, default api.openai.com)
        <provider>:<model>      a named provider from PROVIDERS above, e.g.
                                deepseek:deepseek-chat, moonshot:kimi-k2,
                                qwen:qwen-max, zhipu:glm-4, ollama:llama3.2

    ``auto`` prefers a recorded cache, then a real provider if a key exists,
    then falls back to the mock. Printed once by the CLI so the user always
    knows whether they are seeing real model output.
    """
    spec = (spec or os.environ.get("LENS_LLM") or "mock").strip()
    if spec == "mock":
        return MockLLM(**kwargs)
    if spec.startswith("openai:"):
        return OpenAICompatibleLLM(model=spec.split(":", 1)[1], **kwargs)
    provider, sep, model = spec.partition(":")
    if sep and provider in all_providers():
        entry = all_providers()[provider]
        key_env = f"{provider.upper()}_API_KEY"
        kwargs.setdefault("base_url", entry["base_url"])
        # provider-specific key first, then the generic ones the adapter reads
        kwargs.setdefault(
            "api_key",
            os.environ.get(key_env) or entry.get("api_key"),
        )
        return OpenAICompatibleLLM(model=model, **kwargs)
    if spec == "auto":
        if os.environ.get("LENS_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY"):
            try:
                return OpenAICompatibleLLM(
                    model=os.environ.get("LENS_LLM_MODEL", "gpt-4o-mini"), **kwargs
                )
            except RuntimeError:
                pass
        return MockLLM(**kwargs)
    known = " | ".join(sorted(all_providers())) 
    raise ValueError(
        f"unknown LLM spec {spec!r}; use mock | auto | openai:<model> "
        f"| <provider>:<model> with provider in: {known}"
    )
