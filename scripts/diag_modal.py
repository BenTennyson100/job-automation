"""Read-only: replay the apply-modal timing and record what the fill would touch.

Never fills, never submits. For each URL: goto, wait 1.2s (the agent's wait),
click Apply, then dump dialog presence/text at +1.2s and +6s, and report
whether the visible textareas the filler would grab live inside the dialog.

Usage: python scripts/diag_modal.py URL [URL ...]
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wf_agent.apply_flow import _radio_groups  # noqa: E402
from wf_agent.browser import launch, resolve_profile_dir, stop  # noqa: E402

SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))

DUMP_JS = """() => {
  const vis = (el) => { const r = el.getBoundingClientRect();
    return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
  const dlgs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
  const d = dlgs[dlgs.length - 1] || null;
  const textareas = [...document.querySelectorAll('textarea')].filter(vis).slice(0, 4).map(t => ({
    inDialog: !!(d && d.contains(t)),
    name: (t.name || '').slice(0, 50),
    ph: (t.placeholder || '').slice(0, 50),
  }));
  const submitBtns = d ? [...d.querySelectorAll('button[type="submit"], input[type="submit"]')]
    .map(b => ({text: (b.innerText || b.value || '').trim().slice(0, 40), disabled: !!b.disabled})) : [];
  const radios = d ? [...d.querySelectorAll('input[type="radio"], [role="radio"]')].map(el => ({
    tag: el.tagName, role: el.getAttribute('role') || '', type: el.type || '',
    name: (el.name || '').slice(0, 40), value: (el.value || '').slice(0, 40),
    label: ((el.closest('label') || {}).innerText || el.getAttribute('aria-label') || '').trim().slice(0, 50),
    required: !!el.required,
  })) : [];
  return {
    dialogCount: dlgs.length,
    radios: radios.slice(0, 14),
    dialogText: d ? (d.innerText || '').replace(/\\s+/g, ' ').slice(0, 600) : '',
    dialogSubmit: submitBtns,
    pageTextareas: textareas,
  };
}"""


async def main(urls: list[str]) -> None:
    session = await launch(SETTINGS, resolve_profile_dir(SETTINGS), start_url=urls[0])
    page = session.page
    try:
        for url in urls:
            print("=" * 80)
            print(url)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(1200)
                for sel in ('button:has-text("Apply")', 'a:has-text("Apply")',
                            'button[data-test="apply-button"]'):
                    btn = page.locator(sel).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click(timeout=15000)
                        print("clicked:", sel)
                        break
                else:
                    print("no Apply button visible")
                await page.wait_for_timeout(1200)
                early = await page.evaluate(DUMP_JS)
                print("T+1.2s dialogCount:", early["dialogCount"],
                      "| submit:", early["dialogSubmit"])
                print("  text:", early["dialogText"][:260])
                print("  textareas:", early["pageTextareas"])
                for r in early.get("radios") or []:
                    print("  radio:", r)
                try:
                    gs = await _radio_groups(page)
                    print("  groups:", len(gs))
                    for g in gs:
                        print("   group:", g.get("name"), "| q:", (g.get("question") or "")[:70],
                              "| opts:", [o.get("text")[:40] for o in (g.get("options") or [])])
                except Exception as exc:  # noqa: BLE001
                    print("  groups error:", type(exc).__name__, str(exc)[:150])
                await page.wait_for_timeout(4800)
                late = await page.evaluate(DUMP_JS)
                print("T+6s   dialogCount:", late["dialogCount"],
                      "| submit:", late["dialogSubmit"])
                print("  text:", late["dialogText"][:260])
                print("  textareas:", late["pageTextareas"])
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                print("ERROR:", type(exc).__name__, str(exc)[:200])
    finally:
        await stop(session)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("usage: diag_modal.py URL [URL ...]")
        sys.exit(2)
    asyncio.run(main(args))
