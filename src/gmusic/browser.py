"""Real Google Chrome management, auto-closing OAuth login, and cookie session capture.

Key empirical findings on macOS + Google Flow Music (`https://www.flowmusic.app`):
1. Flow Music authenticates `/__api/*` via `HttpOnly` same-origin cookies (`credentials: 'include'`),
   and `GET /__api/users/me` is the canonical session oracle (`null` when signed out,
   `{id, username, email, ...}` when signed in).
2. Launching real Chrome via Playwright `launch_persistent_context` with:
   - `channel="chrome"`
   - `chromium_sandbox=True` (prevents `--no-sandbox` warning banner & automation signal)
   - `ignore_default_args=["--enable-automation"]`
   - `--disable-blink-features=AutomationControlled` (keeps `navigator.webdriver === false`)
   - `--password-store=basic` (prevents macOS Keychain popup & cookie decryption mismatch)
   allows seamless Google OAuth sign-in AND lets `gmusic auth login` detect sign-in completion
   automatically and close the Chrome window for the user (avoiding macOS's `proc.wait()` hang
   where closing a Chrome window leaves the app process running in the Dock).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from playwright.sync_api import BrowserContext, Page, Request, sync_playwright

from .config import (
    FLOW_MUSIC_ORIGIN,
    RuntimeConfig,
    clear_auth_cache,
    save_auth_cache,
)
from .errors import AuthError, BrowserError

GOOGLE_REJECTED_MARKER = "accounts.google.com/v3/signin/rejected"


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


def is_playwright_chrome_channel_available() -> bool:
    """Return True when Google Chrome exists at Playwright's standard `channel='chrome'` path."""
    if sys.platform == "darwin":
        return Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").exists()
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        return any(
            p.exists()
            for p in (
                Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
                Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
                Path(local_app) / "Google/Chrome/Application/chrome.exe",
            )
        )
    return Path("/opt/google/chrome/chrome").exists()


def build_persistent_launch_kwargs(
    config: RuntimeConfig,
    *,
    headless: bool,
    for_login: bool = False,
) -> dict[str, Any]:
    """Build stealth-hardened Playwright persistent Chrome launch arguments."""
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
        # Critical on macOS: prevents 'Chrome Safe Storage' Keychain prompts AND ensures
        # cookies written during interactive login decrypt identically in headless runs.
        "--password-store=basic",
    ]
    if not headless:
        args.extend(
            [
                "--window-size=1280,900",
                "--window-position=80,60",
            ]
        )

    kwargs: dict[str, Any] = {
        "user_data_dir": str(config.profile_dir),
        "headless": headless,
        "accept_downloads": True,
        "chromium_sandbox": True,
        "locale": "en-US",
        "ignore_default_args": ["--enable-automation"],
        "args": args,
    }
    if for_login or not headless:
        kwargs["no_viewport"] = True
    else:
        kwargs["viewport"] = {"width": 1440, "height": 900}

    if config.proxy:
        kwargs["proxy"] = {"server": config.proxy}

    if config.chrome_path:
        kwargs["executable_path"] = find_chrome_binary(config.chrome_path)
    elif is_playwright_chrome_channel_available():
        kwargs["channel"] = "chrome"
    else:
        kwargs["executable_path"] = find_chrome_binary(None)

    return kwargs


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
                        f"Chrome profile '{lock_file.stem}' is currently in use by another window.",
                        hint="Close any open Flow Music login Chrome window or wait for the other `gmusic` command to finish.",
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


def _is_safe_to_probe_flow_api(context: BrowserContext) -> Page | None:
    """Return an active `www.flowmusic.app` page ONLY when no Google OAuth step is in flight.

    Never probe `/__api/*` while any tab is on `accounts.google.com` or `/__api/auth/*`,
    preventing OAuth callback state/PKCE cookie rotation races.
    """
    flow_page: Page | None = None
    for p in context.pages:
        if p.is_closed():
            continue
        url = p.url or ""
        if GOOGLE_REJECTED_MARKER in url:
            raise BrowserError(
                "Google rejected the browser sign-in attempt.",
                hint="Close other Chrome windows and re-run `gmusic auth login`.",
            )
        if "accounts.google.com" in url or "/__api/auth/" in url:
            return None
        if url.startswith(FLOW_MUSIC_ORIGIN):
            flow_page = p
    return flow_page


def extract_bearer_from_cookies(cookie_map: dict[str, str]) -> str | None:
    """Extract `Bearer <access_token>` from `@supabase/ssr` chunked cookies (`sb-*-auth-token.0`, `.1`, ...)."""
    import base64
    import json

    groups: dict[str, list[tuple[int, str]]] = {}
    for name, val in cookie_map.items():
        if "auth-token" not in name or not val:
            continue
        if "." in name:
            base, suffix = name.rsplit(".", 1)
            if suffix.isdigit():
                groups.setdefault(base, []).append((int(suffix), val))
                continue
        groups.setdefault(name, []).append((-1, val))

    for _base, parts in groups.items():
        parts.sort(key=lambda item: item[0])
        joined = unquote("".join(seg for _, seg in parts)).strip()
        if not joined:
            continue
        raw_json = joined
        if joined.startswith("base64-"):
            b64_body = joined[len("base64-") :]
            padding = "=" * (-len(b64_body) % 4)
            try:
                raw_json = base64.urlsafe_b64decode(b64_body + padding).decode("utf-8")
            except Exception:
                continue
        try:
            parsed = json.loads(raw_json)
        except Exception:
            continue
        if isinstance(parsed, dict):
            tok = (
                parsed.get("access_token")
                or (parsed.get("currentSession") or {}).get("access_token")
                or (parsed.get("session") or {}).get("access_token")
            )
            if isinstance(tok, str) and len(tok) > 20:
                return f"Bearer {tok}"
    return None


def _extract_supabase_bearer_in_page(page: Page) -> str | None:
    """Extract `Bearer <access_token>` from Supabase Auth localStorage if present."""
    try:
        token = page.evaluate(
            """() => {
                try {
                    for (let i = 0; i < localStorage.length; i++) {
                        const k = localStorage.key(i) || '';
                        if (!k.includes('auth-token') && !k.includes('supabase')) continue;
                        const raw = localStorage.getItem(k);
                        if (!raw) continue;
                        let parsed = null;
                        try { parsed = JSON.parse(raw); } catch (_) {}
                        if (parsed && typeof parsed === 'object') {
                            const tok = parsed.access_token
                                || parsed?.currentSession?.access_token
                                || parsed?.session?.access_token;
                            if (typeof tok === 'string' && tok.length > 20) {
                                return 'Bearer ' + tok;
                            }
                        }
                    }
                } catch (_) {}
                return null;
            }"""
        )
        return str(token) if token else None
    except Exception:
        return None


def _probe_flow_session_in_page(
    page: Page,
    captured_headers: dict[str, str] | None = None,
    cookie_map: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Query `/__api/users/me` and `/__api/billing/credits` using Supabase Bearer token + cookies."""
    headers = dict(captured_headers or {})
    if "authorization" not in {k.lower() for k in headers}:
        cookie_bearer = extract_bearer_from_cookies(cookie_map or {})
        if cookie_bearer:
            headers["authorization"] = cookie_bearer
        else:
            sb_bearer = _extract_supabase_bearer_in_page(page)
            if sb_bearer:
                headers["authorization"] = sb_bearer

    try:
        res = page.evaluate(
            """async (hdrs) => {
                try {
                    const reqInit = { credentials: 'include', headers: hdrs || {} };
                    const meRes = await fetch('/__api/users/me', reqInit);
                    if (!meRes.ok) return { authenticated: false, status: meRes.status };
                    const me = await meRes.json();
                    if (!me || typeof me !== 'object' || !me.id) {
                        return { authenticated: false, status: meRes.status, me: null };
                    }
                    let credits = null;
                    let tokens = null;
                    try {
                        const crRes = await fetch('/__api/billing/credits', reqInit);
                        if (crRes.ok) {
                            const crBody = await crRes.json();
                            credits = crBody?.data?.credits_remaining ?? null;
                            tokens = crBody?.data?.tokens_remaining ?? null;
                        }
                    } catch (_) {}
                    return {
                        authenticated: true,
                        user_id: String(me.id),
                        username: me.username || me.handle || me.name || null,
                        email: me.email || null,
                        credits_remaining: credits,
                        tokens_remaining: tokens,
                    };
                } catch (err) {
                    return { authenticated: false, error: String(err) };
                }
            }""",
            headers,
        )
        if isinstance(res, dict) and res.get("authenticated"):
            if headers.get("authorization"):
                res["authorization"] = headers["authorization"]
            return res
        return None
    except Exception:
        return None


def _auto_trigger_google_oauth(page: Page) -> None:
    """Click visible `Log in` -> `Continue with Google` so the window lands directly on Google Sign-In."""
    with contextlib.suppress(Exception):
        login_btn = page.locator(
            'button:has-text("Log in"):visible, button:has-text("Sign in"):visible, button:has-text("登录"):visible'
        ).first
        if login_btn.count() > 0:
            login_btn.click(timeout=3000)
            page.wait_for_timeout(800)
        google_btn = page.locator(
            '[role="dialog"] button:has-text("Google"):visible, button:has-text("Continue with Google"):visible'
        ).first
        if google_btn.count() > 0:
            google_btn.click(timeout=3000)


def interactive_login(
    config: RuntimeConfig,
    *,
    login_timeout_sec: int = 300,
    reset_broken_cookies: bool = True,
    log_stderr: bool = True,
) -> dict[str, Any]:
    """Open real Google Chrome, auto-detect Flow Music sign-in, and auto-close the window.

    No manual `Cmd+Q` required on macOS: as soon as Google OAuth returns to Flow Music
    and `/__api/users/me` resolves your account, `gmusic` flushes cookies to disk,
    closes the browser window automatically, and verifies headless readback.
    """
    profile_dir = config.profile_dir
    marker_file = profile_dir / ".gmusic_basic_store"

    # Migrate legacy profiles created without `--password-store=basic` (which caused
    # macOS Keychain encryption mismatches where headless probes saw 0 auth cookies).
    if reset_broken_cookies and profile_dir.exists() and not marker_file.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)

    profile_dir.mkdir(parents=True, exist_ok=True)
    marker_file.write_text("basic\n", encoding="utf-8")
    clear_auth_cache(config)

    if log_stderr:
        sys.stderr.write(
            "\n============================================================\n"
            f"[gmusic] 正在打开 Google Chrome 登录窗口 (profile: {config.profile})\n"
            "  1. 在弹出的窗口中点击 Google 账号完成 Flow Music 登录\n"
            "  2. 登录成功进入工作台后，gmusic 会【自动检测并帮你关闭窗口】\n"
            "     （无需手动 Cmd+Q 退出浏览器）\n"
            "============================================================\n"
        )
        sys.stderr.flush()

    detected_info: dict[str, Any] | None = None

    with profile_lock(config.lock_path, timeout_sec=10.0):
        _cleanup_stale_singleton_locks(profile_dir)
        pw = sync_playwright().start()
        ctx: BrowserContext | None = None
        captured = CapturedAuth()
        try:
            launch_kwargs = build_persistent_launch_kwargs(
                config,
                headless=False,
                for_login=True,
            )
            ctx = pw.chromium.launch_persistent_context(**launch_kwargs)
            ctx.on("request", captured.observe_request)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(f"{FLOW_MUSIC_ORIGIN}/", wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(1500)

            # Check if this profile is ALREADY signed in
            init_cookies = {
                c["name"]: c["value"] for c in ctx.cookies([FLOW_MUSIC_ORIGIN]) if c.get("name")
            }
            detected_info = _probe_flow_session_in_page(page, captured.headers, init_cookies)
            if not detected_info:
                # Automatically click `Log in` -> `Continue with Google` so the user
                # lands straight on Google's account chooser!
                _auto_trigger_google_oauth(page)

            deadline = time.monotonic() + float(login_timeout_sec)
            while detected_info is None and time.monotonic() < deadline:
                # CRITICAL: Call a Playwright IPC method (`wait_for_timeout` + `ctx.cookies`)
                # instead of `time.sleep()`! In Playwright sync_api, `time.sleep()` blocks
                # the greenlet dispatcher so `p.url` and `ctx.on("request")` never update!
                open_pages = [p for p in ctx.pages if not p.is_closed()]
                if not open_pages:
                    break
                with contextlib.suppress(Exception):
                    open_pages[0].wait_for_timeout(1000)

                open_pages = [p for p in ctx.pages if not p.is_closed()]
                if not open_pages:
                    break

                live_cookies = {
                    c["name"]: c["value"]
                    for c in ctx.cookies([FLOW_MUSIC_ORIGIN])
                    if c.get("name")
                }
                probe_page = _is_safe_to_probe_flow_api(ctx)
                if probe_page is not None:
                    cur_url = probe_page.url or ""
                    if "/auth?" not in cur_url and "#access_token=" not in cur_url:
                        detected_info = _probe_flow_session_in_page(
                            probe_page,
                            captured.headers,
                            live_cookies,
                        )
                        if detected_info:
                            break

            if detected_info is not None and ctx is not None:
                who = detected_info.get("username") or detected_info.get("email") or detected_info.get("user_id")
                cr = detected_info.get("credits_remaining")
                cr_note = f", 剩余积分: {cr}" if cr is not None else ""
                if log_stderr:
                    sys.stderr.write(
                        f"[gmusic] ✓ 检测到登录成功 ({who}{cr_note})，正在落盘保存并自动关闭窗口...\n"
                    )
                    sys.stderr.flush()

                cookies_raw = ctx.cookies([FLOW_MUSIC_ORIGIN])
                cookie_map = {c["name"]: c["value"] for c in cookies_raw if c.get("name")}
                merged_headers = dict(captured.headers)
                if detected_info.get("authorization"):
                    merged_headers["authorization"] = detected_info["authorization"]
                save_auth_cache(
                    config,
                    {
                        "profile": config.profile,
                        "headers": merged_headers,
                        "cookies": cookie_map,
                        "user_id": detected_info.get("user_id"),
                        "username": detected_info.get("username"),
                        "email": detected_info.get("email"),
                    },
                )
                # Pump Playwright IPC for 800ms so Chromium flushes SQLite cookie WAL to disk
                with contextlib.suppress(Exception):
                    page.wait_for_timeout(800)
        finally:
            if ctx is not None:
                with contextlib.suppress(Exception):
                    ctx.close()
            with contextlib.suppress(Exception):
                pw.stop()

    if detected_info is None:
        # Even if the user closed the window quickly right as login completed,
        # verify the on-disk profile headlessly before declaring failure!
        try:
            return verify_and_refresh_auth(config, headless=True)
        except AuthError as exc:
            raise AuthError(
                "未检测到有效的 Flow Music 登录会话（窗口在完成登录前被关闭或已超时）。",
                hint="请重新运行 `gmusic auth login`，在弹出的窗口中完成 Google 账号登录，直到进入 Flow Music 页面（窗口会自动关闭）。",
            ) from exc

    # Prove on-disk durability by reading back in headless mode (or confirming cached cookies work)
    try:
        verified = verify_and_refresh_auth(config, headless=True)
        return verified
    except Exception:
        return {
            "authenticated": True,
            "profile": config.profile,
            "profile_dir": str(config.profile_dir),
            **detected_info,
        }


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
    email: str | None = None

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
        for idx, seg in enumerate(parts):
            if seg in {"user", "users"} and idx + 1 < len(parts):
                candidate = parts[idx + 1]
                if len(candidate) == 36 and candidate.count("-") == 4:
                    self.user_id = candidate


class BrowserSession:
    """Context manager wrapping a persistent Chrome Playwright context with cookie capture."""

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
            launch_kwargs = build_persistent_launch_kwargs(
                self.config,
                headless=self.headless,
                for_login=False,
            )
            self.context = self._pw.chromium.launch_persistent_context(**launch_kwargs)
            self.context.on("request", self.captured.observe_request)
            pages = self.context.pages
            self.page = pages[0] if pages else self.context.new_page()
            # Keep UI action timeouts fast (15s); `config.timeout_sec` applies to generation polling.
            self.page.set_default_timeout(15_000)
            return self
        except Exception as exc:
            self._cleanup()
            if isinstance(exc, (AuthError, BrowserError)):
                raise
            raise BrowserError(f"Failed to launch Google Chrome context: {exc}") from exc

    def persist_captured_auth(self) -> dict[str, Any]:
        """Export cookies + Supabase Bearer header into the `0600` local cache."""
        if not self.context:
            return {}
        cookies_raw = self.context.cookies([FLOW_MUSIC_ORIGIN])
        cookie_map = {c["name"]: c["value"] for c in cookies_raw if c.get("name")}
        headers = dict(self.captured.headers)
        if "authorization" not in {k.lower() for k in headers}:
            cookie_bearer = extract_bearer_from_cookies(cookie_map)
            if cookie_bearer:
                headers["authorization"] = cookie_bearer
                self.captured.headers["authorization"] = cookie_bearer
        payload: dict[str, Any] = {
            "profile": self.config.profile,
            "headers": headers,
            "cookies": cookie_map,
            "user_id": self.captured.user_id,
            "username": self.captured.username,
            "email": self.captured.email,
        }
        if cookie_map or payload["headers"]:
            save_auth_cache(self.config, payload)
        return payload

    def ensure_authenticated(self, target_path: str = "/session") -> Page:
        """Navigate to Flow Music and verify signed-in state via `/__api/users/me` in <1.5s."""
        assert self.page is not None
        assert self.context is not None
        url = (
            target_path
            if target_path.startswith("http")
            else f"{FLOW_MUSIC_ORIGIN}{target_path}"
        )
        self.page.goto(url, wait_until="domcontentloaded")

        info: dict[str, Any] | None = None
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            cookie_map = {
                c["name"]: c["value"]
                for c in self.context.cookies([FLOW_MUSIC_ORIGIN])
                if c.get("name")
            }
            info = _probe_flow_session_in_page(self.page, self.captured.headers, cookie_map)
            if info:
                break
            self.page.wait_for_timeout(400)

        if not info:
            clear_auth_cache(self.config)
            raise AuthError(
                f"Profile '{self.config.profile}' is not signed in to Google Flow Music.",
                hint="Run `gmusic auth login` — sign in once in the opened Chrome window and it will close automatically.",
            )

        if info.get("authorization"):
            self.captured.headers["authorization"] = info["authorization"]
        self.captured.user_id = info.get("user_id") or self.captured.user_id
        self.captured.username = info.get("username") or self.captured.username
        self.captured.email = info.get("email") or self.captured.email
        self.persist_captured_auth()
        return self.page

    def _cleanup(self) -> None:
        if self.captured.user_id:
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
    """Verify Flow Music authentication headlessly via `/__api/users/me` & cache cookies."""
    _ = discover_user
    with BrowserSession(config, headless=headless) as session:
        page = session.ensure_authenticated("/session")
        assert session.context is not None
        cookie_map = {
            c["name"]: c["value"]
            for c in session.context.cookies([FLOW_MUSIC_ORIGIN])
            if c.get("name")
        }
        info = _probe_flow_session_in_page(page, session.captured.headers, cookie_map)
        if not info:
            raise AuthError(
                f"Profile '{config.profile}' is not signed in to Google Flow Music.",
                hint="Run `gmusic auth login` to sign in.",
            )
        if info.get("authorization"):
            session.captured.headers["authorization"] = info["authorization"]
        session.captured.user_id = info.get("user_id")
        session.captured.username = info.get("username")
        session.captured.email = info.get("email")
        cached = session.persist_captured_auth()

    return {
        "authenticated": True,
        "profile": config.profile,
        "profile_dir": str(config.profile_dir),
        "user_id": info.get("user_id"),
        "username": info.get("username"),
        "email": info.get("email"),
        "credits_remaining": info.get("credits_remaining"),
        "tokens_remaining": info.get("tokens_remaining"),
        "cookie_count": len(cached.get("cookies") or {}),
    }
