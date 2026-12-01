"""Read-only probe: open listings, click Apply, dump the modal state for each.

Never fills or submits. Output: state/probe_missing/<jobid>.json + stdout summary.
Usage: python scripts/probe_missing.py URL [URL ...]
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
OUT = ROOT / "state" / "probe_missing"

DUMP_JS = """() => {
  const vis = (el) => { const r = el.getBoundingClientRect();
    return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
  const dlg = document.querySelector('div[role="dialog"], [role="dialog"]');
  const dialogs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
  const d = dialogs[dialogs.length - 1] || null;
  const pick = (root) => ({
    text: (root.innerText || '').slice(0, 3000),
    buttons: [...root.querySelectorAll('button, [role=button], input[type=submit]')].filter(vis)
      .map(b => ({text: (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().slice(0, 60),
                  type: b.getAttribute('type') || '', disabled: !!b.disabled})),
    fields: [...root.querySelectorAll('input, textarea, select')].filter(vis)
      .map(e => ({tag: e.tagName, type: e.type || '', name: (e.name || '').slice(0, 80),
                  ph: e.placeholder || '', aria: e.getAttribute('aria-label') || '',
                  required: !!e.required, empty: String(e.value || '').trim() === '',
                  value: String(e.value || '').slice(0, 40)}))
  });
  return {url: location.href, hasDialog: !!d,
          dialog: d ? pick(d) : null,
          page: pick(document.body)};
}"""


async def main(urls: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    session = await launch(SETTINGS, resolve_profile_dir(SETTINGS), start_url=urls[0])
    page = session.page
    try:
        for url in urls:
            record = {"url": url, "clicked": "", "dump": None, "error": ""}
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(2500)
                for sel in ('button:has-text("Apply")', 'a:has-text("Apply")',
                            'button[data-test="apply-button"]'):
                    btn = page.locator(sel).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click(timeout=15000)
                        record["clicked"] = sel
                        break
                await page.wait_for_timeout(5000)
                record["dump"] = await page.evaluate(DUMP_JS)
                shot = OUT / (url.rstrip("/").rsplit("/", 1)[-1][:40] + ".png")
                await page.screenshot(path=str(shot), full_page=False)
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                record["error"] = f"{type(exc).__name__}: {exc}"
            name = url.rstrip("/").rsplit("/", 1)[-1][:60]
            (OUT / f"{name}.json").write_text(json.dumps(record, indent=1, ensure_ascii=False),
                                              encoding="utf-8")
            d = (record.get("dump") or {}).get("dialog")
            print("=" * 80)
            print(url)
            print("clicked:", record["clicked"], "| dialog open:", bool(d), "|", record["error"][:120])
            if d:
                print("TEXT:", " ".join(d["text"].split())[:700])
                print("BTNS:", [(b["text"][:28], b["type"], b["disabled"]) for b in d["buttons"]][:10])
                print("FIELDS:", [(f["tag"], f["type"], f["name"][:30], "REQ" if f["required"] else "",
                                   "EMPTY" if f["empty"] else f["value"][:12]) for f in d["fields"]][:14])
            else:
                body = (record.get("dump") or {}).get("page") or {}
                print("PAGE TEXT:", " ".join((body.get("text") or "").split())[:400])
    finally:
        await stop(session)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("usage: probe_missing.py URL [URL ...]")
        sys.exit(2)
    asyncio.run(main(args))
