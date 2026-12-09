"""Persistent configuration, profile paths, and secure auth token cache."""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from .errors import ValidationError

FLOW_MUSIC_ORIGIN = "https://www.flowmusic.app"

ALLOWED_CONFIG_KEYS: dict[str, str] = {
    "GMUSIC_PROFILE": "Default Chrome profile name (default: 'default').",
    "GMUSIC_OUTPUT_DIR": "Default directory for downloaded media files.",
    "GMUSIC_BROWSER_VISIBILITY": "Browser visibility mode: auto | headless | headed.",
    "GMUSIC_DEFAULT_MODEL": "Default Lyria model: lyria-3.5 | lyria-3-pro.",
    "GMUSIC_DEFAULT_FORMAT": "Default audio download format: wav | mp3 | m4a.",
    "GMUSIC_MAX_CREDITS": "Default maximum credits allowed per command.",
    "GMUSIC_TIMEOUT_SEC": "Generation and download timeout in seconds (default: 240).",
    "GMUSIC_PROXY": "Optional HTTP/SOCKS5 proxy URL for Chrome and API calls.",
    "GMUSIC_CHROME_PATH": "Optional explicit path to the Google Chrome binary.",
}


def gmusic_home() -> Path:
    """Return the platform-idiomatic gmusic data & configuration directory."""
    override = os.environ.get("GMUSIC_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "gmusic"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        return base / "gmusic"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "gmusic"


def env_file_path() -> Path:
    """Return the persistent `.env` file path under `gmusic_home()`."""
    return gmusic_home() / ".env"


def read_persisted_config() -> dict[str, str]:
    """Read key-value settings persisted in `gmusic_home() / '.env'`."""
    path = env_file_path()
    if not path.exists():
        return {}
    raw = dotenv_values(path)
    return {k: str(v) for k, v in raw.items() if k and v is not None}


def write_persisted_config(values: dict[str, str]) -> Path:
    """Atomically write persisted configuration to `.env` with `0600` permissions."""
    home = gmusic_home()
    home.mkdir(parents=True, exist_ok=True)
    path = env_file_path()
    lines = ["# Managed by `gmusic config`"]
    for key in sorted(values):
        val = values[key].replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{key}="{val}"')
    content = "\n".join(lines) + "\n"
    tmp = path.with_suffix(".env.tmp")
    tmp.write_text(content, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def set_config_value(key: str, value: str) -> Path:
    """Validate and persist a configuration key."""
    norm_key = key.strip().upper()
    if norm_key not in ALLOWED_CONFIG_KEYS:
        valid = ", ".join(sorted(ALLOWED_CONFIG_KEYS))
        raise ValidationError(
            f"Unknown config key '{key}'.",
            hint=f"Allowed keys: {valid}",
        )
    norm_val = value.strip()
    if norm_key == "GMUSIC_BROWSER_VISIBILITY" and norm_val not in {"auto", "headless", "headed"}:
        raise ValidationError("GMUSIC_BROWSER_VISIBILITY must be one of: auto, headless, headed.")
    if norm_key == "GMUSIC_DEFAULT_MODEL" and norm_val not in {"lyria-3.5", "lyria-3-pro"}:
        raise ValidationError("GMUSIC_DEFAULT_MODEL must be 'lyria-3.5' or 'lyria-3-pro'.")
    if norm_key == "GMUSIC_DEFAULT_FORMAT" and norm_val not in {"wav", "mp3", "m4a"}:
        raise ValidationError("GMUSIC_DEFAULT_FORMAT must be one of: wav, mp3, m4a.")
    if norm_key in {"GMUSIC_MAX_CREDITS", "GMUSIC_TIMEOUT_SEC"}:
        try:
            parsed = int(norm_val)
            if parsed < 0:
                raise ValueError
        except ValueError as exc:
            raise ValidationError(f"{norm_key} must be a non-negative integer.") from exc

    current = read_persisted_config()
    current[norm_key] = norm_val
    return write_persisted_config(current)


def unset_config_value(key: str) -> Path:
    """Remove a persisted configuration key."""
    norm_key = key.strip().upper()
    current = read_persisted_config()
    current.pop(norm_key, None)
    return write_persisted_config(current)


def get_effective_config() -> dict[str, str]:
    """Merge persisted `.env` settings with process environment overrides."""
    persisted = read_persisted_config()
    effective: dict[str, str] = {}
    for key in ALLOWED_CONFIG_KEYS:
        if key in os.environ and os.environ[key].strip() != "":
            effective[key] = os.environ[key].strip()
        elif key in persisted:
            effective[key] = persisted[key]
    return effective


@dataclass(frozen=True)
class RuntimeConfig:
    """Resolved runtime configuration for a CLI invocation."""

    home: Path
    profile: str
    output_dir: Path
    browser_visibility: str
    default_model: str
    default_format: str
    max_credits: int | None
    timeout_sec: int
    proxy: str | None
    chrome_path: str | None

    @classmethod
    def load(
        cls,
        *,
        profile: str | None = None,
        visibility: str | None = None,
        max_credits: int | None = None,
        timeout_sec: int | None = None,
        proxy: str | None = None,
    ) -> RuntimeConfig:
        cfg = get_effective_config()
        resolved_profile = (profile or cfg.get("GMUSIC_PROFILE") or "default").strip()
        if not resolved_profile or "/" in resolved_profile or "\\" in resolved_profile:
            raise ValidationError(f"Invalid profile name '{resolved_profile}'.")

        out_raw = cfg.get("GMUSIC_OUTPUT_DIR", "").strip()
        resolved_out = Path(out_raw).expanduser().resolve() if out_raw else Path.cwd()

        vis = (visibility or cfg.get("GMUSIC_BROWSER_VISIBILITY") or "auto").strip().lower()
        if vis not in {"auto", "headless", "headed"}:
            raise ValidationError(f"Invalid browser visibility '{vis}'. Expected auto|headless|headed.")

        default_model = cfg.get("GMUSIC_DEFAULT_MODEL", "lyria-3.5").strip().lower()
        default_format = cfg.get("GMUSIC_DEFAULT_FORMAT", "wav").strip().lower()

        resolved_max_credits = max_credits
        if resolved_max_credits is None and cfg.get("GMUSIC_MAX_CREDITS"):
            resolved_max_credits = int(cfg["GMUSIC_MAX_CREDITS"])

        resolved_timeout = timeout_sec if timeout_sec is not None else int(cfg.get("GMUSIC_TIMEOUT_SEC", "240"))
        resolved_proxy = (proxy or cfg.get("GMUSIC_PROXY") or "").strip() or None
        chrome_path = cfg.get("GMUSIC_CHROME_PATH", "").strip() or None

        return cls(
            home=gmusic_home(),
            profile=resolved_profile,
            output_dir=resolved_out,
            browser_visibility=vis,
            default_model=default_model,
            default_format=default_format,
            max_credits=resolved_max_credits,
            timeout_sec=resolved_timeout,
            proxy=resolved_proxy,
            chrome_path=chrome_path,
        )

    @property
    def profile_dir(self) -> Path:
        return self.home / "profiles" / self.profile

    @property
    def lock_path(self) -> Path:
        return self.home / "locks" / f"{self.profile}.lock"

    @property
    def auth_cache_file(self) -> Path:
        return self.home / "auth_cache" / f"{self.profile}.json"


def load_auth_cache(config: RuntimeConfig, *, max_age_sec: int = 2700) -> dict[str, Any] | None:
    """Load cached `/__api/` auth headers & cookies if still fresh (default 45 min)."""
    path = config.auth_cache_file
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_at = float(data.get("saved_at", 0))
        if time.time() - saved_at > max_age_sec:
            return None
        if not data.get("headers") and not data.get("cookies"):
            return None
        return data
    except Exception:
        return None


def save_auth_cache(config: RuntimeConfig, payload: dict[str, Any]) -> None:
    """Save captured `/__api/` auth headers & cookies with `0600` permissions."""
    path = config.auth_cache_file
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(payload)
    record["saved_at"] = time.time()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def clear_auth_cache(config: RuntimeConfig) -> None:
    """Delete cached auth headers for a profile."""
    try:
        config.auth_cache_file.unlink(missing_ok=True)
    except OSError:
        pass
