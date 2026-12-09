"""Playwright UI + network hybrid drivers for Flow Music generative workflows.

Covers Compose (`gmusic generate`), Producer chat & Chat Settings (`gmusic producer`),
all Remix modes (`gmusic remix`), 4-track stem separation (`gmusic stems`),
Social & Music Video generation (`gmusic video`), and song detail/privacy editing.
"""

from __future__ import annotations

import contextlib
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from playwright.sync_api import Locator, Page, Response

from .api import FlowMusicApiClient
from .browser import BrowserSession
from .config import FLOW_MUSIC_ORIGIN, RuntimeConfig
from .errors import ApiError, BrowserError
from .models import (
    MODEL_UI_LABELS,
    ComposeRequest,
    PrivacyLevel,
    ProducerRequest,
    RemixRequest,
    StemsRequest,
    VideoRequest,
    format_mmss,
    parse_clip_ref,
    slugify_filename,
)

UUID_EXACT_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
SONG_HREF_RE = re.compile(
    r"/song/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)
STEM_NAMES = ("vocals", "drums", "bass", "other")


def _log(msg: str) -> None:
    """Emit operational progress strictly to stderr (keeping stdout clean for file paths/JSON)."""
    sys.stderr.write(f"[gmusic] {msg}\n")
    sys.stderr.flush()


class _ClipTracker:
    """Tracks pre-existing vs newly minted clip UUIDs across library API, DOM, and `/__api/clips`."""

    def __init__(self, page: Page, api: FlowMusicApiClient | None = None) -> None:
        self.page = page
        self.api = api
        self.expected_user_id: str | None = None
        self.baseline_ids: set[str] = set()
        self.discovered_ids: list[str] = []
        self.stem_records: list[dict[str, Any]] = []
        self.video_urls: list[str] = []

    def snapshot_baseline(self) -> None:
        self.baseline_ids.update(self._dom_song_ids())
        if self.api is not None:
            with contextlib.suppress(Exception):
                self.expected_user_id = self.api.resolve_user_id()
            with contextlib.suppress(Exception):
                for item in self.api.list_songs(limit=100):
                    if item.get("clip_id"):
                        self.baseline_ids.add(str(item["clip_id"]).lower())
        self.page.on("response", self._on_response)

    def _dom_song_ids(self) -> list[str]:
        try:
            hrefs: list[str] = self.page.eval_on_selector_all(
                'a[href*="/song/"]',
                "els => els.map(e => e.getAttribute('href') || '')",
            )
        except Exception:
            return []
        found: list[str] = []
        for href in hrefs:
            match = SONG_HREF_RE.search(href)
            if match:
                cid = match.group(1).lower()
                if cid not in found:
                    found.append(cid)
        return found

    def _record_candidate(self, cid: str) -> None:
        norm = cid.strip().lower()
        if UUID_EXACT_RE.match(norm) and norm not in self.baseline_ids and norm not in self.discovered_ids:
            self.discovered_ids.append(norm)

    def _on_response(self, response: Response) -> None:
        url = response.url
        if response.status >= 400:
            return
        try:
            if "/__api/clips" in url:
                body = response.json()
                clips = body.get("clips") if isinstance(body, dict) else None
                if isinstance(clips, dict):
                    for cid, obj in clips.items():
                        if (
                            self.expected_user_id
                            and isinstance(obj, dict)
                            and obj.get("author_id")
                            and str(obj.get("author_id")) != self.expected_user_id
                        ):
                            continue
                        self._record_candidate(str(cid))
                elif isinstance(clips, list):
                    for item in clips:
                        if isinstance(item, dict) and item.get("id"):
                            if (
                                self.expected_user_id
                                and item.get("author_id")
                                and str(item.get("author_id")) != self.expected_user_id
                            ):
                                continue
                            self._record_candidate(str(item["id"]))
            elif "/__api/music-video" in url or "/__api/music-videos" in url:
                body = response.json()
                self._extract_video_urls(body)
        except Exception:
            return

    def _extract_video_urls(self, node: Any) -> None:
        if isinstance(node, str) and (".mp4" in node or "video" in node) and node.startswith("http"):
            if node not in self.video_urls:
                self.video_urls.append(node)
        elif isinstance(node, dict):
            for v in node.values():
                self._extract_video_urls(v)
        elif isinstance(node, list):
            for item in node:
                self._extract_video_urls(item)

    def poll_new_completed_clips(
        self,
        api: FlowMusicApiClient,
        *,
        expected_count: int = 1,
        timeout_sec: int = 240,
    ) -> list[dict[str, Any]]:
        """Wait until at least `expected_count` new clip(s) reach playable COMPLETE state."""
        deadline = time.monotonic() + timeout_sec
        completed: dict[str, dict[str, Any]] = {}

        while time.monotonic() < deadline:
            for dom_id in self._dom_song_ids():
                self._record_candidate(dom_id)

            with contextlib.suppress(Exception):
                for recent in api.list_songs(limit=15):
                    rcid = recent.get("clip_id")
                    if rcid:
                        self._record_candidate(str(rcid))

            pending_ids = [cid for cid in self.discovered_ids if cid not in completed]
            if pending_ids:
                with contextlib.suppress(Exception):
                    clips_map = api.get_clips(pending_ids)
                    for cid, raw in clips_map.items():
                        if (
                            self.expected_user_id
                            and raw.get("author_id")
                            and str(raw.get("author_id")) != self.expected_user_id
                        ):
                            self.baseline_ids.add(cid)
                            continue
                        summary = api.normalize_clip_summary(raw)
                        status = str(summary.get("status") or "").upper()
                        dur = summary.get("duration_s")
                        if status in {"FAILED", "ERROR", "CANCELLED", "CANCELED"}:
                            raise BrowserError(f"Flow Music generation failed for clip {cid}.")
                        if status in {"COMPLETE", "COMPLETED"} and isinstance(dur, (int, float)) and dur > 0:
                            completed[cid] = summary

            if len(completed) >= expected_count:
                ordered = [completed[cid] for cid in self.discovered_ids if cid in completed]
                return ordered[:expected_count]

            self.page.wait_for_timeout(2500)

        raise BrowserError(
            f"Timed out after {timeout_sec}s waiting for Flow Music audio generation to complete.",
            hint="Check `gmusic songs list` in a moment or increase `GMUSIC_TIMEOUT_SEC`.",
        )


def _open_song_more_menu(page: Page) -> None:
    """Open the target song's own `...` menu inside `<main>` (avoiding the bottom mini-player)."""
    page.wait_for_timeout(800)
    menu_btn = page.locator('main button[aria-haspopup="menu"]:visible').first
    menu_btn.wait_for(state="visible", timeout=10_000)
    menu_btn.click()
    page.wait_for_timeout(300)


def _is_switch_checked(locator: Locator) -> bool:
    aria = locator.get_attribute("aria-checked")
    if aria is not None:
        return aria.lower() == "true"
    state = locator.get_attribute("data-state")
    if state is not None:
        return state.lower() == "checked"
    return False


def _set_switch(locator: Locator, desired: bool) -> None:
    locator.wait_for(state="visible", timeout=10_000)
    if _is_switch_checked(locator) != desired:
        locator.click()


def _fill_labeled_field(page: Page, label_text: str, value: str) -> None:
    """Fill a visible input located inside or next to a visible label (e.g. BPM, Length, Seed, Start:)."""
    filled = page.evaluate(
        """({ labelText, val }) => {
            const norm = (s) => (s || '').trim().replace(/:$/, '').toLowerCase();
            const isVis = (node) => {
                if (!node) return false;
                const r = node.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            };
            const target = norm(labelText);
            const nodes = Array.from(document.querySelectorAll('span, div, label'));
            for (const el of nodes) {
                if (el.children.length > 1 || !isVis(el)) continue;
                if (norm(el.textContent) === target) {
                    let container = el.parentElement;
                    for (let depth = 0; depth < 4 && container; depth++) {
                        const candidates = Array.from(
                            container.querySelectorAll('input:not([type="file"]):not([type="hidden"]), textarea')
                        ).filter(i => !i.disabled && isVis(i));
                        if (candidates.length === 1) {
                            const input = candidates[0];
                            input.focus();
                            const proto = input.tagName === 'TEXTAREA'
                                ? window.HTMLTextAreaElement.prototype
                                : window.HTMLInputElement.prototype;
                            const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                            if (setter) {
                                setter.call(input, val);
                            } else {
                                input.value = val;
                            }
                            input.dispatchEvent(new Event('input', { bubbles: true }));
                            input.dispatchEvent(new Event('change', { bubbles: true }));
                            input.blur();
                            return true;
                        }
                        if (candidates.length > 1) {
                            break;
                        }
                        container = container.parentElement;
                    }
                }
            }
            return false;
        }""",
        {"labelText": label_text, "val": value},
    )
    if not filled:
        raise BrowserError(f"Could not locate Flow Music input control for '{label_text}'.")


def _set_range_slider(page: Page, value: float) -> None:
    """Set Cover Strength slider (`0.00..1.00`, step `0.01`), supporting Radix `[role='slider']`."""
    clamped = round(max(0.0, min(1.0, value)), 2)
    ok = page.evaluate(
        """(val) => {
            const slider = document.querySelector('input[type="range"]');
            if (!slider) return false;
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) setter.call(slider, String(val));
            else slider.value = String(val);
            slider.dispatchEvent(new Event('input', { bubbles: true }));
            slider.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        }""",
        clamped,
    )
    if ok:
        return

    # Flow Music uses Radix UI `[role="slider"]` (min=0, max=1, step=0.01, default=0.5)
    slider = page.locator('[role="slider"]:visible').first
    if slider.count() > 0:
        slider.scroll_into_view_if_needed()
        slider.focus()
        now_attr = slider.get_attribute("aria-valuenow")
        try:
            current = float(now_attr) if now_attr is not None else 0.5
        except ValueError:
            slider.press("Home")
            current = 0.0
        delta_steps = int(round((clamped - current) * 100))
        key = "ArrowRight" if delta_steps > 0 else "ArrowLeft"
        for _ in range(abs(delta_steps)):
            slider.press(key)
        return

    raise BrowserError("Could not locate Cover Strength slider control.")


# -----------------------------------------------------------------------------
# 1. Compose (`gmusic generate`)
# -----------------------------------------------------------------------------


def generate_song(
    config: RuntimeConfig,
    api: FlowMusicApiClient,
    req: ComposeRequest,
) -> dict[str, Any]:
    """Drive the Flow Music Compose panel (including Advanced Dynamics) and download audio."""
    credits_before = api.enforce_budget(req.estimated_credits)

    with BrowserSession(config) as session:
        page = session.ensure_authenticated("/session?t=true")
        page.wait_for_timeout(800)
        sound_box = page.locator('textarea[aria-label="Sound description"]:visible').first
        if sound_box.count() == 0:
            toggle_btn = page.locator('button[aria-label*="compose panel" i]:visible').first
            toggle_btn.click()
            sound_box = page.locator('textarea[aria-label="Sound description"]:visible').first
            sound_box.wait_for(state="visible", timeout=10_000)

        tracker = _ClipTracker(page, api)
        tracker.snapshot_baseline()

        # 1. Lyrics & Instrumental toggle
        inst_switch = page.locator('[aria-label="Toggle instrumental mode"]:visible').first
        if req.instrumental:
            _set_switch(inst_switch, True)
        else:
            _set_switch(inst_switch, False)
            if req.lyrics:
                lyrics_box = page.locator('textarea[aria-label="Lyrics"]:visible').first
                lyrics_box.fill(req.lyrics)

        # 2. Sound description
        sound_box.fill(req.sound)

        # 3. Advanced Dynamics (BPM, Length, Seed, Model)
        needs_advanced = (
            req.bpm is not None
            or req.length_s is not None
            or req.seed is not None
            or req.model != "lyria-3.5"
        )
        if needs_advanced:
            adv_switch = page.locator('[aria-label="Toggle advanced sound mode"]:visible').first
            _set_switch(adv_switch, True)
            page.wait_for_timeout(300)

            if req.model:
                target_label = MODEL_UI_LABELS[req.model]
                model_btn = page.get_by_role(
                    "button", name=re.compile(r"Lyria 3(\.5| Pro)", re.I)
                ).first
                if model_btn.is_visible() and target_label.lower() not in (model_btn.inner_text() or "").lower():
                    model_btn.click()
                    page.get_by_text(target_label, exact=False).first.click()
                    page.wait_for_timeout(250)

            if req.bpm is not None:
                _fill_labeled_field(page, "BPM", str(req.bpm))
            if req.length_s is not None:
                length_val = "" if req.length_s == 0 else format_mmss(req.length_s)
                _fill_labeled_field(page, "Length", length_val)
            if req.seed is not None:
                _fill_labeled_field(page, "Seed", str(req.seed))

        # 4. Optional Details (Title, Cover Image, Prompt Image)
        if req.title or req.cover_image or req.cover_prompt:
            expand_details = page.locator('button[aria-label="Expand Details section"]:visible').first
            if expand_details.count() > 0:
                expand_details.scroll_into_view_if_needed()
                expand_details.click()
                page.wait_for_timeout(300)

            if req.title:
                title_input = page.locator(
                    'textarea[maxlength="100"]:visible, input[maxlength="100"]:visible'
                ).last
                title_input.scroll_into_view_if_needed()
                title_input.fill(req.title)

            if req.cover_image:
                hidden_img = page.locator('input[type="file"][accept*="image"]').last
                if hidden_img.count() > 0:
                    hidden_img.set_input_files(str(req.cover_image))
                else:
                    with page.expect_file_chooser(timeout=10_000) as fc_info:
                        page.get_by_role("button", name=re.compile("Upload image", re.I)).first.click()
                    fc_info.value.set_files(str(req.cover_image))
                page.wait_for_timeout(1200)
            elif req.cover_prompt:
                page.get_by_role("button", name=re.compile("Prompt image", re.I)).first.click()
                dialog = page.get_by_role("dialog").last
                dialog.get_by_role("textbox").first.fill(req.cover_prompt)
                dialog.get_by_role("button", name=re.compile("Generate", re.I)).click()
                dialog.wait_for(state="hidden", timeout=45_000)

        # 5. Click Compose Generate
        _log(f"Submitting Compose generation ({MODEL_UI_LABELS[req.model]})...")
        gen_btn = page.get_by_role("button", name="Generate", exact=True).last
        gen_btn.click()

        new_clips = tracker.poll_new_completed_clips(
            api,
            expected_count=1,
            timeout_sec=config.timeout_sec,
        )
        session.persist_captured_auth()

    clip = new_clips[0]
    _log(f"Clip ready: {clip['clip_id']} ({clip.get('title')}, {clip.get('duration_s')}s). Downloading {req.audio_format.upper()}...")
    dl = api.download_clip(
        clip["clip_id"],
        audio_format=req.audio_format,
        out_path=req.out_path,
        title_hint=req.title or clip.get("title"),
    )

    credits_after = None
    with contextlib.suppress(Exception):
        credits_after = api.get_credits().get("credits_remaining")

    return {
        "ok": True,
        "clip_id": clip["clip_id"],
        "title": req.title or clip.get("title") or dl.get("title"),
        "duration_s": clip.get("duration_s"),
        "bpm": req.bpm,
        "seed": req.seed,
        "model": req.model,
        "instrumental": req.instrumental,
        "format": req.audio_format,
        "path": dl["path"],
        "size_bytes": dl["size_bytes"],
        "song_url": clip.get("song_url"),
        "credits_before": credits_before,
        "credits_after": credits_after,
    }


# -----------------------------------------------------------------------------
# 2. Producer Conversational Co-Producer (`gmusic producer`)
# -----------------------------------------------------------------------------


def run_producer(
    config: RuntimeConfig,
    api: FlowMusicApiClient,
    req: ProducerRequest,
) -> dict[str, Any]:
    """Configure Producer Chat Settings and/or send a multimodal Producer prompt."""
    credits_before = api.enforce_budget(req.estimated_credits)
    target = f"/session/{req.session_id}" if req.session_id else "/session"

    with BrowserSession(config) as session:
        page = session.ensure_authenticated(target)
        tracker = _ClipTracker(page, api)
        tracker.snapshot_baseline()

        # Apply Chat Settings if requested
        if any(v is not None for v in (req.instrument, req.ghostwriter, req.thinking, req.instructions)):
            settings_btn = page.get_by_role("button", name=re.compile("Chat settings", re.I)).first
            settings_btn.click()
            page.wait_for_timeout(300)

            if req.instrument:
                label = MODEL_UI_LABELS[req.instrument]
                page.get_by_text(label, exact=False).first.click()
            if req.ghostwriter:
                gw_label = "Pro" if req.ghostwriter == "pro" else "Standard"
                page.get_by_text("Ghostwriter", exact=False).first.hover()
                page.get_by_text(gw_label, exact=True).first.click()
            if req.thinking:
                th_label = "Fast" if req.thinking == "fast" else "Standard"
                page.get_by_text("Producer", exact=True).last.hover()
                page.get_by_text(th_label, exact=True).last.click()
            if req.instructions:
                page.get_by_text("Customize Producer", exact=False).first.click()
                dialog = page.get_by_role("dialog").last
                dialog.locator("textarea").first.fill(req.instructions)
                save_btn = dialog.get_by_role("button", name=re.compile("Save|Done", re.I)).first
                if save_btn.count() > 0:
                    save_btn.click()
                else:
                    page.keyboard.press("Escape")
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)

        # Attach multimodal audio or image via Flow Music's dedicated hidden file inputs
        if req.ref_audio:
            audio_input = page.locator('input[type="file"][aria-label="Upload audio file"]').first
            if audio_input.count() > 0:
                audio_input.set_input_files(str(req.ref_audio))
            else:
                with page.expect_file_chooser(timeout=10_000) as fc_info:
                    page.get_by_role("button", name=re.compile("Add audio or image", re.I)).first.click()
                    page.get_by_text(re.compile("Audio", re.I)).first.click()
                fc_info.value.set_files(str(req.ref_audio))
            page.wait_for_timeout(1800)

        if req.ref_image:
            img_input = page.locator('input[type="file"][aria-label="Upload image file"]').first
            if img_input.count() > 0:
                img_input.set_input_files(str(req.ref_image))
            else:
                with page.expect_file_chooser(timeout=10_000) as fc_info:
                    page.get_by_role("button", name=re.compile("Add audio or image", re.I)).first.click()
                    page.get_by_text(re.compile("Image", re.I)).first.click()
                fc_info.value.set_files(str(req.ref_image))
            page.wait_for_timeout(1500)

        generated_clips: list[dict[str, Any]] = []
        reply_excerpt = ""
        current_url = page.url

        if req.prompt:
            _log("Sending message to Flow Music Producer...")
            chat_box = page.locator(
                'textarea[aria-label="Chat message"]:visible, [role="textbox"][aria-label="Chat message"]:visible, textarea[placeholder*="Producer" i]:visible'
            ).first
            chat_box.fill(req.prompt)
            send_btn = page.locator('button[aria-label*="Send message" i]:visible').first
            if send_btn.count() > 0 and send_btn.is_enabled():
                send_btn.click()
            else:
                chat_box.press("Enter")

            if req.download_tracks:
                generated_clips = tracker.poll_new_completed_clips(
                    api,
                    expected_count=1,
                    timeout_sec=config.timeout_sec,
                )
                current_url = page.url
            else:
                started_wait = time.monotonic()
                deadline = started_wait + min(config.timeout_sec, 180)
                while time.monotonic() < deadline:
                    page.wait_for_timeout(3000)
                    current_url = page.url
                    for dom_id in tracker._dom_song_ids():
                        tracker._record_candidate(dom_id)
                    with contextlib.suppress(Exception):
                        for recent in api.list_songs(limit=10):
                            if recent.get("clip_id"):
                                tracker._record_candidate(str(recent["clip_id"]))
                    if tracker.discovered_ids:
                        generated_clips = tracker.poll_new_completed_clips(
                            api,
                            expected_count=len(tracker.discovered_ids),
                            timeout_sec=max(30, int(deadline - time.monotonic())),
                        )
                        break
                    busy = page.locator('button[aria-label*="Stop" i]:visible').count() > 0
                    if not busy and "/session/" in current_url and (time.monotonic() - started_wait) >= 12.0:
                        break

            with contextlib.suppress(Exception):
                reply_excerpt = page.locator("main").inner_text()[-1200:].strip()

        session.persist_captured_auth()

    downloaded: list[dict[str, Any]] = []
    if req.download_tracks and generated_clips:
        for clip in generated_clips:
            dl = api.download_clip(
                clip["clip_id"],
                audio_format=req.audio_format,
                out_path=req.out_dir,
                title_hint=clip.get("title"),
            )
            downloaded.append(dl)

    credits_after = None
    with contextlib.suppress(Exception):
        credits_after = api.get_credits().get("credits_remaining")

    session_match = re.search(r"/session/([^/?#]+)", current_url)
    resolved_session_id = session_match.group(1) if session_match else req.session_id

    return {
        "ok": True,
        "session_id": resolved_session_id,
        "session_url": current_url,
        "clips": generated_clips,
        "downloaded": downloaded,
        "path": downloaded[0]["path"] if downloaded else None,
        "reply_excerpt": reply_excerpt or None,
        "credits_before": credits_before,
        "credits_after": credits_after,
    }


# -----------------------------------------------------------------------------
# 3. Remix (`gmusic remix`: cover, extend, replace, trim, use-prompt, variation)
# -----------------------------------------------------------------------------


def remix_song(
    config: RuntimeConfig,
    api: FlowMusicApiClient,
    req: RemixRequest,
) -> dict[str, Any]:
    """Execute any of Flow Music's 6 song Remix workflows and download the result."""
    if req.mode == "use-prompt":
        meta = api.get_clip(req.clip_id)
        return {
            "ok": True,
            "mode": "use-prompt",
            "clip_id": req.clip_id,
            "title": meta.get("title"),
            "sound_prompt": meta.get("sound_prompt"),
            "lyrics": meta.get("lyrics"),
            "song_url": meta.get("song_url"),
            "credits_spent": 0,
        }

    credits_before = api.enforce_budget(req.estimated_credits)

    mode_menu_label = {
        "cover": "Cover",
        "extend": "Extend",
        "replace": "Replace",
        "trim": "Trim",
        "variation": "Variation",
    }[req.mode]

    with BrowserSession(config) as session:
        page = session.ensure_authenticated(f"/song/{req.clip_id}")
        tracker = _ClipTracker(page, api)
        tracker.snapshot_baseline()
        tracker.baseline_ids.add(req.clip_id)

        # Open target song's top-level Remix menu directly (avoids nested hover submenu dismissal)
        page.wait_for_timeout(800)
        remix_btn = page.locator('main button[aria-label="Remix"]:visible').first
        if remix_btn.count() > 0:
            remix_btn.click()
            page.wait_for_timeout(300)
        else:
            _open_song_more_menu(page)
            rem_item = page.locator('[role="menuitem"]:has-text("Remix"):visible').first
            rem_item.focus()
            page.keyboard.press("ArrowRight")
            page.wait_for_timeout(300)

        page.locator(f'[role="menuitem"]:has-text("{mode_menu_label}"):visible').first.click()
        page.wait_for_timeout(900)

        if req.mode == "variation":
            _log("Triggered Variation (--yes confirmed); waiting for new clip...")
        elif req.mode == "trim":
            assert req.trim_start_s is not None and req.trim_end_s is not None
            dialog = page.get_by_role("dialog").last
            dialog.wait_for(state="visible", timeout=10_000)
            _fill_labeled_field(page, "Start:", format_mmss(req.trim_start_s))
            _fill_labeled_field(page, "End:", format_mmss(req.trim_end_s))
            if req.loop:
                loop_switch = dialog.get_by_role("switch").first
                if loop_switch.count() > 0:
                    _set_switch(loop_switch, True)
            dialog.get_by_role("button", name="Trim", exact=True).click()
        else:
            # Cover / Extend / Replace navigate to `/session?t=true` with the right-hand Remix panel
            page.wait_for_timeout(1200)
            inst_box = page.locator(
                'textarea[aria-label="Instruction"]:visible, input[aria-label="Instruction"]:visible, [role="textbox"][aria-label="Instruction"]:visible'
            ).first
            if inst_box.count() == 0:
                toggle_btn = page.locator('button[aria-label*="compose panel" i]:visible').first
                if toggle_btn.count() > 0:
                    toggle_btn.click()
                    page.wait_for_timeout(600)
                inst_box = page.locator(
                    'textarea[aria-label="Instruction"]:visible, input[aria-label="Instruction"]:visible, [role="textbox"][aria-label="Instruction"]:visible'
                ).first
                inst_box.wait_for(state="visible", timeout=10_000)

            if req.mode == "cover":
                _set_range_slider(page, req.strength)
            elif req.mode == "extend":
                settings_btn = page.get_by_role("button", name="Settings", exact=True).first
                if (req.extend_from_s is not None or req.extend_length_s is not None) and settings_btn.count() > 0:
                    settings_btn.click()
                    page.wait_for_timeout(250)
                    if req.extend_from_s is not None:
                        _fill_labeled_field(page, "Extend from", format_mmss(req.extend_from_s))
                    if req.extend_length_s is not None:
                        with contextlib.suppress(BrowserError):
                            _fill_labeled_field(page, "Length", format_mmss(req.extend_length_s))
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(200)
            elif req.mode == "replace":
                add_region_btn = page.locator('button[aria-label="Add region"]:visible').first
                for idx, (_start_s, _end_s) in enumerate(req.regions):
                    if idx > 0 and add_region_btn.count() > 0 and add_region_btn.is_enabled():
                        add_region_btn.click()
                        page.wait_for_timeout(200)

            if req.instruction:
                inst_box.fill(req.instruction)

            if req.lyrics:
                edit_lyrics_btn = page.get_by_role("button", name=re.compile("Edit Lyrics", re.I)).first
                if edit_lyrics_btn.count() > 0 and edit_lyrics_btn.is_visible():
                    edit_lyrics_btn.click()
                    page.wait_for_timeout(250)
                lyrics_box = page.locator('textarea[aria-label="Lyrics"], textarea').last
                lyrics_box.fill(req.lyrics)

            if req.seed is not None:
                expand_adv = page.locator('button[aria-label="Expand Advanced section"]:visible').first
                if expand_adv.count() > 0:
                    expand_adv.scroll_into_view_if_needed()
                    expand_adv.click()
                    page.wait_for_timeout(250)
                _fill_labeled_field(page, "Seed", str(req.seed))

            if req.title:
                expand_det = page.locator('button[aria-label="Expand Details section"]:visible').first
                if expand_det.count() > 0:
                    expand_det.scroll_into_view_if_needed()
                    expand_det.click()
                    page.wait_for_timeout(250)
                title_in = page.locator('textarea[maxlength="100"]:visible, input[maxlength="100"]:visible').last
                if title_in.count() > 0:
                    title_in.scroll_into_view_if_needed()
                    title_in.fill(req.title)

            submit_btn = page.get_by_role("button", name="Generate", exact=True).last
            submit_btn.click()

        _log(f"Waiting for {mode_menu_label} clip rendering...")
        new_clips = tracker.poll_new_completed_clips(
            api,
            expected_count=1,
            timeout_sec=config.timeout_sec,
        )
        session.persist_captured_auth()

    clip = new_clips[0]
    dl = api.download_clip(
        clip["clip_id"],
        audio_format=req.audio_format,
        out_path=req.out_path,
        title_hint=req.title or clip.get("title"),
    )

    credits_after = None
    with contextlib.suppress(Exception):
        credits_after = api.get_credits().get("credits_remaining")

    return {
        "ok": True,
        "source_clip_id": req.clip_id,
        "mode": req.mode,
        "clip_id": clip["clip_id"],
        "title": req.title or clip.get("title") or dl.get("title"),
        "duration_s": clip.get("duration_s"),
        "format": req.audio_format,
        "path": dl["path"],
        "size_bytes": dl["size_bytes"],
        "song_url": clip.get("song_url"),
        "credits_before": credits_before,
        "credits_after": credits_after,
    }


# -----------------------------------------------------------------------------
# 4. Split Stems (`gmusic stems`: vocals, drums, bass, other)
# -----------------------------------------------------------------------------


def split_stems(
    config: RuntimeConfig,
    api: FlowMusicApiClient,
    req: StemsRequest,
) -> dict[str, Any]:
    """Trigger `Split stems` (`audio__split_stems`) and download all 4 isolated stem tracks."""
    credits_before = api.enforce_budget(req.estimated_credits)
    source_meta = api.get_clip(req.clip_id)
    base_slug = slugify_filename(source_meta.get("title") or "stems")
    target_dir = (
        req.out_dir.expanduser().resolve()
        if req.out_dir
        else (config.output_dir / f"{base_slug}-{req.clip_id[:8]}-stems").resolve()
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    with BrowserSession(config) as session:
        page = session.ensure_authenticated(f"/song/{req.clip_id}")
        tracker = _ClipTracker(page, api)
        tracker.snapshot_baseline()
        tracker.baseline_ids.add(req.clip_id)

        _open_song_more_menu(page)
        split_item = page.locator('[role="menuitem"]:has-text("Split stems"):visible').first
        if split_item.count() > 0:
            split_item.click()
        else:
            page.locator('[role="menuitem"]:has-text("Download"):visible').first.hover()
            page.wait_for_timeout(250)
            page.get_by_text(re.compile("Get stems|Split stems", re.I)).first.click()

        _log(f"Splitting 4 stems (vocals, drums, bass, other) for {req.clip_id[:8]}...")
        stem_clips = tracker.poll_new_completed_clips(
            api,
            expected_count=4,
            timeout_sec=config.timeout_sec,
        )
        session.persist_captured_auth()

    stems_out: list[dict[str, Any]] = []
    for idx, clip in enumerate(stem_clips):
        title_lower = (clip.get("title") or "").lower()
        matched_stem = next((s for s in STEM_NAMES if s in title_lower), STEM_NAMES[idx % 4])
        out_file = target_dir / f"{matched_stem}.{req.audio_format}"
        dl = api.download_clip(
            clip["clip_id"],
            audio_format=req.audio_format,
            out_path=out_file,
            title_hint=f"{source_meta.get('title')}-{matched_stem}",
        )
        stems_out.append(
            {
                "stem": matched_stem,
                "clip_id": clip["clip_id"],
                "format": req.audio_format,
                "path": dl["path"],
                "size_bytes": dl["size_bytes"],
            }
        )

    credits_after = None
    with contextlib.suppress(Exception):
        credits_after = api.get_credits().get("credits_remaining")

    return {
        "ok": True,
        "source_clip_id": req.clip_id,
        "title": source_meta.get("title"),
        "format": req.audio_format,
        "out_dir": str(target_dir),
        "path": str(target_dir),
        "stems": stems_out,
        "credits_before": credits_before,
        "credits_after": credits_after,
    }


# -----------------------------------------------------------------------------
# 5. Video (`gmusic video`: social 8s/15s + music-video + download)
# -----------------------------------------------------------------------------


def create_video(
    config: RuntimeConfig,
    api: FlowMusicApiClient,
    req: VideoRequest,
) -> dict[str, Any]:
    """Generate a Social video (10 free/day) or full Music video and download `.mp4`."""
    credits_before = api.enforce_budget(req.estimated_credits)
    source_meta = api.get_clip(req.clip_id)
    dest = api.resolve_output_path(
        clip_id=req.clip_id,
        title=f"{source_meta.get('title')}-{req.mode}",
        ext="mp4",
        explicit_out=req.out_path,
    )

    baseline_video_ids: set[str] = set()
    with contextlib.suppress(Exception):
        existing = api.list_music_videos(limit=20)
        for item in _extract_video_records(existing):
            if item.get("id"):
                baseline_video_ids.add(str(item["id"]))

    saved_via_download = False
    discovered_video_url: str | None = None
    discovered_video_id: str | None = None

    with BrowserSession(config) as session:
        page = session.ensure_authenticated(f"/song/{req.clip_id}")
        tracker = _ClipTracker(page, api)
        tracker.snapshot_baseline()

        _open_song_more_menu(page)
        page.locator('[role="menuitem"]:has-text("Create video"):visible').first.click()
        dialog = page.locator('[role="dialog"]:visible').last
        dialog.wait_for(state="visible", timeout=10_000)
        page.wait_for_timeout(400)

        if req.mode == "social":
            if req.template in {"modern", "player", "simple"}:
                tpl_label = req.template.capitalize()
                _log(f"Rendering '{tpl_label}' Social video card for {req.clip_id[:8]}...")
                card = dialog.locator(f'div.cursor-pointer:has-text("{tpl_label}")').last
                try:
                    with page.expect_download(timeout=45_000) as dl_info:
                        card.click()
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dl_info.value.save_as(str(dest))
                    saved_via_download = True
                except Exception:
                    vid_src = page.evaluate(
                        """() => {
                            const v = document.querySelector('[role="dialog"] video, video');
                            return v ? (v.currentSrc || v.src || null) : null;
                        }"""
                    )
                    if vid_src and str(vid_src).startswith("http"):
                        discovered_video_url = str(vid_src)
            else:
                # AI Hook Social video (`8s` or `15s`, 10 free/day)
                len_btn = dialog.get_by_role("button", name=f"{req.length_s}s", exact=True).first
                if len_btn.count() > 0:
                    len_btn.click()
                    page.wait_for_timeout(200)
                social_card = dialog.locator('div.cursor-pointer:has-text("Social video")').first
                social_card.click()
                page.wait_for_timeout(1000)
        else:
            # Full AI Music Video
            mv_card = dialog.locator('div.cursor-pointer:has-text("Music video")').first
            mv_card.click()
            page.wait_for_timeout(800)
            onboard_btn = page.locator(
                '[role="dialog"] button:has-text("Continue"), [role="dialog"] button:has-text("Create"), [role="dialog"] button:has-text("Start"), [role="dialog"] button:has-text("Got it")'
            ).first
            if onboard_btn.count() > 0 and onboard_btn.is_visible():
                onboard_btn.click()
                page.wait_for_timeout(1000)
            if req.prompt:
                chat_box = page.locator('textarea[aria-label="Chat message"]:visible').first
                if chat_box.count() > 0:
                    chat_box.fill(req.prompt)
                    send_btn = page.get_by_role("button", name=re.compile("Send message", re.I)).first
                    if send_btn.count() > 0 and send_btn.is_enabled():
                        send_btn.click()

        if not saved_via_download and not discovered_video_url:
            _log(f"Waiting for Flow Music {req.mode} video render...")
            deadline = time.monotonic() + config.timeout_sec
            while time.monotonic() < deadline:
                if tracker.video_urls:
                    discovered_video_url = tracker.video_urls[-1]
                    break
                vid_src = page.evaluate(
                    """() => {
                        const v = document.querySelector('[role="dialog"] video, main video');
                        const src = v ? (v.currentSrc || v.src || '') : '';
                        return src.startsWith('http') ? src : null;
                    }"""
                )
                if vid_src:
                    discovered_video_url = str(vid_src)
                    break
                with contextlib.suppress(Exception):
                    latest = api.list_music_videos(limit=10)
                    for rec in _extract_video_records(latest):
                        vid_id = str(rec.get("id") or "")
                        v_url = (
                            rec.get("final_video_url")
                            or rec.get("video_url")
                            or rec.get("url")
                            or rec.get("download_url")
                        )
                        if vid_id and vid_id not in baseline_video_ids and v_url:
                            discovered_video_id = vid_id
                            discovered_video_url = str(v_url)
                            break
                    if discovered_video_url:
                        break
                dl_btn = page.locator('[role="dialog"] button:has-text("Download"):visible').last
                if dl_btn.count() > 0 and dl_btn.is_enabled():
                    with page.expect_download(timeout=60_000) as dl_info:
                        dl_btn.click()
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dl_info.value.save_as(str(dest))
                    saved_via_download = True
                    break
                page.wait_for_timeout(3000)

        session.persist_captured_auth()

    if not saved_via_download:
        if not discovered_video_url:
            raise BrowserError(
                f"Timed out waiting for {req.mode} video file URL.",
                hint="Check `gmusic video list` to view render status and download when ready.",
            )
        download_video_asset(api, discovered_video_url, dest)

    credits_after = None
    with contextlib.suppress(Exception):
        credits_after = api.get_credits().get("credits_remaining")

    return {
        "ok": True,
        "mode": req.mode,
        "source_clip_id": req.clip_id,
        "video_id": discovered_video_id,
        "length_s": req.length_s if req.mode == "social" else None,
        "template": req.template if req.mode == "social" else None,
        "format": "mp4",
        "path": str(dest),
        "size_bytes": dest.stat().st_size if dest.exists() else 0,
        "credits_before": credits_before,
        "credits_after": credits_after,
    }


def _extract_video_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("videos", "music_videos", "items", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
            if isinstance(val, dict):
                return [x for x in val.values() if isinstance(x, dict)]
    return []


def download_video_asset(api: FlowMusicApiClient, video_id_or_url: str, out_path: Path | None) -> dict[str, Any]:
    """Download an existing Flow Music video by video ID or direct `.mp4` URL."""
    ref = video_id_or_url.strip()
    video_url = ref if ref.startswith("http") and ".mp4" in ref else None
    video_id = None

    if not video_url:
        records = _extract_video_records(api.list_music_videos(limit=50))
        for rec in records:
            rid = str(rec.get("id") or "")
            if rid == ref or ref in rid:
                video_id = rid
                video_url = rec.get("video_url") or rec.get("url") or rec.get("download_url")
                break

    if not video_url:
        raise ApiError(
            f"Could not resolve downloadable MP4 URL for '{video_id_or_url}'.",
            hint="Run `gmusic video list -o json` to inspect available video IDs and URLs.",
        )

    dest = (
        out_path.expanduser().resolve()
        if out_path
        else (api.config.output_dir / f"flow-video-{(video_id or 'clip')[:8]}.mp4").resolve()
    )
    dest.parent.mkdir(parents=True, exist_ok=True)

    with httpx.Client(proxy=api.config.proxy, follow_redirects=True, timeout=300.0) as client:
        resp = client.get(video_url)
        if resp.status_code >= 400:
            raise ApiError(f"Video download failed with HTTP {resp.status_code}")
        dest.write_bytes(resp.content)

    return {
        "ok": True,
        "video_id": video_id,
        "video_url": video_url,
        "format": "mp4",
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
    }


# -----------------------------------------------------------------------------
# 6. Song Details & Privacy Management (`gmusic songs edit-details / privacy`)
# -----------------------------------------------------------------------------


def edit_song_details(
    config: RuntimeConfig,
    clip_ref: str,
    *,
    title: str | None = None,
    displayed_lyrics: str | None = None,
    cover_image: Path | None = None,
) -> dict[str, Any]:
    """Update a song's Name, Cover art, or Displayed lyrics via `Details -> Edit details`."""
    cid = parse_clip_ref(clip_ref)
    with BrowserSession(config) as session:
        page = session.ensure_authenticated(f"/song/{cid}")
        _open_song_more_menu(page)
        det_item = page.locator('[role="menuitem"]:has-text("Details"):visible').first
        det_item.focus()
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(250)
        page.locator('[role="menuitem"]:has-text("Edit details"):visible').first.click()

        dialog = page.get_by_role("dialog").last
        dialog.wait_for(state="visible", timeout=10_000)

        if title is not None:
            name_box = dialog.get_by_role("textbox", name="Song name").first
            if name_box.count() > 0:
                name_box.fill(title)
            else:
                dialog.locator("input[type='text'], input:not([type])").first.fill(title)
        if displayed_lyrics is not None:
            dialog.locator("textarea").first.fill(displayed_lyrics)
        if cover_image is not None:
            file_in = dialog.locator('input[type="file"][accept*="image"], input[type="file"]')
            if file_in.count() > 0:
                file_in.first.set_input_files(str(cover_image))
            else:
                with page.expect_file_chooser(timeout=10_000) as fc_info:
                    dialog.get_by_role("button", name="Upload", exact=True).click()
                fc_info.value.set_files(str(cover_image))

        dialog.get_by_role("button", name=re.compile("^Save$", re.I)).first.click()
        dialog.wait_for(state="hidden", timeout=15_000)
        session.persist_captured_auth()

    return {
        "ok": True,
        "clip_id": cid,
        "updated": {
            "title": title,
            "displayed_lyrics_updated": displayed_lyrics is not None,
            "cover_image": str(cover_image) if cover_image else None,
        },
        "song_url": f"{FLOW_MUSIC_ORIGIN}/song/{cid}",
    }


def set_song_privacy(
    config: RuntimeConfig,
    clip_ref: str,
    *,
    visibility: PrivacyLevel,
    allow_remix: bool | None = None,
) -> dict[str, Any]:
    """Update song visibility (`only-me`, `link-only`, `public`) and community remix switch."""
    cid = parse_clip_ref(clip_ref)
    ui_label = {
        "only-me": "Only me",
        "link-only": "Anyone with the link",
        "public": "Publish",
    }[visibility]

    with BrowserSession(config) as session:
        page = session.ensure_authenticated(f"/song/{cid}")
        _open_song_more_menu(page)
        det_item = page.locator('[role="menuitem"]:has-text("Details"):visible').first
        det_item.focus()
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(250)
        priv_item = page.locator('[role="menuitem"]:has-text("Privacy"):visible').first
        priv_item.focus()
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(250)

        if allow_remix is not None:
            remix_switch = page.get_by_role("switch").first
            if remix_switch.count() > 0:
                _set_switch(remix_switch, allow_remix)

        target_opt = page.get_by_text(re.compile(ui_label, re.I)).first
        target_opt.click()
        page.wait_for_timeout(800)
        session.persist_captured_auth()

    return {
        "ok": True,
        "clip_id": cid,
        "visibility": visibility,
        "allow_community_remix": allow_remix,
        "song_url": f"{FLOW_MUSIC_ORIGIN}/song/{cid}",
    }
