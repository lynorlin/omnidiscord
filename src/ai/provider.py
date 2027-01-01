"""Provider-agnostic LLM client with structured JSON/tool planning and chat support."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from src.config import Settings

log = logging.getLogger("omnidiscord")


@dataclass(slots=True)
class ToolCallRequest:
    name: str
    arguments: dict[str, Any]


@dataclass(slots=True)
class AIResponse:
    text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = "none"
    model: str = "none"


class AIProvider(Protocol):
    async def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int = 300,
    ) -> AIResponse: ...

    async def plan_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_schemas: list[dict[str, Any]],
    ) -> AIResponse: ...


def _extract_json_block(raw: str) -> dict[str, Any] | None:
    """Safely extract JSON object from model output (raw or ```json fenced)."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        brace_start = text.find("{")
        brace_end = text.rfind("}")
        if brace_start != -1 and brace_end > brace_start:
            text = text[brace_start : brace_end + 1]
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _parse_plan_payload(raw_text: str, provider: str, model: str, in_tok: int, out_tok: int) -> AIResponse:
    data = _extract_json_block(raw_text)
    if not data:
        return AIResponse(
            text=raw_text.strip(),
            tool_calls=[],
            input_tokens=in_tok,
            output_tokens=out_tok,
            provider=provider,
            model=model,
        )
    summary = str(data.get("summary", "Here is the plan:")).strip()
    raw_steps = data.get("steps") or data.get("tool_calls") or []
    calls: list[ToolCallRequest] = []
    for item in raw_steps:
        if isinstance(item, dict) and "name" in item:
            calls.append(
                ToolCallRequest(
                    name=str(item["name"]),
                    arguments=dict(item.get("arguments") or {}),
                )
            )
    return AIResponse(
        text=summary,
        tool_calls=calls,
        input_tokens=in_tok,
        output_tokens=out_tok,
        provider=provider,
        model=model,
    )


class OpenAICompatibleProvider:
    """Works with Groq, SambaNova, OpenAI, OpenRouter, NVIDIA NIM, and local Ollama."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        provider_name: str,
        fallback_models: tuple[str, ...] = (),
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.provider_name = provider_name
        self.fallback_models = fallback_models

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _discover_fallback_model(self, client: httpx.AsyncClient) -> str | None:
        try:
            r = await client.get(f"{self.base_url}/models", headers=self._headers())
            if r.status_code != 200:
                return None
            models = [str(m.get("id", "")) for m in r.json().get("data", []) if m.get("id")]
            skip = ("whisper", "guard", "orpheus", "tts", "embed", "rerank", "safeguard")
            chat_models = [m for m in models if not any(s in m.lower() for s in skip)]
            return chat_models[0] if chat_models else None
        except Exception:
            return None

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        candidates = [self.model, *[m for m in self.fallback_models if m != self.model]]
        last_resp: httpx.Response | None = None
        async with httpx.AsyncClient(timeout=45.0) as client:
            for idx, model_name in enumerate(candidates):
                req_payload = {**payload, "model": model_name}
                if self.provider_name == "groq" and model_name.startswith("openai/gpt-oss"):
                    req_payload.setdefault("reasoning_effort", "low")
                else:
                    req_payload.pop("reasoning_effort", None)

                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json=req_payload,
                )
                if resp.status_code == 400 and "reasoning_effort" in req_payload:
                    req_payload.pop("reasoning_effort", None)
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=self._headers(),
                        json=req_payload,
                    )
                last_resp = resp
                if resp.status_code == 200:
                    data = resp.json()
                    content = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                    if content or idx == len(candidates) - 1:
                        self.model = model_name
                        return data
                    continue
                if resp.status_code in (404, 410, 429):
                    log.warning("AI provider %s model %s returned HTTP %s; trying fallback", self.provider_name, model_name, resp.status_code)
                    continue
                resp.raise_for_status()

            fallback = await self._discover_fallback_model(client)
            if fallback and fallback not in candidates:
                self.model = fallback
                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json={**payload, "model": fallback},
                )
                last_resp = resp
            assert last_resp is not None
            last_resp.raise_for_status()
            return last_resp.json()

    async def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int = 450,
    ) -> AIResponse:
        full_msgs = [{"role": "system", "content": system_prompt}, *messages]
        effective_max = max(max_output_tokens, 550)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": full_msgs,
            "max_tokens": effective_max,
            "temperature": 0.76,
        }
        if self.provider_name in {"groq", "openai"}:
            payload["frequency_penalty"] = 0.45
            payload["presence_penalty"] = 0.35
        data = await self._post(payload)
        choice = (data.get("choices") or [{}])[0]
        content = str((choice.get("message") or {}).get("content") or "").strip()
        usage = data.get("usage") or {}
        return AIResponse(
            text=content,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            provider=self.provider_name,
            model=self.model,
        )

    async def plan_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_schemas: list[dict[str, Any]],
    ) -> AIResponse:
        schema_txt = json.dumps(tool_schemas, separators=(",", ":"))
        planner_sys = (
            f"{system_prompt}\n\n"
            "Return ONLY a single JSON object with keys:\n"
            '{"summary": "<1 concise human sentence>", "steps": [{"name": "<tool_name>", "arguments": {...}}]}\n'
            f"Available tools: {schema_txt}"
        )
        data = await self._post(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": planner_sys},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": 1000,
                "temperature": 0.1,
            }
        )
        choice = (data.get("choices") or [{}])[0]
        content = str((choice.get("message") or {}).get("content") or "")
        usage = data.get("usage") or {}
        return _parse_plan_payload(
            content,
            self.provider_name,
            self.model,
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
        )


class GeminiProvider:
    """Google Gemini REST adapter using generativelanguage.googleapis.com."""

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def _generate(self, system_prompt: str, contents: list[dict[str, Any]], max_tokens: int, temp: float) -> dict[str, Any]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temp},
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, params={"key": self.api_key}, json=payload)
            resp.raise_for_status()
            return resp.json()

    async def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int = 300,
    ) -> AIResponse:
        contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in messages
        ]
        data = await self._generate(system_prompt, contents, max_output_tokens, 0.7)
        cands = data.get("candidates") or [{}]
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        usage = data.get("usageMetadata") or {}
        return AIResponse(
            text=text,
            input_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=int(usage.get("candidatesTokenCount", 0)),
            provider="gemini",
            model=self.model,
        )

    async def plan_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_schemas: list[dict[str, Any]],
    ) -> AIResponse:
        schema_txt = json.dumps(tool_schemas, separators=(",", ":"))
        planner_sys = (
            f"{system_prompt}\n\n"
            "Return ONLY a JSON object:\n"
            '{"summary": "<1 concise human sentence>", "steps": [{"name": "<tool_name>", "arguments": {...}}]}\n'
            f"Available tools: {schema_txt}"
        )
        data = await self._generate(
            planner_sys,
            [{"role": "user", "parts": [{"text": user_prompt}]}],
            1000,
            0.1,
        )
        cands = data.get("candidates") or [{}]
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text", "")) for p in parts)
        usage = data.get("usageMetadata") or {}
        return _parse_plan_payload(
            text,
            "gemini",
            self.model,
            int(usage.get("promptTokenCount", 0)),
            int(usage.get("candidatesTokenCount", 0)),
        )


class AnthropicProvider:
    """Anthropic Claude REST adapter."""

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    async def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int = 300,
    ) -> AIResponse:
        data = await self._post(
            {
                "model": self.model,
                "system": system_prompt,
                "messages": messages,
                "max_tokens": max_output_tokens,
            }
        )
        blocks = data.get("content") or []
        text = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text").strip()
        usage = data.get("usage") or {}
        return AIResponse(
            text=text,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            provider="anthropic",
            model=self.model,
        )

    async def plan_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_schemas: list[dict[str, Any]],
    ) -> AIResponse:
        schema_txt = json.dumps(tool_schemas, separators=(",", ":"))
        planner_sys = (
            f"{system_prompt}\n\n"
            "Return ONLY a JSON object:\n"
            '{"summary": "<1 concise human sentence>", "steps": [{"name": "<tool_name>", "arguments": {...}}]}\n'
            f"Available tools: {schema_txt}"
        )
        data = await self._post(
            {
                "model": self.model,
                "system": planner_sys,
                "messages": [{"role": "user", "content": user_prompt}],
                "max_tokens": 1000,
            }
        )
        blocks = data.get("content") or []
        text = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
        usage = data.get("usage") or {}
        return _parse_plan_payload(
            text,
            "anthropic",
            self.model,
            int(usage.get("input_tokens", 0)),
            int(usage.get("output_tokens", 0)),
        )


class DisabledAIProvider:
    """Safe offline/disabled fallback when AI_PROVIDER=none or no key is configured."""

    async def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int = 300,
    ) -> AIResponse:
        return AIResponse(
            text="AI chat isn't hooked up to an API key right now, but every slash command, game, analyzer, and workflow is ready.",
            provider="none",
            model="none",
        )

    async def plan_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_schemas: list[dict[str, Any]],
    ) -> AIResponse:
        return AIResponse(
            text="AI planner requires an AI provider in `.env` (Ollama is free & local). You can still use all slash commands directly.",
            tool_calls=[],
            provider="none",
            model="none",
        )


class FreeFailoverAIProvider:
    """Rotates automatically across free providers (Groq -> Gemini -> SambaNova -> NVIDIA -> OpenRouter -> Ollama)."""

    def __init__(self, providers: list[AIProvider]) -> None:
        self.providers = providers
        self._cooldown_until: dict[int, float] = {}

    async def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int = 300,
    ) -> AIResponse:
        last_err: Exception | None = None
        now = time.monotonic()
        for idx, prov in enumerate(self.providers):
            if now < self._cooldown_until.get(idx, 0.0):
                continue
            try:
                resp = await prov.chat(system_prompt, messages, max_output_tokens)
                if resp.text:
                    return resp
            except httpx.HTTPStatusError as exc:
                last_err = exc
                if exc.response.status_code in (401, 402, 403):
                    self._cooldown_until[idx] = now + 600.0
                log.warning("AI chat provider #%d failed (%s); failing over", idx, exc.response.status_code)
                continue
            except Exception as exc:
                last_err = exc
                log.warning("AI chat provider #%d error (%s); failing over", idx, type(exc).__name__)
                continue
        if last_err is not None:
            return AIResponse(
                text=f"All configured free AI providers hit rate limits right now ({type(last_err).__name__}). Try again in a minute!",
                provider="auto_free",
                model="exhausted",
            )
        return await DisabledAIProvider().chat(system_prompt, messages, max_output_tokens)

    async def plan_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_schemas: list[dict[str, Any]],
    ) -> AIResponse:
        last_err: Exception | None = None
        now = time.monotonic()
        for idx, prov in enumerate(self.providers):
            if now < self._cooldown_until.get(idx, 0.0):
                continue
            try:
                resp = await prov.plan_tools(system_prompt, user_prompt, tool_schemas)
                if resp.tool_calls or resp.text:
                    return resp
            except httpx.HTTPStatusError as exc:
                last_err = exc
                if exc.response.status_code in (401, 402, 403):
                    self._cooldown_until[idx] = now + 600.0
                log.warning("AI planner provider #%d failed (%s); failing over", idx, exc.response.status_code)
                continue
            except Exception as exc:
                last_err = exc
                log.warning("AI planner provider #%d error (%s); failing over", idx, type(exc).__name__)
                continue
        if last_err is not None:
            return AIResponse(
                text=f"All configured free AI providers hit limits right now ({type(last_err).__name__}).",
                tool_calls=[],
                provider="auto_free",
                model="exhausted",
            )
        return await DisabledAIProvider().plan_tools(system_prompt, user_prompt, tool_schemas)


def _split_keys(raw: str) -> list[str]:
    return [k.strip() for k in raw.split(",") if k.strip()]


def _providers_for_name(settings: Settings, name: str) -> list[AIProvider]:
    if name == "groq":
        return [
            OpenAICompatibleProvider(
                "https://api.groq.com/openai/v1",
                k,
                settings.ai_model or "openai/gpt-oss-120b",
                "groq",
                fallback_models=("qwen/qwen3.8-27b", "openai/gpt-oss-20b"),
            )
            for k in _split_keys(settings.groq_api_key.get_secret_value())
        ]
    if name == "gemini":
        return [
            GeminiProvider(k, settings.ai_model or "gemini-2.5-flash")
            for k in _split_keys(settings.gemini_api_key.get_secret_value())
        ]
    if name == "sambanova":
        return [
            OpenAICompatibleProvider(
                "https://api.sambanova.ai/v1",
                k,
                settings.ai_model or "gpt-oss-120b",
                "sambanova",
            )
            for k in _split_keys(settings.sambanova_api_key.get_secret_value())
        ]
    if name == "nvidia":
        return [
            OpenAICompatibleProvider(
                "https://integrate.api.nvidia.com/v1",
                k,
                settings.ai_model or "meta/llama-3.3-70b-instruct",
                "nvidia",
            )
            for k in _split_keys(settings.nvidia_api_key.get_secret_value())
        ]
    if name == "openrouter":
        return [
            OpenAICompatibleProvider(
                "https://openrouter.ai/api/v1",
                k,
                settings.ai_model or "meta-llama/llama-3.3-70b-instruct:free",
                "openrouter",
            )
            for k in _split_keys(settings.openrouter_api_key.get_secret_value())
        ]
    if name == "ollama":
        return [
            OpenAICompatibleProvider(
                settings.ollama_base_url,
                "",
                settings.ai_model or settings.ollama_model or "llama3.2",
                "ollama",
            )
        ]
    if name == "openai":
        return [
            OpenAICompatibleProvider(
                "https://api.openai.com/v1",
                k,
                settings.ai_model or "gpt-4o-mini",
                "openai",
            )
            for k in _split_keys(settings.openai_api_key.get_secret_value())
        ]
    if name == "anthropic":
        return [
            AnthropicProvider(k, settings.ai_model or "claude-3-5-haiku-latest")
            for k in _split_keys(settings.anthropic_api_key.get_secret_value())
        ]
    return []


def create_ai_provider(settings: Settings) -> AIProvider:
    if settings.ai_provider == "none":
        return DisabledAIProvider()
    if settings.ai_provider == "auto_free":
        chain: list[AIProvider] = []
        for pname in ("groq", "sambanova", "gemini", "nvidia", "openrouter"):
            chain.extend(_providers_for_name(settings, pname))
        if settings.ollama_base_url:
            chain.extend(_providers_for_name(settings, "ollama"))
        return FreeFailoverAIProvider(chain) if chain else DisabledAIProvider()

    chosen = _providers_for_name(settings, settings.ai_provider)
    if not chosen:
        return DisabledAIProvider()
    return FreeFailoverAIProvider(chosen) if len(chosen) > 1 else chosen[0]
