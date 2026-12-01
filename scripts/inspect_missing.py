"""Read-only: show the history records behind the 15 unconfirmed applications."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
audit = json.loads((ROOT / "state" / "applied_page_audit.json").read_text(encoding="utf-8"))
missing = {u for *_x, u in audit["missing"]}
h = json.loads((ROOT / "state" / "history.json").read_text(encoding="utf-8", errors="replace"))["records"]
for r in h:
    if r["url"] in missing:
        print(f"{r['status']:<18} | {r['title'][:45]:<45} | {(r.get('reason') or '')[:200]}")
