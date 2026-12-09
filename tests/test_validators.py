"""Unit tests for offline Flow Music & Lyria 3.5 parameter validators."""

from __future__ import annotations

from pathlib import Path

import pytest

from gmusic.errors import ExitCode, ValidationError
from gmusic.models import (
    ComposeRequest,
    ProducerRequest,
    RemixRequest,
    StemsRequest,
    VideoRequest,
    format_mmss,
    parse_clip_ref,
    parse_duration_seconds,
    parse_region,
)

SAMPLE_UUID = "fe109db6-749c-4be1-b9cb-6f9c1a4c49cf"


def test_parse_clip_ref_uuid_and_url() -> None:
    assert parse_clip_ref(SAMPLE_UUID.upper()) == SAMPLE_UUID
    assert parse_clip_ref(f"https://www.flowmusic.app/song/{SAMPLE_UUID}?share=1") == SAMPLE_UUID

    with pytest.raises(ValidationError) as exc_info:
        parse_clip_ref("not-a-valid-clip")
    assert exc_info.value.exit_code == ExitCode.USAGE_ERROR


def test_parse_duration_and_format_mmss() -> None:
    assert parse_duration_seconds(75) == 75.0
    assert parse_duration_seconds("1:15") == 75.0
    assert parse_duration_seconds("2:48.6") == pytest.approx(168.6)
    assert format_mmss(60) == "1:00"
    assert format_mmss(169) == "2:49"

    with pytest.raises(ValidationError):
        parse_duration_seconds("1:75")
    with pytest.raises(ValidationError):
        parse_duration_seconds("-5")


def test_parse_region_formats() -> None:
    assert parse_region("1:09-1:39") == (69.0, 99.0)
    assert parse_region("30..45.5") == (30.0, 45.5)
    assert parse_region("15:30") == (15.0, 30.0)

    with pytest.raises(ValidationError):
        parse_region("1:40-1:10")


def test_compose_lyria_35_min_60s_constraint() -> None:
    # Lyria 3.5 rejects non-zero lengths under 60s
    with pytest.raises(ValidationError, match="minimum non-zero song length of 60 seconds"):
        ComposeRequest(sound="1980s City Pop, 105 BPM", length_s=45, model="lyria-3.5")

    # 60s succeeds on Lyria 3.5
    ok_35 = ComposeRequest(sound="1980s City Pop, 105 BPM", length_s=60, model="lyria-3.5")
    assert ok_35.length_s == 60

    # <60s is permitted on legacy Lyria 3 Pro
    ok_pro = ComposeRequest(sound="Short jingle", length_s=30, model="lyria-3-pro")
    assert ok_pro.length_s == 30


def test_compose_instrumental_and_lyrics_conflict() -> None:
    with pytest.raises(ValidationError, match="Cannot combine --instrumental with --lyrics"):
        ComposeRequest(
            sound="Ambient piano. Instrumental only, no vocals.",
            lyrics="[Verse 1]\nHello world",
            instrumental=True,
        )


def test_compose_bounds_and_cover_image(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        ComposeRequest(sound="Pop", bpm=0)
    with pytest.raises(ValidationError):
        ComposeRequest(sound="Pop", bpm=1000)
    with pytest.raises(ValidationError):
        ComposeRequest(sound="Pop", length_s=181)
    with pytest.raises(ValidationError):
        ComposeRequest(sound="a" * 3001)
    with pytest.raises(ValidationError):
        ComposeRequest(sound="Pop", title="t" * 101)

    img = tmp_path / "cover.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    req = ComposeRequest(sound="Dream pop", cover_image=img)
    assert req.cover_image == img.resolve()

    with pytest.raises(ValidationError, match="either --cover-image or --cover-prompt"):
        ComposeRequest(sound="Dream pop", cover_image=img, cover_prompt="Neon harbor")


def test_remix_modes_and_variation_guard() -> None:
    # Variation without --yes must block when dry_run=False
    with pytest.raises(ValidationError, match="no confirmation modal"):
        RemixRequest(clip_id=SAMPLE_UUID, mode="variation", yes=False, dry_run=False)

    # Variation succeeds with --yes or dry_run=True
    var_ok = RemixRequest(clip_id=SAMPLE_UUID, mode="variation", yes=True)
    assert var_ok.estimated_credits == 10
    var_dry = RemixRequest(clip_id=SAMPLE_UUID, mode="variation", dry_run=True)
    assert var_dry.mode == "variation"

    # Cover strength bounds
    with pytest.raises(ValidationError):
        RemixRequest(clip_id=SAMPLE_UUID, mode="cover", instruction="Jazz", strength=1.2)

    # Trim is 0 credits and validates start < end
    trim_req = RemixRequest(
        clip_id=SAMPLE_UUID,
        mode="trim",
        trim_start_s=10.0,
        trim_end_s=25.0,
        loop=True,
    )
    assert trim_req.estimated_credits == 0

    with pytest.raises(ValidationError):
        RemixRequest(clip_id=SAMPLE_UUID, mode="trim", trim_start_s=30.0, trim_end_s=10.0)


def test_producer_stems_and_video_requests(tmp_path: Path) -> None:
    audio = tmp_path / "motif.mp3"
    audio.write_bytes(b"ID3fakeaudio")
    prod = ProducerRequest(
        prompt="Arrange as chamber pop",
        ghostwriter="pro",
        ref_audio=audio,
    )
    assert prod.estimated_credits == 10

    settings_only = ProducerRequest(ghostwriter="pro", thinking="standard")
    assert settings_only.estimated_credits == 0

    stems = StemsRequest(clip_id=SAMPLE_UUID, audio_format="wav")
    assert stems.clip_id == SAMPLE_UUID

    social = VideoRequest(mode="social", clip_id=SAMPLE_UUID, length_s=15, template="modern")
    assert social.estimated_credits == 0
    mv = VideoRequest(mode="music-video", clip_id=SAMPLE_UUID, prompt="Neon rain")
    assert mv.estimated_credits == 25


def test_stealth_chrome_launch_kwargs(tmp_path: Path) -> None:
    from gmusic.browser import build_persistent_launch_kwargs
    from gmusic.config import RuntimeConfig

    cfg = RuntimeConfig(
        home=tmp_path,
        profile="default",
        output_dir=tmp_path,
        browser_visibility="auto",
        default_model="lyria-3.5",
        default_format="wav",
        max_credits=None,
        timeout_sec=120,
        proxy=None,
        chrome_path=None,
    )
    login_kw = build_persistent_launch_kwargs(cfg, headless=False, for_login=True)
    assert login_kw["chromium_sandbox"] is True
    assert login_kw["locale"] == "en-US"
    assert login_kw["no_viewport"] is True
    assert "--enable-automation" in login_kw["ignore_default_args"]
    assert "--password-store=basic" in login_kw["args"]
    assert "--disable-blink-features=AutomationControlled" in login_kw["args"]


def test_extract_bearer_from_supabase_ssr_chunked_cookies() -> None:
    import base64
    import json

    from gmusic.browser import extract_bearer_from_cookies

    fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJiYjgwNjM1NyJ9.sig123456"
    raw = "base64-" + base64.urlsafe_b64encode(
        json.dumps({"access_token": fake_jwt, "token_type": "bearer"}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    mid = len(raw) // 2
    cookies = {
        "sb-sb-auth-token.1": raw[mid:],
        "sb-sb-auth-token.0": raw[:mid],
        "theme": "dark",
    }
    assert extract_bearer_from_cookies(cookies) == f"Bearer {fake_jwt}"
