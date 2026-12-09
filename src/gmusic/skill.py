"""Bundled Agent Skill loader and multi-agent installer (`gmusic skill`)."""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Literal

from .errors import ValidationError

SkillTarget = Literal["antigravity", "claude", "agents", "all"]
SkillScope = Literal["user", "project"]


def read_bundled_skill() -> str:
    """Read the canonical `SKILL.md` shipped inside `gmusic.data`."""
    data_pkg = resources.files("gmusic").joinpath("data/SKILL.md")
    if data_pkg.is_file():
        return data_pkg.read_text(encoding="utf-8")
    # Dev editable fallback to repo `skills/flow-music/SKILL.md`
    repo_fallback = Path(__file__).resolve().parents[2] / "skills" / "flow-music" / "SKILL.md"
    if repo_fallback.exists():
        return repo_fallback.read_text(encoding="utf-8")
    raise ValidationError("Bundled SKILL.md resource was not found in gmusic installation.")


def resolve_skill_destinations(
    *,
    target: SkillTarget = "antigravity",
    scope: SkillScope = "user",
    project_dir: Path | None = None,
) -> list[Path]:
    """Compute target `SKILL.md` installation paths for Antigravity, Claude Code, and `.agents`."""
    targets = ["antigravity", "claude", "agents"] if target == "all" else [target]
    home = Path.home()
    root = (project_dir or Path.cwd()).expanduser().resolve()

    destinations: list[Path] = []
    for item in targets:
        if item == "antigravity":
            if scope == "user":
                destinations.append(home / ".gemini" / "config" / "skills" / "flow-music" / "SKILL.md")
            else:
                destinations.append(root / ".agent" / "skills" / "flow-music" / "SKILL.md")
        elif item == "claude":
            if scope == "user":
                destinations.append(home / ".claude" / "skills" / "flow-music" / "SKILL.md")
            else:
                destinations.append(root / ".claude" / "skills" / "flow-music" / "SKILL.md")
        elif item == "agents":
            if scope == "user":
                destinations.append(home / ".agents" / "skills" / "flow-music" / "SKILL.md")
            else:
                destinations.append(root / ".agents" / "skills" / "flow-music" / "SKILL.md")
        else:
            raise ValidationError(f"Unsupported skill target '{item}'.")
    return destinations


def install_bundled_skill(
    *,
    target: SkillTarget = "antigravity",
    scope: SkillScope = "user",
    project_dir: Path | None = None,
    force: bool = False,
) -> list[Path]:
    """Write the bundled `flow-music` `SKILL.md` to one or more AI agent skill directories."""
    content = read_bundled_skill()
    destinations = resolve_skill_destinations(
        target=target,
        scope=scope,
        project_dir=project_dir,
    )
    existing = [p for p in destinations if p.exists()]
    if existing and not force:
        joined = ", ".join(str(p) for p in existing)
        raise ValidationError(
            f"Skill file already exists: {joined}",
            hint="Re-run with `--force` to overwrite with the latest bundled SKILL.md.",
        )

    written: list[Path] = []
    for dest in destinations:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written.append(dest)
    return written
