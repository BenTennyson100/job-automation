#!/usr/bin/env python3
"""Find the interaction that actually registers Ashby's Yes/No radio toggles."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from wf_agent.browser import launch, resolve_profile_dir, stop  # noqa: E402
import ashby_apply as A  # noqa: E402

JID = "2288cde3-0012-4dc3-9ee1-6e68f997911b"


async def main() -> None:
    p = A.POSTS[JID]
    url = f"https://jobs.ashbyhq.com/{p['handle']}/{JID}"
    session = await launch(A.SETTINGS, resolve_profile_dir(A.SETTINGS), start_url="https://jobs.ashbyhq.com/checkly")
    page = await session.context.new_page()
    setvals: list[str] = []
    submits: list[str] = []
    page.on(
        "request",
        lambda r: (
            setvals.append(r.url[-60:]) if "ApiSetFormValue" in r.url else None,
            submits.append(r.url[-60:]) if "ApiSubmitApplicationForm" in r.url or "postApplication" in r.url.lower() else None,
        ),
    )
    try:
        await page.goto(url, timeout=60000, wait_until="domcontentloaded")
        await page.locator("button:has-text('Apply')").first.click(timeout=10000)
        await page.wait_for_timeout(3000)
        await A.fill_labeled_fields(page, {})
        await A.attach_resume(page, {})

        yes = await page.locator("button:text-is('Yes')").all()
        print(f"yes buttons: {len(yes)}")
        if yes:
            print("class before:", (await yes[0].get_attribute("class"))[:120])
            # variant A: plain single locator click
            await yes[0].click(timeout=5000)
            await page.wait_for_timeout(2500)
            print("variant A (click) -> SetFormValue count:", len(setvals), " class now:", (await yes[0].get_attribute("class"))[:160])

            # check DOM: is the button now marked selected per Ashby's own CSS?
            sel = await page.evaluate(
                """() => Array.from(document.querySelectorAll('button')).filter(b => b.textContent==='Yes')
                       .map(b => ({cls: (b.className||'').slice(0,150), aria: b.getAttribute('aria-pressed')}))"""
            )
            print("yes buttons state:", sel)
            print("setvals observed:", setvals)
    finally:
        await stop(session)


if __name__ == "__main__":
    asyncio.run(main())
