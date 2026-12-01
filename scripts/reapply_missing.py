"""Re-apply to the applications that never reached Wellfound's Applied page.

Workflow:
1. read state/applied_page_audit.json -> the "missing" rows (title, company, url)
2. back up state/history.json and remove just those listings' records so the
   duplicate guard does not block the retry (they were never delivered)
3. run the normal career-mode pipeline on exactly those URLs
   (same screening + tightened location gate + verification)

Usage: python scripts/reapply_missing.py [--max-runtime MIN] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wf_agent import runner  # noqa: E402
from wf_agent.history import normalize_job_url  # noqa: E402
from wf_agent.screening import Listing  # noqa: E402

AUDIT = ROOT / "state" / "applied_page_audit.json"
HISTORY = ROOT / "state" / "history.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-runtime", type=float, default=60.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", nargs="*", default=None, help="job URL substrings to limit the retry")
    args = ap.parse_args()

    audit = json.loads(AUDIT.read_text(encoding="utf-8"))
    rows = audit.get("missing") or []
    if args.only:
        rows = [r for r in rows if any(o in r[-1] for o in args.only)]
    if not rows:
        print("nothing to re-apply")
        return 0

    urls = {normalize_job_url(r[-1]) for r in rows}
    if HISTORY.exists():
        raw = json.loads(HISTORY.read_text(encoding="utf-8", errors="replace"))
        backup = ROOT / "state" / f"history.bak_{time.strftime('%Y%m%d_%H%M%S')}.json"
        backup.write_text(HISTORY.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        before = len(raw.get("records", []))
        raw["records"] = [rec for rec in raw.get("records", [])
                          if normalize_job_url(rec.get("url", "")) not in urls]
        HISTORY.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"history backup: {backup.name} | removed {before - len(raw['records'])} blocking records")

    listings = [
        Listing(url=r[-1], title=r[1], company=r[2])
        for r in rows
    ]

    settings = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    settings = dict(settings, message_generation="template")
    profile = json.loads((ROOT / "config" / "candidate.json").read_text(encoding="utf-8"))

    result = runner.run(
        ROOT, settings, profile,
        dry_run=args.dry_run,
        requested_limit=len(listings),
        max_runtime_minutes=args.max_runtime,
        batch_mode="career",
        direct_listings=listings,
    )
    print("\nRESULT:", result.get("stop_reason") or result.get("block_reason"))
    for job in (result.get("report") or {}).get("jobs", []):
        print(f"  {job.get('status'):<18} | {job.get('title', '')[:42]:<42} | {(job.get('reason') or '')[:150]}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
