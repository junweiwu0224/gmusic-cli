"""Offline request validators and canonical data models for Google Flow Music.

Every parameter constraint in this module reflects live audited behavior on
`https://www.flowmusic.app` (Compose panel, Advanced Dynamics drawer, Producer
Chat Settings, Remix drawers, Split Stems, and Social/Music Video dialogs).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .errors import ValidationError

UUID_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)

AudioFormat = Literal["wav", "mp3", "m4a"]
LyriaModel = Literal["lyria-3.5", "lyria-3-pro"]
GhostwriterTier = Literal["standard", "pro"]
ProducerTier = Literal["standard", "fast"]
RemixMode = Literal["cover", "extend", "replace", "trim", "use-prompt", "variation"]
VideoMode = Literal["social", "music-video"]
SocialTemplate = Literal["modern", "player", "simple", "ai"]
PrivacyLevel = Literal["only-me", "link-only", "public"]

MODEL_UI_LABELS: dict[str, str] = {
    "lyria-3.5": "Lyria 3.5",
    "lyria-3-pro": "Lyria 3 Pro",
}

MAX_SOUND_CHARS = 3000
MAX_LYRICS_CHARS = 3000
MAX_TITLE_CHARS = 100
MAX_CHAT_CHARS = 40000
MAX_CUSTOM_INSTRUCTIONS_CHARS = 10000
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_AUDIO_BYTES = 40 * 1024 * 1024  # 40 MB


def parse_clip_ref(ref: str) -> str:
    """Extract canonical clip UUID from a clip ID or `https://www.flowmusic.app/song/<id>` URL."""
    cleaned = (ref or "").strip()
    match = UUID_RE.search(cleaned)
    if not match:
        raise ValidationError(
            f"Invalid song clip ID or URL: '{ref}'.",
            hint="Pass a valid UUID (e.g. fe109db6-749c-4be1-b9cb-6f9c1a4c49cf) or https://www.flowmusic.app/song/<uuid>.",
        )
    return match.group(1).lower()


def parse_duration_seconds(raw: str | int | float) -> float:
    """Parse seconds (`75`, `168.6`) or `M:SS` / `MM:SS.ms` (`1:15`, `2:48.6`) into float seconds."""
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val < 0:
            raise ValidationError(f"Duration cannot be negative: {raw}")
        return val

    text = str(raw).strip()
    if not text:
        raise ValidationError("Duration value cannot be empty.")

    if ":" in text:
        parts = text.split(":")
        if len(parts) != 2:
            raise ValidationError(
                f"Invalid timestamp '{raw}'. Expected seconds (e.g. 75) or M:SS (e.g. 1:15)."
            )
        try:
            minutes = int(parts[0])
            seconds = float(parts[1])
        except ValueError as exc:
            raise ValidationError(f"Invalid timestamp '{raw}'.") from exc
        if minutes < 0 or seconds < 0 or seconds >= 60:
            raise ValidationError(
                f"Invalid timestamp '{raw}'. Seconds component must be in 0..59.99."
            )
        return minutes * 60.0 + seconds

    try:
        val = float(text)
    except ValueError as exc:
        raise ValidationError(
            f"Invalid duration '{raw}'. Expected seconds (e.g. 90) or M:SS (e.g. 1:30)."
        ) from exc
    if val < 0:
        raise ValidationError(f"Duration cannot be negative: '{raw}'.")
    return val


def format_mmss(seconds: float | int) -> str:
    """Format seconds into Flow Music UI timestamp format (`M:SS`)."""
    total = max(0, int(round(float(seconds))))
    mins, secs = divmod(total, 60)
    return f"{mins}:{secs:02d}"


def parse_region(spec: str) -> tuple[float, float]:
    """Parse a replace time region like `1:09-1:39`, `69..99`, `69-99`, or `69:99`."""
    text = (spec or "").strip()
    if not text:
        raise ValidationError("Region specification cannot be empty.")

    if ".." in text:
        left, right = text.split("..", 1)
    elif "-" in text:
        left, right = text.split("-", 1)
    elif text.count(":") == 1:
        # Support `START:END` in plain seconds (e.g. `30:45`).
        left, right = text.split(":", 1)
    else:
        raise ValidationError(
            f"Invalid region '{spec}'. Use START-END (e.g. '1:09-1:39' or '30-45') or START..END."
        )

    start_s = parse_duration_seconds(left)
    end_s = parse_duration_seconds(right)
    if end_s <= start_s:
        raise ValidationError(
            f"Invalid region '{spec}': end time ({end_s:.2f}s) must be greater than start time ({start_s:.2f}s)."
        )
    return (round(start_s, 2), round(end_s, 2))


def validate_file_attachment(
    path: Path,
    *,
    kind: Literal["image", "audio"],
    max_bytes: int,
    allowed_exts: set[str],
) -> Path:
    """Validate local existence, extension, and size limit for uploaded reference files."""
    resolved = path.expanduser().resolve()
    if not resolved.exists() or not resolved.is_file():
        raise ValidationError(f"{kind.capitalize()} file does not exist: {resolved}")
    ext = resolved.suffix.lower()
    if ext not in allowed_exts:
        allowed_str = ", ".join(sorted(allowed_exts))
        raise ValidationError(
            f"Unsupported {kind} file format '{ext}' for {resolved.name}.",
            hint=f"Allowed extensions: {allowed_str}",
        )
    size = resolved.stat().st_size
    if size <= 0:
        raise ValidationError(f"{kind.capitalize()} file is empty: {resolved}")
    if size > max_bytes:
        mb = max_bytes / (1024 * 1024)
        actual_mb = size / (1024 * 1024)
        raise ValidationError(
            f"{kind.capitalize()} file '{resolved.name}' is {actual_mb:.1f} MB, exceeding Flow Music's {mb:.0f} MB limit."
        )
    return resolved


def slugify_filename(text: str, *, fallback: str = "flow-music") -> str:
    """Create a filesystem-safe stem preserving CJK and alphanumeric characters."""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "-", (text or "").strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    return (cleaned[:48] or fallback).lower()


class ComposeRequest(BaseModel):
    """Validated parameters for `gmusic generate` (Flow Music Compose + Advanced Dynamics)."""

    model_config = ConfigDict(extra="forbid")

    sound: str
    lyrics: str | None = None
    instrumental: bool = False
    bpm: int | None = None
    length_s: int | None = None
    seed: int | None = None
    model: LyriaModel = "lyria-3.5"
    title: str | None = None
    cover_image: Path | None = None
    cover_prompt: str | None = None
    audio_format: AudioFormat = "wav"
    out_path: Path | None = None

    @model_validator(mode="after")
    def _validate_compose(self) -> ComposeRequest:
        self.sound = self.sound.strip()
        if not self.sound:
            raise ValidationError("--sound cannot be empty.")
        if len(self.sound) > MAX_SOUND_CHARS:
            raise ValidationError(
                f"--sound is {len(self.sound)} characters (Flow Music max is {MAX_SOUND_CHARS})."
            )

        if self.lyrics is not None:
            self.lyrics = self.lyrics.strip()
            if self.lyrics == "":
                self.lyrics = None

        if self.instrumental and self.lyrics:
            raise ValidationError(
                "Cannot combine --instrumental with --lyrics (Flow Music disables the Lyrics field in Instrumental mode).",
                hint="Remove --instrumental to sing your lyrics, or omit --lyrics for pure instrumental BGM.",
            )

        if self.lyrics and len(self.lyrics) > MAX_LYRICS_CHARS:
            raise ValidationError(
                f"--lyrics is {len(self.lyrics)} characters (Flow Music max is {MAX_LYRICS_CHARS})."
            )

        if self.bpm is not None and not (1 <= self.bpm <= 999):
            raise ValidationError(f"--bpm must be between 1 and 999 (got {self.bpm}).")

        if self.length_s is not None:
            if not (0 <= self.length_s <= 180):
                raise ValidationError(
                    f"--length must be between 0 and 180 seconds / 3:00 (got {self.length_s}s)."
                )
            if self.model == "lyria-3.5" and 0 < self.length_s < 60:
                raise ValidationError(
                    f"Lyria 3.5 enforces a minimum non-zero song length of 60 seconds (1:00); got {self.length_s}s.",
                    hint="Use --length >= 60 (or omit --length for Auto), or switch to --model lyria-3-pro for <60s clips, or trim post-generation with `gmusic remix --mode trim`.",
                )

        if self.seed is not None and self.seed < 0:
            raise ValidationError(f"--seed must be a non-negative integer (got {self.seed}).")

        if self.title is not None:
            self.title = self.title.strip() or None
            if self.title and len(self.title) > MAX_TITLE_CHARS:
                raise ValidationError(
                    f"--title is {len(self.title)} characters (Flow Music max is {MAX_TITLE_CHARS})."
                )

        if self.cover_image and self.cover_prompt:
            raise ValidationError("Pass either --cover-image or --cover-prompt, not both.")

        if self.cover_image:
            self.cover_image = validate_file_attachment(
                self.cover_image,
                kind="image",
                max_bytes=MAX_IMAGE_BYTES,
                allowed_exts={".png", ".jpg", ".jpeg", ".webp"},
            )

        if self.cover_prompt is not None:
            self.cover_prompt = self.cover_prompt.strip() or None

        return self

    @property
    def estimated_credits(self) -> int:
        return 10

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "action": "generate",
            "model": self.model,
            "model_ui_label": MODEL_UI_LABELS[self.model],
            "sound": self.sound,
            "instrumental": self.instrumental,
            "lyrics_chars": len(self.lyrics) if self.lyrics else 0,
            "has_lyrics": bool(self.lyrics),
            "advanced_dynamics": {
                "bpm": self.bpm,
                "length_s": self.length_s,
                "length_mmss": format_mmss(self.length_s) if self.length_s else "Auto",
                "seed": self.seed,
            },
            "details": {
                "title": self.title,
                "cover_image": str(self.cover_image) if self.cover_image else None,
                "cover_prompt": self.cover_prompt,
            },
            "audio_format": self.audio_format,
            "out_path": str(self.out_path) if self.out_path else None,
            "estimated_credits": self.estimated_credits,
        }


class ProducerRequest(BaseModel):
    """Validated parameters for `gmusic producer` conversational co-producer & settings."""

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = None
    session_id: str | None = None
    instrument: LyriaModel | None = None
    ghostwriter: GhostwriterTier | None = None
    thinking: ProducerTier | None = None
    instructions: str | None = None
    ref_audio: Path | None = None
    ref_image: Path | None = None
    download_tracks: bool = False
    audio_format: AudioFormat = "wav"
    out_dir: Path | None = None

    @model_validator(mode="after")
    def _validate_producer(self) -> ProducerRequest:
        if self.prompt is not None:
            self.prompt = self.prompt.strip() or None
        if self.instructions is not None:
            self.instructions = self.instructions.strip() or None

        has_settings_update = any(
            v is not None
            for v in (self.instrument, self.ghostwriter, self.thinking, self.instructions)
        )
        if not self.prompt and not has_settings_update:
            raise ValidationError(
                "Provide a Producer message (--prompt / positional prompt) or at least one Chat Settings option (--instrument, --ghostwriter, --thinking, --instructions)."
            )

        if self.prompt and len(self.prompt) > MAX_CHAT_CHARS:
            raise ValidationError(
                f"Producer prompt is {len(self.prompt)} chars (max is {MAX_CHAT_CHARS})."
            )

        if self.instructions and len(self.instructions) > MAX_CUSTOM_INSTRUCTIONS_CHARS:
            raise ValidationError(
                f"Custom Producer instructions are {len(self.instructions)} chars (max is {MAX_CUSTOM_INSTRUCTIONS_CHARS})."
            )

        if self.ref_audio:
            self.ref_audio = validate_file_attachment(
                self.ref_audio,
                kind="audio",
                max_bytes=MAX_AUDIO_BYTES,
                allowed_exts={".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"},
            )
        if self.ref_image:
            self.ref_image = validate_file_attachment(
                self.ref_image,
                kind="image",
                max_bytes=MAX_IMAGE_BYTES,
                allowed_exts={".png", ".jpg", ".jpeg", ".webp"},
            )
        return self

    @property
    def estimated_credits(self) -> int:
        return 10 if self.prompt else 0

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "action": "producer",
            "session_id": self.session_id,
            "prompt": self.prompt,
            "chat_settings": {
                "instrument": self.instrument,
                "ghostwriter": self.ghostwriter,
                "producer_thinking": self.thinking,
                "custom_instructions_chars": len(self.instructions) if self.instructions else None,
            },
            "attachments": {
                "ref_audio": str(self.ref_audio) if self.ref_audio else None,
                "ref_image": str(self.ref_image) if self.ref_image else None,
            },
            "download_tracks": self.download_tracks,
            "audio_format": self.audio_format,
            "estimated_credits": self.estimated_credits,
        }


class RemixRequest(BaseModel):
    """Validated parameters for `gmusic remix` across all 6 Flow Music remix modes."""

    model_config = ConfigDict(extra="forbid")

    clip_id: str
    mode: RemixMode
    instruction: str | None = None
    lyrics: str | None = None
    strength: float = 0.5
    extend_from_s: float | None = None
    extend_length_s: float | None = None
    regions: list[tuple[float, float]] = Field(default_factory=list)
    trim_start_s: float | None = None
    trim_end_s: float | None = None
    loop: bool = False
    seed: int | None = None
    title: str | None = None
    yes: bool = False
    dry_run: bool = False
    audio_format: AudioFormat = "wav"
    out_path: Path | None = None

    @model_validator(mode="after")
    def _validate_remix(self) -> RemixRequest:
        self.clip_id = parse_clip_ref(self.clip_id)

        if self.instruction is not None:
            self.instruction = self.instruction.strip() or None
            if self.instruction and len(self.instruction) > MAX_SOUND_CHARS:
                raise ValidationError(
                    f"--instruction exceeds {MAX_SOUND_CHARS} characters."
                )

        if self.lyrics is not None:
            self.lyrics = self.lyrics.strip() or None
            if self.lyrics and len(self.lyrics) > MAX_LYRICS_CHARS:
                raise ValidationError(f"--lyrics exceeds {MAX_LYRICS_CHARS} characters.")

        if self.seed is not None and self.seed < 0:
            raise ValidationError("--seed must be non-negative.")

        if self.title is not None:
            self.title = self.title.strip() or None
            if self.title and len(self.title) > MAX_TITLE_CHARS:
                raise ValidationError(f"--title exceeds {MAX_TITLE_CHARS} characters.")

        if self.mode == "cover":
            if not (0.0 <= self.strength <= 1.0):
                raise ValidationError(
                    f"--strength for Cover must be between 0.0 and 1.0 (got {self.strength})."
                )
            if not self.instruction and not self.lyrics:
                raise ValidationError(
                    "Cover mode requires --instruction (e.g. 'Acoustic jazz trio cover') and/or --lyrics."
                )

        elif self.mode == "extend":
            if self.extend_length_s is None or self.extend_length_s <= 0:
                raise ValidationError(
                    "Extend mode requires a positive --extend-length (in seconds or M:SS)."
                )
            if self.extend_from_s is not None and self.extend_from_s < 0:
                raise ValidationError("--extend-from cannot be negative.")

        elif self.mode == "replace":
            if not self.regions:
                raise ValidationError(
                    "Replace mode requires at least one --region START-END (e.g. --region 1:09-1:39)."
                )
            if not self.instruction and not self.lyrics:
                raise ValidationError(
                    "Replace mode requires --instruction and/or updated --lyrics."
                )

        elif self.mode == "trim":
            if self.trim_start_s is None or self.trim_end_s is None:
                raise ValidationError(
                    "Trim mode requires both --trim-start and --trim-end (in seconds or M:SS)."
                )
            if self.trim_end_s <= self.trim_start_s:
                raise ValidationError(
                    f"--trim-end ({self.trim_end_s}s) must be greater than --trim-start ({self.trim_start_s}s)."
                )

        elif self.mode == "variation":
            if not self.dry_run and not self.yes:
                raise ValidationError(
                    "Flow Music's 'Variation' action submits immediately with no confirmation modal and spends ~10 credits.",
                    hint="Re-run with `--yes` to confirm credit spend, or use `--dry-run` to preview.",
                )

        return self

    @property
    def estimated_credits(self) -> int:
        if self.mode in {"trim", "use-prompt"}:
            return 0
        return 10

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "action": "remix",
            "clip_id": self.clip_id,
            "mode": self.mode,
            "instruction": self.instruction,
            "has_lyrics": bool(self.lyrics),
            "strength": round(self.strength, 2) if self.mode == "cover" else None,
            "extend": (
                {
                    "extend_from_s": self.extend_from_s,
                    "extend_length_s": self.extend_length_s,
                }
                if self.mode == "extend"
                else None
            ),
            "regions": (
                [{"start_s": s, "end_s": e} for s, e in self.regions]
                if self.mode == "replace"
                else None
            ),
            "trim": (
                {
                    "start_s": self.trim_start_s,
                    "end_s": self.trim_end_s,
                    "loop": self.loop,
                }
                if self.mode == "trim"
                else None
            ),
            "seed": self.seed,
            "title": self.title,
            "audio_format": self.audio_format,
            "out_path": str(self.out_path) if self.out_path else None,
            "estimated_credits": self.estimated_credits,
        }


class StemsRequest(BaseModel):
    """Validated parameters for `gmusic stems` (4-stem separation & download)."""

    model_config = ConfigDict(extra="forbid")

    clip_id: str
    audio_format: AudioFormat = "wav"
    out_dir: Path | None = None

    @model_validator(mode="after")
    def _validate_stems(self) -> StemsRequest:
        self.clip_id = parse_clip_ref(self.clip_id)
        return self

    @property
    def estimated_credits(self) -> int:
        return 5

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "action": "stems",
            "clip_id": self.clip_id,
            "tracks": ["vocals", "drums", "bass", "other"],
            "audio_format": self.audio_format,
            "out_dir": str(self.out_dir) if self.out_dir else None,
            "estimated_credits": self.estimated_credits,
        }


class VideoRequest(BaseModel):
    """Validated parameters for `gmusic video social` and `gmusic video music-video`."""

    model_config = ConfigDict(extra="forbid")

    mode: VideoMode
    clip_id: str
    length_s: Literal[8, 15] = 15
    template: SocialTemplate = "modern"
    prompt: str | None = None
    out_path: Path | None = None

    @model_validator(mode="after")
    def _validate_video(self) -> VideoRequest:
        self.clip_id = parse_clip_ref(self.clip_id)
        if self.prompt is not None:
            self.prompt = self.prompt.strip() or None
        return self

    @property
    def estimated_credits(self) -> int:
        # Social videos have a 10 free/day quota on Flow Music; full Music videos consume credits.
        return 0 if self.mode == "social" else 25

    def to_plan_dict(self) -> dict[str, Any]:
        return {
            "action": "video",
            "mode": self.mode,
            "clip_id": self.clip_id,
            "length_s": self.length_s if self.mode == "social" else None,
            "template": self.template if self.mode == "social" else None,
            "prompt": self.prompt if self.mode == "music-video" else None,
            "out_path": str(self.out_path) if self.out_path else None,
            "estimated_credits": self.estimated_credits,
            "note": (
                "Flow Music provides 10 free Social videos per day."
                if self.mode == "social"
                else "Music video generation directs a full visual video for the track."
            ),
        }
