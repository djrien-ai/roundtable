"""Universeel spoor: OpenAI-compatible provider voor Ollama, Grok, DeepSeek, Azure OpenAI, LM Studio e.d."""

from __future__ import annotations

import httpx

from backend.models import (
    AgentConfig,
    ProviderConfig,
    TimelineEntry,
    enforce_caveman_limits,
    format_timeline_for_llm,
)
from backend.providers.base import BaseLLMProvider, ProviderError


class OpenAICompatibleProvider(BaseLLMProvider):
    """Universele OpenAI Chat Completions provider met custom Base URL + modelnaam + optionele key."""

    mode = "openai_compatible"

    def __init__(self, config: ProviderConfig, timeout_seconds: float = 60.0) -> None:
        self.config = config
        self.base_url = (config.base_url or "").strip().rstrip("/")
        self.model_name = (config.model or "").strip() or "llama3.2"
        self.timeout_seconds = timeout_seconds

    def _resolve_endpoint(self) -> str:
        if not self.base_url:
            raise ProviderError(
                "Geen Base URL opgegeven voor de OpenAI-compatible provider "
                "(bijv. http://localhost:11434/v1 voor Ollama of https://api.deepseek.com/v1)."
            )

        if self.base_url.endswith("/chat/completions") or "chat/completions?" in self.base_url:
            return self.base_url
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        endpoint = self._resolve_endpoint()
        transcript = format_timeline_for_llm(timeline)
        user_prompt = (
            f"Gedeelde gesprekstijdlijn tot nu toe:\n{transcript}\n\n"
            f"Jij ({agent.display_name}) krijgt nu het woord. Reageer direct volgens de Caveman-regels."
        )

        headers: dict[str, str] = {"Content-Type": "application/json"}
        headers.update(self.config.extra_headers)

        token = (self.config.api_key or self.config.oauth_token or "").strip()
        if token:
            if "openai.azure.com" in endpoint.lower():
                headers["api-key"] = token
            else:
                headers["Authorization"] = f"Bearer {token}"

        body = {
            "model": self.model_name,
            "temperature": 0.6,
            "max_tokens": 260,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(endpoint, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Kon OpenAI-compatible endpoint ({endpoint}) niet bereiken: {exc}"
            ) from exc

        if resp.status_code >= 400:
            snippet = resp.text[:260].strip()
            raise ProviderError(
                f"OpenAI-compatible fout ({resp.status_code}) van {endpoint}: {snippet}"
            )

        try:
            data = resp.json()
            text = (data["choices"][0]["message"]["content"] or "").strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Onverwacht antwoord van {endpoint}.") from exc

        if not text:
            raise ProviderError(f"Leeg antwoord ontvangen van {self.model_name} ({endpoint}).")

        return enforce_caveman_limits(text, max_sentences=4)
