"""Abstracte basis en uitzonderingen voor alle Roundtable LLM-providers."""

from __future__ import annotations

from abc import ABC, abstractmethod

from backend.models import AgentConfig, TimelineEntry


class ProviderError(RuntimeError):
    """Algemene fout bij het aanroepen van een LLM-provider."""


class CLIProviderError(ProviderError):
    """Specifieke fout wanneer een lokale CLI-tool ontbreekt of niet is ingelogd."""


class BaseLLMProvider(ABC):
    """Abstracte interface voor mock-, CLI-, directe API- en OpenAI-compatible providers."""

    mode: str = "mock"
    model_name: str = ""

    @abstractmethod
    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        """Genereert een Caveman-antwoord op basis van systeemprompt en gedeelde tijdlijn."""
