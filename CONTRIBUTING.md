# Contributing to `gmusic-cli`

Thank you for your interest in improving `gmusic-cli`!

## Local Development Setup

`gmusic-cli` uses **[uv](https://docs.astral.sh/uv/)**, **Hatchling**, **Ruff**, and **Pytest**.

```bash
git clone https://github.com/junweiwu0224/gmusic-cli.git
cd gmusic-cli
uv sync --extra dev
```

## Quality Checks Before Opening a PR

1. **Linting**:
   ```bash
   uv run ruff check src tests
   ```
2. **Unit & Offline CLI Contract Tests**:
   ```bash
   uv run pytest -v
   ```
3. **Bundled Skill Parity**:
   If you update `skills/flow-music/SKILL.md`, keep `src/gmusic/data/SKILL.md` identical (`tests/test_config_and_skill.py` enforces byte-for-byte parity).
4. **GitHub Actions CI Template**:
   A ready-to-run macOS + Ubuntu Python 3.11–3.13 matrix workflow is shipped at [`ci/github-actions-ci.yml`](./ci/github-actions-ci.yml). To activate it on GitHub Actions via `gh`, refresh workflow scope (`gh auth refresh -h github.com -s workflow`) and move it to `.github/workflows/ci.yml`.

## Engineering Design Principles

- **Clean `stdout` Contract**: Media commands must only print file/directory paths (or structured JSON when `--json` / `-o json` is set) on `stdout`. All progress logs belong on `stderr`.
- **Zero-Credit Pre-Flight Safety**: Validate every parameter constraint offline in `src/gmusic/models.py` so invalid flags return exit code `2` before launching Chrome or spending Flow Music credits.
- **No Secrets in Git**: Never commit `.env` files, cookies, bearer tokens, or Chromium `profiles/` directories.
