"""Real Google Chrome management, profile locking, and session token capture.

Why real Chrome instead of bundled Chromium for login:
Google OAuth blocks browsers launched with Playwright's `--enable-automation` flag
("This browser or app may not be secure"). `gmusic auth login` launches the user's
real installed Google Chrome directly with `--user-data-dir=<profile_dir>` and NO
automation flags. Subsequent headless commands reuse that exact profile via
Playwright `launch_persistent_context(..., channel="chrome")` and capture live
`/__api/` bearer tokens automatically.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import BrowserContext, Page, Request, sync_playwright

from .config import (
    FLOW_MUSIC_ORIGIN,
    RuntimeConfig,
    clear_auth_cache,
    save_auth_cache,
)
from .errors import AuthError, BrowserError

UUID_SEGMENT_LEN = 36


def find_chrome_binary(explicit_path: str | None = None) -> str:
    """Locate the installed Google Chrome executable across macOS, Linux, and Windows."""
    if explicit_path:
        candidate = Path(explicit_path).expanduser()
        if candidate.exists():
            return str(candidate)
        raise BrowserError(f"Configured GMUSIC_CHROME_PATH does not exist: {explicit_path}")

    candidates: list[str] = []
    if sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
            ]
        )
    elif sys.platform == "win32":
        for env_var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_var)
            if base:
                candidates.append(str(Path(base) / "Google/Chrome/Application/chrome.exe"))
    else:
        for bin_name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            resolved = shutil.which(bin_name)
            if resolved:
                candidates.append(resolved)

    for path in candidates:
        if Path(path).exists():
            return path

    raise BrowserError(
        "Google Chrome executable was not found on this machine.",
        hint="Install Google Chrome or set `gmusic config set GMUSIC_CHROME_PATH /path/to/chrome`.",
    )


@contextlib.contextmanager
def profile_lock(lock_file: Path, *, timeout_sec: float = 30.0) -> Iterator[None]:
    """Acquire an exclusive OS file lock so concurrent CLI calls never corrupt a profile."""
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_file, "a+", encoding="utf-8")
    deadline = time.monotonic() + timeout_sec
    acquired = False
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise BrowserError(
                        f"Chrome profile lock is busy ({lock_file.name}).",
                        hint="Close any open Flow Music login Chrome window or wait for another running `gmusic` command to finish.",
                    ) from exc
                time.sleep(0.25)
        yield
    finally:
        if acquired:
            with contextlib.suppress(OSError):
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def _cleanup_stale_singleton_locks(profile_dir: Path) -> None:
    """Remove dangling Chromium SingletonLock symlinks left after an unclean exit."""
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        target = profile_dir / name
        if target.is_symlink() or target.exists():
            with contextlib.suppress(OSError):
                target.unlink()


def interactive_login(config: RuntimeConfig, *, log_stderr: bool = True) -> dict[str, Any]:
    """Launch real Chrome without automation flags so the user can complete Google OAuth."""
    chrome_bin = find_chrome_binary(config.chrome_path)
    profile_dir = config.profile_dir
    profile_dir.mkdir(parents=True, exist_ok=True)
    clear_auth_cache(config)

    with profile_lock(config.lock_path, timeout_sec=5.0):
        _cleanup_stale_singleton_locks(profile_dir)
        cmd = [
            chrome_bin,
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            f"{FLOW_MUSIC_ORIGIN}/session",
        ]
        if config.proxy:
            cmd.append(f"--proxy-server={config.proxy}")

        if log_stderr:
            sys.stderr.write(
                f"[gmusic] Opening Google Chrome for profile '{config.profile}'...\n"
                f"[gmusic] 1. Sign in to {FLOW_MUSIC_ORIGIN} with your Google account.\n"
                f"[gmusic] 2. Close that Chrome window when your Flow Music workspace loads.\n"
            )
            sys.stderr.flush()

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            raise

    # Verify the newly persisted session headlessly and warm up the `/__api/` token cache.
    return verify_and_refresh_auth(config, headless=True)


def logout_profile(config: RuntimeConfig, *, wipe_profile: bool = False) -> dict[str, Any]:
    """Clear cached auth tokens and optionally delete the persistent Chrome profile."""
    clear_auth_cache(config)
    removed_profile = False
    if wipe_profile and config.profile_dir.exists():
        with profile_lock(config.lock_path, timeout_sec=5.0):
            shutil.rmtree(config.profile_dir, ignore_errors=True)
            removed_profile = True
    return {
        "ok": True,
        "profile": config.profile,
        "cache_cleared": True,
        "profile_removed": removed_profile,
        "profile_dir": str(config.profile_dir),
    }


@dataclass
class CapturedAuth:
    """In-memory record of headers, cookies, and user metadata observed on `/__api/`."""

    headers: dict[str, str] = field(default_factory=dict)
    user_id: str | None = None
    username: str | None = None

    def observe_request(self, request: Request) -> None:
        url = request.url
        if "/__api/" not in url:
            return
        req_headers = request.headers
        auth = req_headers.get("authorization")
        if auth:
            self.headers["authorization"] = auth
        for h_name in ("x-client-version", "x-session-id", "user-agent"):
            if h_name in req_headers:
                self.headers[h_name] = req_headers[h_name]

        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p]
        # Match `/__api/clips/user/<uuid>` or `/__api/users/<uuid>/...`
        for idx, seg in enumerate(parts):
            if seg in {"user", "users"} and idx + 1 < len(parts):
                candidate = parts[idx + 1]
                if len(candidate) == UUID_SEGMENT_LEN and candidate.count("-") == 4:
                    self.user_id = candidate


class BrowserSession:
    """Context manager wrapping a persistent Chrome Playwright context with auth capture."""

    def __init__(self, config: RuntimeConfig, *, headless: bool | None = None) -> None:
        self.config = config
        if headless is not None:
            self.headless = headless
        else:
            self.headless = config.browser_visibility != "headed"
        self.captured = CapturedAuth()
        self._lock_cm: contextlib.AbstractContextManager[None] | None = None
        self._pw: Any = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    def __enter__(self) -> BrowserSession:
        if not self.config.profile_dir.exists():
            raise AuthError(
                f"No Chrome profile found for '{self.config.profile}'.",
                hint="Run `gmusic auth login` once to sign in with your Google account.",
            )

        self._lock_cm = profile_lock(self.config.lock_path, timeout_sec=30.0)
        self._lock_cm.__enter__()
        try:
            _cleanup_stale_singleton_locks(self.config.profile_dir)
            self._pw = sync_playwright().start()

            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(self.config.profile_dir),
                "headless": self.headless,
                "accept_downloads": True,
                "viewport": {"width": 1440, "height": 900},
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            }
            if self.config.proxy:
                launch_kwargs["proxy"] = {"server": self.config.proxy}

            try:
                if self.config.chrome_path:
                    launch_kwargs["executable_path"] = find_chrome_binary(self.config.chrome_path)
                else:
                    launch_kwargs["channel"] = "chrome"
                self.context = self._pw.chromium.launch_persistent_context(**launch_kwargs)
            except Exception:
                launch_kwargs.pop("channel", None)
                launch_kwargs["executable_path"] = find_chrome_binary(self.config.chrome_path)
                self.context = self._pw.chromium.launch_persistent_context(**launch_kwargs)

            self.context.on("request", self.captured.observe_request)
            pages = self.context.pages
            self.page = pages[0] if pages else self.context.new_page()
            self.page.set_default_timeout(self.config.timeout_sec * 1000)
            return self
        except Exception as exc:
            self._cleanup()
            if isinstance(exc, (AuthError, BrowserError)):
                raise
            raise BrowserError(f"Failed to launch Google Chrome context: {exc}") from exc

    def persist_captured_auth(self) -> dict[str, Any]:
        """Export cookies + captured `/__api/` headers into the encrypted/0600 local cache."""
        if not self.context:
            return {}
        cookies_raw = self.context.cookies([FLOW_MUSIC_ORIGIN])
        cookie_map = {c["name"]: c["value"] for c in cookies_raw if c.get("name")}
        payload: dict[str, Any] = {
            "profile": self.config.profile,
            "headers": dict(self.captured.headers),
            "cookies": cookie_map,
            "user_id": self.captured.user_id,
            "username": self.captured.username,
        }
        if payload["headers"] or payload["cookies"]:
            save_auth_cache(self.config, payload)
        return payload

    def ensure_authenticated(self, target_path: str = "/session") -> Page:
        """Navigate to Flow Music, wait for `/__api/` hydration, and verify signed-in state."""
        assert self.page is not None
        url = (
            target_path
            if target_path.startswith("http")
            else f"{FLOW_MUSIC_ORIGIN}{target_path}"
        )
        self.page.goto(url, wait_until="domcontentloaded")

        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if self.captured.headers.get("authorization"):
                break
            self.page.wait_for_timeout(400)

        # Probe `/__api/billing/credits` in-page or check for unauthenticated landing markers.
        probe = self.page.evaluate(
            """async (headers) => {
                try {
                    const res = await fetch('/__api/billing/credits', {
                        credentials: 'include',
                        headers: headers || {}
                    });
                    if (!res.ok) return { ok: false, status: res.status };
                    const body = await res.json();
                    return { ok: true, status: res.status, body };
                } catch (err) {
                    return { ok: false, error: String(err) };
                }
            }""",
            self.captured.headers,
        )

        if not probe.get("ok"):
            clear_auth_cache(self.config)
            raise AuthError(
                f"Profile '{self.config.profile}' is not authenticated on Google Flow Music.",
                hint="Run `gmusic auth login` to sign in with your Google account.",
                details={"probe": probe},
            )

        self.persist_captured_auth()
        return self.page

    def _cleanup(self) -> None:
        with contextlib.suppress(Exception):
            self.persist_captured_auth()
        if self.context is not None:
            with contextlib.suppress(Exception):
                self.context.close()
            self.context = None
        if self._pw is not None:
            with contextlib.suppress(Exception):
                self._pw.stop()
            self._pw = None
        if self._lock_cm is not None:
            with contextlib.suppress(Exception):
                self._lock_cm.__exit__(None, None, None)
            self._lock_cm = None

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._cleanup()


def verify_and_refresh_auth(
    config: RuntimeConfig,
    *,
    headless: bool = True,
    discover_user: bool = True,
) -> dict[str, Any]:
    """Verify Flow Music authentication headlessly and cache `/__api/` credentials + user_id."""
    with BrowserSession(config, headless=headless) as session:
        page = session.ensure_authenticated("/library/my-songs" if discover_user else "/session")
        if discover_user and not session.captured.user_id:
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline and not session.captured.user_id:
                page.wait_for_timeout(350)

        credits_resp = page.evaluate(
            """async (headers) => {
                const res = await fetch('/__api/billing/credits', {
                    credentials: 'include',
                    headers: headers || {}
                });
                return { status: res.status, body: res.ok ? await res.json() : null };
            }""",
            session.captured.headers,
        )
        cached = session.persist_captured_auth()

    credits_body = (credits_resp or {}).get("body") or {}
    credits_data = credits_body.get("data") or {}
    return {
        "authenticated": True,
        "profile": config.profile,
        "profile_dir": str(config.profile_dir),
        "user_id": cached.get("user_id"),
        "credits_remaining": credits_data.get("credits_remaining"),
        "tokens_remaining": credits_data.get("tokens_remaining"),
        "has_bearer_token": bool((cached.get("headers") or {}).get("authorization")),
    }
