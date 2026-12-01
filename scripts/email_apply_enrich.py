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


MAILTO_HREF = re.compile(r"mailto:([^\"<>\s]+)", re.I)


def apply_bar(html_text: str) -> tuple[str, str]:
    """Return (instruction text, mailto href) from the rendered apply bar.

    Every HireDoor page also repeats "How to apply" inside an FAQ answer
    ("Send your application by email using the address shown in How to apply ..."),
    so the first occurrence is boilerplate. Only the rendered apply bar is
    followed by a mailto: link, which is what makes the listing email-applyable
    and also carries the required subject line as a query parameter.
    """
    i = html_text.find("How to apply")
    best: tuple[str, str] = ("", "")
    while i >= 0:
        window = html_text[i:i + 800]
        href = MAILTO_HREF.search(window)
        if href:
            best = (window, href.group(1))
            break
        i = html_text.find("How to apply", i + 1)
    return best


def instruction(chunk_html: str) -> str:
    if not chunk_html:
        return ""
    chunk = TAG.sub(" ", chunk_html)
    chunk = html.unescape(chunk)
    chunk = re.sub(r"\s+", " ", chunk)
    # stop at the next section heading if present
    for stop in ("About the role", "About the company", "Similar jobs"):
        j = chunk.find(stop)
        if j > 20:
            chunk = chunk[:j]
    return chunk.strip()[:400]


def subject_from_mailto(href: str) -> str:
    """The subject= param of the listing's own mailto: link, if any."""
    from urllib.parse import parse_qs, unquote

    # Unescape first: the href carries entities like &#x27; (apostrophe) and
    # &amp;, and a raw &#x27; would otherwise split the query at its '&'.
    href = html.unescape(href or "")
    if "?" not in href:
        return ""
    qs = parse_qs(href.split("?", 1)[1], keep_blank_values=False)
    vals = qs.get("subject") or []
    return unquote(vals[0]).strip() if vals else ""


def enrich(rec: dict) -> dict:
    out = dict(rec)
    try:
        page = fetch(rec["url"])
    except Exception as exc:  # noqa: BLE001
        out["live"] = False
        out["instruction"] = f"fetch failed: {type(exc).__name__}"
        return out
    out["live"] = True
    bar, href = apply_bar(page)
    text = instruction(bar)
    out["instruction"] = text
    out["apply_mailto"] = html.unescape(href).split("?", 1)[0] if href else ""
    out["live_emails"] = company_emails(page)[:3]
    subj = subject_from_mailto(href)
    if not subj:
        found = SUBJECT_RE.search(text) or SUBJECT_ALT.search(text)
        subj = found.group(1).strip() if found else ""
    out["subject_hint"] = subj
    # Email is the channel only when the page's own apply bar offers a mailto:.
    out["email_channel"] = bool(href and out["email"])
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
