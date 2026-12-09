# Google Official Lyria 3.5 Prompting & AV Mixing Guide (`docs/LYRIA_PROMPTING.md`)

This guide distills Google's official **Lyria 3.5 Prompt Guide** into concrete patterns tailored for `gmusic generate`, `gmusic producer`, `gmusic remix`, and video soundtrack production.

---

## 1. The 6-Part `--sound` Architecture

Lyria 3.5 responds strongest when `--sound` orders musical attributes from macro genre identity down to time-aligned structural cues:

```text
[1. Genre + Era / Cultural Fusion]
  -> [2. Specific Named Instruments & Playing Technique]
  -> [3. Exact BPM + Key / Scale]
  -> [4. Mood, Acoustic Space & Dynamic Progression]
  -> [5. Vocal Register & Delivery (or Dual Instrumental Lock)]
  -> [6. Arrow Section Outline & Beat-Drop Second Anchors]
```

### Bad vs. Studio-Grade Prompt Comparison

- **Weak**: `"Sad Chinese pop song with piano and drums, slow, female singer"`
- **Studio-Grade (`Lyria 3.5`)**:
  > `"Modern Mandopop cinematic chamber ballad, intimate Upright Felt Piano arpeggios joined by solo Cello, warm Fretless Bass, and subtle brushed snare entering in the second verse, 76 BPM in D minor, bittersweet late-autumn nostalgia with wide concert-hall reverb, Female Alto warm breathy close-mic vocal building to an emotional soaring chorus. Structure: [Intro] -> [Verse 1] -> [Pre-Chorus] -> [Chorus] -> [Bridge] -> [Outro]."`

---

## 2. High-Affinity Lyria 3.5 Vocabulary

| Dimension | Recommended Specific Terms |
| :--- | :--- |
| **Keys & Synths** | `Fender Rhodes Electric Piano`, `Wurlitzer`, `Upright Felt Piano`, `Juno-106 Analog Synth Pads`, `Moog Sub-Bass`, `Prophet-5 Brass Synth` |
| **Guitars & Bass** | `Fingerstyle Nylon Acoustic Guitar`, `Chorus-drenched Jazzmaster`, `Muted Funk Stratocaster`, `Slap Precision Bass`, `Fretless Upright Bass` |
| **Drums & Rhythm** | `TR-808`, `TR-909 Drum Machine`, `Tight Gated 80s Snare`, `Brushed Jazz Kit`, `Dusty Vinyl Boom-Bap Kit`, `Cinematic Taiko Ensemble` |
| **East Asian / Orchestral** | `Guqin`, `Pipa`, `Erhu`, `Dizi Bamboo Flute`, `Guzheng`, `Koto`, `Solo Cello`, `Viola & Violin Chamber Ensemble`, `Muted Jazz Trumpet` |
| **Scales & Keys** | `in G major`, `in F# minor`, `in D Dorian`, `in C pentatonic scale` *(essential for authentic Chinese Guofeng / East Asian phrasing)* |
| **Vocal Registers** | `Female Soprano` (airy/crystalline), `Female Alto` (warm/smoky), `Male Tenor` (bright/belting), `Male Baritone` (velvety/intimate) |

---

## 3. Critical Guardrails

1. **Never Mix Stage Directions into `--lyrics`**:
   - Put all arrangement cues (`guitar solo`, `whispered`, `drums drop out`) inside `--sound`. Anything placed inside `--lyrics` outside standard section tags (`[Verse 1]`, `[Chorus]`) risks being sung literally.
2. **Use Parentheses for Backing Vocals & Echoes**:
   ```text
   [Chorus]
   穿过霓虹闪烁的街口 (闪烁的街口)
   直到黎明把夜色温柔带走 (温柔带走)
   ```
3. **Dual Lock for Pure Instrumental BGM**:
   Always combine `--instrumental` on the CLI with `"Instrumental only, no vocals."` at the end of `--sound`.
4. **Short-Form Video Timing (`15s` / `30s` / `60s`)**:
   - Because `Lyria 3.5` requires `--length >= 60` (`1:00`) whenever `--length` is non-zero, score short 15s–30s Reels/TikTok/Douyin videos by generating a `60s` cue with explicit timestamp anchors (`"Hit a dramatic beat drop at 8 seconds"`) and either:
     - Trimming losslessly for `0` credits: `gmusic remix <id> --mode trim --trim-start 0:00 --trim-end 0:15 --loop`, or
     - Letting `gflow video assemble --music "$BGM" --duck` auto-fit and duck the soundtrack under narration.

---

## 4. Stem-Based Voiceover Mixing (`gmusic stems` + `ffmpeg`)

When a generated song has incredible instrumentation *and* vocals, sung lyrics can clash with a spoken voiceover (e.g., from `notebooklm` or TTS). Use `gmusic stems` to isolate the instrumental beds:

```bash
# 1. Split into vocals.wav, drums.wav, bass.wav, and other.wav
STEM_DIR=$(gmusic stems <clip_id> --format wav)

# 2. Merge drums + bass + other into a pure studio instrumental bed with ffmpeg
ffmpeg -y \
  -i "$STEM_DIR/drums.wav" \
  -i "$STEM_DIR/bass.wav" \
  -i "$STEM_DIR/other.wav" \
  -filter_complex "amix=inputs=3:normalize=0" \
  instrumental-bed.wav
```
