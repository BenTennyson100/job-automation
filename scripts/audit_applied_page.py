"""Read-only audit: compare today's application records with Wellfound's Applied page."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wf_agent.browser import launch, resolve_profile_dir, stop  # noqa: E402

SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
RUNS = [
    "state/runs/20261127_125721_283538.json",
    "state/runs/20261127_130831_1f154f.json",
    "state/runs/20261127_131737_9bd6ab.json",
    "state/runs/20261127_133256_60a948.json",
    "state/runs/20261127_140148_d3dbf0.json",
    "state/runs/20261127_141649_f94fe6.json",
    "state/runs/20261127_143701_fb9d5c.json",
    "state/runs/20261127_152435_1ad0c0.json",
]


def norm(s: str) -> str:
    return " ".join((s or "").lower().split())


async def main() -> None:
    records = []
    for rel in RUNS:
        d = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        for j in d["jobs"]:
            if j.get("status") in ("submitted", "awaiting_approval"):
                records.append((j.get("status"), j.get("title", ""), j.get("company", ""), j.get("url", "")))

    session = await launch(SETTINGS, resolve_profile_dir(SETTINGS), start_url="https://wellfound.com/jobs/applications")
    page = session.page
    try:
        await page.goto("https://wellfound.com/jobs/applications", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(4000)
        for _ in range(6):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(1500)
        text = norm(await page.evaluate("document.body ? document.body.innerText : ''"))
        (ROOT / "state" / "applied_page_dump.txt").write_text(text, encoding="utf-8")

        confirmed, missing = [], []
        for status, title, company, url in records:
            t = norm(title).split("(")[0].strip()[:24]
            if t and t in text:
                confirmed.append((title, company, url))
            else:
                missing.append((status, title, company, url))

        print(f"ON APPLIED PAGE: {len(confirmed)} / {len(records)}")
        print(f"NOT FOUND: {len(missing)}")
        for m in missing:
            print("  missing:", m[0], "|", m[1], "|", m[2])
        (ROOT / "state" / "applied_page_audit.json").write_text(
            json.dumps({"confirmed": confirmed, "missing": missing}, indent=1, ensure_ascii=False),
            encoding="utf-8",
        )
    finally:
        await stop(session)


if __name__ == "__main__":
    asyncio.run(main())
