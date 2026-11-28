"""Groq adapter (OpenAI-compatible Chat Completions API, standard library only).
Also works for any OpenAI-compatible endpoint via LLM_BASE_URL.
STATUS: written, offline-tested for request/response conversion, NOT tested against the real API."""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

from .provider import LLMResponse, ProviderError, ToolCall

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"


def convert_messages(system, messages) -> list:
    out = [{"role": "system", "content": system}]
    for m in messages:
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        elif m.role == "assistant" and m.tool_calls:
            out.append({"role": "assistant", "content": m.content or None,
                        "tool_calls": [{"id": tc.id, "type": "function",
                                        "function": {"name": tc.name, "arguments": json.dumps(tc.args)}}
                                       for tc in m.tool_calls]})
        else:
            out.append({"role": m.role, "content": m.content})
    return out


def convert_tools(tools) -> list:
    return [{"type": "function",
             "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
            for t in tools]


def parse_response(data) -> LLMResponse:
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError("BadResponse") from exc
    calls = []
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}                                   # tool layer validates args and rejects bad ones
        calls.append(ToolCall(c["id"], c["function"]["name"], args if isinstance(args, dict) else {}))
    return LLMResponse(text=(msg.get("content") or "").strip(), tool_calls=calls)


class GroqProvider:
    def __init__(self, api_key: str, model: str, base_url: str = DEFAULT_BASE_URL,
                 max_tokens: int = 500, timeout: float = 20.0):
        self.api_key, self.model, self.max_tokens, self.timeout = api_key, model, max_tokens, timeout
        self.url = base_url.rstrip("/") + "/chat/completions"

    def _post(self, body: dict) -> dict:
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "content-type": "application/json",
                     "User-Agent": "trading-agent-platform/1.0"})   # default urllib UA is often blocked
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ProviderError(type(exc).__name__) from exc       # never include the key/body

    async def complete(self, system, messages, tools) -> LLMResponse:
        body = {"model": self.model, "max_tokens": self.max_tokens,
                "messages": convert_messages(system, messages)}
        if tools:
            body["tools"] = convert_tools(tools)
        data = await asyncio.to_thread(self._post, body)
        return parse_response(data)
