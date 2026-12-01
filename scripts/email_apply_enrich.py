#!/usr/bin/env python3
"""Read each shortlisted listing's "How to apply" instruction.

Many HireDoor listings require an email with a specific subject line, and a few
are form-only. This step captures the instruction text, the required subject,
and whether email is really the channel, so applications match what the poster
asked for.

Output: state/email_apply_enriched.json
"""
from __future__ import annotations

import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
SHORTLIST = STATE / "email_apply_shortlist.json"
OUT = STATE / "email_apply_enriched.json"

sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from hiredoor_harvest import fetch, company_emails  # noqa: E402

TAG = re.compile(r"<[^>]+>")
SUBJECT_RE = re.compile(r"subject(?:\s+line)?\s*[:\-]?\s*[\"“']([^\"”']{3,120})[\"”']", re.I)
SUBJECT_ALT = re.compile(r"subject(?:\s+line)?\s*[:\-]\s*([^\n.]{3,120})", re.I)


def instruction(html_text: str) -> str:
    i = html_text.find("How to apply")
    if i < 0:
        return ""
    chunk = TAG.sub(" ", html_text[i:i + 700])
    chunk = html.unescape(chunk)
    chunk = re.sub(r"\s+", " ", chunk)
    # stop at the next section heading if present
    for stop in ("About the role", "About the company", "Similar jobs"):
        j = chunk.find(stop)
        if j > 20:
            chunk = chunk[:j]
    return chunk.strip()[:400]


def enrich(rec: dict) -> dict:
    out = dict(rec)
    try:
        page = fetch(rec["url"])
    except Exception as exc:  # noqa: BLE001
        out["live"] = False
        out["instruction"] = f"fetch failed: {type(exc).__name__}"
        return out
    out["live"] = True
    text = instruction(page)
    out["instruction"] = text
    out["live_emails"] = company_emails(page)[:3]
    subj = SUBJECT_RE.search(text) or SUBJECT_ALT.search(text)
    out["subject_hint"] = (subj.group(1).strip() if subj else "")
    mentions_email = bool(re.search(r"\b(mail|email|e-mail|resume|cv)\b", text, re.I))
    out["email_channel"] = bool(mentions_email and out["email"])
    return out


def main() -> int:
    rows = json.loads(SHORTLIST.read_text(encoding="utf-8"))["shortlist"]
    with ThreadPoolExecutor(10) as pool:
        enriched = list(pool.map(enrich, rows))
    OUT.write_text(json.dumps({"count": len(enriched), "rows": enriched},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    email_rows = [r for r in enriched if r.get("email_channel")]
    print(f"{len(enriched)} rows -> {len(email_rows)} confirmed email-apply")
    for r in email_rows:
        hint = f' | subj: "{r["subject_hint"]}"' if r.get("subject_hint") else ""
        print(f"  [{r['score']:>2}] {r['company'][:24]:<24} | {r['title'][:38]:<38} | "
              f"{r['email']}{hint}")
    dropped = [r for r in enriched if not r.get("email_channel")]
    print(f"\ndropped (form-only/unclear): {len(dropped)}")
    for r in dropped:
        print(f"  x {r['company'][:24]:<24} | {r['instruction'][:90]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
