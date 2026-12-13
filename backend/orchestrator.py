"""Centrale gespreksregisseur (PanelOrchestrator) voor Roundtable v3.

Beheert de gedeelde tijdlijn, dwingt strikte beurtverdeling + WebSocket TTS audio-lock af,
ondersteunt de Dual-Track Provider-laag (`mock`, `cli`, `api`, `openai_compatible`),
en persisteert instellingen lokaal in `config.local.json` en `.env`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any
import uuid

from backend.avatar_bridge import AvatarWorkerClient
from backend.models import (
    CAVEMAN_RULES_SUMMARY,
    AgentConfig,
    ProviderConfig,
    TimelineEntry,
    build_agent_system_prompt,
    default_agents,
)
from backend.providers.base import BaseLLMProvider
from backend.providers.mock_provider import MockLLMProvider
from backend.providers.registry import (
    ENV_KEY_MAP,
    LocalConfigStore,
    build_provider,
    detect_environment_status,
)
from backend.tts import DEFAULT_VOICES, NeuralTTSService, normalize_edge_rate


class TurnBusyError(RuntimeError):
    """Wordt geworpen wanneer een andere agent nog aan het woord is."""


EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class PanelOrchestrator:
    """Centrale gespreksregisseur voor Roundtable v3."""

    def __init__(self, speech_fallback_min: float = 6.0, speech_fallback_max: float = 32.0) -> None:
        self.timeline: list[TimelineEntry] = []
        self.agents: dict[str, AgentConfig] = default_agents()
        self.config_store = LocalConfigStore()

        loaded = self.config_store.load()
        self.provider_configs: dict[str, ProviderConfig] = loaded["providers"]
        self.avatar_bridge = AvatarWorkerClient(worker_url=loaded["avatar_worker_url"])
        self.tts_settings: dict[str, Any] = loaded["tts"]
        self._sync_tts_voice_defaults()

        self._mock_provider = MockLLMProvider(language=self.tts_settings["language"])
        self.providers: dict[str, BaseLLMProvider] = {}
        self._rebuild_all_providers()

        self.active_speaker: str | None = None
        self.active_phase: str | None = None  # "thinking" | "speaking" | None
        self._turn_lock = asyncio.Lock()

        # Audio-lock voor TTS synchronisatie tussen backend en frontend
        self._speech_done_event = asyncio.Event()
        self._pending_speech_turn_id: str | None = None
        self._speech_fallback_min = speech_fallback_min
        self._speech_fallback_max = speech_fallback_max

    def _sync_tts_voice_defaults(self) -> None:
        lang = "en" if self.tts_settings.get("language") == "en" else "nl"
        self.tts_settings["language"] = lang
        self.tts_settings["rate"] = normalize_edge_rate(self.tts_settings.get("rate", "+5%"))
        voices = dict(DEFAULT_VOICES[lang])
        saved_voices = self.tts_settings.get("voices")
        if isinstance(saved_voices, dict):
            for agent_id, voice_id in saved_voices.items():
                if isinstance(voice_id, str) and voice_id.strip():
                    voices[agent_id] = voice_id.strip()
        self.tts_settings["voices"] = voices

    def _rebuild_all_providers(self) -> None:
        self._mock_provider.language = self.tts_settings.get("language", "nl")
        self.providers = {}
        for agent_id, cfg in self.provider_configs.items():
            # Synchroniseer agent-metadata (zoals aangepaste naam/enabled voor 3e deelnemer)
            if agent_id in self.agents:
                self.agents[agent_id].enabled = cfg.enabled
                if cfg.display_name:
                    self.agents[agent_id].display_name = cfg.display_name
                if cfg.role:
                    self.agents[agent_id].role = cfg.role
            self.providers[agent_id] = build_provider(cfg, self._mock_provider)

    @property
    def is_busy(self) -> bool:
        return self._turn_lock.locked()

    def get_enabled_agent_ids(self) -> list[str]:
        return [agent_id for agent_id, cfg in self.agents.items() if cfg.enabled]

    def get_panel_mode(self) -> str:
        active_modes = {
            self.provider_configs[agent_id].mode
            for agent_id in self.get_enabled_agent_ids()
        }
        if not active_modes or active_modes == {"mock"}:
            return "mock"
        if "mock" not in active_modes:
            if len(active_modes) == 1:
                return next(iter(active_modes))
            return "live"
        return "hybrid"

    async def get_providers_status(self) -> dict[str, Any]:
        return await detect_environment_status(self.provider_configs)

    def get_settings(self) -> dict[str, Any]:
        """Retourneert de volledige runtime-instellingen zonder ruwe API-keys."""
        return {
            "avatar_worker_url": self.avatar_bridge.url,
            "avatar_mode": self.avatar_bridge.mode,
            "panel_mode": self.get_panel_mode(),
            "tts": {
                "language": self.tts_settings["language"],
                "rate": self.tts_settings["rate"],
                "voices": dict(self.tts_settings["voices"]),
                "catalog": NeuralTTSService.get_catalog(),
            },
            "providers": {
                agent_id: cfg.to_public_dict()
                for agent_id, cfg in self.provider_configs.items()
            },
            # Compat-velden voor v2 klanten
            "gemini_configured": self.provider_configs["gemini"].mode != "mock",
            "claude_configured": self.provider_configs["claude"].mode != "mock",
        }

    def update_settings(self, updates: dict[str, Any], persist: bool = True) -> dict[str, Any]:
        """Werkt providers, TTS en Colab Avatar Worker URL bij en slaat op in `.env` + `config.local.json`."""
        secrets_to_persist: dict[str, str] = {}

        if "avatar_worker_url" in updates and updates["avatar_worker_url"] is not None:
            self.avatar_bridge.set_url(str(updates["avatar_worker_url"]))

        # TTS instellingen
        tts_updates = updates.get("tts")
        if isinstance(tts_updates, dict):
            prev_lang = self.tts_settings["language"]
            new_lang = tts_updates.get("language")
            if new_lang in ("nl", "en"):
                self.tts_settings["language"] = new_lang
                if new_lang != prev_lang and not tts_updates.get("voices"):
                    # Reset stemmen naar passende defaults voor de nieuw gekozen taal
                    self.tts_settings["voices"] = dict(DEFAULT_VOICES[new_lang])
            if "rate" in tts_updates and tts_updates["rate"] is not None:
                self.tts_settings["rate"] = normalize_edge_rate(tts_updates["rate"])
            if isinstance(tts_updates.get("voices"), dict):
                for agent_id, voice_id in tts_updates["voices"].items():
                    if isinstance(voice_id, str) and voice_id.strip():
                        self.tts_settings["voices"][agent_id] = voice_id.strip()
            self._sync_tts_voice_defaults()

        # Gestructureerde v3 provider-updates per deelnemer
        providers_updates = updates.get("providers")
        if isinstance(providers_updates, dict):
            for agent_id, p_upd in providers_updates.items():
                if agent_id not in self.provider_configs or not isinstance(p_upd, dict):
                    continue
                cfg = self.provider_configs[agent_id]
                if p_upd.get("mode") in ("mock", "cli", "api", "openai_compatible"):
                    cfg.mode = p_upd["mode"]
                if p_upd.get("api_vendor") in ("gemini", "claude", "openai"):
                    cfg.api_vendor = p_upd["api_vendor"]
                if "model" in p_upd and p_upd["model"] is not None:
                    cfg.model = str(p_upd["model"]).strip()
                if "base_url" in p_upd and p_upd["base_url"] is not None:
                    cfg.base_url = str(p_upd["base_url"]).strip()
                if "cli_binary" in p_upd and p_upd["cli_binary"] is not None:
                    cfg.cli_binary = str(p_upd["cli_binary"]).strip()
                if "enabled" in p_upd and isinstance(p_upd["enabled"], bool) and agent_id == "custom":
                    cfg.enabled = p_upd["enabled"]
                if "display_name" in p_upd and str(p_upd["display_name"] or "").strip():
                    cfg.display_name = str(p_upd["display_name"]).strip()
                if "role" in p_upd and str(p_upd["role"] or "").strip():
                    cfg.role = str(p_upd["role"]).strip()

                api_key_val = str(p_upd.get("api_key") or "").strip()
                if api_key_val:
                    cfg.api_key = api_key_val
                    env_primary = ENV_KEY_MAP.get(agent_id, ("CUSTOM_API_KEY", ""))[0]
                    if agent_id == "custom" and cfg.mode == "openai_compatible":
                        env_primary = "CUSTOM_API_KEY"
                    secrets_to_persist[env_primary] = api_key_val

                oauth_val = str(p_upd.get("oauth_token") or "").strip()
                if oauth_val:
                    cfg.oauth_token = oauth_val
                    env_oauth = ENV_KEY_MAP.get(agent_id, ("", ""))[1]
                    if env_oauth:
                        secrets_to_persist[env_oauth] = oauth_val

        # Backward-compat platte v2 velden
        if updates.get("gemini_api_key"):
            val = str(updates["gemini_api_key"]).strip()
            self.provider_configs["gemini"].api_key = val
            secrets_to_persist["GEMINI_API_KEY"] = val
        if updates.get("gemini_oauth_token"):
            val = str(updates["gemini_oauth_token"]).strip()
            self.provider_configs["gemini"].oauth_token = val
            secrets_to_persist["GEMINI_OAUTH_TOKEN"] = val
        if updates.get("anthropic_api_key"):
            val = str(updates["anthropic_api_key"]).strip()
            self.provider_configs["claude"].api_key = val
            secrets_to_persist["ANTHROPIC_API_KEY"] = val
        if updates.get("claude_oauth_token"):
            val = str(updates["claude_oauth_token"]).strip()
            self.provider_configs["claude"].oauth_token = val
            secrets_to_persist["CLAUDE_OAUTH_TOKEN"] = val

        self._rebuild_all_providers()

        if persist:
            self.config_store.save(
                providers=self.provider_configs,
                avatar_worker_url=self.avatar_bridge.url,
                tts_settings=self.tts_settings,
                secrets_to_persist=secrets_to_persist or None,
            )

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
                "model": "",
                "enabled": True,
            }
        ]
        for agent_id, cfg in self.agents.items():
            pcfg = self.provider_configs[agent_id]
            participants.append(
                {
                    "id": cfg.agent_id,
                    "name": cfg.display_name,
                    "role": cfg.role,
                    "accent": cfg.accent,
                    "mode": pcfg.mode,
                    "model": pcfg.model,
                    "enabled": cfg.enabled,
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
        model: str = "",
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
            model=model,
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
        self._pending_speech_turn_id = None
        self._speech_done_event.set()

    def _estimate_speech_timeout(self, text: str) -> float:
        estimated = len(text) * 0.09 + 5.0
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
        if not self.agents[agent_id].enabled:
            raise ValueError(f"Deelnemer '{self.agents[agent_id].display_name}' is uitgeschakeld in Instellingen.")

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
        """Voert een volledige ronde uit waarin alle actieve agents strikt na elkaar spreken."""
        turn_order = order or self.get_enabled_agent_ids()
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
        language = self.tts_settings.get("language", "nl")
        system_prompt = build_agent_system_prompt(agent, language=language)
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
        used_model = provider.model_name

        try:
            response_text = await provider.generate(agent, system_prompt, timeline_snapshot)
        except Exception as exc:
            if provider is not self._mock_provider:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"{agent.display_name} ({provider.mode}) faalde: {exc} — teruggevallen op simulatiemodus.",
                    }
                )
                response_text = await self._mock_provider.generate(
                    agent, system_prompt, timeline_snapshot
                )
                used_mode = "mock"
                used_model = self._mock_provider.model_name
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
            model=used_model,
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
                pass
            finally:
                self._pending_speech_turn_id = None

        return entry

    def reset(self, force: bool = False) -> None:
        if self._turn_lock.locked() and not force:
            raise TurnBusyError("Kan het gesprek niet resetten terwijl een agent spreekt.")
        self.cancel_active_speech()
        self.timeline.clear()
        self.active_speaker = None
        self.active_phase = None
