"""Load and validate configuration from environment variables / `.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE_FILE = PROJECT_ROOT / "data" / "state.json"
DEFAULT_CANVAS_BASE_URL = "https://mango-cmu.instructure.com"
DEFAULT_POLL_INTERVAL_MINUTES = 5


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


def mask_token(token: str | None) -> str:
    """Return a log-safe representation of a secret (never the full value)."""
    if not token:
        return "<empty>"
    if len(token) <= 8:
        return "****"
    return f"****{token[-4:]}"


@dataclass(frozen=True)
class Config:
    discord_token: str = field(repr=False)
    discord_channel_id: int
    canvas_base_url: str
    canvas_token: str = field(repr=False)
    discord_guild_id: int | None = None
    poll_interval_minutes: int = DEFAULT_POLL_INTERVAL_MINUTES
    state_file: Path = DEFAULT_STATE_FILE
    log_level: str = "INFO"

    def safe_summary(self) -> str:
        return (
            f"canvas_base_url={self.canvas_base_url} "
            f"channel_id={self.discord_channel_id} "
            f"guild_id={self.discord_guild_id or '-'} "
            f"poll_interval={self.poll_interval_minutes}min "
            f"state_file={self.state_file} "
            f"discord_token={mask_token(self.discord_token)} "
            f"canvas_token={mask_token(self.canvas_token)}"
        )


def _parse_int(
    name: str,
    raw: str | None,
    errors: list[str],
    *,
    required: bool,
    default: int | None = None,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int | None:
    value = (raw or "").strip()
    if not value:
        if required:
            errors.append(f"{name} is required")
        return default
    try:
        parsed = int(value)
    except ValueError:
        errors.append(f"{name} must be an integer (got {value!r})")
        return default
    if min_value is not None and parsed < min_value:
        errors.append(f"{name} must be >= {min_value}")
        return default
    if max_value is not None and parsed > max_value:
        errors.append(f"{name} must be <= {max_value}")
        return default
    return parsed


def _normalize_base_url(raw: str, errors: list[str]) -> str:
    url = (raw or "").strip() or DEFAULT_CANVAS_BASE_URL
    url = url.rstrip("/")
    if url.endswith("/api/v1"):
        url = url[: -len("/api/v1")]
    if not url.startswith(("https://", "http://")):
        errors.append("CANVAS_BASE_URL must start with https://")
    return url


def load_config(
    env_file: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Config:
    """Build a validated :class:`Config`.

    If ``environ`` is given it is used as-is (handy for tests); otherwise the
    ``.env`` file is loaded into ``os.environ`` (existing variables win).
    """
    if environ is None:
        load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
        environ = os.environ

    errors: list[str] = []

    def required_str(name: str) -> str:
        value = (environ.get(name) or "").strip()
        if not value:
            errors.append(f"{name} is required")
        return value

    discord_token = required_str("DISCORD_TOKEN")
    canvas_token = required_str("CANVAS_TOKEN")
    channel_id = _parse_int(
        "DISCORD_CHANNEL_ID", environ.get("DISCORD_CHANNEL_ID"), errors, required=True, min_value=1
    )
    guild_id = _parse_int(
        "DISCORD_GUILD_ID", environ.get("DISCORD_GUILD_ID"), errors, required=False, min_value=1
    )
    poll_interval = _parse_int(
        "POLL_INTERVAL_MINUTES",
        environ.get("POLL_INTERVAL_MINUTES"),
        errors,
        required=False,
        default=DEFAULT_POLL_INTERVAL_MINUTES,
        min_value=1,
        max_value=1440,
    )
    base_url = _normalize_base_url(environ.get("CANVAS_BASE_URL", ""), errors)

    state_raw = (environ.get("STATE_FILE") or "").strip()
    state_file = Path(state_raw) if state_raw else DEFAULT_STATE_FILE
    if not state_file.is_absolute():
        state_file = PROJECT_ROOT / state_file

    log_level = (environ.get("LOG_LEVEL") or "INFO").strip().upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        errors.append("LOG_LEVEL must be one of DEBUG/INFO/WARNING/ERROR/CRITICAL")

    if errors:
        raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(errors))

    assert channel_id is not None and poll_interval is not None
    return Config(
        discord_token=discord_token,
        discord_channel_id=channel_id,
        canvas_base_url=base_url,
        canvas_token=canvas_token,
        discord_guild_id=guild_id,
        poll_interval_minutes=poll_interval,
        state_file=state_file,
        log_level=log_level,
    )

