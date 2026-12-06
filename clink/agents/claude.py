"""Claude-specific CLI agent hooks."""

from __future__ import annotations

import json
import os
from pathlib import Path

from clink.models import ResolvedCLIRole
from clink.parsers.base import ParserError

from .base import AgentOutput, BaseCLIAgent

# Single source of truth for proxy / timezone / telemetry environment settings.
# PAL injects whatever this file currently contains into the CLI child process, so
# editing ~/.claude/settings.json takes effect on the next run without touching the
# PAL configuration or restarting the MCP server.
CLAUDE_SETTINGS_PATH = Path.home() / ".claude" / "settings.json"


class ClaudeAgent(BaseCLIAgent):
    """Claude CLI agent with system-prompt injection support."""

    def _build_command(
        self,
        *,
        role: ResolvedCLIRole,
        system_prompt: str | None,
        resume_session_id: str | None = None,
    ) -> list[str]:
        command = list(self.client.executable)
        command.extend(self.client.internal_args)
        command.extend(self.client.config_args)

        native_resume_requested = bool(resume_session_id) and not (
            "--resume" in self.client.config_args or "-r" in self.client.config_args
        )

        if native_resume_requested and resume_session_id:
            # Resume the underlying Claude Code session so the CLI reuses its own
            # conversation state and prompt cache instead of rebuilding it from a
            # fully reconstructed history prompt.
            command.extend(["--resume", resume_session_id])

        # Only inject the system prompt when starting a fresh session: on resume the
        # CLI replays the snapshot recorded for the original session, and appending it
        # again would invalidate the cached prefix.
        if not native_resume_requested and system_prompt and "--append-system-prompt" not in self.client.config_args:
            command.extend(["--append-system-prompt", system_prompt])

        command.extend(role.role_args)
        return command

    def _build_environment(self) -> dict[str, str]:
        """Build the child environment, mirroring the user's Claude settings.

        The user's proxy / timezone / telemetry switches live in
        ``~/.claude/settings.json``; mirroring them here means they are already in
        the OS-level environment when the CLI boots (earlier and more reliable than
        the CLI reading its own settings), and any later edit is picked up on the
        next run. ``client.env`` still wins so explicit PAL overrides keep working.
        """
        env = os.environ.copy()

        try:
            if CLAUDE_SETTINGS_PATH.is_file():
                data = json.loads(CLAUDE_SETTINGS_PATH.read_text(encoding="utf-8"))
                settings_env = data.get("env")
                if isinstance(settings_env, dict):
                    for key, value in settings_env.items():
                        if isinstance(key, str) and isinstance(value, str):
                            env[key] = value
        except Exception:
            self._logger.warning(
                "Failed to mirror %s env into the CLI process; falling back to inherited environment",
                CLAUDE_SETTINGS_PATH,
                exc_info=True,
            )

        env.update(self.client.env)
        return env

    def _recover_from_error(
        self,
        *,
        returncode: int,
        stdout: str,
        stderr: str,
        sanitized_command: list[str],
        duration_seconds: float,
        output_file_content: str | None,
    ) -> AgentOutput | None:
        try:
            parsed = self._parser.parse(stdout, stderr)
        except ParserError:
            return None

        return AgentOutput(
            parsed=parsed,
            sanitized_command=sanitized_command,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=duration_seconds,
            parser_name=self._parser.name,
            output_file_content=output_file_content,
        )
