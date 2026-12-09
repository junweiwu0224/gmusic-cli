# gmusic-cli (`gmusic`)

[![Tests](https://img.shields.io/badge/tests-37%20passed-brightgreen.svg)](./tests)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent_Skill-Antigravity_%7C_Claude_Code_%7C_.agents-8A2BE2)](./skills/flow-music/SKILL.md)

**English** | **[简体中文](./README.zh-CN.md)**

Production command-line interface and AI Agent Skill for **[Google Flow Music](https://www.flowmusic.app)** (**Lyria 3.5**): compose studio-grade vocal songs & instrumental soundtracks, collaborate with Producer (`Ghostwriter Pro`), remix (`Cover`, `Extend`, `Replace`, `Trim`), split 4-track stems (`vocals`, `drums`, `bass`, `other`), render Social & Music videos, and download lossless `WAV` / `MP3` / `M4A` directly to disk.

---

## Why `gmusic-cli`?

1. **Zero-Friction Google OAuth Persistence**: `gmusic auth login` opens your real system Google Chrome *without* `--enable-automation` flags so Google sign-in never blocks. Subsequent commands run headlessly against that isolated profile with OS file locking and `0600` `/__api/` bearer-token caching for sub-second queries.
2. **Bypasses Sandboxed `blob:` Download Failures**: Instead of clicking fragile browser download menus that fail in embedded webviews, `gmusic` streams raw audio bytes directly from Flow Music's authenticated `/__api/download/audio/<clip_id>?format=wav|mp3|m4a` endpoint.
3. **Google Official `gemini-api-cli` Engineering Contract**:
   - **Composable Unix Pipes**: Media commands print **only the saved file path on `stdout`** (progress logs go strictly to `stderr`), making `BGM=$(gmusic generate ...)` effortless.
   - **Structured Metadata (`-o json` / `--json`)**: Machine-readable envelopes with `clip_id`, `duration_s`, `song_url`, `path`, `size_bytes`, `credits_before`, and `credits_after`.
   - **Zero-Credit Pre-Flight Guardrails (`--dry-run` & `--max-credits`)**: Catches invalid parameters (such as `Lyria 3.5`'s `>= 60s` non-zero length floor or `--instrumental` + `--lyrics` conflicts) offline with deterministic exit codes (`0..4`) before spending a single credit.
4. **Bundled Google Official Lyria 3.5 Agent Skill**: Ships with a ready-to-install `SKILL.md` encoding Google's official 6-part Lyria 3.5 prompt architecture for **Google Antigravity**, **Claude Code**, and `.agents`-compatible coding agents.

```mermaid
flowchart LR
    Agent["Developer / AI Agent"] --> Skill["flow-music Skill (Official Lyria 3.5 Rules)"]
    Skill -->|"--dry-run / -o json"| CLI["gmusic CLI (Real Chrome Profile + /__api/ Client)"]
    CLI -->|"Authenticated Stream"| Disk["Local Lossless WAV / MP3 / 4-Track Stems / MP4"]
    Disk -->|"Unix Pipe"| AV["gflow / ffmpeg Video Soundtrack Mixing"]
```

---

## Installation

### Recommended: Install globally with `uv`

```bash
uv tool install git+https://github.com/junweiwu0224/gmusic-cli.git
```

Or from a local clone:

```bash
git clone https://github.com/junweiwu0224/gmusic-cli.git
cd gmusic-cli
uv tool install .
```

> **Prerequisite**: Standard **Google Chrome** installed on macOS, Linux, or Windows.

### Install the Bundled AI Agent Skill

Install the `flow-music` Skill into **Google Antigravity** (`~/.gemini/config/skills/flow-music/SKILL.md`), **Claude Code** (`~/.claude/skills/flow-music/SKILL.md`), or `.agents` in one command:

```bash
# Install for Google Antigravity
gmusic skill install --target antigravity --force

# Or install across Antigravity + Claude Code + ~/.agents simultaneously
gmusic skill install --target all --force
```

---

## Quick Start

### 1. Authenticate Once

```bash
gmusic auth login
```

Sign in to `https://www.flowmusic.app` in the opened Chrome window, then close that window. Verify your session and live credit balance (`1 credit = 12 tokens`):

```bash
gmusic auth status
gmusic credits --subscription --social-quota -o json
```

### 2. Compose a Studio Song (with Hidden `Advanced Dynamics` Controls)

```bash
gmusic generate \
  --title "Midnight Neon Ferry" \
  --sound "Late-1980s Mandarin City Pop fused with modern Neo-Soul, Fender Rhodes electric piano, slap Precision Bass, warm Juno-106 analog synth pads, tight gated snare, 102 BPM in F# minor, nostalgic harbor rain atmosphere, Male Baritone warm velvety vocal. Structure: [Intro] -> [Verse 1] -> [Pre-Chorus] -> [Chorus] -> [Outro]." \
  --lyrics-file ./lyrics.txt \
  --bpm 102 \
  --length 1:45 \
  --seed 42 \
  --format wav \
  --out ./midnight-neon-ferry.wav
```

### 3. Score & Assemble a Video in Two Lines (`gmusic` + `gflow`)

```bash
BGM=$(gmusic generate --instrumental --bpm 120 --length 60 \
  --sound "Cinematic synthwave score, pulsing Moog arpeggio, crisp TR-909 drums, 120 BPM in D minor, build to a clean beat drop at 12 seconds. Instrumental only, no vocals." \
  --format wav)

gflow video assemble scene1.mp4 scene2.mp4 --music "$BGM" --duck -o final-cut.mp4
```

### 4. Split 4-Track Stems, Remix & Create Social Videos

```bash
# Separate into vocals.wav, drums.wav, bass.wav, and other.wav
gmusic stems <clip_id_or_url> --format wav --out-dir ./stems

# Cover arrangement (--strength 0.00 = faithful .. 1.00 = radical)
gmusic remix <clip_id_or_url> --mode cover \
  --instruction "Intimate acoustic jazz trio cover with upright bass and brushed snare" \
  --strength 0.55

# Replace / inpaint a specific section (e.g. 1:09 to 1:39)
gmusic remix <clip_id_or_url> --mode replace \
  --region 1:09-1:39 \
  --instruction "Deliver chorus with soaring Female Soprano harmony"

# Render a 15-second Social Video (Flow Music includes 10 free/day!)
gmusic video social <clip_id_or_url> --length 15 --template modern --out ./social.mp4
```

---

## Command Overview

| Command | Description |
| :--- | :--- |
| `gmusic auth login\|status\|logout` | Manage persistent real-Chrome Google authentication and token cache |
| `gmusic config list\|get\|set\|unset\|path` | Configure default profile, output directory, model, audio format, proxy, and credit caps |
| `gmusic credits` | Query exact remaining credits (`/__api/billing/credits`), subscription tier, and daily free video quota |
| `gmusic generate` | Full Compose panel + hidden `Advanced Dynamics` (`--bpm`, `--length`, `--seed`, `--model lyria-3.5\|lyria-3-pro`, `--instrumental`, `--cover-image`, `--cover-prompt`) |
| `gmusic producer` | Conversational Producer sessions, `Chat settings` (`--instrument`, `--ghostwriter standard\|pro`, `--thinking standard\|fast`, `--instructions`), and multimodal `--ref-audio` (`<=40MB`) / `--ref-image` (`<=5MB`) |
| `gmusic remix` | All 6 song post-processing modes: `cover`, `extend`, `replace` (multi-region), `trim` (`0` credits), `use-prompt` (`0` credits), and `variation` (protected by mandatory `--yes`) |
| `gmusic stems` | Trigger `audio__split_stems` and download all 4 separated stem tracks (`vocals`, `drums`, `bass`, `other`) |
| `gmusic video social\|music-video\|list\|download` | Render 8s/15s Social videos (`modern\|player\|simple`, 10 free/day), direct full Music Videos, and download `.mp4` assets |
| `gmusic songs list\|get\|edit-details\|privacy` | Browse personal library (`0` credits), inspect prompts/lyrics, edit titles/covers, and set visibility |
| `gmusic download` | Direct lossless `WAV` / `MP3` / `M4A` download of single songs or `--batch` ZIP archives (`0` credits) |
| `gmusic sessions\|playlists\|projects\|spaces\|turntable` | Inspect Producer chat history, playlists, multi-track projects, interactive Spaces / VST plugins, and Turntable A/B progress |
| `gmusic skill show\|install` | Inspect or install the bundled `flow-music` Agent Skill |

---

## Deterministic Exit Codes

| Exit Code | Meaning | Credit Spend |
| :---: | :--- | :---: |
| `0` | Command succeeded | Normal (or `0` with `--dry-run`) |
| `1` | Runtime, network, or browser automation error | Depends on failure stage |
| `2` | Offline parameter / validation error | **Guaranteed `0` credits** |
| `3` | Not authenticated or session expired (`gmusic auth login`) | **Guaranteed `0` credits** |
| `4` | `--max-credits` cap or account balance exceeded | **Guaranteed `0` credits** |

---

## Documentation

- **[Complete CLI Usage & JSON Schema Reference](./docs/USAGE.md)**
- **[Google Official Lyria 3.5 Prompting & AV Mixing Guide](./docs/LYRIA_PROMPTING.md)**
- **[Bundled AI Agent Skill (`SKILL.md`)](./skills/flow-music/SKILL.md)**
- **[Contributing Guide](./CONTRIBUTING.md)** & **[Changelog](./CHANGELOG.md)**

---

## Disclaimer

`gmusic-cli` is an independent open-source developer tool and is not affiliated with, endorsed by, or officially supported by Google LLC. Usage of Google Flow Music is subject to Google's Terms of Service and your account's credit quota.

## License

Released under the [MIT License](./LICENSE).
