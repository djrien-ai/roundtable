"""Consumenten-spoor: roept lokaal ingelogde CLI-tools (`gemini`, `claude`) aan via subprocess.

Geoptimaliseerd voor lage latentie in live spraakgesprekken:
- stdin wordt expliciet gesloten (`/dev/null`). Zonder dat wacht `claude -p` ~3s op stdin-data.
- `claude`: `--strict-mcp-config` met lege MCP-config, `--setting-sources ""` en
  `--disable-slash-commands`, zodat er geen plugins/MCP-servers worden opgestart (~1s winst).
- `claude` streamt via `--output-format stream-json --include-partial-messages`, zodat de
  orchestrator de eerste zin al naar TTS kan sturen (~1s tot het eerste woord met Haiku).
- Beide draaien vanuit een lege temp-map zodat ze geen grote werkdirectory of CLAUDE.md inlezen.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import os
from pathlib import Path
import shutil
import tempfile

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

CLI_WORKDIR = Path(tempfile.gettempdir()) / "roundtable_cli_cwd"
CLI_WORKDIR.mkdir(parents=True, exist_ok=True)

AUTH_HINTS = ("login", "auth", "unauthenticated", "credential", "api key", "sign in")


def resolve_cli_binary(binary_name: str) -> str | None:
    """Zoekt een lokale CLI-binary op in PATH én gangbare macOS/Linux installatiemappen."""
    if not binary_name:
        return None
    found = shutil.which(binary_name)
    if found:
        return found

    search_path = os.pathsep.join([os.environ.get("PATH", ""), *COMMON_BIN_DIRS])
    return shutil.which(binary_name, path=search_path)


class CLIProvider(BaseLLMProvider):
    """Roept lokaal geïnstalleerde en ingelogde `gemini` of `claude` CLI aan zonder extra API-kosten."""

    mode = "cli"

    def __init__(self, config: ProviderConfig, timeout_seconds: float = 65.0) -> None:
        self.config = config
        self.binary_name = (
            config.cli_binary.strip()
            or ("claude" if config.api_vendor == "claude" or config.agent_id == "claude" else "gemini")
        )
        self.model_name = config.model.strip() or f"{self.binary_name}-cli"
        self.timeout_seconds = timeout_seconds

    @property
    def _is_claude(self) -> bool:
        return "claude" in Path(self.binary_name).name.lower()

    def _resolve_binary(self) -> str:
        binary_path = resolve_cli_binary(self.binary_name)
        if not binary_path:
            raise CLIProviderError(
                f"CLI '{self.binary_name}' is niet geïnstalleerd of niet gevonden in PATH. "
                f"Installeer de {self.binary_name}-CLI of kies modus 'api' / 'mock' in Instellingen."
            )
        return binary_path

    @staticmethod
    def _turn_prompt(agent: AgentConfig, timeline: list[TimelineEntry]) -> str:
        transcript = format_timeline_for_llm(timeline)
        return (
            f"Shared conversation timeline so far:\n{transcript}\n\n"
            f"It is your turn ({agent.display_name}) to speak right now. "
            "Respond directly in character with 2 to 4 short spoken sentences and zero fluff."
        )

    @staticmethod
    def _env() -> dict[str, str]:
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join([env.get("PATH", ""), *COMMON_BIN_DIRS])
        CLI_WORKDIR.mkdir(parents=True, exist_ok=True)
        return env

    def _auth_or_generic_error(self, returncode: int | None, stderr: str, stdout: str) -> CLIProviderError:
        lower_err = f"{stderr} {stdout}".lower()
        if any(k in lower_err for k in AUTH_HINTS):
            return CLIProviderError(
                f"CLI '{self.binary_name}' is nog niet ingelogd. "
                f"Open je terminal, log eenmalig in met `{self.binary_name}` en probeer opnieuw."
            )
        detail = (stderr or stdout)[:260]
        return CLIProviderError(f"CLI '{self.binary_name}' faalde (exit {returncode}): {detail}")

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        if self._is_claude:
            parts = [delta async for delta in self.stream(agent, system_prompt, timeline)]
            text = "".join(parts).strip()
            if not text:
                raise CLIProviderError(f"CLI '{self.binary_name}' gaf een leeg antwoord terug.")
            return enforce_caveman_limits(text, max_sentences=4)

        binary_path = self._resolve_binary()
        cmd = self._build_command(binary_path, system_prompt, self._turn_prompt(agent, timeline))

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._env(),
                cwd=str(CLI_WORKDIR),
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
            raise CLIProviderError(f"Kon CLI '{self.binary_name}' niet starten: {exc}") from exc

        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            raise self._auth_or_generic_error(proc.returncode, stderr, stdout)
        if not stdout:
            raise CLIProviderError(f"CLI '{self.binary_name}' gaf een leeg antwoord terug.")

        return enforce_caveman_limits(stdout, max_sentences=4)

    async def stream(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> AsyncIterator[str]:
        if not self._is_claude:
            yield await self.generate(agent, system_prompt, timeline)
            return

        binary_path = self._resolve_binary()
        cmd = self._build_command(
            binary_path,
            system_prompt,
            self._turn_prompt(agent, timeline),
            streaming=True,
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._env(),
                cwd=str(CLI_WORKDIR),
                limit=4 * 1024 * 1024,
            )
        except OSError as exc:
            raise CLIProviderError(f"Kon CLI '{self.binary_name}' niet starten: {exc}") from exc

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout_seconds
        produced = False
        result_text = ""
        error_text = ""
        try:
            assert proc.stdout is not None
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise CLIProviderError(
                        f"CLI '{self.binary_name}' reageerde niet binnen {int(self.timeout_seconds)}s."
                    )
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
                if not line:
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                etype = event.get("type")
                if etype == "stream_event":
                    inner = event.get("event") or {}
                    delta = inner.get("delta") or {}
                    if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                        text = delta.get("text") or ""
                        if text:
                            produced = True
                            yield text
                elif etype == "result":
                    result_text = str(event.get("result") or "")
                    if event.get("is_error"):
                        error_text = result_text or "onbekende fout"
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError as exc:
            raise CLIProviderError(
                f"CLI '{self.binary_name}' reageerde niet binnen {int(self.timeout_seconds)}s."
            ) from exc
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

        if error_text or (proc.returncode not in (0, None) and not produced):
            stderr = ""
            if proc.stderr is not None:
                try:
                    stderr = (await asyncio.wait_for(proc.stderr.read(), timeout=1)).decode(
                        "utf-8", errors="replace"
                    )
                except (asyncio.TimeoutError, OSError):
                    stderr = ""
            raise self._auth_or_generic_error(proc.returncode, stderr.strip(), error_text)

        # Sommige CLI-versies sturen geen partial deltas: val dan terug op het eindresultaat.
        if not produced and result_text.strip():
            yield result_text

    def _build_command(
        self,
        binary_path: str,
        system_prompt: str,
        turn_prompt: str,
        streaming: bool = False,
    ) -> list[str]:
        model = self.config.model.strip()

        if self._is_claude:
            cmd = [
                binary_path,
                "-p",
                turn_prompt,
                "--system-prompt",
                system_prompt,
                "--no-session-persistence",
                "--tools",
                "",
                "--effort",
                "low",
                # Geen plugins/MCP-servers/hooks opstarten: scheelt ~1s per beurt.
                "--strict-mcp-config",
                "--mcp-config",
                '{"mcpServers":{}}',
                "--setting-sources",
                "",
                "--disable-slash-commands",
            ]
            if streaming:
                cmd.extend(["--output-format", "stream-json", "--include-partial-messages", "--verbose"])
            else:
                cmd.extend(["--output-format", "text"])
            # Live gesprek: standaard Haiku (snelste). Een Gemini-modelnaam uit de API-modus negeren.
            if not model or model.endswith("-cli") or model.startswith("gemini"):
                model = "haiku"
            cmd.extend(["--model", model])
            return cmd

        # Gemini CLI: snelle headless tekstmodus zonder workspace-trust prompt
        combined = f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\n---\n\n{turn_prompt}"
        cmd = [
            binary_path,
            "-p",
            combined,
            "-o",
            "text",
            "--skip-trust",
        ]
        if model and not model.endswith("-cli"):
            cmd.extend(["-m", model])
        return cmd
