"""Centrale gespreksregisseur (PanelOrchestrator) voor Roundtable v4.

Ondersteunt:
- Dual-Track LLM providers (`mock`, `cli`, `api`, `openai_compatible`)
- Naamherkenning in gebruikersberichten (genoemde deelnemer krijgt als eerste het woord)
- Strikte audio/animatie-sync fasen: `thinking` -> `preparing` -> frontend `playing` -> `speech_done`
- Piste 1 (Colab MuseTalk GPU MP4 met ingebouwde `edge-tts` audio) & Piste 2 (lokaal portret + audio-visualizer)
- Directe Barge-in (`interrupt`) zonder het gespreksverloop te wissen
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
import re
import time
from typing import Any
import uuid

from backend.avatar_bridge import AvatarWorkerClient, save_local_audio
from backend.models import (
    CAVEMAN_RULES_SUMMARY,
    GTA_VI_RULES_SUMMARY,
    SCENARIO_GTA_VI,
    SCENARIO_STANDARD,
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

BASE_DIR = Path(__file__).resolve().parent.parent
AVATARS_DIR = BASE_DIR / "frontend" / "assets" / "avatars"


class TurnBusyError(RuntimeError):
    """Wordt geworpen wanneer een andere agent nog aan het woord is."""


EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class PanelOrchestrator:
    """Centrale gespreksregisseur voor Roundtable v4."""

    def __init__(
        self,
        tts_service: NeuralTTSService | None = None,
        speech_fallback_min: float = 8.0,
        speech_fallback_max: float = 42.0,
    ) -> None:
        self.timeline: list[TimelineEntry] = []
        self.agents: dict[str, AgentConfig] = default_agents()
        self.config_store = LocalConfigStore()
        self.tts_service = tts_service or NeuralTTSService()

        loaded = self.config_store.load()
        self.provider_configs: dict[str, ProviderConfig] = loaded["providers"]
        self.avatar_bridge = AvatarWorkerClient(worker_url=loaded["avatar_worker_url"])
        self.scenario: str = loaded.get("scenario", SCENARIO_GTA_VI)
        self.tts_settings: dict[str, Any] = loaded["tts"]
        self._sync_tts_voice_defaults()

        self._mock_provider = MockLLMProvider(
            language=self.tts_settings["language"],
            scenario=self.scenario,
        )
        self.providers: dict[str, BaseLLMProvider] = {}
        self._rebuild_all_providers()

        self.active_speaker: str | None = None
        self.active_phase: str | None = None  # "thinking" | "preparing" | "speaking" | None
        self._turn_lock = asyncio.Lock()

        # Audio-lock voor TTS/video synchronisatie tussen backend en frontend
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
        self._mock_provider.scenario = self.scenario
        self.providers = {}
        for agent_id, cfg in self.provider_configs.items():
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

    def resolve_round_order(self, text: str | None = None) -> list[str]:
        """Bepaalt de spreekvolgorde voor een ronde met slimme naamherkenning.

        Als de gebruiker expliciet de naam van een deelnemer noemt (bijv. "Claude, ..."
        of "Gemini, ..."), krijgt die deelnemer als eerste het woord in de ronde.
        """
        enabled = self.get_enabled_agent_ids()
        if not enabled:
            return []

        source_text = text
        if source_text is None:
            user_entries = [e for e in self.timeline if e.speaker == "user"]
            source_text = user_entries[-1].text if user_entries else ""

        if not source_text:
            return enabled

        lowered = source_text.lower()
        matches: list[tuple[int, str]] = []

        for agent_id in enabled:
            cfg = self.agents[agent_id]
            candidates = {agent_id.lower()}
            if agent_id == "gemini":
                candidates.update({"jason", "jase"})
            elif agent_id == "claude":
                candidates.update({"lucia", "luce"})
            # Voeg losse naamdelen toe (bijv. "ChatGPT / Custom" -> "chatgpt", "custom")
            for part in re.split(r"[\s/·,-]+", cfg.display_name.lower()):
                cleaned = part.strip()
                if len(cleaned) >= 3:
                    candidates.add(cleaned)

            earliest: int | None = None
            for token in candidates:
                m = re.search(rf"\b{re.escape(token)}\b", lowered)
                if m and (earliest is None or m.start() < earliest):
                    earliest = m.start()

            if earliest is not None:
                matches.append((earliest, agent_id))

        if not matches:
            return enabled

        matches.sort(key=lambda item: item[0])
        prioritized = [agent_id for _, agent_id in matches]
        remaining = [agent_id for agent_id in enabled if agent_id not in prioritized]
        return prioritized + remaining

    def get_avatar_assets(self) -> dict[str, dict[str, Any]]:
        """Geeft cache-busted portret-URL's voor alle AI-deelnemers uit `frontend/assets/avatars/`."""
        AVATARS_DIR.mkdir(parents=True, exist_ok=True)
        assets: dict[str, dict[str, Any]] = {}
        for agent_id in self.agents:
            jpg_path = AVATARS_DIR / f"{agent_id}.jpg"
            exists = jpg_path.exists()
            version = int(jpg_path.stat().st_mtime) if exists else 0
            assets[agent_id] = {
                "url": f"/static/assets/avatars/{agent_id}.jpg?v={version}" if exists else "",
                "exists": exists,
                "size_bytes": jpg_path.stat().st_size if exists else 0,
            }
        return assets

    def _read_portrait_base64(self, agent_id: str) -> str | None:
        jpg_path = AVATARS_DIR / f"{agent_id}.jpg"
        if not jpg_path.exists():
            return None
        try:
            return base64.b64encode(jpg_path.read_bytes()).decode("ascii")
        except OSError:
            return None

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

    def get_effective_agent_meta(self, agent_id: str) -> dict[str, str]:
        cfg = self.agents[agent_id]
        if self.scenario == SCENARIO_GTA_VI:
            if agent_id == "gemini":
                return {
                    "name": "Jason",
                    "badge": "AI · Jason (GTA VI)",
                    "role": "Vice City · Partner in Crime",
                }
            if agent_id == "claude":
                return {
                    "name": "Lucia",
                    "badge": "AI · Lucia (GTA VI)",
                    "role": "Vice City · Mastermind",
                }
            short = cfg.display_name.split("/")[0].strip()
            return {
                "name": cfg.display_name,
                "badge": f"AI · {short} (GTA VI)",
                "role": "Vice City · Crew Fixer",
            }
        short = cfg.display_name.split("/")[0].strip()
        return {
            "name": cfg.display_name,
            "badge": f"AI · {short}",
            "role": cfg.role,
        }

    def get_settings(self) -> dict[str, Any]:
        return {
            "avatar_worker_url": self.avatar_bridge.url,
            "avatar_mode": self.avatar_bridge.mode,
            "scenario": self.scenario,
            "panel_mode": self.get_panel_mode(),
            "avatars": self.get_avatar_assets(),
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
            "gemini_configured": self.provider_configs["gemini"].mode != "mock",
            "claude_configured": self.provider_configs["claude"].mode != "mock",
        }

    def update_settings(self, updates: dict[str, Any], persist: bool = True) -> dict[str, Any]:
        secrets_to_persist: dict[str, str] = {}

        if "avatar_worker_url" in updates and updates["avatar_worker_url"] is not None:
            self.avatar_bridge.set_url(str(updates["avatar_worker_url"]))

        if updates.get("scenario") in (SCENARIO_STANDARD, SCENARIO_GTA_VI):
            self.scenario = str(updates["scenario"])

        tts_updates = updates.get("tts")
        if isinstance(tts_updates, dict):
            prev_lang = self.tts_settings["language"]
            new_lang = tts_updates.get("language")
            if new_lang in ("nl", "en"):
                self.tts_settings["language"] = new_lang
                if new_lang != prev_lang and not tts_updates.get("voices"):
                    self.tts_settings["voices"] = dict(DEFAULT_VOICES[new_lang])
            if "rate" in tts_updates and tts_updates["rate"] is not None:
                self.tts_settings["rate"] = normalize_edge_rate(tts_updates["rate"])
            if isinstance(tts_updates.get("voices"), dict):
                for agent_id, voice_id in tts_updates["voices"].items():
                    if isinstance(voice_id, str) and voice_id.strip():
                        self.tts_settings["voices"][agent_id] = voice_id.strip()
            self._sync_tts_voice_defaults()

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
                scenario=self.scenario,
                secrets_to_persist=secrets_to_persist or None,
            )

        return self.get_settings()

    def get_state(self) -> dict[str, Any]:
        avatar_assets = self.get_avatar_assets()
        idle_urls = self.avatar_bridge.get_cached_idle_urls(tuple(self.agents.keys()))
        participants = [
            {
                "id": "user",
                "name": "Jij",
                "role": "Gespreksleider",
                "accent": "#818cf8",
                "mode": "human",
                "model": "",
                "enabled": True,
                "avatar_url": "",
                "idle_video_url": "",
            }
        ]
        for agent_id, cfg in self.agents.items():
            pcfg = self.provider_configs[agent_id]
            meta = self.get_effective_agent_meta(agent_id)
            participants.append(
                {
                    "id": cfg.agent_id,
                    "name": meta["name"],
                    "badge": meta["badge"],
                    "role": meta["role"],
                    "accent": cfg.accent,
                    "mode": pcfg.mode,
                    "model": pcfg.model,
                    "enabled": cfg.enabled,
                    "avatar_url": avatar_assets.get(agent_id, {}).get("url", ""),
                    "idle_video_url": idle_urls.get(agent_id, ""),
                }
            )

        return {
            "type": "state_sync",
            "timeline": [entry.to_dict() for entry in self.timeline],
            "active_speaker": self.active_speaker,
            "active_phase": self.active_phase,
            "is_busy": self.is_busy,
            "scenario": self.scenario,
            "panel_mode": self.get_panel_mode(),
            "avatar_mode": self.avatar_bridge.mode,
            "avatar_worker_url": self.avatar_bridge.url,
            "participants": participants,
            "caveman_rules": (
                GTA_VI_RULES_SUMMARY if self.scenario == SCENARIO_GTA_VI else CAVEMAN_RULES_SUMMARY
            ),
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
        if self._pending_speech_turn_id is None:
            return False
        if turn_id is not None and turn_id != self._pending_speech_turn_id:
            return False
        self._speech_done_event.set()
        return True

    def cancel_active_speech(self) -> None:
        """Ontgrendelt een actieve audio-lock onmiddellijk (bij Barge-in, disconnect of reset)."""
        self._pending_speech_turn_id = None
        self._speech_done_event.set()

    def _estimate_speech_timeout(self, text: str) -> float:
        estimated = len(text) * 0.1 + 6.0
        return max(self._speech_fallback_min, min(self._speech_fallback_max, estimated))

    async def run_agent_turn(
        self,
        agent_id: str,
        emit: EventCallback,
        wait_for_speech: bool = True,
    ) -> TimelineEntry:
        if agent_id not in self.agents:
            raise ValueError(f"Onbekende agent: {agent_id}")
        if not self.agents[agent_id].enabled:
            raise ValueError(
                f"Deelnemer '{self.agents[agent_id].display_name}' is uitgeschakeld in Instellingen."
            )

        if self._turn_lock.locked():
            raise TurnBusyError("Er is al een panellid aan het woord. Wacht of klik op Onderbreken.")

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
        """Voert een volledige ronde uit met automatische naamherkenning en audio-lock."""
        turn_order = order or self.resolve_round_order()
        for agent_id in turn_order:
            if agent_id not in self.agents:
                raise ValueError(f"Onbekende agent in ronde: {agent_id}")

        if self._turn_lock.locked():
            raise TurnBusyError("Er loopt al een ronde. Wacht of gebruik Spatiebalk om te onderbreken.")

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
        meta = self.get_effective_agent_meta(agent_id)
        provider = self.providers[agent_id]
        language = "en" if self.scenario == SCENARIO_GTA_VI else self.tts_settings.get("language", "nl")
        system_prompt = build_agent_system_prompt(agent, language=language, scenario=self.scenario)
        turn_id = uuid.uuid4().hex[:10]

        # Fase 1: Denkt na (LLM bezig — nog GEEN spreek-animatie of geluidsring)
        self.active_speaker = agent_id
        self.active_phase = "thinking"
        await emit(
            {
                "type": "speaker_state",
                "speaker": agent_id,
                "speaker_name": meta["name"],
                "phase": "thinking",
                "turn_id": turn_id,
                "is_busy": True,
            }
        )

        timeline_snapshot = list(self.timeline)
        used_mode = provider.mode
        used_model = provider.model_name

        effective_agent = AgentConfig(
            agent_id=agent.agent_id,
            display_name=meta["name"],
            role=meta["role"],
            persona_prompt=agent.persona_prompt,
            accent=agent.accent,
            enabled=agent.enabled,
        )

        t_turn_start = time.perf_counter()
        t_llm_start = t_turn_start
        try:
            response_text = await provider.generate(effective_agent, system_prompt, timeline_snapshot)
        except Exception as exc:
            if provider is not self._mock_provider:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"{meta['name']} ({provider.mode}) faalde: {exc} — teruggevallen op simulatie.",
                    }
                )
                response_text = await self._mock_provider.generate(
                    effective_agent, system_prompt, timeline_snapshot
                )
                used_mode = "mock"
                used_model = self._mock_provider.model_name
            else:
                raise
        t_llm = time.perf_counter() - t_llm_start

        # Fase 2: Bereidt voor (edge-tts MP3 genereren + optioneel Colab GPU MP4 renderen)
        self.active_phase = "preparing"
        await emit(
            {
                "type": "speaker_state",
                "speaker": agent_id,
                "speaker_name": meta["name"],
                "phase": "preparing",
                "turn_id": turn_id,
                "is_busy": True,
            }
        )

        # Genereer ALTIJD eerst de echte neurale edge-tts MP3 op de backend en cache lokaal.
        # Zo speelt de frontend ALTIJD de echte neurale stem af, zelfs als Colab faalt of een timeout geeft!
        t_tts = 0.0
        audio_bytes: bytes | None = None
        local_audio_url: str | None = None
        if wait_for_speech:
            t_tts_start = time.perf_counter()
            try:
                audio_bytes, _ = await self.tts_service.synthesize(
                    text=response_text,
                    speaker=agent.agent_id,
                    language=language,
                    configured_voices=self.tts_settings.get("voices", {}),
                    rate=self.tts_settings.get("rate", "+5%"),
                    scenario=self.scenario,
                )
                local_audio_url = save_local_audio(turn_id, audio_bytes)
            except Exception as exc:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"Neurale TTS (edge-tts) tijdelijk niet bereikbaar: {exc}",
                    }
                )
            t_tts = time.perf_counter() - t_tts_start

        t_colab = 0.0
        avatar_media: dict[str, Any] | None = None
        if self.avatar_bridge.is_configured() and audio_bytes:
            t_colab_start = time.perf_counter()
            try:
                audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
                portrait_b64 = self._read_portrait_base64(agent.agent_id)
                avatar_media = await self.avatar_bridge.render_avatar(
                    agent_id=agent.agent_id,
                    text=response_text,
                    turn_id=turn_id,
                    audio_base64=audio_b64,
                    portrait_base64=portrait_b64,
                )
            except Exception as exc:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"Colab MuseTalk overgeslagen ({exc}); neurale edge-tts audio op lokaal portret gebruikt.",
                    }
                )
                avatar_media = None
            t_colab = time.perf_counter() - t_colab_start

        t_total = time.perf_counter() - t_turn_start
        print(
            f"[TIMING] LLM: {t_llm:.2f}s | TTS (edge-tts): {t_tts:.2f}s | "
            f"Colab MuseTalk: {t_colab:.2f}s | Totaal: {t_total:.2f}s  ({meta['name']} via {used_mode})",
            flush=True,
        )

        entry = self._create_entry(
            speaker=agent.agent_id,
            speaker_name=meta["name"],
            role=meta["role"],
            text=response_text,
            mode=used_mode,
            model=used_model,
        )
        self.timeline.append(entry)

        if wait_for_speech:
            self._pending_speech_turn_id = turn_id
            self._speech_done_event.clear()

        # Blijf in `preparing` tot de frontend exact op het `playing`-event van <audio>/<video>
        # de spreekring + animatie aanzet.
        await emit(
            {
                "type": "message",
                "entry": entry.to_dict(),
                "turn_id": turn_id,
                "await_speech": wait_for_speech,
                "audio_url": local_audio_url,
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
