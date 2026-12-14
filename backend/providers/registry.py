"""Provider-factory, automatische CLI/.env-detectie en lokale opslag (.env + config.local.json)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv, set_key
import httpx

from backend.models import ProviderConfig
from backend.providers.api_provider import DirectAPIProvider
from backend.providers.base import BaseLLMProvider
from backend.providers.cli_provider import CLIProvider, resolve_cli_binary
from backend.providers.mock_provider import MockLLMProvider
from backend.providers.openai_compat_provider import OpenAICompatibleProvider

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = ROOT_DIR / ".env"
CONFIG_FILE = ROOT_DIR / "config.local.json"

ENV_KEY_MAP = {
    "gemini": ("GEMINI_API_KEY", "GEMINI_OAUTH_TOKEN"),
    "claude": ("ANTHROPIC_API_KEY", "CLAUDE_OAUTH_TOKEN"),
    "custom": ("OPENAI_API_KEY", "CUSTOM_API_KEY"),
}


def load_local_env() -> None:
    """Laadt .env vanuit de projectroot in os.environ zonder bestaande env-vars te overschrijven."""
    if ENV_FILE.exists():
        load_dotenv(dotenv_path=ENV_FILE, override=False)


def build_provider(
    config: ProviderConfig,
    mock_fallback: MockLLMProvider,
) -> BaseLLMProvider:
    """Bouwt de juiste provider-instantie voor de gekozen modus (`mock`, `cli`, `api`, `openai_compatible`)."""
    mode = (config.mode or "mock").lower().strip()
    if mode == "cli":
        return CLIProvider(config)
    if mode == "api":
        return DirectAPIProvider(config)
    if mode == "openai_compatible":
        return OpenAICompatibleProvider(config)
    return mock_fallback


async def _probe_ollama() -> dict[str, Any]:
    """Snelle, niet-blokkerende check of lokale Ollama draait op poort 11434."""
    try:
        async with httpx.AsyncClient(timeout=0.45) as client:
            resp = await client.get("http://127.0.0.1:11434/api/tags")
            if resp.status_code == 200:
                models = [m.get("name", "") for m in resp.json().get("models", [])[:8]]
                return {"running": True, "base_url": "http://localhost:11434/v1", "models": models}
    except Exception:
        pass
    return {"running": False, "base_url": "http://localhost:11434/v1", "models": []}


async def detect_environment_status(
    provider_configs: dict[str, ProviderConfig],
) -> dict[str, Any]:
    """Detecteert beschikbare lokale CLI-tools (`gemini`, `claude`), `.env` API-keys en lokale Ollama."""
    load_local_env()

    gemini_cli = resolve_cli_binary("gemini")
    claude_cli = resolve_cli_binary("claude")
    ollama_info = await _probe_ollama()

    env_keys = {
        "GEMINI_API_KEY": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "GEMINI_OAUTH_TOKEN": bool(os.getenv("GEMINI_OAUTH_TOKEN", "").strip()),
        "ANTHROPIC_API_KEY": bool(os.getenv("ANTHROPIC_API_KEY", "").strip()),
        "CLAUDE_OAUTH_TOKEN": bool(os.getenv("CLAUDE_OAUTH_TOKEN", "").strip()),
        "OPENAI_API_KEY": bool(os.getenv("OPENAI_API_KEY", "").strip()),
        "CUSTOM_API_KEY": bool(os.getenv("CUSTOM_API_KEY", "").strip()),
    }

    return {
        "cli": {
            "gemini": {"available": bool(gemini_cli), "path": gemini_cli},
            "claude": {"available": bool(claude_cli), "path": claude_cli},
        },
        "env_keys": env_keys,
        "ollama": ollama_info,
        "env_file_exists": ENV_FILE.exists(),
        "config_file_exists": CONFIG_FILE.exists(),
        "participants": {
            agent_id: cfg.to_public_dict()
            for agent_id, cfg in provider_configs.items()
        },
    }


class LocalConfigStore:
    """Beheert lokale opslag van provider/TTS/Colab-instellingen (`config.local.json`) en secrets (`.env`)."""

    def __init__(self, env_path: Path = ENV_FILE, config_path: Path = CONFIG_FILE) -> None:
        self.env_path = env_path
        self.config_path = config_path

    def default_provider_configs(self) -> dict[str, ProviderConfig]:
        load_local_env()
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        gemini_oauth = os.getenv("GEMINI_OAUTH_TOKEN", "").strip()
        claude_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        claude_oauth = os.getenv("CLAUDE_OAUTH_TOKEN", "").strip()
        openai_key = os.getenv("OPENAI_API_KEY", "").strip() or os.getenv("CUSTOM_API_KEY", "").strip()

        gemini_cli = resolve_cli_binary("gemini")
        claude_cli = resolve_cli_binary("claude")

        # Prioriteit voor echte AI: 1) API-key/.env -> 2) lokaal ingelogde CLI -> 3) veilige mock-fallback
        gemini_default_mode = "api" if (gemini_key or gemini_oauth) else ("cli" if gemini_cli else "mock")
        claude_default_mode = "api" if (claude_key or claude_oauth) else ("cli" if claude_cli else "mock")

        return {
            "gemini": ProviderConfig(
                agent_id="gemini",
                mode=gemini_default_mode,
                api_vendor="gemini",
                model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
                cli_binary="gemini",
                api_key=gemini_key,
                oauth_token=gemini_oauth,
                enabled=True,
                display_name="Gemini",
                role="Analytisch & Architectuur",
            ),
            "claude": ProviderConfig(
                agent_id="claude",
                mode=claude_default_mode,
                api_vendor="claude",
                model=os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514").strip(),
                cli_binary="claude",
                api_key=claude_key,
                oauth_token=claude_oauth,
                enabled=True,
                display_name="Claude",
                role="Kritisch & Nuance",
            ),
            "custom": ProviderConfig(
                agent_id="custom",
                mode="api" if openai_key else "mock",
                api_vendor="openai",
                model=os.getenv("CUSTOM_MODEL", "gpt-4o-mini").strip(),
                base_url=os.getenv("CUSTOM_BASE_URL", "http://localhost:11434/v1").strip(),
                cli_binary="",
                api_key=openai_key,
                oauth_token="",
                enabled=False,
                display_name="ChatGPT / Custom",
                role="Pragmatisch & Synthese",
            ),
        }

    def load(self) -> dict[str, Any]:
        """Laadt opgeslagen instellingen uit `config.local.json` aangevuld met `.env` secrets."""
        load_local_env()
        defaults = self.default_provider_configs()
        stored: dict[str, Any] = {}

        if self.config_path.exists():
            try:
                stored = json.loads(self.config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                stored = {}

        providers_data = stored.get("providers", {}) if isinstance(stored, dict) else {}
        for agent_id, cfg in defaults.items():
            saved = providers_data.get(agent_id)
            if not isinstance(saved, dict):
                continue
            if saved.get("mode") in ("mock", "cli", "api", "openai_compatible"):
                cfg.mode = saved["mode"]
            if saved.get("api_vendor") in ("gemini", "claude", "openai"):
                cfg.api_vendor = saved["api_vendor"]
            if isinstance(saved.get("model"), str):
                cfg.model = saved["model"].strip()
            if isinstance(saved.get("base_url"), str):
                cfg.base_url = saved["base_url"].strip()
            if isinstance(saved.get("cli_binary"), str):
                cfg.cli_binary = saved["cli_binary"].strip()
            if isinstance(saved.get("enabled"), bool):
                cfg.enabled = saved["enabled"]
            if isinstance(saved.get("display_name"), str) and saved["display_name"].strip():
                cfg.display_name = saved["display_name"].strip()
            if isinstance(saved.get("role"), str) and saved["role"].strip():
                cfg.role = saved["role"].strip()

        avatar_url = (
            stored.get("avatar_worker_url")
            if isinstance(stored.get("avatar_worker_url"), str)
            else os.getenv("AVATAR_WORKER_URL", "")
        )
        scenario = stored.get("scenario") if stored.get("scenario") in ("standard", "gta_vi", "boardroom") else "gta_vi"
        tts_settings = stored.get("tts", {}) if isinstance(stored.get("tts"), dict) else {}

        def _pick(key: str, allowed: tuple[str, ...]) -> str:
            value = stored.get(key) if isinstance(stored, dict) else None
            return value if value in allowed else ""

        return {
            "providers": defaults,
            "voice_engine": _pick("voice_engine", ("live", "kokoro", "gemini", "edge")),
            "kokoro_voices": stored.get("kokoro_voices") if isinstance(stored.get("kokoro_voices"), dict) else {},
            "player_progress": stored.get("player_progress") if isinstance(stored.get("player_progress"), dict) else {},
            "avatar_engine": _pick("avatar_engine", ("live", "colab")),
            "gemini_tts_model": str(stored.get("gemini_tts_model") or "").strip(),
            "gemini_voices": stored.get("gemini_voices") if isinstance(stored.get("gemini_voices"), dict) else {},
            "avatar_worker_url": (avatar_url or "").strip(),
            "scenario": scenario,
            "tts": {
                "language": (
                    tts_settings.get("language")
                    if tts_settings.get("language") in ("nl", "en")
                    else ("en" if scenario in ("gta_vi", "boardroom") else "nl")
                ),
                "rate": tts_settings.get("rate", "+5%"),
                "voices": tts_settings.get("voices", {}) if isinstance(tts_settings.get("voices"), dict) else {},
            },
        }

    def save(
        self,
        providers: dict[str, ProviderConfig],
        avatar_worker_url: str,
        tts_settings: dict[str, Any],
        scenario: str = "standard",
        secrets_to_persist: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Schrijft niet-geheime instellingen naar `config.local.json` en API-keys naar `.env`."""
        payload: dict[str, Any] = {
            **(extra or {}),
            "avatar_worker_url": avatar_worker_url,
            "scenario": scenario,
            "tts": tts_settings,
            "providers": {
                agent_id: {
                    "mode": cfg.mode,
                    "api_vendor": cfg.api_vendor,
                    "model": cfg.model,
                    "base_url": cfg.base_url,
                    "cli_binary": cfg.cli_binary,
                    "enabled": cfg.enabled,
                    "display_name": cfg.display_name,
                    "role": cfg.role,
                }
                for agent_id, cfg in providers.items()
            },
        }
        self.config_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        if secrets_to_persist:
            if not self.env_path.exists():
                self.env_path.write_text("# Lokale secrets voor Roundtable (niet in Git)\n", encoding="utf-8")
            for env_name, value in secrets_to_persist.items():
                os.environ[env_name] = value
                set_key(str(self.env_path), env_name, value)
