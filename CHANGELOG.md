# Changelog

All notable changes to `gmusic-cli` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.2] - 2026-12-09

### Fixed (End-to-End Live Production Verification)
- **Playwright Sync IPC Pump & `@supabase/ssr` Chunked Cookie Decoder (`gmusic auth login`)**:
  - Replaced `time.sleep()` inside the synchronous Playwright login polling loop with `page.wait_for_timeout()` + `ctx.cookies()` IPC calls so `page.url` navigation events from `accounts.google.com` back to `www.flowmusic.app` update in real time and Chrome closes automatically upon sign-in.
  - Added `extract_bearer_from_cookies()` to decode `@supabase/ssr` chunked `base64-` session cookies (`sb-sb-auth-token.0`, `sb-sb-auth-token.1`, ...) directly into `Authorization: Bearer <access_token>`.
- **Compose, Remix, Stems & Video Live E2E Hardening (`driver.py`, `api.py`)**:
  - Parsed string `duration.value` (`"72.56..."`) and lowercase `"completed"` status in `/__api/clips`, and seeded `_ClipTracker` baselines from `/__api/clips/auth-user` with `author_id` filtering so mini-player tracks never shadow newly generated clips.
  - Scoped visible Compose `Title` (`textarea[maxlength="100"]:visible`) and single-column `BPM`/`Length`/`Seed` inputs so adjacent controls never collide.
  - Targeted `main button[aria-haspopup="menu"]:visible` and top-level `main button[aria-label="Remix"]:visible` on `/song/<id>` (avoiding bottom mini-player collisions and nested Radix submenu hover loss).
  - Updated `gmusic video social` to support instant `modern|player|simple` 9:16 H.264 MP4 visualizer export as well as `ai` (8s/15s AI hook videos, 10 free/day).

## [0.1.1] - 2026-12-09

### Fixed
- **macOS OAuth Login Auto-Detection & Auto-Close (`gmusic auth login`)**:
  - Replaced raw `subprocess.Popen` (`proc.wait()`) — which hung on macOS when closing a Chrome window without quitting the app and triggered macOS Keychain encryption mismatches — with a Playwright-owned real Chrome session (`chromium_sandbox=True`, `ignore_default_args=["--enable-automation"]`, `--disable-blink-features=AutomationControlled`, `--password-store=basic`).
  - `gmusic auth login` now auto-triggers Flow Music's sign-in modal, watches `/__api/users/me` passively (skipping probes while Google OAuth tabs are active), flushes session cookies, and **automatically closes Chrome** as soon as login succeeds.
- **Same-Origin Cookie Session Oracle (`/__api/users/me`)**:
  - Removed the 20-second wait for a non-existent `authorization` header (`flowmusic.app` authenticates `/__api/*` via `HttpOnly` cookies), cutting headless session verification from >20s to ~1s.
- **Audited DOM & Radix UI Controls (`driver.py`)**:
  - Fixed `Cover` strength Radix `[role="slider"]` (`0.00..1.00`, `step=0.01`) stepping, `Trim Song` colon-suffixed labels (`Start:` / `End:`), `Extend` Settings popover opening, collapsible `Expand Advanced/Details section` buttons, dedicated `Upload audio file` / `Upload image file` inputs in `Producer`, and `More options for <song>` aria-label matching.

## [0.1.0] - 2026-12-09

### Added
- **Authentication & Persistent Real-Chrome Engine (`gmusic auth`, `gmusic config`)**:
  - `gmusic auth login` using system Google Chrome without `--enable-automation` flags, OS-level profile locking, and `0600` `/__api/` bearer-token caching.
  - `gmusic auth status`, `gmusic auth logout`, and `gmusic config list|get|set|unset|path`.
- **Billing & Quota Inspection (`gmusic credits`)**:
  - Live `/__api/billing/credits` balance (`1 credit = 12 tokens`), subscription tier, and daily free Social Video quota inspection.
- **Full Compose & Hidden Advanced Dynamics (`gmusic generate`)**:
  - Support for `--sound`, `--lyrics` / `--lyrics-file` / `--stdin`, `--instrumental`, `--bpm` (`1..999`), `--length` (`0..180s` with Lyria 3.5 `>= 60s` floor validation), `--seed`, `--model lyria-3.5|lyria-3-pro`, `--title`, `--cover-image`, and `--cover-prompt`.
- **Conversational Co-Producer (`gmusic producer`)**:
  - `Chat settings` automation (`--instrument`, `--ghostwriter standard|pro`, `--thinking standard|fast`, `--instructions`) plus multimodal `--ref-audio` (`<= 40MB`) and `--ref-image` (`<= 5MB`) uploads.
- **6-Mode Song Remixing (`gmusic remix`)**:
  - `cover` (`--strength 0.0..1.0`), `extend`, `replace` (repeatable `--region START-END`), `trim` (`0` credits), `use-prompt` (`0` credits), and `variation` gated behind mandatory `--yes` confirmation.
- **4-Track Stem Separation (`gmusic stems`)**:
  - Automated `audio__split_stems` extraction and lossless download of `vocals`, `drums`, `bass`, and `other` stems.
- **Social & Music Video Generation (`gmusic video`)**:
  - `gmusic video social` (`8s` / `15s`, `modern|player|simple` templates, 10 free/day), `gmusic video music-video`, `gmusic video list`, and `gmusic video download`.
- **Library, Lossless Direct Download & Workspace Commands**:
  - `gmusic songs list|get|edit-details|privacy`, `gmusic download` (single `wav|mp3|m4a` and `--batch`), `gmusic sessions`, `gmusic playlists`, `gmusic projects`, `gmusic spaces` (`spaces` & VST `plugins`), and `gmusic turntable status|pairs`.
- **Bundled Official-Standard Agent Skill (`gmusic skill show|install`)**:
  - Ships `flow-music` v2 Skill aligned with Google's official `gemini-api-cli` engineering contract and Google's official Lyria 3.5 Prompt Guide for Antigravity, Claude Code, and `.agents`.
