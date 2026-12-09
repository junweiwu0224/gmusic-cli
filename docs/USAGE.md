# `gmusic` CLI Reference & JSON Contract (`docs/USAGE.md`)

`gmusic` (`gmusic-cli`) follows **Google's official `gemini-api-cli` engineering specification** so both human developers and autonomous AI coding agents can compose, remix, separate stems, render videos, and download lossless audio without fragile scraping or interactive prompts.

---

## 1. Output & Pipeline Contract

1. **Text Mode (Default)**:
   - Commands that produce or download files (`generate`, `remix`, `stems`, `download`, `video social`, `video music-video`, `video download`) write the artifact(s) to disk and print **only the local path on `stdout`**.
   - All progress logs (`[gmusic] ...`) and human error hints are emitted on `stderr`.
   - Safe for shell substitution:
     ```bash
     TRACK=$(gmusic download fe109db6-749c-4be1-b9cb-6f9c1a4c49cf --format wav)
     ffprobe -hide_banner "$TRACK"
     ```
2. **Structured JSON Mode (`-o json` or `--json`)**:
   - Prints a single formatted JSON object on `stdout` containing `"ok": true` on success or `"ok": false, "error": {...}` on failure.

### Standard `generate` / `remix` JSON Envelope
```json
{
  "ok": true,
  "clip_id": "fe109db6-749c-4be1-b9cb-6f9c1a4c49cf",
  "title": "凌晨三点的霓虹渡口",
  "duration_s": 169.0,
  "bpm": 102,
  "seed": 42,
  "model": "lyria-3.5",
  "instrumental": false,
  "format": "wav",
  "path": "/Users/you/Music/凌晨三点的霓虹渡口-fe109db6.wav",
  "size_bytes": 32451820,
  "song_url": "https://www.flowmusic.app/song/fe109db6-749c-4be1-b9cb-6f9c1a4c49cf",
  "credits_before": 30510,
  "credits_after": 30500
}
```

---

## 2. Deterministic Exit Codes

| Code | Constant | Description |
| :---: | :--- | :--- |
| `0` | `ExitCode.OK` | Command completed normally |
| `1` | `ExitCode.RUNTIME_ERROR` | Network, API (`/__api/`), or Playwright Chrome failure |
| `2` | `ExitCode.USAGE_ERROR` | Offline parameter validation failed (**0 credits spent**) |
| `3` | `ExitCode.AUTH_ERROR` | Profile missing or session expired — run `gmusic auth login` |
| `4` | `ExitCode.BUDGET_ERROR` | Estimated spend exceeds `--max-credits` or account credit balance |

---

## 3. Configuration Keys (`gmusic config`)

Settings live in `~/Library/Application Support/gmusic/.env` on macOS (`~/.config/gmusic/.env` on Linux, `%APPDATA%\gmusic\.env` on Windows), overridable via `GMUSIC_HOME` or environment variables:

| Key | Allowed Values | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `GMUSIC_PROFILE` | profile name | `default` | Active isolated Chrome profile under `profiles/<name>` |
| `GMUSIC_OUTPUT_DIR` | directory path | current directory | Default output folder when `--out` / `--out-dir` is omitted |
| `GMUSIC_BROWSER_VISIBILITY` | `auto\|headless\|headed` | `auto` | Run Chrome headlessly (`auto`/`headless`) or visibly (`headed`) |
| `GMUSIC_DEFAULT_MODEL` | `lyria-3.5\|lyria-3-pro` | `lyria-3.5` | Default Compose model |
| `GMUSIC_DEFAULT_FORMAT` | `wav\|mp3\|m4a` | `wav` | Default audio download container |
| `GMUSIC_MAX_CREDITS` | integer `>= 0` | unset | Hard per-command credit cap |
| `GMUSIC_TIMEOUT_SEC` | integer `>= 0` | `240` | Generation & rendering timeout in seconds |
| `GMUSIC_PROXY` | proxy URL | unset | HTTP or SOCKS5 proxy for Chrome & `httpx` |
| `GMUSIC_CHROME_PATH` | executable path | auto-detected | Explicit path to Google Chrome binary |

---

## 4. Subcommand Reference

### `gmusic auth`
- `gmusic auth login [--profile NAME]` — Opens system Google Chrome without `--enable-automation` so Google OAuth succeeds cleanly, then caches `/__api/` credentials once you close the window.
- `gmusic auth status [--refresh] [-o json]` — Reports profile health, `user_id`, and live `credits_remaining`.
- `gmusic auth logout [--wipe-profile]` — Clears cached bearer tokens (and optionally removes the Chrome profile folder).

### `gmusic credits`
- `gmusic credits [--subscription] [--social-quota] [-o json]` — Queries `/__api/billing/credits` (`1 credit = 12 tokens`), subscription tier, and daily free Social Video quota.

### `gmusic generate`
Maps 1:1 to Flow Music's **Compose** panel and hidden **Advanced Dynamics** drawer:
- `-s, --sound TEXT` *(required, `1..3000` chars)* — Sound, genre, instrumentation, tempo, key, vocal timbre, and structure.
- `-l, --lyrics TEXT` | `-f, --lyrics-file PATH` | `--stdin` *(`<= 3000` chars)* — Song lyrics. Mutually exclusive with `--instrumental`.
- `--instrumental` — Disables vocals/lyrics in Compose.
- `--bpm INT` *(`1..999`)* — Exact BPM in Advanced Dynamics.
- `--length DURATION` *(`0..180` seconds or `M:SS`, e.g. `90` or `1:30`)* — **Note**: `lyria-3.5` enforces a minimum non-zero duration of **`60` seconds (`1:00`)**.
- `--seed INT` — Deterministic seed in Advanced Dynamics.
- `--model lyria-3.5|lyria-3-pro` — Select flagship `Lyria 3.5` or legacy `Lyria 3 Pro`.
- `-t, --title TEXT` *(`<= 100` chars)* — Track title.
- `--cover-image PATH` *(`<= 5 MB`)* | `--cover-prompt TEXT` — Upload local cover art or generate AI cover art.
- `--format wav|mp3|m4a`, `--out PATH`, `--max-credits INT`, `--dry-run`, `-o json`.

### `gmusic producer`
Drives conversational **Producer** sessions and **Chat settings**:
- `[PROMPT]` or `-p, --prompt TEXT` *(`<= 40,000` chars)*
- `--session-id ID` — Resume an existing conversation.
- `--instrument lyria-3.5|lyria-3-pro`
- `--ghostwriter standard|pro` — `pro` activates **deep-thinking lyric composition**.
- `--thinking standard|fast` — Producer reasoning depth.
- `--instructions TEXT` *(`<= 10,000` chars)* — Global `Customize Producer` instructions.
- `--ref-audio PATH` *(`<= 40 MB`)* & `--ref-image PATH` *(`<= 5 MB`)* — Multimodal reference attachments.
- `--download`, `--format wav|mp3|m4a`, `--out-dir PATH`, `--dry-run`, `-o json`.

### `gmusic remix <CLIP_ID_OR_URL>`
Accepts either a UUID or a full `https://www.flowmusic.app/song/<uuid>` URL:
- `--mode cover` — Requires `--instruction` and/or `--lyrics`; supports `--strength 0.0..1.0` (default `0.5`).
- `--mode extend` — Requires `--extend-length` (seconds or `M:SS`); optional `--extend-from`, `--instruction`, `--lyrics`, `--seed`.
- `--mode replace` — Requires one or more `--region START-END` flags (e.g. `--region 1:09-1:39`) plus `--instruction` and/or `--lyrics`.
- `--mode trim` — Lossless `0`-credit cut/loop using `--trim-start`, `--trim-end`, and optional `--loop`.
- `--mode use-prompt` — `0`-credit extraction of a song's original `sound_prompt` and `lyrics` JSON.
- `--mode variation` — Requires `--yes` (guards against Flow Music's no-modal instant credit spend).

### `gmusic stems <CLIP_ID_OR_URL>`
- Splits a track via `audio__split_stems` and downloads `vocals.<ext>`, `drums.<ext>`, `bass.<ext>`, and `other.<ext>` into `--out-dir`.

### `gmusic video`
- `gmusic video social <CLIP_ID_OR_URL> [--length 8|15] [--template modern|player|simple] [--out FILE.mp4]` — Uses Flow Music's **10 free Social videos/day** quota.
- `gmusic video music-video <CLIP_ID_OR_URL> [--prompt TEXT] [--out FILE.mp4]` — Directs and downloads a full AI Music Video.
- `gmusic video list [--quota] [-o json]` & `gmusic video download <VIDEO_ID_OR_URL> [--out FILE.mp4]`.

### Library & Workspace Inspection (`0` Credits)
- `gmusic songs list [--limit 20] [--public-only] [-o json]`
- `gmusic songs get <CLIP_ID_OR_URL> [-o json]`
- `gmusic songs edit-details <CLIP_ID_OR_URL> [--title ...] [--lyrics-file ...] [--cover-image ...]`
- `gmusic songs privacy <CLIP_ID_OR_URL> --visibility only-me|link-only|public [--allow-remix/--no-allow-remix]`
- `gmusic download <CLIP_IDS...> [--format wav|mp3|m4a] [--batch] [--out PATH]`
- `gmusic sessions`, `gmusic playlists`, `gmusic projects`, `gmusic spaces --kind spaces|plugins`, `gmusic turntable status|pairs`.
