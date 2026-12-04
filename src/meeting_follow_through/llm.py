"""Optional, off by default: send the extraction prompt to a model and return its text.

Tool-free by construction: the request carries no tools, and the reply is only parsed as JSON and then
checked line by line by validate.py. The model cannot write to the board or send anything.
Most hosts should not use this: a tool-using host agent runs `mft prompt` with its own model instead.
"""
from __future__ import annotations

import json
import os
import urllib.request

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"


class LLMError(Exception):
    pass


def _http(url: str, headers: dict, body: dict, timeout: float = 120) -> dict:
    req = urllib.request.Request(url, method="POST", data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


class AnthropicAdapter:
    def __init__(self, model: str, api_key: str, max_tokens: int = 4000, transport=_http):
        if not model:
            raise LLMError("llm.model is required (no default model is assumed)")
        if not api_key:
            raise LLMError("model API key env var is empty")
        self.model, self.key, self.max_tokens, self.t = model, api_key, max_tokens, transport

    def request_body(self, prompt: str) -> dict:
        return {"model": self.model, "max_tokens": self.max_tokens,
                "messages": [{"role": "user", "content": prompt}]}   # no "tools" key, ever

    def complete(self, prompt: str) -> str:
        body = self.request_body(prompt)
        assert "tools" not in body
        data = self.t(ANTHROPIC_URL, {"x-api-key": self.key, "anthropic-version": "2023-06-01",
                                      "content-type": "application/json"}, body)
        parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        if not parts:
            raise LLMError("model returned no text")
        return "".join(parts)


def from_config(llm_cfg: dict) -> AnthropicAdapter:
    if not llm_cfg.get("enabled"):
        raise LLMError("the model adapter is disabled; set llm.enabled true, or use `mft prompt` + `--from`")
    if llm_cfg.get("provider", "anthropic") != "anthropic":
        raise LLMError("only provider 'anthropic' is implemented")
    return AnthropicAdapter(llm_cfg.get("model", ""), os.environ.get(llm_cfg.get("api_key_env", "ANTHROPIC_API_KEY"), ""),
                            int(llm_cfg.get("max_tokens", 4000)))
