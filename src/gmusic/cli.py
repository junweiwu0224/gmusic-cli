"""Command-line entrypoint for `gmusic` (Google Flow Music CLI).

Follows Google's official `gemini-api-cli` contract:
- Media commands write to disk and print ONLY the output path on `stdout` in text mode.
- Operational logs and progress messages go strictly to `stderr`.
- `--json` / `-o json` emits deterministic structured JSON metadata on `stdout`.
- `--dry-run` validates all constraints offline with 0 credit spend.
- Deterministic exit codes: 0 (OK), 1 (Runtime/API), 2 (Validation/Usage), 3 (Auth), 4 (Budget).
"""

from __future__ import annotations

import functools
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from . import __version__
from .api import FlowMusicApiClient
from .browser import interactive_login, logout_profile, verify_and_refresh_auth
from .config import (
    ALLOWED_CONFIG_KEYS,
    RuntimeConfig,
    env_file_path,
    get_effective_config,
    gmusic_home,
    load_auth_cache,
    read_persisted_config,
    set_config_value,
    unset_config_value,
)
from .driver import (
    create_video,
    download_video_asset,
    edit_song_details,
    generate_song,
    remix_song,
    run_producer,
    set_song_privacy,
    split_stems,
)
from .errors import ExitCode, GMusicError, ValidationError
from .models import (
    ComposeRequest,
    ProducerRequest,
    RemixRequest,
    StemsRequest,
    VideoRequest,
    parse_clip_ref,
    parse_duration_seconds,
    parse_region,
    validate_file_attachment,
)
from .skill import install_bundled_skill, read_bundled_skill


def _wants_json(as_json: bool, output_format: str | None) -> bool:
    return bool(as_json or (output_format and output_format.lower() == "json"))


def _emit_json(payload: Any) -> None:
    click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def _read_lyrics_input(
    lyrics: str | None,
    lyrics_file: Path | None,
    from_stdin: bool = False,
) -> str | None:
    sources = sum(bool(x) for x in (lyrics, lyrics_file, from_stdin))
    if sources > 1:
        raise ValidationError(
            "Pass only one of --lyrics, --lyrics-file, or --stdin."
        )
    if lyrics_file is not None:
        resolved = lyrics_file.expanduser().resolve()
        if not resolved.exists() or not resolved.is_file():
            raise ValidationError(f"Lyrics file does not exist: {resolved}")
        return resolved.read_text(encoding="utf-8")
    if from_stdin:
        if sys.stdin.isatty():
            raise ValidationError("--stdin was set, but stdin is an interactive terminal (no piped text).")
        return sys.stdin.read()
    return lyrics


def _output_options(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Attach standard `--json` and `-o / --output-format text|json` flags."""

    @click.option("--json", "as_json", is_flag=True, help="Output structured JSON metadata on stdout.")
    @click.option(
        "-o",
        "--output-format",
        type=click.Choice(["text", "json"], case_sensitive=False),
        default=None,
        help="Output format (Google CLI standard: text or json).",
    )
    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    return _wrapped


def _runtime_options(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Attach profile, visibility, proxy, and timeout overrides."""

    @click.option("--profile", default=None, help="Chrome profile name (default: 'default').")
    @click.option(
        "--visibility",
        type=click.Choice(["auto", "headless", "headed"], case_sensitive=False),
        default=None,
        help="Browser visibility mode.",
    )
    @click.option("--proxy", default=None, help="HTTP/SOCKS5 proxy URL.")
    @click.option("--timeout", "timeout_sec", type=int, default=None, help="Timeout in seconds.")
    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    return _wrapped


def _handle_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Convert `GMusicError` into deterministic exit codes and clean stderr/JSON envelopes."""

    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        json_mode = _wants_json(
            bool(kwargs.get("as_json")),
            kwargs.get("output_format"),
        )
        try:
            return fn(*args, **kwargs)
        except GMusicError as err:
            if json_mode:
                _emit_json(err.to_dict())
            else:
                click.echo(f"Error [{err.error_code}]: {err.message}", err=True)
                if err.hint:
                    click.echo(f"Hint: {err.hint}", err=True)
            sys.exit(int(err.exit_code))
        except Exception as exc:
            from .errors import BrowserError

            wrapped = BrowserError(str(exc))
            if json_mode:
                _emit_json(wrapped.to_dict())
            else:
                click.echo(f"Error [{wrapped.error_code}]: {wrapped.message}", err=True)
            sys.exit(int(wrapped.exit_code))

    return _wrapped


class GMusicGroup(click.Group):
    """Custom Click group ensuring parameter parsing errors return ExitCode.USAGE_ERROR (2)."""

    def main(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("standalone_mode", False)
        try:
            rv = super().main(*args, **kwargs)
            sys.exit(int(rv) if isinstance(rv, int) else 0)
        except click.ClickException as exc:
            exc.show(file=sys.stderr)
            sys.exit(int(exc.exit_code))
        except GMusicError as err:
            click.echo(f"Error [{err.error_code}]: {err.message}", err=True)
            if err.hint:
                click.echo(f"Hint: {err.hint}", err=True)
            sys.exit(int(err.exit_code))
        except KeyboardInterrupt:
            click.echo("\nInterrupted.", err=True)
            sys.exit(130)


@click.group(cls=GMusicGroup, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=__version__, prog_name="gmusic")
def cli() -> None:
    """gmusic: CLI and AI Agent Skill for Google Flow Music (Lyria 3.5).

    Compose studio songs, direct conversational Producer sessions, remix tracks
    (Cover, Extend, Replace, Trim), split 4-track stems, generate Social & Music
    videos, and download lossless WAV/MP3/M4A directly to disk.
    """


# =============================================================================
# 1. `gmusic auth`
# =============================================================================


@cli.group("auth")
def auth_group() -> None:
    """Authenticate and manage persistent Google Chrome profiles for Flow Music."""


@auth_group.command("login")
@_runtime_options
@_output_options
@_handle_errors
def auth_login(
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Open real Google Chrome (no automation flags) to sign in to Flow Music."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        proxy=proxy,
        timeout_sec=timeout_sec,
    )
    status = interactive_login(cfg, log_stderr=True)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, **status})
    else:
        who = status.get("username") or status.get("email") or cfg.profile
        credits = status.get("credits_remaining")
        credit_str = f" | 剩余积分: {credits}" if credits is not None else ""
        click.echo(f"✓ 登录成功: @{who} (profile: {cfg.profile}{credit_str})")


@auth_group.command("status")
@click.option("--refresh", is_flag=True, help="Force headless verification against Flow Music.")
@_runtime_options
@_output_options
@_handle_errors
def auth_status(
    refresh: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Check Flow Music login state, cached token health, and remaining credits."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        proxy=proxy,
        timeout_sec=timeout_sec,
    )
    if not cfg.profile_dir.exists():
        payload = {
            "ok": False,
            "authenticated": False,
            "profile": cfg.profile,
            "profile_dir": str(cfg.profile_dir),
            "hint": "Run `gmusic auth login` to sign in.",
        }
        if _wants_json(as_json, output_format):
            _emit_json(payload)
        else:
            click.echo(
                f"Not logged in (profile '{cfg.profile}' does not exist). Run `gmusic auth login`.",
                err=True,
            )
        sys.exit(int(ExitCode.AUTH_ERROR))

    if refresh or not load_auth_cache(cfg):
        status = verify_and_refresh_auth(cfg, headless=(cfg.browser_visibility != "headed"))
    else:
        api = FlowMusicApiClient(cfg)
        me = api.get_me()
        credits = api.get_credits()
        cached = load_auth_cache(cfg) or {}
        status = {
            "authenticated": True,
            "profile": cfg.profile,
            "profile_dir": str(cfg.profile_dir),
            "user_id": str(me.get("id") or cached.get("user_id") or ""),
            "username": me.get("username") or cached.get("username"),
            "email": me.get("email") or cached.get("email"),
            "credits_remaining": credits.get("credits_remaining"),
            "tokens_remaining": credits.get("tokens_remaining"),
            "cookie_count": len(cached.get("cookies") or {}),
        }

    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, **status})
    else:
        who = status.get("username") or status.get("email") or status.get("user_id") or "yes"
        click.echo(
            f"Profile: {status['profile']} | Account: {who} | Credits: {status.get('credits_remaining')}"
        )


@auth_group.command("logout")
@click.option("--wipe-profile", is_flag=True, help="Also delete the local Chrome profile directory.")
@_runtime_options
@_output_options
@_handle_errors
def auth_logout(
    wipe_profile: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Clear cached Flow Music bearer tokens (and optionally delete the Chrome profile)."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        proxy=proxy,
        timeout_sec=timeout_sec,
    )
    res = logout_profile(cfg, wipe_profile=wipe_profile)
    if _wants_json(as_json, output_format):
        _emit_json(res)
    else:
        msg = f"Cleared auth cache for profile '{cfg.profile}'."
        if res["profile_removed"]:
            msg += " Deleted Chrome profile directory."
        click.echo(msg)


# =============================================================================
# 2. `gmusic config`
# =============================================================================


@cli.group("config")
def config_group() -> None:
    """Inspect and persist `gmusic` configuration settings."""


@config_group.command("list")
@click.option("--effective", is_flag=True, help="Include environment variable overrides.")
@_output_options
@_handle_errors
def config_list(effective: bool, as_json: bool, output_format: str | None) -> None:
    """List persisted (or effective) configuration settings."""
    values = get_effective_config() if effective else read_persisted_config()
    if _wants_json(as_json, output_format):
        _emit_json(
            {
                "ok": True,
                "path": str(env_file_path()),
                "values": values,
                "allowed_keys": ALLOWED_CONFIG_KEYS,
            }
        )
    else:
        if not values:
            click.echo(f"No custom settings persisted ({env_file_path()}).")
            return
        for k, v in sorted(values.items()):
            click.echo(f"{k}={v}")


@config_group.command("get")
@click.argument("key")
@_output_options
@_handle_errors
def config_get(key: str, as_json: bool, output_format: str | None) -> None:
    """Get the effective value for a configuration key."""
    norm = key.strip().upper()
    if norm not in ALLOWED_CONFIG_KEYS:
        raise ValidationError(
            f"Unknown config key '{key}'.",
            hint=f"Allowed keys: {', '.join(sorted(ALLOWED_CONFIG_KEYS))}",
        )
    val = get_effective_config().get(norm)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "key": norm, "value": val})
    elif val is not None:
        click.echo(val)


@config_group.command("set")
@click.argument("key")
@click.argument("value")
@_output_options
@_handle_errors
def config_set(key: str, value: str, as_json: bool, output_format: str | None) -> None:
    """Validate and persist a configuration key in `.env`."""
    path = set_config_value(key, value)
    norm = key.strip().upper()
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "key": norm, "value": value.strip(), "path": str(path)})
    else:
        click.echo(f"{norm}={value.strip()}")


@config_group.command("unset")
@click.argument("key")
@_output_options
@_handle_errors
def config_unset(key: str, as_json: bool, output_format: str | None) -> None:
    """Remove a persisted configuration key."""
    path = unset_config_value(key)
    norm = key.strip().upper()
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "unset": norm, "path": str(path)})
    else:
        click.echo(f"Unset {norm}")


@config_group.command("path")
@_output_options
def config_path(as_json: bool, output_format: str | None) -> None:
    """Print the platform configuration directory and `.env` file path."""
    home = gmusic_home()
    env_p = env_file_path()
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "home": str(home), "env_file": str(env_p)})
    else:
        click.echo(str(env_p))


# =============================================================================
# 3. `gmusic credits`
# =============================================================================


@cli.command("credits")
@click.option("--subscription", is_flag=True, help="Also fetch subscription plan details.")
@click.option("--social-quota", is_flag=True, help="Also fetch daily free Social Video quota.")
@_runtime_options
@_output_options
@_handle_errors
def credits_cmd(
    subscription: bool,
    social_quota: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Query exact Flow Music credit balance (`1 credit = 12 tokens`) and quotas."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        proxy=proxy,
        timeout_sec=timeout_sec,
    )
    api = FlowMusicApiClient(cfg)
    payload: dict[str, Any] = {"ok": True, **api.get_credits()}
    if subscription:
        payload["subscription"] = api.get_subscription()
    if social_quota:
        payload["social_video_quota"] = api.get_social_video_quota()

    if _wants_json(as_json, output_format):
        _emit_json(payload)
    else:
        click.echo(
            f"Credits remaining: {payload.get('credits_remaining')} "
            f"(tokens: {payload.get('tokens_remaining')})"
        )


# =============================================================================
# 4. `gmusic generate` (Full Compose + Hidden Advanced Dynamics)
# =============================================================================


@cli.command("generate")
@click.option("-s", "--sound", required=True, help="Sound description (genre, instruments, BPM/key, vocal tone, structure; max 3000 chars).")
@click.option("-l", "--lyrics", default=None, help="Song lyrics with section headers like [Verse 1], [Chorus] (max 3000 chars).")
@click.option("-f", "--lyrics-file", type=click.Path(path_type=Path), default=None, help="Read lyrics from a UTF-8 text file.")
@click.option("--stdin", "from_stdin", is_flag=True, help="Read lyrics from standard input.")
@click.option("--instrumental", is_flag=True, help="Enable pure instrumental mode (disables vocals/lyrics).")
@click.option("--bpm", type=int, default=None, help="Advanced Dynamics: exact BPM (1..999).")
@click.option("--length", "length_raw", default=None, help="Advanced Dynamics: target duration in seconds or M:SS (0..180s; Lyria 3.5 non-zero min is 60s / 1:00).")
@click.option("--seed", type=int, default=None, help="Advanced Dynamics: deterministic integer seed.")
@click.option(
    "--model",
    type=click.Choice(["lyria-3.5", "lyria-3-pro"], case_sensitive=False),
    default=None,
    help="Lyria generation model (default: lyria-3.5).",
)
@click.option("-t", "--title", default=None, help="Optional song title (max 100 chars).")
@click.option("--cover-image", type=click.Path(path_type=Path), default=None, help="Upload local PNG/JPEG cover art (max 5 MB).")
@click.option("--cover-prompt", default=None, help="Generate AI cover art from an image prompt.")
@click.option(
    "--format",
    "audio_format",
    type=click.Choice(["wav", "mp3", "m4a"], case_sensitive=False),
    default=None,
    help="Audio download format (default: wav).",
)
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None, help="Destination file or directory path.")
@click.option("--max-credits", type=int, default=None, help="Abort with exit code 4 if estimated spend exceeds this cap.")
@click.option("--dry-run", is_flag=True, help="Validate all Compose & Lyria 3.5 constraints offline (0 credits spent).")
@_runtime_options
@_output_options
@_handle_errors
def generate_cmd(
    sound: str,
    lyrics: str | None,
    lyrics_file: Path | None,
    from_stdin: bool,
    instrumental: bool,
    bpm: int | None,
    length_raw: str | None,
    seed: int | None,
    model: str | None,
    title: str | None,
    cover_image: Path | None,
    cover_prompt: str | None,
    audio_format: str | None,
    out_path: Path | None,
    max_credits: int | None,
    dry_run: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Compose a new song via Flow Music's Compose + Advanced Dynamics panel and download it."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        max_credits=max_credits,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    resolved_lyrics = _read_lyrics_input(lyrics, lyrics_file, from_stdin)
    length_s = int(round(parse_duration_seconds(length_raw))) if length_raw is not None else None

    req = ComposeRequest(
        sound=sound,
        lyrics=resolved_lyrics,
        instrumental=instrumental,
        bpm=bpm,
        length_s=length_s,
        seed=seed,
        model=(model or cfg.default_model).lower(),  # type: ignore[arg-type]
        title=title,
        cover_image=cover_image,
        cover_prompt=cover_prompt,
        audio_format=(audio_format or cfg.default_format).lower(),  # type: ignore[arg-type]
        out_path=out_path,
    )

    if cfg.max_credits is not None and req.estimated_credits > cfg.max_credits:
        from .errors import BudgetError

        raise BudgetError(
            f"Estimated spend ({req.estimated_credits} credits) exceeds --max-credits ({cfg.max_credits})."
        )

    if dry_run:
        plan = {"ok": True, "dry_run": True, **req.to_plan_dict()}
        if _wants_json(as_json, output_format):
            _emit_json(plan)
        else:
            click.echo(
                f"Dry-run OK: model={req.model} format={req.audio_format} "
                f"bpm={req.bpm or 'Auto'} length={req.length_s or 'Auto'} "
                f"estimated_credits={req.estimated_credits}"
            )
        return

    api = FlowMusicApiClient(cfg)
    result = generate_song(cfg, api, req)
    if _wants_json(as_json, output_format):
        _emit_json(result)
    else:
        click.echo(result["path"])


# =============================================================================
# 5. `gmusic producer` (Conversational Co-Producer & 3-Brain Chat Settings)
# =============================================================================


@cli.command("producer")
@click.argument("prompt_arg", required=False)
@click.option("-p", "--prompt", "prompt_opt", default=None, help="Message to send to Producer (max 40,000 chars).")
@click.option("--session-id", default=None, help="Continue an existing Producer conversation ID.")
@click.option(
    "--instrument",
    type=click.Choice(["lyria-3.5", "lyria-3-pro"], case_sensitive=False),
    default=None,
    help="Chat Settings -> Instrument model.",
)
@click.option(
    "--ghostwriter",
    type=click.Choice(["standard", "pro"], case_sensitive=False),
    default=None,
    help="Chat Settings -> Ghostwriter lyric brain ('pro' enables deep-thinking lyric composition).",
)
@click.option(
    "--thinking",
    type=click.Choice(["standard", "fast"], case_sensitive=False),
    default=None,
    help="Chat Settings -> Producer reasoning brain.",
)
@click.option("--instructions", default=None, help="Customize Producer global instructions (max 10,000 chars).")
@click.option("--ref-audio", type=click.Path(path_type=Path), default=None, help="Attach reference audio file (max 40 MB).")
@click.option("--ref-image", type=click.Path(path_type=Path), default=None, help="Attach reference image file (max 5 MB).")
@click.option("--download", "download_tracks", is_flag=True, help="Download any tracks generated in Producer's response.")
@click.option(
    "--format",
    "audio_format",
    type=click.Choice(["wav", "mp3", "m4a"], case_sensitive=False),
    default=None,
    help="Download format when --download is set.",
)
@click.option("--out-dir", type=click.Path(path_type=Path), default=None, help="Directory for downloaded tracks.")
@click.option("--max-credits", type=int, default=None, help="Maximum credit budget cap.")
@click.option("--dry-run", is_flag=True, help="Validate Producer options and attachments offline (0 credits).")
@_runtime_options
@_output_options
@_handle_errors
def producer_cmd(
    prompt_arg: str | None,
    prompt_opt: str | None,
    session_id: str | None,
    instrument: str | None,
    ghostwriter: str | None,
    thinking: str | None,
    instructions: str | None,
    ref_audio: Path | None,
    ref_image: Path | None,
    download_tracks: bool,
    audio_format: str | None,
    out_dir: Path | None,
    max_credits: int | None,
    dry_run: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Chat with Flow Music Producer, upload audio/image references, or configure Chat Settings."""
    if prompt_arg and prompt_opt:
        raise ValidationError("Pass the prompt either as a positional argument or via --prompt, not both.")
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        max_credits=max_credits,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    req = ProducerRequest(
        prompt=prompt_opt or prompt_arg,
        session_id=session_id,
        instrument=instrument.lower() if instrument else None,  # type: ignore[arg-type]
        ghostwriter=ghostwriter.lower() if ghostwriter else None,  # type: ignore[arg-type]
        thinking=thinking.lower() if thinking else None,  # type: ignore[arg-type]
        instructions=instructions,
        ref_audio=ref_audio,
        ref_image=ref_image,
        download_tracks=download_tracks,
        audio_format=(audio_format or cfg.default_format).lower(),  # type: ignore[arg-type]
        out_dir=out_dir,
    )

    if cfg.max_credits is not None and req.estimated_credits > cfg.max_credits:
        from .errors import BudgetError

        raise BudgetError(
            f"Estimated spend ({req.estimated_credits} credits) exceeds --max-credits ({cfg.max_credits})."
        )

    if dry_run:
        plan = {"ok": True, "dry_run": True, **req.to_plan_dict()}
        if _wants_json(as_json, output_format):
            _emit_json(plan)
        else:
            click.echo(f"Dry-run OK: action=producer estimated_credits={req.estimated_credits}")
        return

    api = FlowMusicApiClient(cfg)
    result = run_producer(cfg, api, req)
    if _wants_json(as_json, output_format):
        _emit_json(result)
    elif result.get("path"):
        click.echo(result["path"])
    else:
        click.echo(result.get("session_url") or "Producer updated.")


# =============================================================================
# 6. `gmusic remix` (Cover, Extend, Replace, Trim, Use-Prompt, Safe Variation)
# =============================================================================


@cli.command("remix")
@click.argument("clip_ref")
@click.option(
    "-m",
    "--mode",
    required=True,
    type=click.Choice(
        ["cover", "extend", "replace", "trim", "use-prompt", "variation"],
        case_sensitive=False,
    ),
    help="Remix mode.",
)
@click.option("-i", "--instruction", default=None, help="Remix sound/arrangement instruction (Cover, Extend, Replace).")
@click.option("-l", "--lyrics", default=None, help="Updated lyrics text.")
@click.option("-f", "--lyrics-file", type=click.Path(path_type=Path), default=None, help="Read updated lyrics from file.")
@click.option("--strength", type=float, default=0.5, show_default=True, help="Cover transformation strength (0.00 = closer to original .. 1.00 = more divergent).")
@click.option("--extend-from", default=None, help="Extend start timestamp in seconds or M:SS.")
@click.option("--extend-length", default=None, help="Extension duration in seconds or M:SS (required for --mode extend).")
@click.option(
    "--region",
    "region_specs",
    multiple=True,
    help="Replace time region START-END (repeatable, e.g. `--region 1:09-1:39`).",
)
@click.option("--trim-start", default=None, help="Trim start timestamp in seconds or M:SS.")
@click.option("--trim-end", default=None, help="Trim end timestamp in seconds or M:SS.")
@click.option("--loop", is_flag=True, help="Enable Loop switch in Trim mode.")
@click.option("--seed", type=int, default=None, help="Deterministic integer seed.")
@click.option("-t", "--title", default=None, help="Optional title for the remixed track.")
@click.option("-y", "--yes", is_flag=True, help="Confirm immediate credit spend for `--mode variation` (which has no UI confirmation dialog).")
@click.option(
    "--format",
    "audio_format",
    type=click.Choice(["wav", "mp3", "m4a"], case_sensitive=False),
    default=None,
    help="Audio download format (default: wav).",
)
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None, help="Destination file or directory path.")
@click.option("--max-credits", type=int, default=None, help="Maximum credit budget cap.")
@click.option("--dry-run", is_flag=True, help="Validate all Remix arguments offline (0 credits spent).")
@_runtime_options
@_output_options
@_handle_errors
def remix_cmd(
    clip_ref: str,
    mode: str,
    instruction: str | None,
    lyrics: str | None,
    lyrics_file: Path | None,
    strength: float,
    extend_from: str | None,
    extend_length: str | None,
    region_specs: tuple[str, ...],
    trim_start: str | None,
    trim_end: str | None,
    loop: bool,
    seed: int | None,
    title: str | None,
    yes: bool,
    audio_format: str | None,
    out_path: Path | None,
    max_credits: int | None,
    dry_run: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Remix an existing song: Cover, Extend, Replace regions, Trim, inspect prompt, or Variation."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        max_credits=max_credits,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    resolved_lyrics = _read_lyrics_input(lyrics, lyrics_file, False)
    parsed_regions = [parse_region(spec) for spec in region_specs]

    req = RemixRequest(
        clip_id=clip_ref,
        mode=mode.lower(),  # type: ignore[arg-type]
        instruction=instruction,
        lyrics=resolved_lyrics,
        strength=strength,
        extend_from_s=parse_duration_seconds(extend_from) if extend_from is not None else None,
        extend_length_s=parse_duration_seconds(extend_length) if extend_length is not None else None,
        regions=parsed_regions,
        trim_start_s=parse_duration_seconds(trim_start) if trim_start is not None else None,
        trim_end_s=parse_duration_seconds(trim_end) if trim_end is not None else None,
        loop=loop,
        seed=seed,
        title=title,
        yes=yes,
        dry_run=dry_run,
        audio_format=(audio_format or cfg.default_format).lower(),  # type: ignore[arg-type]
        out_path=out_path,
    )

    if cfg.max_credits is not None and req.estimated_credits > cfg.max_credits:
        from .errors import BudgetError

        raise BudgetError(
            f"Estimated spend ({req.estimated_credits} credits) exceeds --max-credits ({cfg.max_credits})."
        )

    if dry_run:
        plan = {"ok": True, "dry_run": True, **req.to_plan_dict()}
        if _wants_json(as_json, output_format):
            _emit_json(plan)
        else:
            click.echo(
                f"Dry-run OK: remix mode={req.mode} clip={req.clip_id} "
                f"estimated_credits={req.estimated_credits}"
            )
        return

    api = FlowMusicApiClient(cfg)
    result = remix_song(cfg, api, req)
    if _wants_json(as_json, output_format) or req.mode == "use-prompt":
        _emit_json(result)
    else:
        click.echo(result["path"])


# =============================================================================
# 7. `gmusic stems` (4-Track Stem Separation)
# =============================================================================


@cli.command("stems")
@click.argument("clip_ref")
@click.option(
    "--format",
    "audio_format",
    type=click.Choice(["wav", "mp3", "m4a"], case_sensitive=False),
    default=None,
    help="Audio format for separated stems (default: wav).",
)
@click.option("--out-dir", type=click.Path(path_type=Path), default=None, help="Directory to write vocals, drums, bass, and other stems.")
@click.option("--max-credits", type=int, default=None, help="Maximum credit budget cap.")
@click.option("--dry-run", is_flag=True, help="Validate stem extraction parameters offline (0 credits).")
@_runtime_options
@_output_options
@_handle_errors
def stems_cmd(
    clip_ref: str,
    audio_format: str | None,
    out_dir: Path | None,
    max_credits: int | None,
    dry_run: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Split a song into 4 isolated stems (vocals, drums, bass, other) and download all tracks."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        max_credits=max_credits,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    req = StemsRequest(
        clip_id=clip_ref,
        audio_format=(audio_format or cfg.default_format).lower(),  # type: ignore[arg-type]
        out_dir=out_dir,
    )

    if cfg.max_credits is not None and req.estimated_credits > cfg.max_credits:
        from .errors import BudgetError

        raise BudgetError(
            f"Estimated spend ({req.estimated_credits} credits) exceeds --max-credits ({cfg.max_credits})."
        )

    if dry_run:
        plan = {"ok": True, "dry_run": True, **req.to_plan_dict()}
        if _wants_json(as_json, output_format):
            _emit_json(plan)
        else:
            click.echo(f"Dry-run OK: stems clip={req.clip_id} format={req.audio_format}")
        return

    api = FlowMusicApiClient(cfg)
    result = split_stems(cfg, api, req)
    if _wants_json(as_json, output_format):
        _emit_json(result)
    else:
        click.echo(result["out_dir"])


# =============================================================================
# 8. `gmusic video` (Social Video 10 Free/Day, Full Music Video, List, Download)
# =============================================================================


@cli.group("video")
def video_group() -> None:
    """Generate and download Flow Music Social videos (10 free/day) and full Music videos."""


@video_group.command("social")
@click.argument("clip_ref")
@click.option(
    "--length",
    "length_s",
    type=click.Choice(["8", "15"]),
    default="15",
    show_default=True,
    help="Social video clip length in seconds (8s or 15s).",
)
@click.option(
    "--template",
    type=click.Choice(["modern", "player", "simple", "ai"], case_sensitive=False),
    default="modern",
    show_default=True,
    help="Visual style: 'modern'|'player'|'simple' instant lyric visualizer MP4, or 'ai' (8s/15s AI hook video, 10 free/day).",
)
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None, help="Destination `.mp4` path.")
@click.option("--max-credits", type=int, default=None, help="Maximum credit budget cap.")
@click.option("--dry-run", is_flag=True, help="Validate Social video settings offline (0 credits).")
@_runtime_options
@_output_options
@_handle_errors
def video_social_cmd(
    clip_ref: str,
    length_s: str,
    template: str,
    out_path: Path | None,
    max_credits: int | None,
    dry_run: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Create an 8s or 15s Social video (10 free/day on Flow Music) and download `.mp4`."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        max_credits=max_credits,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    req = VideoRequest(
        mode="social",
        clip_id=clip_ref,
        length_s=int(length_s),  # type: ignore[arg-type]
        template=template.lower(),  # type: ignore[arg-type]
        out_path=out_path,
    )
    if dry_run:
        plan = {"ok": True, "dry_run": True, **req.to_plan_dict()}
        if _wants_json(as_json, output_format):
            _emit_json(plan)
        else:
            click.echo(
                f"Dry-run OK: social video clip={req.clip_id} length={req.length_s}s template={req.template}"
            )
        return

    api = FlowMusicApiClient(cfg)
    result = create_video(cfg, api, req)
    if _wants_json(as_json, output_format):
        _emit_json(result)
    else:
        click.echo(result["path"])


@video_group.command("music-video")
@click.argument("clip_ref")
@click.option("-p", "--prompt", default=None, help="Visual direction / storyboard prompt for the Music Video.")
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None, help="Destination `.mp4` path.")
@click.option("--max-credits", type=int, default=None, help="Maximum credit budget cap.")
@click.option("--dry-run", is_flag=True, help="Validate Music video request offline (0 credits).")
@_runtime_options
@_output_options
@_handle_errors
def video_mv_cmd(
    clip_ref: str,
    prompt: str | None,
    out_path: Path | None,
    max_credits: int | None,
    dry_run: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Direct a full Music Video for a Flow Music track and download `.mp4`."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        max_credits=max_credits,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    req = VideoRequest(
        mode="music-video",
        clip_id=clip_ref,
        prompt=prompt,
        out_path=out_path,
    )
    if cfg.max_credits is not None and req.estimated_credits > cfg.max_credits:
        from .errors import BudgetError

        raise BudgetError(
            f"Estimated spend ({req.estimated_credits} credits) exceeds --max-credits ({cfg.max_credits})."
        )

    if dry_run:
        plan = {"ok": True, "dry_run": True, **req.to_plan_dict()}
        if _wants_json(as_json, output_format):
            _emit_json(plan)
        else:
            click.echo(
                f"Dry-run OK: music-video clip={req.clip_id} estimated_credits={req.estimated_credits}"
            )
        return

    api = FlowMusicApiClient(cfg)
    result = create_video(cfg, api, req)
    if _wants_json(as_json, output_format):
        _emit_json(result)
    else:
        click.echo(result["path"])


@video_group.command("list")
@click.option("--limit", type=int, default=20, show_default=True, help="Maximum videos to list.")
@click.option("--offset", type=int, default=0, show_default=True, help="Pagination offset.")
@click.option("--quota", is_flag=True, help="Also include daily free Social video quota.")
@_runtime_options
@_output_options
@_handle_errors
def video_list_cmd(
    limit: int,
    offset: int,
    quota: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """List generated Music & Social videos in `/library/videos`."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    api = FlowMusicApiClient(cfg)
    videos = api.list_music_videos(limit=limit, offset=offset)
    payload: dict[str, Any] = {"ok": True, "videos": videos}
    if quota:
        payload["social_quota"] = api.get_social_video_quota()

    if _wants_json(as_json, output_format):
        _emit_json(payload)
    else:
        _emit_json(payload["videos"])


@video_group.command("download")
@click.argument("video_id_or_url")
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None, help="Destination `.mp4` path.")
@_runtime_options
@_output_options
@_handle_errors
def video_download_cmd(
    video_id_or_url: str,
    out_path: Path | None,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Download an existing Music or Social video `.mp4` by video ID or URL."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    api = FlowMusicApiClient(cfg)
    res = download_video_asset(api, video_id_or_url, out_path)
    if _wants_json(as_json, output_format):
        _emit_json(res)
    else:
        click.echo(res["path"])


# =============================================================================
# 9. `gmusic songs` & `gmusic download`
# =============================================================================


@cli.group("songs")
def songs_group() -> None:
    """Inspect, edit details, and manage privacy of songs in your Flow Music library."""


@songs_group.command("list")
@click.option("--limit", type=int, default=20, show_default=True, help="Maximum songs to return.")
@click.option("--public-only", is_flag=True, help="Only list published public songs.")
@_runtime_options
@_output_options
@_handle_errors
def songs_list_cmd(
    limit: int,
    public_only: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """List songs in your personal Flow Music library (0 credits)."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    api = FlowMusicApiClient(cfg)
    songs = api.list_songs(limit=limit, public_only=public_only)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "count": len(songs), "songs": songs})
    else:
        if not songs:
            click.echo("No songs found in library.")
            return
        for s in songs:
            dur = f"{s['duration_s']}s" if s.get("duration_s") is not None else "?"
            click.echo(f"{s['clip_id']}  {dur:>7}  {s.get('title')}  ({s.get('song_url')})")


@songs_group.command("get")
@click.argument("clip_ref")
@_runtime_options
@_output_options
@_handle_errors
def songs_get_cmd(
    clip_ref: str,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Fetch full prompt, lyrics, duration, and stream URLs for a song clip."""
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    api = FlowMusicApiClient(cfg)
    meta = api.get_clip(clip_ref)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "song": meta})
    else:
        click.echo(f"Title:    {meta.get('title')}")
        click.echo(f"Clip ID:  {meta.get('clip_id')}")
        click.echo(f"Duration: {meta.get('duration_s')}s ({meta.get('status')})")
        click.echo(f"URL:      {meta.get('song_url')}")
        if meta.get("sound_prompt"):
            click.echo(f"Sound:    {meta['sound_prompt']}")
        if meta.get("lyrics"):
            click.echo(f"\nLyrics:\n{meta['lyrics']}")


@songs_group.command("edit-details")
@click.argument("clip_ref")
@click.option("-t", "--title", default=None, help="New song title (max 100 chars).")
@click.option("-l", "--lyrics", default=None, help="Updated displayed lyrics.")
@click.option("-f", "--lyrics-file", type=click.Path(path_type=Path), default=None, help="Read displayed lyrics from file.")
@click.option("--cover-image", type=click.Path(path_type=Path), default=None, help="New cover art PNG/JPEG (max 5 MB).")
@_runtime_options
@_output_options
@_handle_errors
def songs_edit_details_cmd(
    clip_ref: str,
    title: str | None,
    lyrics: str | None,
    lyrics_file: Path | None,
    cover_image: Path | None,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Edit a song's Name, Cover art, or Displayed lyrics (`Details -> Edit details`)."""
    parse_clip_ref(clip_ref)
    resolved_lyrics = _read_lyrics_input(lyrics, lyrics_file, False)
    if title is None and resolved_lyrics is None and cover_image is None:
        raise ValidationError("Pass at least one of --title, --lyrics / --lyrics-file, or --cover-image.")
    if title is not None and len(title) > 100:
        raise ValidationError("--title cannot exceed 100 characters.")
    validated_cover = None
    if cover_image is not None:
        validated_cover = validate_file_attachment(
            cover_image,
            kind="image",
            max_bytes=5 * 1024 * 1024,
            allowed_exts={".png", ".jpg", ".jpeg", ".webp"},
        )
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    res = edit_song_details(
        cfg,
        clip_ref,
        title=title,
        displayed_lyrics=resolved_lyrics,
        cover_image=validated_cover,
    )
    if _wants_json(as_json, output_format):
        _emit_json(res)
    else:
        click.echo(f"Updated song details for {res['clip_id']}.")


@songs_group.command("privacy")
@click.argument("clip_ref")
@click.option(
    "--visibility",
    "privacy_level",
    required=True,
    type=click.Choice(["only-me", "link-only", "public"], case_sensitive=False),
    help="Song visibility level.",
)
@click.option(
    "--allow-remix/--no-allow-remix",
    default=None,
    help="Toggle 'Allow community remix'.",
)
@_runtime_options
@_output_options
@_handle_errors
def songs_privacy_cmd(
    clip_ref: str,
    privacy_level: str,
    allow_remix: bool | None,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Update song privacy (`only-me`, `link-only`, `public`) and community remix permission."""
    parse_clip_ref(clip_ref)
    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    res = set_song_privacy(
        cfg,
        clip_ref,
        visibility=privacy_level.lower(),  # type: ignore[arg-type]
        allow_remix=allow_remix,
    )
    if _wants_json(as_json, output_format):
        _emit_json(res)
    else:
        click.echo(f"Updated privacy for {res['clip_id']} -> {res['visibility']}.")


@cli.command("download")
@click.argument("clip_refs", nargs=-1, required=True)
@click.option(
    "--format",
    "audio_format",
    type=click.Choice(["wav", "mp3", "m4a"], case_sensitive=False),
    default=None,
    help="Audio format (wav, mp3, or m4a; default: wav).",
)
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None, help="Output file or directory path.")
@click.option("--batch", is_flag=True, help="Bundle multiple clips into a single archive via `/__api/batch-download-clip`.")
@_runtime_options
@_output_options
@_handle_errors
def download_cmd(
    clip_refs: tuple[str, ...],
    audio_format: str | None,
    out_path: Path | None,
    batch: bool,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Download one or more Flow Music songs by clip UUID or song URL (0 credits).

    Prints ONLY the saved local file path on stdout in text mode so it pipes cleanly.
    """
    for ref in clip_refs:
        parse_clip_ref(ref)

    cfg = RuntimeConfig.load(
        profile=profile,
        visibility=visibility,
        timeout_sec=timeout_sec,
        proxy=proxy,
    )
    fmt = (audio_format or cfg.default_format).lower()
    api = FlowMusicApiClient(cfg)

    if batch or len(clip_refs) > 1 and (out_path and out_path.suffix.lower() == ".zip"):
        res = api.batch_download_clips(
            list(clip_refs),
            out_path=out_path,
            audio_format=fmt,  # type: ignore[arg-type]
        )
        if _wants_json(as_json, output_format):
            _emit_json({"ok": True, **res})
        else:
            click.echo(res["path"])
        return

    if len(clip_refs) == 1:
        res = api.download_clip(
            clip_refs[0],
            audio_format=fmt,  # type: ignore[arg-type]
            out_path=out_path,
        )
        if _wants_json(as_json, output_format):
            _emit_json({"ok": True, **res})
        else:
            click.echo(res["path"])
        return

    # Multiple individual downloads into a directory
    results = []
    for ref in clip_refs:
        results.append(
            api.download_clip(
                ref,
                audio_format=fmt,  # type: ignore[arg-type]
                out_path=out_path,
            )
        )
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "count": len(results), "files": results})
    else:
        for item in results:
            click.echo(item["path"])


# =============================================================================
# 10. Workspace & Discovery Commands (`sessions`, `playlists`, `projects`, `spaces`, `turntable`)
# =============================================================================


@cli.command("sessions")
@click.option("--limit", type=int, default=20, show_default=True, help="Maximum sessions to list.")
@click.option("--offset", type=int, default=0, show_default=True, help="Pagination offset.")
@_runtime_options
@_output_options
@_handle_errors
def sessions_cmd(
    limit: int,
    offset: int,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """List recent Producer conversations (`GET /__api/conversations`)."""
    cfg = RuntimeConfig.load(profile=profile, visibility=visibility, timeout_sec=timeout_sec, proxy=proxy)
    data = FlowMusicApiClient(cfg).list_sessions(limit=limit, offset=offset)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "sessions": data})
    else:
        _emit_json(data)


@cli.command("playlists")
@click.option("--favorites", is_flag=True, help="Filter favorite playlists.")
@click.option("--public", is_flag=True, help="Filter public playlists.")
@click.option("--limit", type=int, default=20, show_default=True, help="Maximum playlists to list.")
@click.option("--offset", type=int, default=0, show_default=True, help="Pagination offset.")
@_runtime_options
@_output_options
@_handle_errors
def playlists_cmd(
    favorites: bool,
    public: bool,
    limit: int,
    offset: int,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """List playlists in your Flow Music library (`/library/playlists`)."""
    cfg = RuntimeConfig.load(profile=profile, visibility=visibility, timeout_sec=timeout_sec, proxy=proxy)
    data = FlowMusicApiClient(cfg).list_playlists(
        favorites=favorites,
        public=public,
        limit=limit,
        offset=offset,
    )
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "playlists": data})
    else:
        _emit_json(data)


@cli.command("projects")
@click.option("--limit", type=int, default=20, show_default=True, help="Maximum projects to list.")
@click.option("--offset", type=int, default=0, show_default=True, help="Pagination offset.")
@_runtime_options
@_output_options
@_handle_errors
def projects_cmd(
    limit: int,
    offset: int,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """List Flow Music multi-track projects (`/projects`)."""
    cfg = RuntimeConfig.load(profile=profile, visibility=visibility, timeout_sec=timeout_sec, proxy=proxy)
    data = FlowMusicApiClient(cfg).list_projects(limit=limit, offset=offset)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "projects": data})
    else:
        _emit_json(data)


@cli.command("spaces")
@click.option(
    "--kind",
    type=click.Choice(["spaces", "plugins"], case_sensitive=False),
    default="spaces",
    show_default=True,
    help="'spaces' (interactive frontend audio components) or 'plugins' (VST instruments & effects).",
)
@click.option("--limit", type=int, default=20, show_default=True, help="Maximum entries to list.")
@click.option("--offset", type=int, default=0, show_default=True, help="Pagination offset.")
@_runtime_options
@_output_options
@_handle_errors
def spaces_cmd(
    kind: str,
    limit: int,
    offset: int,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """List vibe-coded interactive audio Spaces and VST Plugins (`/library/spaces` & `/library/plugins`)."""
    cfg = RuntimeConfig.load(profile=profile, visibility=visibility, timeout_sec=timeout_sec, proxy=proxy)
    data = FlowMusicApiClient(cfg).list_spaces(kind=kind.lower(), limit=limit, offset=offset)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "kind": kind.lower(), "items": data})
    else:
        _emit_json(data)


@cli.group("turntable")
def turntable_group() -> None:
    """Inspect Turntable blind-listening evaluation progress and Side A / Side B pairs."""


@turntable_group.command("status")
@_runtime_options
@_output_options
@_handle_errors
def turntable_status_cmd(
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Fetch Turntable rating checkpoint progress (`GET /__api/turntable/progress`)."""
    cfg = RuntimeConfig.load(profile=profile, visibility=visibility, timeout_sec=timeout_sec, proxy=proxy)
    data = FlowMusicApiClient(cfg).get_turntable_progress()
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "progress": data})
    else:
        _emit_json(data)


@turntable_group.command("pairs")
@click.option("--limit", type=int, default=10, show_default=True, help="Number of blind A/B pairs to fetch.")
@_runtime_options
@_output_options
@_handle_errors
def turntable_pairs_cmd(
    limit: int,
    profile: str | None,
    visibility: str | None,
    proxy: str | None,
    timeout_sec: int | None,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Fetch active Side A / Side B evaluation pairs (`GET /__api/turntable/pairs`)."""
    cfg = RuntimeConfig.load(profile=profile, visibility=visibility, timeout_sec=timeout_sec, proxy=proxy)
    data = FlowMusicApiClient(cfg).get_turntable_pairs(limit=limit)
    if _wants_json(as_json, output_format):
        _emit_json({"ok": True, "pairs": data})
    else:
        _emit_json(data)


# =============================================================================
# 11. `gmusic skill` (Bundled Google Official Lyria 3.5 + CLI Agent Skill)
# =============================================================================


@cli.group("skill")
def skill_group() -> None:
    """Inspect or install the bundled `flow-music` AI Agent Skill (Antigravity, Claude Code, `.agents`)."""


@skill_group.command("show")
@_handle_errors
def skill_show_cmd() -> None:
    """Print the bundled `flow-music` `SKILL.md` to stdout."""
    click.echo(read_bundled_skill())


@skill_group.command("install")
@click.option(
    "--target",
    type=click.Choice(["antigravity", "claude", "agents", "all"], case_sensitive=False),
    default="antigravity",
    show_default=True,
    help="Target AI coding agent skill directory.",
)
@click.option(
    "--scope",
    type=click.Choice(["user", "project"], case_sensitive=False),
    default="user",
    show_default=True,
    help="Install globally for the current user or inside a project workspace.",
)
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root when `--scope project` is used.")
@click.option("--force", is_flag=True, help="Overwrite existing `SKILL.md` files.")
@_output_options
@_handle_errors
def skill_install_cmd(
    target: str,
    scope: str,
    project_dir: Path | None,
    force: bool,
    as_json: bool,
    output_format: str | None,
) -> None:
    """Install the bundled `flow-music` v2 Skill into Antigravity, Claude Code, or `.agents`."""
    written = install_bundled_skill(
        target=target.lower(),  # type: ignore[arg-type]
        scope=scope.lower(),  # type: ignore[arg-type]
        project_dir=project_dir,
        force=force,
    )
    if _wants_json(as_json, output_format):
        _emit_json(
            {
                "ok": True,
                "target": target.lower(),
                "scope": scope.lower(),
                "installed": [str(p) for p in written],
            }
        )
    else:
        for p in written:
            click.echo(str(p))


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
