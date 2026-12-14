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
import io
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
import re
import time
from typing import Any
import uuid
import wave

from backend.avatar_bridge import AvatarWorkerClient, save_local_audio
from backend.gemini_live import GeminiLiveUnavailable, GeminiLiveVoice
from backend.kokoro_tts import KOKORO_VOICE_CATALOG, KokoroTTSService
from backend.gemini_tts import (
    DEFAULT_GEMINI_TTS_MODEL,
    GEMINI_VOICE_CATALOG,
    PCM_SAMPLE_RATE,
    GeminiTTSService,
    GeminiTTSUnavailable,
)
from backend.models import (
    CAVEMAN_RULES_SUMMARY,
    GTA_VI_RULES_SUMMARY,
    SCENARIO_GTA_VI,
    SCENARIO_BOARDROOM,
    SCENARIOS,
    ENGLISH_SCENARIOS,
    BOARDROOM_RULES_SUMMARY,
    SCENARIO_STANDARD,
    AgentConfig,
    ProviderConfig,
    TimelineEntry,
    build_agent_system_prompt,
    default_agents,
    enforce_caveman_limits,
    build_turn_prompt,
    format_timeline_for_llm,
    INTERRUPTED_MARK,
)
from backend.providers.base import BaseLLMProvider
from backend.providers.cli_provider import CLIProvider, resolve_cli_binary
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
# Welke beeldenset (frontend/assets/avatars/visemes/<map>) hoort bij welk panellid, per scenario.
VISEME_FOLDERS_BY_SCENARIO = {
    SCENARIO_GTA_VI: {"gemini": "jason", "claude": "lucia"},
    SCENARIO_BOARDROOM: {"gemini": "daniel", "claude": "maya"},
}
VISEME_FOLDERS = VISEME_FOLDERS_BY_SCENARIO[SCENARIO_GTA_VI]  # oude naam, voor compatibiliteit


VOICE_ENGINES = ("live", "kokoro", "gemini", "edge")
AVATAR_ENGINES = ("live", "colab")

# Zinseinde gevolgd door witruimte; korte stukjes ("Mr.", "Yo.") worden niet los gesplitst.
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)\]]*(?=\s)")
_MIN_SEGMENT_CHARS = 18
_MAX_SENTENCES = 4


def _clean_spoken(text: str) -> str:
    """Verwijdert regie-aanwijzingen (*lacht*, [pause]) en overtollige witruimte voor TTS."""
    cleaned = re.sub(r"\*[^*]{0,80}\*", " ", text or "")
    cleaned = re.sub(r"\[[^\]]{0,40}\]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


DEFAULT_PLAYER_PROGRESS: dict[str, Any] = {
    "enabled": True,
    "completion": "23%",
    "chapter": "Early story: Jason and Lucia's first real score together (example profile)",
    "objective": "Lose a 3-star wanted level after the Vice Beach pharmacy job and get the cash to the safehouse",
    "location": "Vice Beach, heading for the causeway",
    "money": "$18,400",
    "vehicle": "Beat-up sedan, low on fuel",
    "stuck": "I keep getting caught by the police helicopter on the causeway bridge",
    "notes": "Haven't unlocked the Leonida Keys yet. Lucia's health is low.",
}

PROGRESS_LABELS = {
    "completion": "Story completion",
    "chapter": "Where in the story",
    "objective": "Current objective",
    "location": "Current location",
    "money": "Money",
    "vehicle": "Vehicle",
    "stuck": "Where the player is stuck",
    "notes": "Other notes",
}


def format_player_progress(progress: dict[str, Any]) -> str:
    rows = [f"- {label}: {progress[k]}" for k, label in PROGRESS_LABELS.items() if str(progress.get(k) or "").strip()]
    if not rows:
        return ""
    return (
        "PLAYER'S LIVE GAME PROGRESS (from the contact's save game, treat it as fact):\n"
        + "\n".join(rows)
        + "\nYou are also the player's in-world companion. When the contact asks about their progress, what to do "
        "next, or how to get past something, give concrete, practical next steps in character (where to go, what "
        "to avoid, what to buy or prep, how to handle the cops), based ONLY on this progress. Do not spoil story "
        "events beyond where the player is now. Keep it short and spoken."
    )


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

        # Live-pijplijn: streaming LLM -> Gemini TTS (PCM) -> browser WebAudio + avatar-loops
        self.gemini_tts = GeminiTTSService()
        self.gemini_live = GeminiLiveVoice()
        self.voice_engine: str = loaded.get("voice_engine") or (
            "live" if self.gemini_tts.api_key() else "edge"
        )
        self.avatar_engine: str = loaded.get("avatar_engine") or "live"
        self.gemini_tts_model: str = loaded.get("gemini_tts_model") or DEFAULT_GEMINI_TTS_MODEL
        self.gemini_voice_overrides: dict[str, str] = dict(loaded.get("gemini_voices") or {})
        self.kokoro = KokoroTTSService()
        self.kokoro_overrides: dict[str, str] = dict(loaded.get("kokoro_voices") or {})
        self.player_progress: dict[str, Any] = {**DEFAULT_PLAYER_PROGRESS, **(loaded.get("player_progress") or {})}

        self._mock_provider = MockLLMProvider(
            language=self.tts_settings["language"],
            scenario=self.scenario,
        )
        self.providers: dict[str, BaseLLMProvider] = {}
        self._claude_cli_backup: BaseLLMProvider | None = None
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

        # Zonder naam: iedereen, maar wie het laatst sprak komt nu als laatste (geen vaste volgorde).
        last_ai = next((e.speaker for e in reversed(self.timeline) if e.speaker in enabled), None)
        default_order = [a for a in enabled if a != last_ai] + ([last_ai] if last_ai in enabled else [])

        if not source_text:
            return default_order

        matches = self._addressed_agents(source_text, enabled)
        if not matches:
            # Geen naam genoemd: blijf bij wie je net aansprak (vervolgvraag aan Lucia blijft voor Lucia),
            # zolang sindsdien alleen die persoon antwoordde.
            user_idx = [i for i, e in enumerate(self.timeline) if e.speaker == "user"]
            if text is None and len(user_idx) >= 2:
                prev_text = self.timeline[user_idx[-2]].text
                prev_addr = [a for _, a in self._addressed_agents(prev_text, enabled)]
                between = {e.speaker for e in self.timeline[user_idx[-2] + 1 : user_idx[-1]] if e.speaker != "user"}
                if len(prev_addr) == 1 and between <= set(prev_addr) and not self._is_group_address(source_text):
                    return prev_addr
            return default_order

        prioritized = [agent_id for _, agent_id in matches]
        # Spreek je iemand bij naam aan, dan antwoordt alleen die persoon -
        # tenzij je duidelijk iedereen aanspreekt ("both", "guys", "jullie", ...).
        if self._is_group_address(source_text):
            return prioritized + [a for a in default_order if a not in prioritized]
        return prioritized

    @staticmethod
    def _is_group_address(text: str) -> bool:
        return bool(
            re.search(
                r"\b(both|you two|guys|everyone|everybody|y'?all|you all|jullie|allebei|iedereen)\b",
                (text or "").lower(),
            )
        )

    def _addressed_agents(self, text: str, enabled: list[str]) -> list[tuple[int, str]]:
        """Welke panelleden worden bij naam genoemd (ook spraakherkenningsvarianten), in volgorde."""
        lowered = (text or "").lower()
        aliases = {
            "gemini": {"jason", "jase", "jace", "jayson", "jaysen", "gemini", "daniel", "dan", "danny", "daniels"},
            "claude": {"lucia", "lucía", "luce", "lucy", "luchia", "lusia", "lucie", "claude", "maya", "maia", "mya", "maja"},
        }
        matches: list[tuple[int, str]] = []
        for agent_id in enabled:
            cfg = self.agents[agent_id]
            candidates = {agent_id.lower()} | aliases.get(agent_id, set())
            for part in re.split(r"[\s/·,-]+", cfg.display_name.lower()):
                if len(part.strip()) >= 3:
                    candidates.add(part.strip())
            positions = [m.start() for t in candidates for m in [re.search(rf"\b{re.escape(t)}\b", lowered)] if m]
            if positions:
                matches.append((min(positions), agent_id))
        matches.sort(key=lambda item: item[0])
        return matches

    def get_avatar_assets(self) -> dict[str, dict[str, Any]]:
        """Geeft cache-busted portret-URL's voor alle AI-deelnemers uit `frontend/assets/avatars/`."""
        AVATARS_DIR.mkdir(parents=True, exist_ok=True)
        assets: dict[str, dict[str, Any]] = {}
        for agent_id in self.agents:
            jpg_path = AVATARS_DIR / f"{agent_id}.jpg"
            exists = jpg_path.exists()
            version = int(jpg_path.stat().st_mtime) if exists else 0
            loops: dict[str, str] = {}
            for kind in ("idle", "talk"):
                loop_path = AVATARS_DIR / f"{agent_id}_{kind}.mp4"
                if loop_path.exists():
                    loops[kind] = f"/static/assets/avatars/{loop_path.name}?v={int(loop_path.stat().st_mtime)}"
            viseme_url = ""
            folders = VISEME_FOLDERS_BY_SCENARIO.get(self.scenario, {})
            for folder in (folders.get(agent_id, agent_id), agent_id):
                manifest = AVATARS_DIR / "visemes" / folder / "atlas" / "manifest.json"
                if manifest.exists():
                    viseme_url = (
                        f"/static/assets/avatars/visemes/{folder}/atlas/manifest.json"
                        f"?v={int(manifest.stat().st_mtime)}"
                    )
                    break
            portrait_url = f"/static/assets/avatars/{agent_id}.jpg?v={version}" if exists else ""
            if viseme_url:
                portrait_url = viseme_url.replace("manifest.json", "base.jpg")
            assets[agent_id] = {
                "viseme_url": viseme_url,
                "url": portrait_url,
                "exists": exists,
                "size_bytes": jpg_path.stat().st_size if exists else 0,
                "idle_video_url": loops.get("idle", ""),
                "talk_video_url": loops.get("talk", ""),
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
        if self.scenario == SCENARIO_BOARDROOM:
            board = {
                "gemini": ("Daniel", "CFO · Finance & Risk"),
                "claude": ("Maya", "Head of Growth · Product & Vision"),
                "custom": ("Sam", "COO · Operations"),
            }
            name, role = board.get(agent_id, (cfg.display_name, cfg.role))
            return {"name": name, "badge": f"AI · {name}", "role": role}
        short = cfg.display_name.split("/")[0].strip()
        return {
            "name": cfg.display_name,
            "badge": f"AI · {short}",
            "role": cfg.role,
        }

    def _system_prompt(self, agent: AgentConfig, language: str) -> str:
        prompt = build_agent_system_prompt(agent, language=language, scenario=self.scenario)
        if self.scenario == SCENARIO_GTA_VI and self.player_progress.get("enabled"):
            block = format_player_progress(self.player_progress)
            if block:
                prompt = f"{prompt}\n\n{block}"
        return prompt

    def update_player_progress(self, updates: dict[str, Any]) -> dict[str, Any]:
        for key in ("enabled", *PROGRESS_LABELS.keys()):
            if key not in updates:
                continue
            if key == "enabled":
                self.player_progress["enabled"] = bool(updates["enabled"])
            else:
                self.player_progress[key] = str(updates[key] or "").strip()[:400]
        self.config_store.save(
            providers=self.provider_configs,
            avatar_worker_url=self.avatar_bridge.url,
            tts_settings=self.tts_settings,
            scenario=self.scenario,
            extra={
                "voice_engine": self.voice_engine,
                "avatar_engine": self.avatar_engine,
                "gemini_tts_model": self.gemini_tts_model,
                "gemini_voices": self.gemini_voice_overrides,
                "kokoro_voices": self.kokoro_overrides,
                "player_progress": self.player_progress,
            },
        )
        return self.player_progress

    @property
    def avatar_mode(self) -> str:
        return "colab" if self.uses_colab else "live"

    @property
    def effective_voice_engine(self) -> str:
        if self.voice_engine == "kokoro" and self.kokoro.is_installed():
            return "kokoro"
        if self.voice_engine in ("live", "gemini") and self.gemini_tts.api_key():
            return self.voice_engine
        return "edge"

    def get_settings(self) -> dict[str, Any]:
        return {
            "avatar_worker_url": self.avatar_bridge.url,
            "avatar_mode": self.avatar_mode,
            "avatar_engine": self.avatar_engine,
            "voice_engine": self.voice_engine,
            "effective_voice_engine": self.effective_voice_engine,
            "gemini_key_present": bool(self.gemini_tts.api_key()),
            "gemini_voices": {
                agent_id: dict(
                    zip(
                        ("voice", "style"),
                        self.gemini_tts.resolve_voice(agent_id, self.scenario, self.gemini_voice_overrides),
                    )
                )
                for agent_id in self.agents
            },
            "gemini_voice_catalog": GEMINI_VOICE_CATALOG,
            "kokoro_installed": self.kokoro.is_installed(),
            "kokoro_voice_catalog": KOKORO_VOICE_CATALOG,
            "kokoro_voices": {
                agent_id: dict(zip(("voice", "speed"), self.kokoro.resolve(agent_id, self.kokoro_overrides)))
                for agent_id in self.agents
            },
            "gemini_tts_model": self.gemini_tts_model,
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

        if updates.get("scenario") in SCENARIOS:
            self.scenario = str(updates["scenario"])
        if updates.get("voice_engine") in VOICE_ENGINES:
            self.voice_engine = str(updates["voice_engine"])
        if updates.get("avatar_engine") in AVATAR_ENGINES:
            self.avatar_engine = str(updates["avatar_engine"])
        kokoro_updates = updates.get("kokoro_voices")
        if isinstance(kokoro_updates, dict):
            for agent_id, choice in kokoro_updates.items():
                if agent_id not in self.agents or not isinstance(choice, dict):
                    continue
                if str(choice.get("voice") or "").strip():
                    self.kokoro_overrides[f"{agent_id}_voice"] = str(choice["voice"]).strip()
                try:
                    speed = float(choice.get("speed"))
                    self.kokoro_overrides[f"{agent_id}_speed"] = str(max(0.5, min(2.0, speed)))
                except (TypeError, ValueError):
                    pass
        voice_updates = updates.get("gemini_voices")
        if isinstance(voice_updates, dict):
            for agent_id, choice in voice_updates.items():
                if agent_id not in self.agents or not isinstance(choice, dict):
                    continue
                for field_name in ("voice", "style"):
                    value = str(choice.get(field_name) or "").strip()
                    if value:
                        self.gemini_voice_overrides[f"{agent_id}_{field_name}"] = value[:600]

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
                extra={
                    "voice_engine": self.voice_engine,
                    "avatar_engine": self.avatar_engine,
                    "gemini_tts_model": self.gemini_tts_model,
                    "gemini_voices": self.gemini_voice_overrides,
                    "kokoro_voices": self.kokoro_overrides,
                    "player_progress": self.player_progress,
                },
            )

        return self.get_settings()

    def get_state(self) -> dict[str, Any]:
        avatar_assets = self.get_avatar_assets()
        if self.uses_colab:
            colab_idle = self.avatar_bridge.get_cached_idle_urls(tuple(self.agents.keys()))
            idle_urls = {a: colab_idle.get(a, "") for a in self.agents}
            talk_urls: dict[str, str] = {}
        else:
            idle_urls = {a: avatar_assets.get(a, {}).get("idle_video_url", "") for a in self.agents}
            talk_urls = {a: avatar_assets.get(a, {}).get("talk_video_url", "") for a in self.agents}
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
                "talk_video_url": "",
            }
        ]
        live = self.effective_voice_engine == "live"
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
                    "mode": "live" if live else pcfg.mode,
                    "model": self.gemini_live.model if live else pcfg.model,
                    "enabled": cfg.enabled,
                    "avatar_url": avatar_assets.get(agent_id, {}).get("url", ""),
                    "idle_video_url": idle_urls.get(agent_id, ""),
                    "talk_video_url": talk_urls.get(agent_id, ""),
                    "viseme_url": avatar_assets.get(agent_id, {}).get("viseme_url", ""),
                }
            )

        return {
            "type": "state_sync",
            "timeline": [entry.to_dict() for entry in self.timeline],
            "active_speaker": self.active_speaker,
            "active_phase": self.active_phase,
            "is_busy": self.is_busy,
            "scenario": self.scenario,
            "panel_mode": "live" if self.effective_voice_engine == "live" else self.get_panel_mode(),
            "avatar_mode": self.avatar_mode,
            "voice_engine": self.effective_voice_engine,
            "avatar_worker_url": self.avatar_bridge.url,
            "participants": participants,
            "caveman_rules": (
                GTA_VI_RULES_SUMMARY
                if self.scenario == SCENARIO_GTA_VI
                else BOARDROOM_RULES_SUMMARY
                if self.scenario == SCENARIO_BOARDROOM
                else CAVEMAN_RULES_SUMMARY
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

    def apply_interruption(self, speaker: str | None, heard_text: str) -> None:
        """Barge-in: bewaar alleen wat er echt hoorbaar gezegd werd, met een markering.

        Gemini Live maakt tekst en stem sneller dan realtime, dus zonder dit denkt het model
        dat het zijn hele antwoord al gezegd heeft en gaat het daarna gewoon verder.
        """
        if not speaker or speaker not in self.agents:
            return
        heard = re.sub(r"\s+", " ", heard_text or "").strip()
        marked = f"{heard} ... {INTERRUPTED_MARK}" if heard else INTERRUPTED_MARK
        last_user = max((i for i, e in enumerate(self.timeline) if e.speaker == "user"), default=-1)
        for entry in reversed(self.timeline[last_user + 1 :]):
            if entry.speaker == speaker:
                if INTERRUPTED_MARK not in entry.text:
                    entry.text = marked
                return
        if heard:
            meta = self.get_effective_agent_meta(speaker)
            self.timeline.append(
                self._create_entry(
                    speaker=speaker,
                    speaker_name=meta["name"],
                    role=meta.get("role", ""),
                    text=marked,
                    mode="live",
                    model="",
                )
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

    def _backup_provider_for(self, provider: BaseLLMProvider) -> BaseLLMProvider | None:
        """Lokale `claude` CLI (Haiku) als back-up wanneer een API-provider faalt (bv. gratis limiet)."""
        if provider.mode in ("cli", "mock"):
            return None
        if self._claude_cli_backup is None and resolve_cli_binary("claude"):
            self._claude_cli_backup = CLIProvider(
                ProviderConfig(agent_id="backup", mode="cli", api_vendor="claude", cli_binary="claude", model="haiku")
            )
        return self._claude_cli_backup

    @property
    def uses_colab(self) -> bool:
        return self.avatar_engine == "colab" and self.avatar_bridge.is_configured()

    async def _execute_single_turn(
        self,
        agent_id: str,
        emit: EventCallback,
        wait_for_speech: bool = True,
    ) -> TimelineEntry:
        if self.uses_colab:
            return await self._execute_colab_turn(agent_id, emit, wait_for_speech)
        return await self._execute_streaming_turn(agent_id, emit, wait_for_speech)

    async def _execute_streaming_turn(
        self,
        agent_id: str,
        emit: EventCallback,
        wait_for_speech: bool = True,
    ) -> TimelineEntry:
        """Live-pijplijn: LLM streamt -> eerste zin direct naar TTS -> PCM-blokken naar de browser.

        De browser speelt de blokken naadloos af via WebAudio en stuurt `speech_done` zodra het
        laatste blok (na `audio_end`) is uitgespeeld. Zo hoort de gebruiker de eerste woorden
        terwijl het LLM nog aan de rest van het antwoord schrijft.
        """
        agent = self.agents[agent_id]
        meta = self.get_effective_agent_meta(agent_id)
        provider = self.providers[agent_id]
        language = "en" if self.scenario in ENGLISH_SCENARIOS else self.tts_settings.get("language", "nl")
        system_prompt = self._system_prompt(agent, language)
        turn_id = uuid.uuid4().hex[:10]
        effective_agent = AgentConfig(
            agent_id=agent.agent_id,
            display_name=meta["name"],
            role=meta["role"],
            persona_prompt=agent.persona_prompt,
            accent=agent.accent,
            enabled=agent.enabled,
            language="en" if language == "en" else "nl",
        )

        self.active_speaker = agent_id
        self.active_phase = "thinking"
        if wait_for_speech:
            self._pending_speech_turn_id = turn_id
            self._speech_done_event.clear()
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

        if wait_for_speech and self.effective_voice_engine == "live":
            live_entry = await self._execute_live_turn(
                agent_id, meta, effective_agent, system_prompt, timeline_snapshot, turn_id, emit
            )
            if live_entry is not None:
                return live_entry

        used = {"mode": provider.mode, "model": provider.model_name}
        segments: asyncio.Queue[str | None] = asyncio.Queue()
        t_start = time.perf_counter()
        timings: dict[str, float] = {}

        async def produce() -> None:
            """Leest LLM-deltas en zet volledige zinnen zo snel mogelijk in de wachtrij."""
            buffer = ""
            sentences = 0
            produced_any = False
            active_provider = provider

            async def push(raw: str) -> None:
                nonlocal sentences, produced_any
                text = _clean_spoken(raw)
                if not text:
                    return
                if not produced_any:
                    text = enforce_caveman_limits(text, max_sentences=_MAX_SENTENCES)
                    timings.setdefault("first_sentence", time.perf_counter() - t_start)
                produced_any = True
                sentences += 1
                await segments.put(text)

            async def run(llm: BaseLLMProvider) -> None:
                nonlocal buffer
                agen = llm.stream(effective_agent, system_prompt, timeline_snapshot)
                try:
                    async for delta in agen:
                        timings.setdefault("first_token", time.perf_counter() - t_start)
                        buffer += delta
                        while sentences < _MAX_SENTENCES:
                            match = _SENTENCE_END.search(buffer, _MIN_SEGMENT_CHARS)
                            if not match:
                                break
                            await push(buffer[: match.end()])
                            buffer = buffer[match.end():]
                        if sentences >= _MAX_SENTENCES:
                            buffer = ""
                            break
                    if buffer.strip() and sentences < _MAX_SENTENCES:
                        await push(buffer)
                finally:
                    await agen.aclose()

            try:
                try:
                    await run(provider)
                except Exception as first_exc:  # noqa: BLE001
                    backup = self._backup_provider_for(provider)
                    if produced_any or backup is None:
                        raise
                    await emit(
                        {
                            "type": "notice",
                            "level": "info",
                            "message": f"{meta['name']}: {provider.mode} faalde ({first_exc}); "
                            "overgeschakeld naar je lokale Claude CLI.",
                        }
                    )
                    active_provider = backup
                    used["mode"] = backup.mode
                    used["model"] = backup.model_name
                    await run(backup)
            except Exception as exc:  # noqa: BLE001 - elke providerfout valt terug op simulatie
                if produced_any or active_provider is self._mock_provider:
                    await emit(
                        {
                            "type": "notice",
                            "level": "warning",
                            "message": f"{meta['name']} ({active_provider.mode}) brak af: {exc}",
                        }
                    )
                else:
                    await emit(
                        {
                            "type": "notice",
                            "level": "warning",
                            "message": f"{meta['name']} ({active_provider.mode}) faalde: {exc} — teruggevallen op simulatie.",
                        }
                    )
                    fallback = await self._mock_provider.generate(
                        effective_agent, system_prompt, timeline_snapshot
                    )
                    used["mode"] = "mock"
                    used["model"] = self._mock_provider.model_name
                    await push(fallback)
            finally:
                timings["llm_total"] = time.perf_counter() - t_start
                await segments.put(None)

        producer = asyncio.create_task(produce())
        spoken: list[str] = []
        seq = 0
        audio_seconds = 0.0
        first_audio_at: float | None = None
        gemini_notice_sent = False

        async def send_chunk(fmt: str, data: bytes, duration: float, sample_rate: int | None = None) -> None:
            nonlocal seq, audio_seconds, first_audio_at
            if first_audio_at is None:
                first_audio_at = time.perf_counter()
                timings["first_audio"] = first_audio_at - t_start
                self.active_phase = "speaking"
            seq += 1
            audio_seconds += duration
            payload: dict[str, Any] = {
                "type": "audio_chunk",
                "turn_id": turn_id,
                "speaker": agent_id,
                "speaker_name": meta["name"],
                "seq": seq,
                "format": fmt,
                "data": base64.b64encode(data).decode("ascii"),
            }
            if sample_rate:
                payload["sample_rate"] = sample_rate
            await emit(payload)

        try:
            finished = False
            while not finished:
                item = await segments.get()
                if item is None:
                    break
                batch = [item]
                # Alles wat al klaarstaat in één TTS-verzoek bundelen (minder verzoeken = gratis tier sparen).
                while not segments.empty():
                    nxt = segments.get_nowait()
                    if nxt is None:
                        finished = True
                        break
                    batch.append(nxt)
                text = " ".join(batch)
                spoken.append(text)

                await emit(
                    {
                        "type": "caption",
                        "turn_id": turn_id,
                        "speaker": agent_id,
                        "speaker_name": meta["name"],
                        "text": " ".join(spoken),
                    }
                )
                if not wait_for_speech:
                    continue

                had_audio = False
                if self.effective_voice_engine == "kokoro":
                    k_voice, k_speed = self.kokoro.resolve(agent_id, self.kokoro_overrides)
                    try:
                        pcm = await self.kokoro.synthesize_pcm(text, k_voice, k_speed)
                        had_audio = True
                        await send_chunk("pcm_s16le", pcm, len(pcm) / (2 * PCM_SAMPLE_RATE), PCM_SAMPLE_RATE)
                    except Exception as exc:  # noqa: BLE001
                        if not gemini_notice_sent:
                            gemini_notice_sent = True
                            await emit({"type": "notice", "level": "warning", "message": f"Kokoro faalde: {exc}"})
                if not had_audio and self.voice_engine == "gemini" and self.gemini_tts.is_available():
                    voice, style = self.gemini_tts.resolve_voice(
                        agent_id, self.scenario, self.gemini_voice_overrides
                    )
                    try:
                        async for pcm in self.gemini_tts.stream_pcm(
                            text, voice, style, model=self.gemini_tts_model
                        ):
                            had_audio = True
                            await send_chunk("pcm_s16le", pcm, len(pcm) / (2 * PCM_SAMPLE_RATE), PCM_SAMPLE_RATE)
                    except GeminiTTSUnavailable as exc:
                        if not gemini_notice_sent and not had_audio:
                            gemini_notice_sent = True
                            await emit({"type": "notice", "level": "warning", "message": str(exc)})

                if not had_audio:
                    try:
                        mp3, _ = await self.tts_service.synthesize(
                            text=text,
                            speaker=agent.agent_id,
                            language=language,
                            configured_voices=self.tts_settings.get("voices", {}),
                            rate=self.tts_settings.get("rate", "+5%"),
                            scenario=self.scenario,
                        )
                        await send_chunk("mp3", mp3, len(text) * 0.065)
                    except Exception as exc:  # noqa: BLE001
                        await emit(
                            {
                                "type": "notice",
                                "level": "warning",
                                "message": f"Geen stem beschikbaar voor dit stuk: {exc}",
                            }
                        )
            await producer
        finally:
            if not producer.done():
                producer.cancel()

        response_text = " ".join(spoken).strip()
        if not response_text:
            response_text = "..."
        entry = self._create_entry(
            speaker=agent.agent_id,
            speaker_name=meta["name"],
            role=meta["role"],
            text=response_text,
            mode=used["mode"],
            model=used["model"],
        )
        self.timeline.append(entry)

        await emit(
            {
                "type": "message",
                "entry": entry.to_dict(),
                "turn_id": turn_id,
                "await_speech": wait_for_speech and seq > 0,
                "streamed": True,
            }
        )

        print(
            "[TIMING] eerste token: {ft:.2f}s | eerste zin: {fs:.2f}s | eerste audio: {fa:.2f}s | "
            "LLM klaar: {lt:.2f}s | audio: {au:.1f}s  ({name} via {mode}, stem: {voice})".format(
                ft=timings.get("first_token", -1),
                fs=timings.get("first_sentence", -1),
                fa=timings.get("first_audio", -1),
                lt=timings.get("llm_total", -1),
                au=audio_seconds,
                name=meta["name"],
                mode=used["mode"],
                voice=self.voice_engine,
            ),
            flush=True,
        )

        if wait_for_speech and seq > 0:
            await emit({"type": "audio_end", "turn_id": turn_id, "chunks": seq})
            started = first_audio_at or time.perf_counter()
            remaining = started + audio_seconds - time.perf_counter()
            fallback_timeout = max(3.0, remaining) + 6.0
            try:
                await asyncio.wait_for(self._speech_done_event.wait(), timeout=fallback_timeout)
            except asyncio.TimeoutError:
                pass
            finally:
                self._pending_speech_turn_id = None
        else:
            self._pending_speech_turn_id = None

        return entry

    async def _execute_live_turn(
        self,
        agent_id: str,
        meta: dict[str, str],
        agent: AgentConfig,
        system_prompt: str,
        timeline_snapshot: list[TimelineEntry],
        turn_id: str,
        emit: EventCallback,
    ) -> TimelineEntry | None:
        """Gemini Live: één verbinding denkt én spreekt. Geeft None terug als we moeten terugvallen."""
        voice, style = self.gemini_tts.resolve_voice(agent_id, self.scenario, self.gemini_voice_overrides)
        live_prompt = (
            f"{system_prompt}\n\nVOICE & DELIVERY: {style} "
            "Sound like a real person talking on a video call. Never read stage directions aloud."
        )
        user_text = build_turn_prompt(agent, timeline_snapshot)

        t_start = time.perf_counter()
        first_audio_at: float | None = None
        audio_seconds = 0.0
        seq = 0
        transcript = ""

        try:
            async for kind, payload in self.gemini_live.speak(live_prompt, user_text, voice):
                if kind == "audio":
                    assert isinstance(payload, bytes)
                    if first_audio_at is None:
                        first_audio_at = time.perf_counter()
                        self.active_phase = "speaking"
                    seq += 1
                    audio_seconds += len(payload) / (2 * PCM_SAMPLE_RATE)
                    await emit(
                        {
                            "type": "audio_chunk",
                            "turn_id": turn_id,
                            "speaker": agent_id,
                            "speaker_name": meta["name"],
                            "seq": seq,
                            "format": "pcm_s16le",
                            "sample_rate": PCM_SAMPLE_RATE,
                            "data": base64.b64encode(payload).decode("ascii"),
                        }
                    )
                else:
                    transcript += str(payload)
                    await emit(
                        {
                            "type": "caption",
                            "turn_id": turn_id,
                            "speaker": agent_id,
                            "speaker_name": meta["name"],
                            "text": re.sub(r"\s+", " ", transcript).strip(),
                        }
                    )
        except GeminiLiveUnavailable as exc:
            if seq == 0:
                await emit(
                    {
                        "type": "notice",
                        "level": "warning",
                        "message": f"Gemini Live niet beschikbaar ({exc}); terugval op tekstmodel + stem.",
                    }
                )
                return None
            await emit({"type": "notice", "level": "warning", "message": f"Gemini Live brak af: {exc}"})

        if seq == 0:
            return None

        text = re.sub(r"\s+", " ", transcript).strip() or "..."
        entry = self._create_entry(
            speaker=agent_id,
            speaker_name=meta["name"],
            role=meta["role"],
            text=text,
            mode="live",
            model=self.gemini_live.model,
        )
        self.timeline.append(entry)
        await emit(
            {
                "type": "message",
                "entry": entry.to_dict(),
                "turn_id": turn_id,
                "await_speech": True,
                "streamed": True,
            }
        )
        print(
            f"[TIMING] Gemini Live | eerste audio: {(first_audio_at or t_start) - t_start:.2f}s | "
            f"klaar: {time.perf_counter() - t_start:.2f}s | audio: {audio_seconds:.1f}s  ({meta['name']}, stem: {voice})",
            flush=True,
        )

        await emit({"type": "audio_end", "turn_id": turn_id, "chunks": seq})
        remaining = (first_audio_at or time.perf_counter()) + audio_seconds - time.perf_counter()
        try:
            await asyncio.wait_for(self._speech_done_event.wait(), timeout=max(3.0, remaining) + 6.0)
        except asyncio.TimeoutError:
            pass
        finally:
            self._pending_speech_turn_id = None
        return entry

    async def preview_voice(
        self,
        agent_id: str,
        voice: str | None = None,
        style: str | None = None,
        engine: str | None = None,
        speed: float | None = None,
    ) -> bytes:
        """Laat een panellid één korte zin zeggen via Gemini Live en geeft een WAV terug."""
        if agent_id not in self.agents:
            raise ValueError(f"Onbekende deelnemer: {agent_id}")
        if engine == "kokoro":
            k_voice, k_speed = self.kokoro.resolve(agent_id, self.kokoro_overrides)
            sample = {
                "gemini": "Look, man... that's a whole lotta heat for one night. We wait, we watch, then we move.",
                "claude": "Oh, come on, Jase! This is the score we've been waiting for, and you wanna sit on it?",
            }.get(agent_id, "Alright, here's the plan. We keep it simple and we keep it quiet.")
            pcm = await self.kokoro.synthesize_pcm(sample, voice or k_voice, float(speed or k_speed))
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(PCM_SAMPLE_RATE)
                wav.writeframes(pcm)
            return buf.getvalue()
        default_voice, default_style = self.gemini_tts.resolve_voice(
            agent_id, self.scenario, self.gemini_voice_overrides
        )
        voice = (voice or default_voice).strip()
        style = (style or default_style).strip()
        meta = self.get_effective_agent_meta(agent_id)
        language = "en" if self.scenario in ENGLISH_SCENARIOS else self.tts_settings.get("language", "nl")
        system_prompt = self._system_prompt(self.agents[agent_id], language)
        prompt = f"{system_prompt}\n\nVOICE & DELIVERY: {style} Sound like a real person on a video call."
        user_text = (
            f"Voice check before the call starts: as {meta['name']}, say two short in-character sentences "
            "to your crew about tonight's plan."
        )
        pcm = b""
        async for kind, payload in self.gemini_live.speak(prompt, user_text, voice):
            if kind == "audio" and isinstance(payload, bytes):
                pcm += payload
        if not pcm:
            raise GeminiLiveUnavailable("Geen audio ontvangen.")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(PCM_SAMPLE_RATE)
            wav.writeframes(pcm)
        return buf.getvalue()

    async def _execute_colab_turn(
        self,
        agent_id: str,
        emit: EventCallback,
        wait_for_speech: bool = True,
    ) -> TimelineEntry:
        """Legacy-pad (v4.2): volledige tekst -> edge-tts MP3 -> Colab Wav2Lip MP4."""
        agent = self.agents[agent_id]
        meta = self.get_effective_agent_meta(agent_id)
        provider = self.providers[agent_id]
        language = "en" if self.scenario in ENGLISH_SCENARIOS else self.tts_settings.get("language", "nl")
        system_prompt = self._system_prompt(agent, language)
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
            language="en" if language == "en" else "nl",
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
