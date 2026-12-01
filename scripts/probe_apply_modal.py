"""Diagnostic: open one listing, click Apply, dump the application modal's DOM.

Read-only probe: it never fills or submits anything. Used to find why the
runner reports "application form appeared but no supported fields could be filled".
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
PROFILE = json.loads((ROOT / "config" / "candidate.json").read_text(encoding="utf-8"))
OUT = ROOT / "state" / "apply_modal_probe"

DUMP_JS = """() => {
  const vis = (el) => { const r = el.getBoundingClientRect();
    return (r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
  const dialogs = [...document.querySelectorAll('[role=dialog], dialog, .modal, [class*=modal], [class*=Modal]')]
    .filter(vis).map(d => ({
      tag: d.tagName, cls: String(d.className).slice(0,120),
      text: (d.innerText||'').slice(0, 900),
      fields: [...d.querySelectorAll('input, textarea, select, [contenteditable=true]')].filter(vis).map(e => ({
        tag: e.tagName, type: e.type||'', name: e.name||'', id: e.id||'',
        ph: e.placeholder||'', aria: e.getAttribute('aria-label')||'',
        required: !!e.required, value: String(e.value||'').slice(0,60),
        cls: String(e.className).slice(0,80)
      })),
      buttons: [...d.querySelectorAll('button, [role=button], input[type=submit], a[role=button]')].filter(vis)
        .map(b => ({text:(b.innerText||b.value||b.getAttribute('aria-label')||'').trim().slice(0,40),
                    type:b.getAttribute('type')||'', disabled:!!b.disabled}))
    }));
  return {url: location.href, dialogs,
          bodyInputs: [...document.querySelectorAll('input, textarea')].filter(vis).map(e => ({
            tag:e.tagName, type:e.type||'', name:e.name||'', ph:e.placeholder||'', required:!!e.required}))};
}"""


async def main(url: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    session = await launch(SETTINGS, resolve_profile_dir(SETTINGS), start_url=url)
    page = session.page
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(2500)
        print("loaded:", page.url)
        for sel in ('button:has-text("Apply")', 'a:has-text("Apply")', 'button[data-test="apply-button"]'):
            btn = page.locator(sel).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(timeout=20000)
                print("clicked", sel)
                break
        else:
            print("no Apply button found")
        await page.wait_for_timeout(4000)
        data = await page.evaluate(DUMP_JS)
        (OUT / "dump.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        await page.screenshot(path=str(OUT / "modal.png"), full_page=False)
        print(json.dumps(data, indent=1, ensure_ascii=False)[:6000])
    finally:
        await stop(session)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else
                     "https://wellfound.com/jobs/4379393-mobile-focused-full-stack-developer"))
