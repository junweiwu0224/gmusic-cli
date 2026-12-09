"""Fast authenticated client for Google Flow Music's `/__api/` endpoints.

Combines cached `/__api/` bearer headers + cookies (for sub-second `httpx` calls)
with automatic headless token refresh and binary audio download streaming that
completely bypasses Webview `blob:` download limitations.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from .browser import BrowserSession, verify_and_refresh_auth
from .config import FLOW_MUSIC_ORIGIN, RuntimeConfig, load_auth_cache, save_auth_cache
from .errors import ApiError, AuthError, BudgetError
from .models import AudioFormat, parse_clip_ref, slugify_filename

AUDIO_MAGIC_PREFIXES: tuple[bytes, ...] = (
    b"RIFF",  # WAV
    b"ID3",  # MP3 with ID3 tag
    b"\xff\xfb",  # MP3 frame sync
    b"\xff\xf3",
    b"\xff\xf2",
    b"fLaC",
    b"OggS",
)


def _looks_like_audio_or_zip(header: bytes) -> bool:
    if not header:
        return False
    if any(header.startswith(sig) for sig in AUDIO_MAGIC_PREFIXES):
        return True
    # MP4 / M4A (`ftyp` at offset 4) or ZIP (`PK\x03\x04` for batch downloads)
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return True
    if header.startswith(b"PK\x03\x04"):
        return True
    # Guard against accidentally saving an HTML/JSON error body as `.wav`
    stripped = header.lstrip()
    if stripped.startswith((b"{", b"<!DOCTYPE", b"<html")):
        return False
    return True


class FlowMusicApiClient:
    """Authenticated HTTP client for `https://www.flowmusic.app/__api/`."""

    def __init__(self, config: RuntimeConfig) -> None:
        self.config = config
        self._auth_cache: dict[str, Any] | None = None

    def _ensure_auth_material(self, *, force_refresh: bool = False) -> dict[str, Any]:
        if not force_refresh:
            if self._auth_cache:
                return self._auth_cache
            cached = load_auth_cache(self.config)
            if cached:
                self._auth_cache = cached
                return cached

        verify_and_refresh_auth(self.config, headless=(self.config.browser_visibility != "headed"))
        cached = load_auth_cache(self.config)
        if not cached:
            raise AuthError(
                f"Unable to load authentication tokens for profile '{self.config.profile}'.",
                hint="Run `gmusic auth login` to sign in.",
            )
        self._auth_cache = cached
        return cached

    def _build_httpx_client(self, auth: dict[str, Any], *, timeout: float | None = None) -> httpx.Client:
        headers = {
            "Accept": "application/json, */*",
            "Origin": FLOW_MUSIC_ORIGIN,
            "Referer": f"{FLOW_MUSIC_ORIGIN}/session",
        }
        for k, v in (auth.get("headers") or {}).items():
            if k.lower() in {"authorization", "user-agent", "x-client-version"}:
                headers[k] = v
        cookies = auth.get("cookies") or {}
        return httpx.Client(
            base_url=FLOW_MUSIC_ORIGIN,
            headers=headers,
            cookies=cookies,
            proxy=self.config.proxy,
            timeout=timeout or float(self.config.timeout_sec),
            follow_redirects=True,
        )

    def request_json(
        self,
        method: str,
        api_path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """Perform an authenticated `/__api/` JSON request with automatic 401/403 refresh."""
        norm_path = api_path if api_path.startswith("/") else f"/__api/{api_path}"
        for attempt in range(2):
            auth = self._ensure_auth_material(force_refresh=(attempt > 0))
            with self._build_httpx_client(auth) as client:
                resp = client.request(method.upper(), norm_path, params=params, json=json_body)
            if resp.status_code in {401, 403} and attempt == 0:
                continue
            if resp.status_code in {401, 403}:
                raise AuthError(
                    f"Flow Music rejected authentication on {norm_path} (HTTP {resp.status_code}).",
                    hint="Run `gmusic auth login` to refresh your Google session.",
                )
            if resp.status_code >= 400:
                snippet = resp.text[:400]
                raise ApiError(
                    f"Flow Music API error on {method.upper()} {norm_path}: HTTP {resp.status_code}",
                    details={"status_code": resp.status_code, "body": snippet},
                )
            if not resp.content:
                return {}
            return resp.json()
        raise ApiError(f"Unreachable retry exhaustion for {norm_path}")

    def get_me(self) -> dict[str, Any]:
        """Fetch the signed-in user's account record via `GET /__api/users/me`."""
        for attempt in range(2):
            auth = self._ensure_auth_material(force_refresh=(attempt > 0))
            with self._build_httpx_client(auth) as client:
                resp = client.get("/__api/users/me")
            if resp.status_code == 200 and resp.content:
                body = resp.json()
                if isinstance(body, dict) and body.get("id"):
                    uid = str(body["id"])
                    if not body.get("username"):
                        try:
                            uname_res = self.request_json(
                                "POST",
                                "/__api/usernames/get",
                                json_body={"user_ids": [uid]},
                            )
                            if isinstance(uname_res, dict):
                                mapped = (uname_res.get("usernames") or uname_res).get(uid)
                                if isinstance(mapped, str) and mapped:
                                    body["username"] = mapped
                        except Exception:
                            pass
                    if not auth.get("user_id") or (body.get("username") and not auth.get("username")):
                        auth["user_id"] = uid
                        if body.get("username"):
                            auth["username"] = body["username"]
                        if body.get("email"):
                            auth["email"] = body["email"]
                        save_auth_cache(self.config, auth)
                    return body
            if attempt == 0:
                continue
        raise AuthError(
            f"Profile '{self.config.profile}' is not authenticated on Google Flow Music.",
            hint="Run `gmusic auth login` to sign in.",
        )

    # -------------------------------------------------------------------------
    # Billing & Quotas
    # -------------------------------------------------------------------------

    def get_credits(self) -> dict[str, Any]:
        """Fetch live credit & token balance (`1 credit = 12 tokens`) from `/__api/billing/credits`."""
        raw = self.request_json("GET", "/__api/billing/credits")
        data = raw.get("data") or {}
        cr = data.get("credits_remaining")
        tk = data.get("tokens_remaining")
        if isinstance(cr, float) and cr.is_integer():
            cr = int(cr)
        if isinstance(tk, float) and tk.is_integer():
            tk = int(tk)
        return {
            "credits_remaining": cr,
            "tokens_remaining": tk,
            "tokens_per_credit": 12,
            "transactions": raw.get("add_token_transactions") or [],
        }

    def get_subscription(self) -> dict[str, Any]:
        """Fetch subscription tier metadata from `/__api/billing/subscription`."""
        return self.request_json("GET", "/__api/billing/subscription")

    def get_social_video_quota(self) -> dict[str, Any]:
        """Fetch daily free social video quota (`/__api/music-video/social-quota`)."""
        try:
            return self.request_json("GET", "/__api/music-video/social-quota")
        except ApiError:
            return {"daily_free_limit": 10, "note": "Quota endpoint unavailable; default 10/day."}

    def enforce_budget(self, estimated_credits: int) -> int | None:
        """Verify `--max-credits` cap and live Flow Music balance BEFORE spending credits."""
        if self.config.max_credits is not None and estimated_credits > self.config.max_credits:
            raise BudgetError(
                f"Estimated spend ({estimated_credits} credits) exceeds configured --max-credits cap ({self.config.max_credits}).",
                hint="Increase `--max-credits` or run with `--dry-run`.",
                details={
                    "estimated_credits": estimated_credits,
                    "max_credits": self.config.max_credits,
                },
            )
        if estimated_credits <= 0:
            return None
        info = self.get_credits()
        remaining = info.get("credits_remaining")
        if isinstance(remaining, (int, float)) and remaining < estimated_credits:
            raise BudgetError(
                f"Insufficient Flow Music credits: {remaining} remaining, ~{estimated_credits} needed.",
                details={
                    "credits_remaining": remaining,
                    "estimated_credits": estimated_credits,
                },
            )
        return int(remaining) if isinstance(remaining, (int, float)) else None

    # -------------------------------------------------------------------------
    # Clips, Songs & Downloads
    # -------------------------------------------------------------------------

    def get_clips(self, clip_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Batch lookup rich clip metadata via `POST /__api/clips`."""
        normalized = [parse_clip_ref(cid) for cid in clip_ids]
        raw = self.request_json("POST", "/__api/clips", json_body={"clip_ids": normalized})
        clips = raw.get("clips")
        if isinstance(clips, dict):
            return clips
        if isinstance(clips, list):
            return {str(c.get("id")): c for c in clips if isinstance(c, dict) and c.get("id")}
        return {}

    def get_clip(self, clip_ref: str) -> dict[str, Any]:
        """Fetch metadata for a single song clip."""
        cid = parse_clip_ref(clip_ref)
        clips = self.get_clips([cid])
        clip = clips.get(cid)
        if not clip:
            raise ApiError(f"Clip '{cid}' was not found in Flow Music.")
        # Opportunistically cache `author_id` as `user_id` if missing
        auth = self._ensure_auth_material()
        if not auth.get("user_id") and clip.get("author_id"):
            auth["user_id"] = clip["author_id"]
            save_auth_cache(self.config, auth)
        return self.normalize_clip_summary(clip)

    @staticmethod
    def normalize_clip_summary(clip: dict[str, Any]) -> dict[str, Any]:
        """Extract clean, consistent song fields from Flow Music's internal clip payload."""
        cid = str(clip.get("id") or "")
        dur_obj = clip.get("duration")
        if isinstance(dur_obj, dict):
            raw_dur = dur_obj.get("value")
            status = dur_obj.get("status")
        else:
            raw_dur = dur_obj
            status = clip.get("status")

        parsed_dur: float | None = None
        if raw_dur is not None:
            try:
                parsed_dur = round(float(raw_dur), 2)
            except (TypeError, ValueError):
                parsed_dur = None

        lyrics_obj = clip.get("lyrics")
        lyrics_text = None
        if isinstance(lyrics_obj, dict):
            val = lyrics_obj.get("value")
            if isinstance(val, dict):
                lyrics_text = val.get("text")
            elif isinstance(val, str):
                lyrics_text = val
        elif isinstance(lyrics_obj, str):
            lyrics_text = lyrics_obj

        operation = clip.get("operation") or {}
        sound_prompt = (
            clip.get("sound_prompt")
            or clip.get("user_style_prompt")
            or operation.get("sound_prompt")
            or clip.get("medium_description")
            or clip.get("short_description")
            or clip.get("prompt")
        )
        title = clip.get("title") or clip.get("name") or operation.get("title") or "Untitled"

        return {
            "clip_id": cid,
            "title": title,
            "status": status or "completed",
            "duration_s": parsed_dur,
            "privacy": clip.get("privacy"),
            "has_vocals": clip.get("has_vocals"),
            "op_type": clip.get("op_type") or operation.get("op_type"),
            "sound_prompt": sound_prompt,
            "lyrics": lyrics_text,
            "author_id": clip.get("author_id"),
            "created_at": clip.get("created_at"),
            "song_url": f"{FLOW_MUSIC_ORIGIN}/song/{cid}" if cid else None,
            "audio_url": clip.get("audio_url"),
            "wav_url": clip.get("wav_url"),
            "image_url": clip.get("image_url"),
            "video_url": clip.get("video_url"),
            "stream_m4a_url": (
                clip.get("audio_url")
                or (
                    f"https://storage.googleapis.com/producer-app-public/clips/{cid}.m4a"
                    if cid
                    else None
                )
            ),
        }

    def resolve_user_id(self) -> str:
        """Discover the signed-in user's internal Flow Music UUID via `/__api/users/me`."""
        auth = self._ensure_auth_material()
        if auth.get("user_id"):
            return str(auth["user_id"])
        me = self.get_me()
        return str(me["id"])

    def list_songs(self, *, limit: int = 20, public_only: bool = False) -> list[dict[str, Any]]:
        """List songs in the user's library via `/__api/clips/auth-user` (fallback `/__api/clips/user/<uid>`)."""
        raw: Any = None
        if not public_only:
            try:
                raw = self.request_json(
                    "GET",
                    "/__api/clips/auth-user",
                    params={"limit": limit},
                )
            except ApiError:
                raw = None

        if raw is None:
            uid = self.resolve_user_id()
            raw = self.request_json(
                "GET",
                f"/__api/clips/user/{uid}",
                params={"limit": limit, "public_only": str(public_only).lower()},
            )
        items: list[dict[str, Any]] = []
        candidates = (
            raw.get("clips")
            if isinstance(raw, dict)
            else raw
        )
        if isinstance(candidates, dict):
            iterable = list(candidates.values())
        elif isinstance(candidates, list):
            iterable = candidates
        else:
            iterable = []

        for item in iterable[:limit]:
            if isinstance(item, dict):
                items.append(self.normalize_clip_summary(item))
            elif isinstance(item, str):
                # Some responses return clip ID lists hydrated via `POST /__api/clips`
                hydrated = self.get_clips([item])
                if item in hydrated:
                    items.append(self.normalize_clip_summary(hydrated[item]))
        return items

    def resolve_output_path(
        self,
        *,
        clip_id: str,
        title: str | None,
        ext: str,
        explicit_out: Path | None,
        default_dir: Path | None = None,
    ) -> Path:
        """Compute deterministic output file path without overwriting partial files."""
        clean_ext = ext.lstrip(".").lower()
        if explicit_out:
            target = explicit_out.expanduser().resolve()
            if target.exists() and target.is_dir():
                stem = slugify_filename(title or "song")
                return target / f"{stem}-{clip_id[:8]}.{clean_ext}"
            target.parent.mkdir(parents=True, exist_ok=True)
            return target

        base_dir = (default_dir or self.config.output_dir).expanduser().resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        stem = slugify_filename(title or "flow-music")
        return base_dir / f"{stem}-{clip_id[:8]}.{clean_ext}"

    def download_clip(
        self,
        clip_ref: str,
        *,
        audio_format: AudioFormat = "wav",
        out_path: Path | None = None,
        title_hint: str | None = None,
    ) -> dict[str, Any]:
        """Download lossless WAV, MP3, or M4A directly via `/__api/download/audio/<id>`.

        Streams raw binary bytes to disk via `httpx` with captured auth headers,
        falling back to Playwright Chrome `expect_download()` if needed.
        """
        cid = parse_clip_ref(clip_ref)
        title = title_hint
        duration_s = None
        if not title:
            try:
                meta = self.get_clip(cid)
                title = meta.get("title")
                duration_s = meta.get("duration_s")
            except Exception:
                title = None

        dest = self.resolve_output_path(
            clip_id=cid,
            title=title,
            ext=audio_format,
            explicit_out=out_path,
        )
        part_path = dest.with_suffix(dest.suffix + ".part")

        for attempt in range(2):
            auth = self._ensure_auth_material(force_refresh=(attempt > 0))
            with self._build_httpx_client(auth, timeout=300.0) as client:
                with client.stream(
                    "GET",
                    f"/__api/download/audio/{cid}",
                    params={"format": audio_format},
                ) as resp:
                    if resp.status_code in {401, 403} and attempt == 0:
                        continue
                    if resp.status_code == 200:
                        first_chunk = b""
                        total_bytes = 0
                        with open(part_path, "wb") as fh:
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if not first_chunk:
                                    first_chunk = chunk[:32]
                                fh.write(chunk)
                                total_bytes += len(chunk)
                        if total_bytes > 0 and _looks_like_audio_or_zip(first_chunk):
                            part_path.replace(dest)
                            return {
                                "clip_id": cid,
                                "title": title or "Untitled",
                                "duration_s": duration_s,
                                "format": audio_format,
                                "path": str(dest),
                                "size_bytes": total_bytes,
                                "song_url": f"{FLOW_MUSIC_ORIGIN}/song/{cid}",
                            }
                        part_path.unlink(missing_ok=True)

        # Fallback: drive real Chrome UI download menu (`expect_download().save_as(dest)`).
        return self._download_clip_via_browser_fallback(
            cid,
            audio_format=audio_format,
            dest=dest,
            title=title,
            duration_s=duration_s,
        )

    def _download_clip_via_browser_fallback(
        self,
        clip_id: str,
        *,
        audio_format: AudioFormat,
        dest: Path,
        title: str | None,
        duration_s: float | None,
    ) -> dict[str, Any]:
        with BrowserSession(self.config) as session:
            page = session.ensure_authenticated(f"/song/{clip_id}")
            # Try direct in-page binary fetch returning base64 first
            b64_res = page.evaluate(
                """async ({ clipId, fmt, headers }) => {
                    const res = await fetch(`/__api/download/audio/${clipId}?format=${fmt}`, {
                        credentials: 'include',
                        headers: headers || {}
                    });
                    if (!res.ok) return { ok: false, status: res.status };
                    const buf = new Uint8Array(await res.arrayBuffer());
                    let binary = '';
                    const step = 0x8000;
                    for (let i = 0; i < buf.length; i += step) {
                        binary += String.fromCharCode.apply(null, buf.subarray(i, i + step));
                    }
                    return { ok: true, b64: btoa(binary), size: buf.length };
                }""",
                {
                    "clipId": clip_id,
                    "fmt": audio_format,
                    "headers": session.captured.headers,
                },
            )
            if b64_res and b64_res.get("ok") and b64_res.get("b64"):
                import base64

                raw_bytes = base64.b64decode(b64_res["b64"])
                if _looks_like_audio_or_zip(raw_bytes[:32]):
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(raw_bytes)
                    return {
                        "clip_id": clip_id,
                        "title": title or "Untitled",
                        "duration_s": duration_s,
                        "format": audio_format,
                        "path": str(dest),
                        "size_bytes": len(raw_bytes),
                        "song_url": f"{FLOW_MUSIC_ORIGIN}/song/{clip_id}",
                    }

            # Last resort: click main song More options -> Download -> WAV/MP3/M4A
            more_btn = page.locator('main button[aria-haspopup="menu"]:visible').first
            more_btn.click()
            page.get_by_text("Download", exact=False).first.hover()
            with page.expect_download(timeout=120_000) as dl_info:
                page.get_by_text(audio_format.upper(), exact=False).first.click()
            dl = dl_info.value
            dest.parent.mkdir(parents=True, exist_ok=True)
            dl.save_as(str(dest))
            return {
                "clip_id": clip_id,
                "title": title or "Untitled",
                "duration_s": duration_s,
                "format": audio_format,
                "path": str(dest),
                "size_bytes": dest.stat().st_size,
                "song_url": f"{FLOW_MUSIC_ORIGIN}/song/{clip_id}",
            }

    def batch_download_clips(
        self,
        clip_refs: list[str],
        *,
        out_path: Path | None = None,
        audio_format: AudioFormat = "m4a",
    ) -> dict[str, Any]:
        """Batch-download multiple clips via `POST /__api/batch-download-clip`."""
        cids = [parse_clip_ref(r) for r in clip_refs]
        dest = (
            out_path.expanduser().resolve()
            if out_path
            else (self.config.output_dir / f"flow-music-batch-{len(cids)}-tracks.zip").resolve()
        )
        dest.parent.mkdir(parents=True, exist_ok=True)

        auth = self._ensure_auth_material()
        with self._build_httpx_client(auth, timeout=300.0) as client:
            resp = client.post(
                "/__api/batch-download-clip",
                json={"clip_ids": cids, "format": audio_format},
            )
        if resp.status_code >= 400:
            raise ApiError(
                f"Batch download failed with HTTP {resp.status_code}.",
                details={"clip_ids": cids, "body": resp.text[:300]},
            )
        dest.write_bytes(resp.content)
        return {
            "clip_ids": cids,
            "count": len(cids),
            "format": audio_format,
            "path": str(dest),
            "size_bytes": len(resp.content),
        }

    # -------------------------------------------------------------------------
    # Workspace, Library & Discovery Endpoints
    # -------------------------------------------------------------------------

    def list_sessions(self, *, limit: int = 30, offset: int = 0) -> Any:
        """List Producer conversations (`GET /__api/conversations`)."""
        return self.request_json(
            "GET",
            "/__api/conversations",
            params={"limit": limit, "offset": offset},
        )

    def list_projects(self, *, limit: int = 20, offset: int = 0) -> Any:
        """List Flow Music projects (`GET /__api/projects`)."""
        return self.request_json(
            "GET",
            "/__api/projects",
            params={"offset": offset, "limit": limit},
        )

    def list_music_videos(self, *, limit: int = 20, offset: int = 0) -> Any:
        """List generated music & social videos (`GET /__api/music-videos/get`)."""
        return self.request_json(
            "GET",
            "/__api/music-videos/get",
            params={"offset": offset, "limit": limit},
        )

    def list_playlists(
        self,
        *,
        favorites: bool = False,
        public: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> Any:
        """List user playlists (`GET /__api/users/<uid>/playlists`)."""
        uid = self.resolve_user_id()
        return self.request_json(
            "GET",
            f"/__api/users/{uid}/playlists",
            params={
                "favorites": str(favorites).lower(),
                "public": str(public).lower(),
                "offset": offset,
                "limit": limit,
            },
        )

    def list_spaces(
        self,
        *,
        kind: str = "spaces",
        limit: int = 20,
        offset: int = 0,
    ) -> Any:
        """List vibe-coded interactive Spaces or VST plugins (`GET /__api/spaces/get`)."""
        if kind == "plugins":
            # Flow Music requests both vst_effect and vst_instrument for Plugins
            auth = self._ensure_auth_material()
            with self._build_httpx_client(auth) as client:
                resp = client.get(
                    "/__api/spaces/get",
                    params=[
                        ("space_type", "vst_effect"),
                        ("space_type", "vst_instrument"),
                        ("offset", str(offset)),
                        ("limit", str(limit)),
                    ],
                )
            if resp.status_code >= 400:
                raise ApiError(f"Failed to list VST plugins: HTTP {resp.status_code}")
            return resp.json()

        return self.request_json(
            "GET",
            "/__api/spaces/get",
            params={
                "space_type": "frontend_component",
                "offset": offset,
                "limit": limit,
            },
        )

    def get_turntable_progress(self) -> Any:
        """Fetch Turntable blind-listening progress (`GET /__api/turntable/progress`)."""
        return self.request_json("GET", "/__api/turntable/progress")

    def get_turntable_pairs(self, *, limit: int = 10) -> Any:
        """Fetch active Turntable Side A / Side B evaluation pairs (`GET /__api/turntable/pairs`)."""
        return self.request_json(
            "GET",
            "/__api/turntable/pairs",
            params={"limit": limit},
        )
