"""Centrale gespreksregisseur (PanelOrchestrator) voor Roundtable v2.

Beheert de gedeelde tijdlijn, dwingt strikte beurtverdeling af via een asyncio.Lock,
handhaaft de 'Caveman'-systeemprompt, coördineert de WebSocket TTS audio-lock
(`speech_done` + fallback-timeout) en koppelt optioneel aan een externe Colab GPU Avatar Worker.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import os
import random
import re
from typing import Any
import uuid

from backend.avatar_bridge import AvatarWorkerClient


CAVEMAN_SYSTEM_PROMPT = """JE BENT EEN PANELLID IN EEN GESTRUCTUREERD AI-DISCUSSIEPANEL.
VOLG DEZE 'CAVEMAN'-REGELS STRIKT:
1. GEEN begroetingen, GEEN bedankjes, GEEN beleefdheidsfranje ("Goede vraag", "Zeker!", "Interessant punt").
2. Start direct met je inhoudelijke kernpunt of tegenargument.
3. Maximaal 3 tot 4 korte, scherpe zinnen per beurt.
4. Lees de volledige gedeelde tijdlijn en reageer expliciet op de gespreksleider en op eerdere uitspraken van andere panelleden.
5. Vermijd opvulwoorden en herhaling. Wees concreet, direct en scherp.
6. Antwoord in het Nederlands (tenzij de gespreksleider expliciet om een andere taal vraagt).
""".strip()

CAVEMAN_RULES_SUMMARY = [
    "Geen begroetingen of beleefdheidsfranje",
    "Direct ter zake zonder opvulzinnen",
    "Maximaal 3–4 zinnen per beurt",
    "Reageert op de volledige gedeelde tijdlijn",
]


class TurnBusyError(RuntimeError):
    """Wordt geworpen wanneer een andere agent nog aan het woord is."""


@dataclass(slots=True)
class TimelineEntry:
    """Eén gestructureerde bijdrage in de gedeelde gesprekstijdlijn."""

    id: str
    speaker: str  # "user" | "gemini" | "claude"
    speaker_name: str
    role: str
    text: str
    timestamp: str
    time_display: str
    mode: str = "human"  # "human" | "mock" | "live"

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "speaker": self.speaker,
            "speaker_name": self.speaker_name,
            "role": self.role,
            "text": self.text,
            "timestamp": self.timestamp,
            "time_display": self.time_display,
            "mode": self.mode,
        }


@dataclass(frozen=True, slots=True)
class AgentConfig:
    """Configuratie en persona voor een AI-panellid."""

    agent_id: str
    display_name: str
    role: str
    persona_prompt: str
    accent: str


DEFAULT_AGENTS: dict[str, AgentConfig] = {
    "gemini": AgentConfig(
        agent_id="gemini",
        display_name="Gemini",
        role="Analytisch & Architectuur",
        persona_prompt=(
            "Focus op structuur, schaalbaarheid, feiten en concrete oplossingsrichtingen. "
            "Benoem snel waar de grootste winst of technische bottleneck zit."
        ),
        accent="#38bdf8",
    ),
    "claude": AgentConfig(
        agent_id="claude",
        display_name="Claude",
        role="Kritisch & Nuance",
        persona_prompt=(
            "Focus op blinde vlekken, randgevallen, afwegingen en risico's. "
            "Daag aannames van de gespreksleider of Gemini scherp uit met een concreet alternatief."
        ),
        accent="#fb923c",
    ),
}


def build_agent_system_prompt(agent: AgentConfig) -> str:
    """Combineert de strikte Caveman-regels met de specifieke rol van de agent."""
    return (
        f"{CAVEMAN_SYSTEM_PROMPT}\n\n"
        f"JOUW IDENTITEIT: {agent.display_name} ({agent.role}).\n"
        f"JOUW INVALSHOEK: {agent.persona_prompt}"
    )


def enforce_caveman_limits(text: str, max_sentences: int = 4) -> str:
    """Schoont veelvoorkomende beleefdheidsfranje op en begrenst op max. 4 zinnen."""
    cleaned = text.strip()
    fluff_prefixes = (
        r"^(hallo|hoi|hey|goedemorgen|goedemiddag|goedenavond)[!.,:\s-]+",
        r"^(goede vraag|interessant punt|zeker|natuurlijk|absoluut|bedankt voor je vraag)[!.,:\s-]+",
    )
    for pattern in fluff_prefixes:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()

    if cleaned:
        cleaned = cleaned[0].upper() + cleaned[1:]

    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    if len(sentences) > max_sentences:
        cleaned = " ".join(sentences[:max_sentences]).strip()
    return cleaned


class BaseLLMProvider(ABC):
    """Abstracte basis voor zowel simulatie- als echte LLM-providers."""

    mode: str = "mock"

    @abstractmethod
    def is_configured(self) -> bool:
        """Geeft aan of credentials/API-keys aanwezig zijn."""

    @abstractmethod
    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        """Genereert het volgende antwoord op basis van systeemprompt en tijdlijn."""


class MockLLMProvider(BaseLLMProvider):
    """Ingebouwde simulatiemodus die Caveman-regels en contextuele reacties simuleert."""

    mode = "mock"

    def __init__(self) -> None:
        self._turn_counters: dict[str, int] = {"gemini": 0, "claude": 0}

    def is_configured(self) -> bool:
        return True

    @staticmethod
    def _extract_topic(timeline: list[TimelineEntry]) -> str:
        user_entries = [entry for entry in timeline if entry.speaker == "user"]
        if not user_entries:
            return "dit onderwerp"

        raw = user_entries[-1].text.strip().rstrip("?!.")
        words = raw.split()
        if len(words) <= 9:
            return f"'{raw}'"
        return f"'{' '.join(words[:9])}...'"

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        await asyncio.sleep(random.uniform(0.85, 1.35))
        _ = system_prompt

        idx = self._turn_counters.get(agent.agent_id, 0)
        self._turn_counters[agent.agent_id] = idx + 1

        topic = self._extract_topic(timeline)
        last_entry = timeline[-1] if timeline else None
        other_agent_just_spoke = (
            last_entry is not None
            and last_entry.speaker not in ("user", agent.agent_id)
        )

        if agent.agent_id == "gemini":
            response = self._mock_gemini(topic, last_entry, other_agent_just_spoke, idx)
        else:
            response = self._mock_claude(topic, last_entry, other_agent_just_spoke, idx)

        return enforce_caveman_limits(response, max_sentences=4)

    @staticmethod
    def _mock_gemini(
        topic: str,
        last_entry: TimelineEntry | None,
        other_spoke: bool,
        idx: int,
    ) -> str:
        if not last_entry:
            return (
                "Geen stelling of context op tafel. "
                "Geef een concreet vraagstuk of keuzemoment, dan breek ik het direct af op haalbaarheid en impact. "
                "Zonder duidelijke randvoorwaarden blijft elk paneladvies ruis."
            )

        if other_spoke:
            variants = [
                (
                    f"Claude legt terecht druk op de risico's rond {topic}, maar vertraagt daarmee de kernbeslissing. "
                    "Splits het probleem op in een kleinste werkbare stap en meet binnen één week het resultaat. "
                    "Data uit een kleine test verslaat langdurige theorie."
                ),
                (
                    f"Het tegenpunt van Claude snijdt hout voor de lange termijn, niet voor versie één van {topic}. "
                    "Bouw eerst een strakke basis met duidelijke grenzen en automatiseer pas waar wrijving ontstaat. "
                    "Complexiteit vroeg toevoegen kost snelheid zonder gegarandeerde opbrengst."
                ),
                (
                    f"Claude focust op randgevallen rond {topic}, terwijl de echte bottleneck in de uitvoering zit. "
                    "Kies één meetbare KPI en schrap alles wat daar niet direct aan bijdraagt. "
                    "Als het fundament staat, los je de uitzonderingen gecontroleerd op."
                ),
            ]
            return variants[idx % len(variants)]

        variants = [
            (
                f"Voor {topic} draait de keuze om snelheid versus onderhoudbaarheid. "
                "Begin met een minimalistische kernarchitectuur zonder overbodige abstracties. "
                "Valideer de hoofdaanname met concrete gebruikersacties voordat je verder opschaalt."
            ),
            (
                f"De kern van {topic} is een prioriteringsprobleem, geen gebrek aan opties. "
                "Elimineer eerst alle eisen die niet direct waarde leveren in de eerste iteratie. "
                "Eén strak uitgewerkte stroom werkt beter dan drie halve functies."
            ),
            (
                f"Kijk bij {topic} eerst naar de zwaarste afhankelijkheid in de keten. "
                "Als die stabiel en meetbaar is, valt de rest relatief goedkoop op zijn plek. "
                "Leg de interfaces vast zodat onderdelen later zonder herschrijven te vervangen zijn."
            ),
        ]
        return variants[idx % len(variants)]

    @staticmethod
    def _mock_claude(
        topic: str,
        last_entry: TimelineEntry | None,
        other_spoke: bool,
        idx: int,
    ) -> str:
        if not last_entry:
            return (
                "Er ligt nog geen concreet onderwerp in de tijdlijn. "
                "Stuur eerst een stelling of dilemma in; daarna fileer ik de aannames en blinde vlekken. "
                "Korte context is genoeg."
            )

        if other_spoke:
            variants = [
                (
                    f"Gemini stuurt hard op snelheid bij {topic}, maar onderschat de kosten van vroege shortcuts. "
                    "Een slechte aanname in de basis betaal je later dubbel terug in herwerk en vertrouwen. "
                    "Definieer eerst wat absoluut niet mag falen, en versnel pas daarna."
                ),
                (
                    f"Eens met de focus van Gemini op eenvoud, maar oneens met het parkeren van randgevallen rond {topic}. "
                    "Juist de randgevallen bepalen of een oplossing in de praktijk standhoudt of vastloopt. "
                    "Zet één harde veiligheidsgrens neer voordat je live gaat."
                ),
                (
                    f"Gemini behandelt {topic} te veel als een puur technisch optimalisatieprobleem. "
                    "De echte faalkans zit meestal in verkeerde verwachtingen of onduidelijk eigenaarschap. "
                    "Maak expliciet wie beslist wanneer de data tegenstrijdig is."
                ),
            ]
            return variants[idx % len(variants)]

        variants = [
            (
                f"De grootste blinde vlek bij {topic} is de verborgen aanname dat de context stabiel blijft. "
                "Toets eerst welk scenario de aanpak direct breekt en bouw daar een simpele terugvaloptie voor. "
                "Robuustheid wint op termijn altijd van pure snelheid."
            ),
            (
                f"Voordat je kiest bij {topic}, moet de afruil scherp op tafel liggen: wat offer je bewust op? "
                "Zonder expliciet verliespunt krijg je vage compromissen die niemand echt helpen. "
                "Kies één harde randvoorwaarde en beoordeel elke optie alleen daarop."
            ),
            (
                f"Bij {topic} ligt het risico niet in het idee zelf, maar in de uitvoering onder druk. "
                "Houd het beslismodel transparant zodat fouten direct zichtbaar worden in plaats van weg te lekken. "
                "Kleine, omkeerbare stappen beperken de schade als een aanname niet klopt."
            ),
        ]
        return variants[idx % len(variants)]


class GeminiProvider(BaseLLMProvider):
    """Plug-in provider voor Google Gemini API / OAuth integratie."""

    mode = "live"

    def __init__(
        self,
        api_key: str | None = None,
        oauth_token: str | None = None,
        model: str | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")).strip()
        self.oauth_token = (
            oauth_token if oauth_token is not None else os.getenv("GEMINI_OAUTH_TOKEN", "")
        ).strip()
        self.model = (model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")).strip()

    def is_configured(self) -> bool:
        return bool(self.api_key or self.oauth_token)

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        try:
            from google import genai  # type: ignore[import-not-found]
            from google.genai import types  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Pakket 'google-genai' ontbreekt. Installeer het of gebruik de simulatiemodus."
            ) from exc

        transcript = _format_timeline_for_llm(timeline)
        prompt = (
            f"Gedeelde gesprekstijdlijn tot nu toe:\n{transcript}\n\n"
            f"Jij ({agent.display_name}) krijgt nu het woord. Reageer direct volgens de Caveman-regels."
        )

        def _call_sync() -> str:
            client = genai.Client(api_key=self.api_key or None)
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.6,
                    max_output_tokens=220,
                ),
            )
            return (response.text or "").strip()

        raw_text = await asyncio.to_thread(_call_sync)
        return enforce_caveman_limits(raw_text, max_sentences=4)


class ClaudeProvider(BaseLLMProvider):
    """Plug-in provider voor Anthropic Claude API / OAuth integratie."""

    mode = "live"

    def __init__(
        self,
        api_key: str | None = None,
        oauth_token: str | None = None,
        model: str | None = None,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else os.getenv("ANTHROPIC_API_KEY", "")
        ).strip()
        self.oauth_token = (
            oauth_token if oauth_token is not None else os.getenv("CLAUDE_OAUTH_TOKEN", "")
        ).strip()
        self.model = (model or os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")).strip()

    def is_configured(self) -> bool:
        return bool(self.api_key or self.oauth_token)

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        try:
            import anthropic  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Pakket 'anthropic' ontbreekt. Installeer het of gebruik de simulatiemodus."
            ) from exc

        transcript = _format_timeline_for_llm(timeline)
        user_content = (
            f"Gedeelde gesprekstijdlijn tot nu toe:\n{transcript}\n\n"
            f"Jij ({agent.display_name}) krijgt nu het woord. Reageer direct volgens de Caveman-regels."
        )

        def _call_sync() -> str:
            client = anthropic.Anthropic(
                api_key=self.api_key or None,
                auth_token=self.oauth_token or None,
            )
            message = client.messages.create(
                model=self.model,
                max_tokens=220,
                temperature=0.6,
                system=system_prompt,
                messages=[{"role": "user", "content": user_content}],
            )
            parts = [
                block.text for block in message.content if getattr(block, "type", "") == "text"
            ]
            return " ".join(parts).strip()

        raw_text = await asyncio.to_thread(_call_sync)
        return enforce_caveman_limits(raw_text, max_sentences=4)


def _format_timeline_for_llm(timeline: list[TimelineEntry]) -> str:
    if not timeline:
        return "(Nog geen berichten in de tijdlijn.)"
    return "\n".join(
        f"[{entry.time_display}] {entry.speaker_name}: {entry.text}"
        for entry in timeline
    )


EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class PanelOrchestrator:
    """Centrale gespreksregisseur voor Roundtable v2."""

    def __init__(self, speech_fallback_min: float = 6.0, speech_fallback_max: float = 28.0) -> None:
        self.timeline: list[TimelineEntry] = []
        self.agents: dict[str, AgentConfig] = dict(DEFAULT_AGENTS)
        self.active_speaker: str | None = None
        self.active_phase: str | None = None  # "thinking" | "speaking" | None
        self._turn_lock = asyncio.Lock()
        self._mock_provider = MockLLMProvider()
        self._live_providers: dict[str, GeminiProvider | ClaudeProvider] = {
            "gemini": GeminiProvider(),
            "claude": ClaudeProvider(),
        }
        self.providers: dict[str, BaseLLMProvider] = self._resolve_providers()
        self.avatar_bridge = AvatarWorkerClient()

        # Audio-lock status voor TTS synchronisatie tussen backend en frontend
        self._speech_done_event = asyncio.Event()
        self._pending_speech_turn_id: str | None = None
        self._speech_fallback_min = speech_fallback_min
        self._speech_fallback_max = speech_fallback_max

    def _resolve_providers(self) -> dict[str, BaseLLMProvider]:
        resolved: dict[str, BaseLLMProvider] = {}
        for agent_id, live_provider in self._live_providers.items():
            resolved[agent_id] = (
                live_provider if live_provider.is_configured() else self._mock_provider
            )
        return resolved

    @property
    def is_busy(self) -> bool:
        return self._turn_lock.locked()

    def get_panel_mode(self) -> str:
        modes = {provider.mode for provider in self.providers.values()}
        if modes == {"live"}:
            return "live"
        if modes == {"mock"}:
            return "mock"
        return "hybrid"

    def get_settings(self) -> dict[str, Any]:
        """Retourneert huidige runtime-instellingen (zonder ruwe geheimen)."""
        gemini_live = self._live_providers["gemini"]
        claude_live = self._live_providers["claude"]
        return {
            "avatar_worker_url": self.avatar_bridge.url,
            "avatar_mode": self.avatar_bridge.mode,
            "panel_mode": self.get_panel_mode(),
            "gemini_configured": gemini_live.is_configured(),
            "gemini_model": gemini_live.model,
            "claude_configured": claude_live.is_configured(),
            "claude_model": claude_live.model,
        }

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Werkt AVATAR_WORKER_URL en/of runtime API/OAuth-credentials in-memory bij."""
        if "avatar_worker_url" in updates:
            self.avatar_bridge.set_url(str(updates.get("avatar_worker_url") or ""))

        gemini = self._live_providers["gemini"]
        if "gemini_api_key" in updates and updates["gemini_api_key"] is not None:
            gemini.api_key = str(updates["gemini_api_key"]).strip()
        if "gemini_oauth_token" in updates and updates["gemini_oauth_token"] is not None:
            gemini.oauth_token = str(updates["gemini_oauth_token"]).strip()
        if "gemini_model" in updates and str(updates["gemini_model"] or "").strip():
            gemini.model = str(updates["gemini_model"]).strip()

        claude = self._live_providers["claude"]
        if "anthropic_api_key" in updates and updates["anthropic_api_key"] is not None:
            claude.api_key = str(updates["anthropic_api_key"]).strip()
        if "claude_oauth_token" in updates and updates["claude_oauth_token"] is not None:
            claude.oauth_token = str(updates["claude_oauth_token"]).strip()
        if "claude_model" in updates and str(updates["claude_model"] or "").strip():
            claude.model = str(updates["claude_model"]).strip()

        self.providers = self._resolve_providers()
        return self.get_settings()

    def get_state(self) -> dict[str, Any]:
        """Levert de volledige actuele panelstatus voor nieuwe of herverbindende clients."""
        participants = [
            {
                "id": "user",
                "name": "Jij",
                "role": "Gespreksleider",
                "accent": "#818cf8",
                "mode": "human",
            }
        ]
        for agent_id, cfg in self.agents.items():
            participants.append(
                {
                    "id": cfg.agent_id,
                    "name": cfg.display_name,
                    "role": cfg.role,
                    "accent": cfg.accent,
                    "mode": self.providers[agent_id].mode,
                }
            )

        return {
            "type": "state_sync",
            "timeline": [entry.to_dict() for entry in self.timeline],
            "active_speaker": self.active_speaker,
            "active_phase": self.active_phase,
            "is_busy": self.is_busy,
            "panel_mode": self.get_panel_mode(),
            "avatar_mode": self.avatar_bridge.mode,
            "avatar_worker_url": self.avatar_bridge.url,
            "participants": participants,
            "caveman_rules": CAVEMAN_RULES_SUMMARY,
            "settings": self.get_settings(),
        }

    def _create_entry(
        self,
        speaker: str,
        speaker_name: str,
        role: str,
        text: str,
        mode: str,
    ) -> TimelineEntry:
        now = datetime.now(timezone.utc).astimezone()
        return TimelineEntry(
            id=uuid.uuid4().hex[:10],
            speaker=speaker,
            speaker_name=speaker_name,
            role=role,
            text=text,
            timestamp=now.isoformat(timespec="seconds"),
            time_display=now.strftime("%H:%M:%S"),
            mode=mode,
        )

    def add_user_message(self, text: str) -> TimelineEntry:
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Bericht mag niet leeg zijn.")

        entry = self._create_entry(
            speaker="user",
            speaker_name="Jij",
            role="Gespreksleider",
            text=cleaned,
            mode="human",
        )
        self.timeline.append(entry)
        return entry

    def confirm_speech_done(self, turn_id: str | None = None) -> bool:
        """Ontgrendelt de audio-lock zodra de frontend klaar is met uitspreken (TTS)."""
        if self._pending_speech_turn_id is None:
            return False
        if turn_id is not None and turn_id != self._pending_speech_turn_id:
            return False
        self._speech_done_event.set()
        return True

    def cancel_active_speech(self) -> None:
        """Verbreekt een actieve TTS-wachtstatus (bijv. bij ophangen/reset of disconnect)."""
        self._pending_speech_turn_id = None
        self._speech_done_event.set()

    def _estimate_speech_timeout(self, text: str) -> float:
        # Gemiddelde Nederlandse TTS-snelheid (~13–15 tekens/sec) + veilige marge voor fallback
        estimated = len(text) * 0.085 + 4.5
        return max(self._speech_fallback_min, min(self._speech_fallback_max, estimated))

    async def run_agent_turn(
        self,
        agent_id: str,
        emit: EventCallback,
        wait_for_speech: bool = True,
    ) -> TimelineEntry:
        """Geeft exclusief het woord aan één specifieke agent."""
        if agent_id not in self.agents:
            raise ValueError(f"Onbekende agent: {agent_id}")

        if self._turn_lock.locked():
            raise TurnBusyError("Er is al een panellid aan het woord. Wacht tot deze beurt klaar is.")

        async with self._turn_lock:
            try:
                return await self._execute_single_turn(
                    agent_id,
                    emit,
                    wait_for_speech=wait_for_speech,
                )
            finally:
                self._pending_speech_turn_id = None
                self.active_speaker = None
                self.active_phase = None
                await emit(
                    {
                        "type": "speaker_state",
                        "speaker": None,
                        "phase": None,
                        "is_busy": False,
                    }
                )

    async def run_round(
        self,
        emit: EventCallback,
        order: list[str] | None = None,
        wait_for_speech: bool = True,
    ) -> list[TimelineEntry]:
        """Voert een volledige ronde uit waarin agents strikt na elkaar spreken.

        Met audio-lock wacht de orchestrator na elke spreker tot de frontend `speech_done`
        bevestigt (of de fallback-timeout afloopt) voordat de volgende spreker begint.
        """
        turn_order = order or ["gemini", "claude"]
        for agent_id in turn_order:
            if agent_id not in self.agents:
                raise ValueError(f"Onbekende agent in ronde: {agent_id}")

        if self._turn_lock.locked():
            raise TurnBusyError("Er loopt al een beurt of ronde. Wacht tot deze is afgerond.")

        entries: list[TimelineEntry] = []
        async with self._turn_lock:
            try:
                for index, agent_id in enumerate(turn_order):
                    entry = await self._execute_single_turn(
                        agent_id,
                        emit,
                        wait_for_speech=wait_for_speech,
                    )
                    entries.append(entry)
                    if index < len(turn_order) - 1:
                        self.active_speaker = None
                        self.active_phase = None
                        await emit(
                            {
                                "type": "speaker_state",
                                "speaker": None,
                                "phase": None,
                                "is_busy": True,
                            }
                        )
                        await asyncio.sleep(0.35)
                return entries
            finally:
                self._pending_speech_turn_id = None
                self.active_speaker = None
                self.active_phase = None
                await emit(
                    {
                        "type": "speaker_state",
                        "speaker": None,
                        "phase": None,
                        "is_busy": False,
                    }
                )

    async def _execute_single_turn(
        self,
        agent_id: str,
        emit: EventCallback,
        wait_for_speech: bool = True,
    ) -> TimelineEntry:
        agent = self.agents[agent_id]
        provider = self.providers[agent_id]
        system_prompt = build_agent_system_prompt(agent)
        turn_id = uuid.uuid4().hex[:10]

        self.active_speaker = agent_id
        self.active_phase = "thinking"
        await emit(
            {
                "type": "speaker_state",
                "speaker": agent_id,
                "speaker_name": agent.display_name,
                "phase": "thinking",
                "turn_id": turn_id,
                "is_busy": True,
            }
        )

        timeline_snapshot = list(self.timeline)
        used_mode = provider.mode

        try:
            response_text = await provider.generate(agent, system_prompt, timeline_snapshot)
        except Exception as exc:
            if provider is not self._mock_provider:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"{agent.display_name} live-call faalde ({exc}); teruggevallen op simulatie.",
                    }
                )
                response_text = await self._mock_provider.generate(
                    agent, system_prompt, timeline_snapshot
                )
                used_mode = "mock"
            else:
                raise

        avatar_media: dict[str, Any] | None = None
        if self.avatar_bridge.is_configured():
            try:
                avatar_media = await self.avatar_bridge.render_avatar(
                    speaker=agent.agent_id,
                    text=response_text,
                    turn_id=turn_id,
                )
            except Exception as exc:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"Colab avatar-worker niet bereikbaar ({exc}); lokale avatar gebruikt.",
                    }
                )

        entry = self._create_entry(
            speaker=agent.agent_id,
            speaker_name=agent.display_name,
            role=agent.role,
            text=response_text,
            mode=used_mode,
        )
        self.timeline.append(entry)

        if wait_for_speech:
            self._pending_speech_turn_id = turn_id
            self._speech_done_event.clear()

        self.active_phase = "speaking"
        await emit(
            {
                "type": "speaker_state",
                "speaker": agent_id,
                "speaker_name": agent.display_name,
                "phase": "speaking",
                "turn_id": turn_id,
                "is_busy": True,
            }
        )
        await emit(
            {
                "type": "message",
                "entry": entry.to_dict(),
                "turn_id": turn_id,
                "await_speech": wait_for_speech,
                "avatar_media": avatar_media,
            }
        )

        if wait_for_speech:
            fallback_timeout = self._estimate_speech_timeout(response_text)
            try:
                await asyncio.wait_for(self._speech_done_event.wait(), timeout=fallback_timeout)
            except asyncio.TimeoutError:
                # Fallback voor muted browser of weggevallen client-bevestiging
                pass
            finally:
                self._pending_speech_turn_id = None

        return entry

    def reset(self, force: bool = False) -> None:
        """Wist de gedeelde gesprekstijdlijn."""
        if self._turn_lock.locked() and not force:
            raise TurnBusyError("Kan het gesprek niet resetten terwijl een agent spreekt.")
        self.cancel_active_speech()
        self.timeline.clear()
        self.active_speaker = None
        self.active_phase = None
