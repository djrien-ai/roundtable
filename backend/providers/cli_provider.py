"""Consumenten-spoor: roept lokaal ingelogde CLI-tools (`gemini`, `claude`) aan via subprocess."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil

from backend.models import (
    AgentConfig,
    ProviderConfig,
    TimelineEntry,
    enforce_caveman_limits,
    format_timeline_for_llm,
)
from backend.providers.base import BaseLLMProvider, CLIProviderError

COMMON_BIN_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    str(Path.home() / ".local" / "bin"),
    str(Path.home() / ".npm-global" / "bin"),
    str(Path.home() / ".nvm" / "current" / "bin"),
)


def resolve_cli_binary(binary_name: str) -> str | None:
    """Zoekt een lokale CLI-binary op in PATH én gangbare macOS/Linux installatiemappen."""
    if not binary_name:
        return None
    found = shutil.which(binary_name)
    if found:
        return found

    search_path = os.pathsep.join(
        [os.environ.get("PATH", ""), *COMMON_BIN_DIRS]
    )
    return shutil.which(binary_name, path=search_path)


class CLIProvider(BaseLLMProvider):
    """Roept lokaal geïnstalleerde en ingelogde `gemini` of `claude` CLI aan zonder extra API-kosten."""

    mode = "cli"

    def __init__(self, config: ProviderConfig, timeout_seconds: float = 75.0) -> None:
        self.config = config
        self.binary_name = (
            config.cli_binary.strip()
            or ("claude" if config.api_vendor == "claude" or config.agent_id == "claude" else "gemini")
        )
        self.model_name = config.model.strip() or f"{self.binary_name}-cli"
        self.timeout_seconds = timeout_seconds

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        binary_path = resolve_cli_binary(self.binary_name)
        if not binary_path:
            raise CLIProviderError(
                f"CLI '{self.binary_name}' is niet geïnstalleerd of niet gevonden in PATH. "
                f"Installeer de {self.binary_name}-CLI of kies modus 'api' / 'mock' in Instellingen."
            )

        transcript = format_timeline_for_llm(timeline)
        turn_prompt = (
            f"Gedeelde gesprekstijdlijn tot nu toe:\n{transcript}\n\n"
            f"Jij ({agent.display_name}) krijgt nu het woord. "
            "Reageer direct en scherp volgens de Caveman-regels (max. 3-4 zinnen, geen begroeting)."
        )

        cmd = self._build_command(binary_path, system_prompt, turn_prompt)

        env = os.environ.copy()
        env["PATH"] = os.pathsep.join([env.get("PATH", ""), *COMMON_BIN_DIRS])

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=self.timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            raise CLIProviderError(
                f"CLI '{self.binary_name}' reageerde niet binnen {int(self.timeout_seconds)}s. "
                "Controleer of de CLI niet wacht op een interactieve loginprompt."
            ) from exc
        except OSError as exc:
            raise CLIProviderError(
                f"Kon CLI '{self.binary_name}' niet starten: {exc}"
            ) from exc

        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            lower_err = f"{stderr} {stdout}".lower()
            if any(k in lower_err for k in ("login", "auth", "unauthenticated", "credential", "api key", "sign in")):
                raise CLIProviderError(
                    f"CLI '{self.binary_name}' is nog niet ingelogd. "
                    f"Open je terminal, log eenmalig in met `{self.binary_name}` en probeer opnieuw."
                )
            detail = (stderr or stdout)[:260]
            raise CLIProviderError(
                f"CLI '{self.binary_name}' faalde (exit {proc.returncode}): {detail}"
            )

        if not stdout:
            raise CLIProviderError(
                f"CLI '{self.binary_name}' gaf een leeg antwoord terug."
            )

        return enforce_caveman_limits(stdout, max_sentences=4)

    def _build_command(self, binary_path: str, system_prompt: str, turn_prompt: str) -> list[str]:
        base = Path(self.binary_name).name.lower()
        model = self.config.model.strip()

        if "claude" in base:
            cmd = [
                binary_path,
                "-p",
                turn_prompt,
                "--system-prompt",
                system_prompt,
                "--output-format",
                "text",
            ]
            if model and not model.endswith("-cli"):
                cmd.extend(["--model", model])
            return cmd

        # Gemini CLI (of vergelijkbare prompt-CLI): stuur systeemprompt + tijdlijn mee via -p
        combined = f"SYSTEEMINSTRUCTIE:\n{system_prompt}\n\n---\n\n{turn_prompt}"
        cmd = [binary_path, "-p", combined]
        if model and not model.endswith("-cli"):
            cmd.extend(["-m", model])
        return cmd
