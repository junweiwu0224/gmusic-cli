"""Tests for `gmusic config` persistence and bundled `flow-music` Skill installation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from gmusic.cli import cli
from gmusic.errors import ExitCode


def test_config_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMUSIC_HOME", str(tmp_path / "home"))
    runner = CliRunner()

    r_set = runner.invoke(cli, ["config", "set", "GMUSIC_DEFAULT_FORMAT", "mp3", "-o", "json"])
    assert r_set.exit_code == 0
    assert json.loads(r_set.stdout)["value"] == "mp3"

    r_get = runner.invoke(cli, ["config", "get", "GMUSIC_DEFAULT_FORMAT"])
    assert r_get.exit_code == 0
    assert r_get.stdout.strip() == "mp3"

    r_bad = runner.invoke(cli, ["config", "set", "UNKNOWN_KEY", "foo"])
    assert r_bad.exit_code == int(ExitCode.USAGE_ERROR)

    r_unset = runner.invoke(cli, ["config", "unset", "GMUSIC_DEFAULT_FORMAT"])
    assert r_unset.exit_code == 0

    r_after = runner.invoke(cli, ["config", "get", "GMUSIC_DEFAULT_FORMAT", "-o", "json"])
    assert json.loads(r_after.stdout)["value"] is None


def test_bundled_skill_parity_and_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMUSIC_HOME", str(tmp_path / "home"))
    repo_root = Path(__file__).resolve().parents[1]
    repo_skill = (repo_root / "skills" / "flow-music" / "SKILL.md").read_text(encoding="utf-8")
    pkg_skill = (repo_root / "src" / "gmusic" / "data" / "SKILL.md").read_text(encoding="utf-8")

    assert repo_skill == pkg_skill
    assert "name: flow-music" in pkg_skill
    assert "Lyria 3.5" in pkg_skill
    assert "Instrumental only, no vocals." in pkg_skill
    assert "gmusic video social" in pkg_skill

    runner = CliRunner()
    r_show = runner.invoke(cli, ["skill", "show"])
    assert r_show.exit_code == 0
    assert "name: flow-music" in r_show.stdout

    proj = tmp_path / "sample_project"
    r_install = runner.invoke(
        cli,
        [
            "skill",
            "install",
            "--target",
            "all",
            "--scope",
            "project",
            "--project-dir",
            str(proj),
            "-o",
            "json",
        ],
    )
    assert r_install.exit_code == 0, r_install.output
    installed = json.loads(r_install.stdout)["installed"]
    assert len(installed) == 3
    for p in installed:
        assert Path(p).exists()

    # Second install without --force protects existing files (exit code 2)
    r_dup = runner.invoke(
        cli,
        [
            "skill",
            "install",
            "--target",
            "antigravity",
            "--scope",
            "project",
            "--project-dir",
            str(proj),
        ],
    )
    assert r_dup.exit_code == int(ExitCode.USAGE_ERROR)

    # With --force overwrites cleanly
    r_force = runner.invoke(
        cli,
        [
            "skill",
            "install",
            "--target",
            "antigravity",
            "--scope",
            "project",
            "--project-dir",
            str(proj),
            "--force",
        ],
    )
    assert r_force.exit_code == 0
