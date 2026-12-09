"""CLI contract tests: `--help`, `--dry-run`, `-o json`, and deterministic exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from gmusic.cli import cli
from gmusic.errors import ExitCode

SAMPLE_UUID = "fe109db6-749c-4be1-b9cb-6f9c1a4c49cf"


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "gmusic_home"
    monkeypatch.setenv("GMUSIC_HOME", str(home))
    return home


@pytest.mark.parametrize(
    "subcommand",
    [
        ["--help"],
        ["--version"],
        ["auth", "--help"],
        ["config", "--help"],
        ["credits", "--help"],
        ["generate", "--help"],
        ["producer", "--help"],
        ["remix", "--help"],
        ["stems", "--help"],
        ["video", "--help"],
        ["video", "social", "--help"],
        ["video", "music-video", "--help"],
        ["songs", "--help"],
        ["download", "--help"],
        ["sessions", "--help"],
        ["playlists", "--help"],
        ["projects", "--help"],
        ["spaces", "--help"],
        ["turntable", "--help"],
        ["skill", "--help"],
    ],
)
def test_all_subcommands_help(subcommand: list[str], isolated_env: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(cli, subcommand)
    assert res.exit_code == 0, res.output


def test_generate_dry_run_json_and_lyrics_file(tmp_path: Path, isolated_env: Path) -> None:
    lyrics_path = tmp_path / "lyrics.txt"
    lyrics_path.write_text("[Verse 1]\n月光落在渡口\n\n[Chorus]\n海风吹过 (吹过)\n", encoding="utf-8")

    runner = CliRunner()
    res = runner.invoke(
        cli,
        [
            "generate",
            "--dry-run",
            "--sound",
            "1980s Mandarin City Pop, Fender Rhodes, 102 BPM in F# minor",
            "--lyrics-file",
            str(lyrics_path),
            "--bpm",
            "102",
            "--length",
            "1:45",
            "--seed",
            "7",
            "--title",
            "霓虹渡口",
            "-o",
            "json",
        ],
    )
    assert res.exit_code == int(ExitCode.OK), res.output
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert payload["model"] == "lyria-3.5"
    assert payload["advanced_dynamics"]["bpm"] == 102
    assert payload["advanced_dynamics"]["length_s"] == 105
    assert payload["advanced_dynamics"]["length_mmss"] == "1:45"
    assert payload["advanced_dynamics"]["seed"] == 7
    assert payload["has_lyrics"] is True


def test_generate_exit_code_2_on_lyria35_short_length(isolated_env: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(
        cli,
        [
            "generate",
            "--dry-run",
            "--sound",
            "Short cue",
            "--length",
            "30",
            "-o",
            "json",
        ],
    )
    assert res.exit_code == int(ExitCode.USAGE_ERROR)
    payload = json.loads(res.stdout)
    assert payload["ok"] is False
    assert payload["error"]["exit_code"] == 2


def test_exit_code_4_on_budget_cap_exceeded(isolated_env: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(
        cli,
        [
            "generate",
            "--dry-run",
            "--sound",
            "Ambient synth pad",
            "--max-credits",
            "3",
            "--json",
        ],
    )
    assert res.exit_code == int(ExitCode.BUDGET_ERROR)
    payload = json.loads(res.stdout)
    assert payload["error"]["code"] == "budget_exceeded"
    assert payload["error"]["exit_code"] == 4


def test_exit_code_3_on_unauthenticated_status(isolated_env: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(cli, ["auth", "status", "-o", "json"])
    assert res.exit_code == int(ExitCode.AUTH_ERROR)
    payload = json.loads(res.stdout)
    assert payload["authenticated"] is False


def test_remix_stems_and_video_dry_runs(isolated_env: Path) -> None:
    runner = CliRunner()

    # Remix replace dry-run
    r_replace = runner.invoke(
        cli,
        [
            "remix",
            f"https://www.flowmusic.app/song/{SAMPLE_UUID}",
            "--mode",
            "replace",
            "--region",
            "1:09-1:39",
            "--instruction",
            "Soaring soprano chorus",
            "--dry-run",
            "-o",
            "json",
        ],
    )
    assert r_replace.exit_code == 0, r_replace.output
    assert json.loads(r_replace.stdout)["regions"] == [{"start_s": 69.0, "end_s": 99.0}]

    # Remix variation without --yes fails with exit code 2 when not dry-run
    r_var_fail = runner.invoke(
        cli,
        ["remix", SAMPLE_UUID, "--mode", "variation", "-o", "json"],
    )
    assert r_var_fail.exit_code == int(ExitCode.USAGE_ERROR)

    # Stems dry-run
    r_stems = runner.invoke(
        cli,
        ["stems", SAMPLE_UUID, "--format", "wav", "--dry-run", "-o", "json"],
    )
    assert r_stems.exit_code == 0
    assert json.loads(r_stems.stdout)["tracks"] == ["vocals", "drums", "bass", "other"]

    # Social video & Music video dry-runs
    r_social = runner.invoke(
        cli,
        [
            "video",
            "social",
            SAMPLE_UUID,
            "--length",
            "15",
            "--template",
            "player",
            "--dry-run",
            "-o",
            "json",
        ],
    )
    assert r_social.exit_code == 0
    social_data = json.loads(r_social.stdout)
    assert social_data["mode"] == "social"
    assert social_data["estimated_credits"] == 0

    r_mv = runner.invoke(
        cli,
        [
            "video",
            "music-video",
            SAMPLE_UUID,
            "--prompt",
            "Anamorphic neon rain",
            "--dry-run",
            "-o",
            "json",
        ],
    )
    assert r_mv.exit_code == 0
    assert json.loads(r_mv.stdout)["mode"] == "music-video"
