"""Read-only: is a given title/company present on Wellfound's Applied page?

Prints whether each search term appears, and saves the page text to
state/applied_check.txt for inspection. Never applies to anything.

Usage: python scripts/check_applied_page.py "sardine" "software engineer - backend"
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wf_agent.browser import launch, resolve_profile_dir, stop  # noqa: E402

SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))


def norm(s: str) -> str:
    return " ".join((s or "").lower().split())


async def main(terms: list[str]) -> None:
    session = await launch(SETTINGS, resolve_profile_dir(SETTINGS),
                           start_url="https://wellfound.com/jobs/applications")
    page = session.page
    try:
        await page.goto("https://wellfound.com/jobs/applications", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(4000)
        for _ in range(8):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(1500)
        text = norm(await page.evaluate("document.body ? document.body.innerText : ''"))
        (ROOT / "state" / "applied_check.txt").write_text(text, encoding="utf-8")
        print(f"applied page text: {len(text)} chars")
        for t in terms:
            print(f"  {'FOUND  ' if norm(t) and norm(t) in text else 'missing'} | {t}")
    finally:
        await stop(session)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("usage: check_applied_page.py TERM [TERM ...]")
        sys.exit(2)
    asyncio.run(main(args))
