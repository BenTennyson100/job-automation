"""Browser lifecycle: dedicated persistent profile, explicit launch and close.

Key decisions (from the audit):
- We do NOT point Playwright at the user's live Chrome `User Data` directory.
  That was the old script's root cause of repeated Chrome launches: the live
  profile cannot be shared between two processes, and pointing a persistent
  context at the `.../User Data/Default` subfolder is invalid, which made
  every launch fail, retry and spawn more Chrome instances.
- Instead we use a dedicated Playwright-managed Chromium profile under
  `%LOCALAPPDATA%/WellfoundAgent/browser-profile` (configurable). Login
  persists across runs in that isolated profile.
- We only ever close the context this run created. No chrome/taskkill calls
  anywhere (Phase-3 control 8).
- The backend gateway/scheduler does not launch us: the entry point is the
  manual CLI, which acquires the single-instance lock BEFORE the browser
  starts (runner.py).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from playwright.async_api import BrowserContext, Page


PROFILE_CHECK_SIGNODATA = None  # marker: nothing to clean externally


@dataclass
class BrowserSession:
    context: BrowserContext
    page: Page
    profile_dir: Path

    async def close(self) -> None:
        try:
            await self.context.close()
        except Exception:
            pass  # context may already be gone if the user closed its window


PROFILE_HOME = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "WellfoundAgent"


def resolve_profile_dir(settings: dict) -> Path:
    configured = settings.get("browser_profile_dir") or ""
    path = Path(configured) if configured else PROFILE_HOME / "browser-profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


async def launch(
    settings: dict,
    profile_dir: Path,
    start_url: str,
) -> BrowserSession:
    """Start a fresh, visible Chromium context with the persistent profile.

    headless=False is the intended default: approvals and CAPTCHA help need a
    visible window. A crash here propagates to the caller, which stops the
    run cleanly - we never retry-launch in a loop (Phase-3 control 5).
    """
    from playwright.async_api import async_playwright

    pw = await async_playwright().start()
    timeout_ms = int(float(settings.get("page_timeout_seconds", 45)) * 1000)
    try:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=bool(settings.get("headless", False)),
            viewport={"width": 1440, "height": 900},
            timeout=timeout_ms,
            args=["--disable-blink-features=AutomationControlled"],
        )
    except Exception:
        await pw.stop()
        raise
    page = context.pages[0] if context.pages else await context.new_page()
    page.set_default_timeout(timeout_ms)
    session = BrowserSession(context=context, page=page, profile_dir=profile_dir)
    # keep pw reference so the runner can stop it deterministically
    session.extra = pw  # type: ignore[attr-defined]
    return session


async def stop(session: BrowserSession) -> None:
    await session.close()
    pw = getattr(session, "extra", None)
    if pw is not None:
        try:
            await pw.stop()
        except Exception:
            pass
