---
name: flow-music
description: Music Producer, Google Official Lyria 3.5 Prompt Engineer, and CLI Automation Skill for Google Flow Music (https://www.flowmusic.app) via `gmusic` (`gmusic-cli`). Activate whenever the user wants to generate AI songs, custom lyrics, instrumental BGM, remixes (Cover, Extend, Replace, Trim), 4-track separated stems (vocals, drums, bass, other), or Social/Music videos in Google Flow Music, or mix Flow Music soundtracks with videos from `gflow`, `ffmpeg`, `colab`, or `notebooklm`.
---

# Google Flow Music (`gmusic` CLI & Lyria 3.5 Producer Skill)

Drive **Google Flow Music (`https://www.flowmusic.app`)** deterministically from the terminal through **`gmusic`** (`gmusic-cli`), combining **Google's official `gemini-api-cli` engineering contract** with **Google's official Lyria 3.5 Prompt Guide**.

## 1. Golden Execution Rules for AI Agents

1. **Always Prefer `gmusic` Over Raw Browser Clicking**:
   - `gmusic` reuses a persistent real Google Chrome profile (`~/Library/Application Support/gmusic/profiles/default` on macOS) and streams binary audio directly from `/__api/download/audio/<clip_id>?format=wav|mp3|m4a`, completely avoiding sandboxed Webview `blob:` download failures.
2. **Clean Pipeline Contract (`stdout` = Path, `stderr` = Logs)**:
   - In default text mode, every media-writing command (`generate`, `remix`, `stems`, `download`, `video social`, `video music-video`, `video download`) prints **only the saved local file/directory path on `stdout`**.
   - Pass `-o json` (or `--json`) whenever you need structured metadata (`clip_id`, `title`, `duration_s`, `song_url`, `credits_before`, `credits_after`, `path`, `size_bytes`).
3. **Zero-Credit Pre-Flight Validation (`--dry-run`)**:
   - Run `--dry-run` first whenever validating complex constraints (`Lyria 3.5` length `>= 60s`, remix timestamps, file sizes, or `--max-credits` caps). Exit code `2` guarantees **0 credits were spent**.
4. **Deterministic Exit Codes**:
   - `0`: Success
   - `1`: Runtime, network, or browser error
   - `2`: Parameter validation / usage error (**0 credits spent**)
   - `3`: Not authenticated — instruct the user to run `gmusic auth login` once in their terminal (or run it for them so real Chrome opens without `--enable-automation`)
   - `4`: Credit budget cap (`--max-credits`) or account balance exceeded
5. **High-Risk `Variation` Guard**:
   - Flow Music's `Remix -> Variation` UI item submits immediately with **no confirmation modal** (~10 credits). `gmusic remix --mode variation` intentionally blocks unless `--yes` is explicitly passed. Prefer `cover`, `extend`, `replace`, or `trim` unless the user specifically asks for an instant variation.

---

## 2. Google Official Lyria 3.5 Prompt Engineering Standard

Before calling `gmusic generate` or `gmusic remix`, expand the user's rough idea into a studio-grade `--sound` prompt and structured `--lyrics` following Google's official **Lyria 3.5 Prompt Guide**:

### Rule A — Mandatory 6-Part `--sound` Ordering (Genre & Era First)
Always order `--sound` (`1..3000` chars) from macro identity to micro arrangement:
1. **Genre + Era / Regional Fusion**: e.g., `"Late-1980s Mandarin City Pop fused with modern Neo-Soul"`, `"Cinematic orchestral hybrid score"`.
2. **Specific Instruments & Timbre Interaction** *(avoid vague words like "drums" or "keyboards")*:
   - Keys/Synths: `Fender Rhodes Electric Piano`, `Juno-106 Analog Synth Pads`, `Moog Sub-Bass Oscillations`, `Upright Felt Piano`
   - Guitars/Bass: `Warm Fingerstyle Acoustic Guitar`, `Chorus-drenched Jazzmaster`, `Slap Precision Bass`, `Fretless Upright Bass`
   - Drums/Percussion: `TR-808 / TR-909 Drum Machine`, `Brushed Jazz Snare`, `Tight Boom-Bap Acoustic Kit`, `Taiko Ensemble`
   - Traditional/Strings: `Guqin`, `Pipa`, `Erhu`, `Koto`, `Cello Solo`, `Lush Viola & Violin Chamber Ensemble`, `Muted Trumpet`
3. **Tempo (BPM) & Musical Key / Scale**:
   - Match `--bpm` in prose, plus explicit key/scale: e.g., `"104 BPM in F# minor"`, `"92 BPM in G major"`, `"84 BPM in C pentatonic scale"` (use `pentatonic` for authentic East Asian / Guofeng melodies).
4. **Mood, Mix Space & Dynamic Arc**:
   - e.g., `"Nostalgic midnight rain atmosphere, warm tape saturation, wide stereo chorus, intimate dry verse building into a soaring anthemic hook"`.
5. **Vocal Register & Delivery** *(or dual Instrumental lock)*:
   - Specify vocal range + texture: `Female Soprano (airy, crystalline head voice)`, `Female Alto (warm, smoky, intimate)`, `Male Tenor (clear emotional belt)`, `Male Baritone (velvety late-night croon)`, or duet interplay.
   - For **pure instrumental BGM**, pass `--instrumental` on the CLI **AND** append `"Instrumental only, no vocals."` to `--sound`.
6. **Arrow Section Outline & Exact Video Beat-Drop Timestamps**:
   - Append arrow progression: `"Structure: [Intro] -> [Verse 1] -> [Pre-Chorus] -> [Chorus] -> [Bridge] -> [Chorus] -> [Outro]."`
   - When scoring a video cut, anchor transitions by second: e.g., `"Build tension and hit a crisp beat drop at 12 seconds; full chorus explodes at 24 seconds."`

### Rule B — Strict Physical Isolation Between `--sound` and `--lyrics`
- **NEVER** put instrument cues, BPM notes, or stage directions inside `--lyrics` (Lyria may sing stage directions out loud!).
- Inside `--lyrics` (`<= 3000` chars), use clean bracketed section tags (`[Verse 1]`, `[Pre-Chorus]`, `[Chorus]`, `[Bridge]`, `[Outro]`) and **parentheses for backing vocals / echoes**, e.g.:
  ```text
  [Verse 1]
  便利店关灯前的最后一分钟
  潮湿的海风吹散了霓虹

  [Chorus]
  我们在凌晨三点的渡口重逢 (渡口重逢)
  把没说完的梦留在浪花之中 (浪花之中)
  ```

### Rule C — Audited Flow Music Hardware & Model Constraints
- `--length`: `0..180` seconds (`3:00` max). **When `--model lyria-3.5` (default) is selected, any non-zero `--length` MUST be `>= 60` seconds (`1:00`)**. For `< 60s` short video cues, either generate `60s` and run `gmusic remix <id> --mode trim --trim-start 0 --trim-end 15`, or pass `--model lyria-3-pro`.
- `--bpm`: integer `1..999`.
- Attachments: Cover/reference images `<= 5 MB` (`.png`, `.jpg`, `.jpeg`, `.webp`); Producer reference audio `<= 40 MB` (`.wav`, `.mp3`, `.m4a`, `.flac`, `.ogg`, `.aac`).

---

## 3. Complete `gmusic` CLI Quick Reference

### Authentication & Credits
```bash
# 1. Check login state & live credits (1 credit = 12 tokens; Ultra includes 30,000/month)
gmusic auth status -o json
gmusic credits --subscription --social-quota -o json

# 2. First-time sign-in (opens real Google Chrome with zero automation flags)
gmusic auth login
```

### Compose Studio Songs & Instrumental BGM (`gmusic generate`)
```bash
# Vocal song with external lyrics file, exact BPM/length/seed, lossless WAV output
gmusic generate \
  --title "凌晨三点的霓虹渡口" \
  --sound "Late-1980s Mandarin City Pop fused with modern Neo-Soul, Fender Rhodes electric piano, slap Precision Bass, warm Juno-106 analog synth pads, tight gated snare, 102 BPM in F# minor, nostalgic midnight harbor atmosphere, Male Baritone warm velvety vocal. Structure: [Intro] -> [Verse 1] -> [Pre-Chorus] -> [Chorus] -> [Outro]." \
  --lyrics-file ./lyrics.txt \
  --bpm 102 \
  --length 1:45 \
  --seed 42 \
  --format wav \
  --out ./neon-ferry.wav

# Pure instrumental video BGM (dual instrumental lock + beat-drop timestamp)
BGM=$(gmusic generate \
  --instrumental \
  --sound "Cinematic cyberpunk synthwave score, pulsing Moog arpeggio, deep sub-bass, crisp TR-909 percussion, 124 BPM in D minor, build tension to a clean beat drop at 10 seconds. Instrumental only, no vocals. Structure: [Intro] -> [Build] -> [Drop] -> [Outro]." \
  --bpm 124 \
  --length 60 \
  --format wav)
```

### Conversational Producer & Deep-Thinking Ghostwriter (`gmusic producer`)
```bash
# Enable Ghostwriter Pro (deep-thinking lyricist) + upload a reference audio motif
gmusic producer \
  --instrument lyria-3.5 \
  --ghostwriter pro \
  --thinking standard \
  --ref-audio ./hummed-motif.m4a \
  --download \
  --format wav \
  "Turn my hummed melody into a bittersweet acoustic Mandopop ballad with cello and fingerstyle guitar."
```

### Post-Generation Remixing (`gmusic remix`)
```bash
# 1. Cover / Rearrange (--strength 0.00 = faithful .. 1.00 = radical)
gmusic remix <clip_id_or_url> --mode cover \
  --instruction "Intimate late-night jazz trio cover with brushed snare, upright bass, and muted trumpet" \
  --strength 0.55 --format wav

# 2. Extend song duration
gmusic remix <clip_id_or_url> --mode extend \
  --extend-from 1:40 --extend-length 0:45 \
  --instruction "Soaring electric guitar solo leading into a quiet piano outro"

# 3. Inpaint / Replace a specific time region (e.g. fix pronunciation or rewrite chorus)
gmusic remix <clip_id_or_url> --mode replace \
  --region 1:09-1:39 \
  --instruction "Deliver chorus with powerful Male Tenor harmony" \
  --lyrics-file ./updated_lyrics.txt

# 4. Lossless Trim / Loop for 15s short-form video (0 credits!)
gmusic remix <clip_id_or_url> --mode trim --trim-start 0:22 --trim-end 0:37 --loop

# 5. Inspect original prompt & lyrics of any song (0 credits!)
gmusic remix <clip_id_or_url> --mode use-prompt -o json
```

### 4-Track Stem Separation (`gmusic stems`)
```bash
# Split into vocals.wav, drums.wav, bass.wav, and other.wav (ideal for voiceover ducking!)
gmusic stems <clip_id_or_url> --format wav --out-dir ./stems -o json
```

### Social Videos (10 Free/Day) & Full Music Videos (`gmusic video`)
```bash
# Generate a 15-second shareable Social Video (10 free/day; templates: modern | player | simple)
gmusic video social <clip_id_or_url> --length 15 --template modern --out ./social-card.mp4

# Direct a full AI Music Video
gmusic video music-video <clip_id_or_url> \
  --prompt "Rain-soaked neon ferry terminal in 1990s Hong Kong, 35mm anamorphic film grain" \
  --out ./mv.mp4

# List and download existing videos
gmusic video list --quota -o json
gmusic video download <video_id_or_url> --out ./downloaded-mv.mp4
```

### Library, Batch Download & Workspace Inspection
```bash
gmusic songs list --limit 20 -o json
gmusic songs get <clip_id_or_url> -o json
gmusic songs edit-details <clip_id_or_url> --title "New Title" --cover-image ./cover.png
gmusic songs privacy <clip_id_or_url> --visibility link-only --allow-remix

# Zero-credit direct lossless download of any existing song clip or batch archive
gmusic download <clip_id_or_url> --format wav --out ./track.wav
gmusic download <id1> <id2> --batch --format m4a --out ./tracks.zip

# Inspect Producer sessions, playlists, projects, interactive Spaces/VST plugins, & Turntable
gmusic sessions --limit 20 -o json
gmusic playlists -o json
gmusic projects -o json
gmusic spaces --kind spaces -o json
gmusic spaces --kind plugins -o json
gmusic turntable status -o json
```

---

## 4. Cross-Tool Audio-Video Mixing (`gmusic` + `gflow` / `ffmpeg`)

- **With `gflow` (Google Flow Veo video + auto-ducked narration + Flow Music BGM)**:
  ```bash
  BGM=$(gmusic generate --instrumental --bpm 110 --length 60 \
    --sound "Warm lo-fi chillhop beat, Rhodes chords, vinyl crackle, 110 BPM in G major. Instrumental only, no vocals." \
    --format wav)
  gflow video assemble clip1.mp4 clip2.mp4 --music "$BGM" --duck -o final.mp4
  ```
- **Voiceover-Safe Accompaniment via `gmusic stems`**:
  When pairing a vocal song with spoken narration (e.g., from `notebooklm` or TTS), split stems with `gmusic stems <id> --out-dir ./stems` and mix `drums.wav + bass.wav + other.wav` (excluding `vocals.wav`) under the narrator so sung vocals never clash with speech.
