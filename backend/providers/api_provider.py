"""Zakelijk spoor: directe asynchrone API-calls voor Google Gemini, Anthropic Claude en OpenAI via httpx."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
import os

import httpx

from backend.models import (
    AgentConfig,
    ProviderConfig,
    TimelineEntry,
    enforce_caveman_limits,
    format_timeline_for_llm,
)
from backend.providers.base import BaseLLMProvider, ProviderError


class DirectAPIProvider(BaseLLMProvider):
    """Directe REST API-provider (Gemini, Anthropic Claude, OpenAI) via `httpx`."""

    mode = "api"

    DEFAULT_MODELS = {
        "gemini": "gemini-3.5-flash-lite",
        "claude": "claude-sonnet-4-20250514",
        "openai": "gpt-4o-mini",
    }

    def __init__(self, config: ProviderConfig, timeout_seconds: float = 45.0) -> None:
        self.config = config
        self.vendor = (config.api_vendor or config.agent_id or "gemini").lower()
        self.model_name = config.model.strip() or self.DEFAULT_MODELS.get(self.vendor, "gpt-4o-mini")
        self.timeout_seconds = timeout_seconds

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        api_key, oauth_token = self._credentials()

        if not api_key and not oauth_token:
            raise ProviderError(
                f"Geen API-key of OAuth-token geconfigureerd voor {agent.display_name} (vendor: {self.vendor}). "
                "Vul een sleutel in via Instellingen of `.env`."
            )

        transcript = format_timeline_for_llm(timeline)
        user_prompt = (
            f"Gedeelde gesprekstijdlijn tot nu toe:\n{transcript}\n\n"
            f"Jij ({agent.display_name}) krijgt nu het woord. Reageer direct volgens de Caveman-regels."
        )

        if self.vendor == "gemini":
            raw = await self._call_gemini(system_prompt, user_prompt, api_key, oauth_token)
        elif self.vendor == "claude":
            raw = await self._call_anthropic(system_prompt, user_prompt, api_key, oauth_token)
        elif self.vendor == "openai":
            raw = await self._call_openai(system_prompt, user_prompt, api_key or oauth_token)
        else:
            raise ProviderError(f"Onbekende API-vendor: '{self.vendor}'.")

        return enforce_caveman_limits(raw, max_sentences=4)

    def _credentials(self) -> tuple[str, str]:
        api_key = self.config.api_key.strip()
        oauth_token = self.config.oauth_token.strip()
        # Een gratis AI Studio-key in `.env` werkt voor élk panellid dat vendor `gemini` gebruikt.
        if self.vendor == "gemini" and not api_key and not oauth_token:
            api_key = os.getenv("GEMINI_API_KEY", "").strip()
        return api_key, oauth_token

    def _gemini_generation_config(self) -> dict:
        # Gemini 3.x: denken zo laag mogelijk voor snelle gespreksbeurten.
        level = "minimal" if "lite" in self.model_name else "low"
        return {
            "temperature": 0.8,
            "maxOutputTokens": 400,
            "thinkingConfig": {"thinkingLevel": level},
        }

    async def stream(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> AsyncIterator[str]:
        """Echte streaming voor Gemini (SSE); andere vendors vallen terug op `generate()`."""
        if self.vendor != "gemini":
            yield await self.generate(agent, system_prompt, timeline)
            return

        api_key, oauth_token = self._credentials()
        if not api_key and not oauth_token:
            raise ProviderError(
                f"Geen GEMINI_API_KEY gevonden voor {agent.display_name}. "
                "Maak gratis een key aan op https://aistudio.google.com/apikey en zet hem in `.env`."
            )

        transcript = format_timeline_for_llm(timeline)
        user_prompt = (
            f"Shared conversation timeline so far:\n{transcript}\n\n"
            f"It is your turn ({agent.display_name}) to speak right now. "
            "Respond directly in character with 2 to 4 short spoken sentences and zero fluff."
        )
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:streamGenerateContent"
        )
        headers = {"Content-Type": "application/json"}
        params = {"alt": "sse"}
        if oauth_token and not api_key:
            headers["Authorization"] = f"Bearer {oauth_token}"
        else:
            params["key"] = api_key
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": self._gemini_generation_config(),
        }

        produced = False
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                async with client.stream("POST", url, headers=headers, params=params, json=body) as resp:
                    if resp.status_code >= 400:
                        snippet = (await resp.aread())[:260].decode("utf-8", errors="replace")
                        raise ProviderError(f"Gemini API fout ({resp.status_code}): {snippet}")
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        try:
                            data = json.loads(line[5:])
                        except ValueError:
                            continue
                        candidates = data.get("candidates") or [{}]
                        parts = (candidates[0].get("content") or {}).get("parts") or []
                        for part in parts:
                            text = part.get("text") if isinstance(part, dict) else None
                            if text and not part.get("thought"):
                                produced = True
                                yield text
        except httpx.HTTPError as exc:
            raise ProviderError(f"Netwerkfout richting Gemini API: {exc}") from exc

        if not produced:
            raise ProviderError("Gemini API gaf een leeg antwoord terug.")

    async def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        oauth_token: str,
    ) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent"
        )
        headers = {"Content-Type": "application/json"}
        params: dict[str, str] = {}
        if oauth_token and not api_key:
            headers["Authorization"] = f"Bearer {oauth_token}"
        else:
            params["key"] = api_key

        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": self._gemini_generation_config(),
        }

        data = await self._post_json(url, headers, body, params=params, label="Gemini API")
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Onverwacht antwoord van Gemini API: {data}") from exc

        if not text:
            raise ProviderError("Gemini API gaf een leeg antwoord terug.")
        return text

    async def _call_anthropic(
        self,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        oauth_token: str,
    ) -> str:
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if api_key:
            headers["x-api-key"] = api_key
        else:
            headers["Authorization"] = f"Bearer {oauth_token}"

        body = {
            "model": self.model_name,
            "max_tokens": 260,
            "temperature": 0.6,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }

        data = await self._post_json(url, headers, body, label="Anthropic API")
        try:
            blocks = data.get("content", [])
            text = " ".join(
                b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
            ).strip()
        except Exception as exc:
            raise ProviderError(f"Onverwacht antwoord van Anthropic API: {data}") from exc

        if not text:
            raise ProviderError("Anthropic API gaf een leeg antwoord terug.")
        return text

    async def _call_openai(
        self,
        system_prompt: str,
        user_prompt: str,
        token: str,
    ) -> str:
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }
        body = {
            "model": self.model_name,
            "temperature": 0.6,
            "max_tokens": 260,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        data = await self._post_json(url, headers, body, label="OpenAI API")
        try:
            text = (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Onverwacht antwoord van OpenAI API: {data}") from exc

        if not text:
            raise ProviderError("OpenAI API gaf een leeg antwoord terug.")
        return text

    async def _post_json(
        self,
        url: str,
        headers: dict[str, str],
        body: dict,
        params: dict[str, str] | None = None,
        label: str = "API",
    ) -> dict:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(url, headers=headers, json=body, params=params)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Netwerkfout richting {label}: {exc}") from exc

        if resp.status_code >= 400:
            snippet = resp.text[:260].strip()
            raise ProviderError(f"{label} fout ({resp.status_code}): {snippet}")

        try:
            return resp.json()
        except ValueError as exc:
            raise ProviderError(f"Ongeldige JSON van {label}.") from exc
