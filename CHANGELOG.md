# Changelog

All notable changes to `gmusic-cli` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
