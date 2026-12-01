#!/usr/bin/env python3
"""Scan full job descriptions from public feeds for a published application email.

Complements scripts/email_apply_scan.py (HN + ATS boards). Feeds carry the whole
description, so a "send your CV to jobs@company.com" line in the posting is
verifiable proof that email is the application channel.

Sources: Remotive, Jobicy, ArbeitNow, RemoteOK, Hasjob (India, Atom feed).

Output: state/email_apply_feed_candidates.json / .csv
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

STATE = ROOT / "state"
OUT_JSON = STATE / "email_apply_feed_candidates.json"
OUT_CSV = STATE / "email_apply_feed_candidates.csv"

from email_apply_scan import (  # noqa: E402
    clean_emails, is_relevant, plain, rank_email, snippet_around, INDIA, UA,
)

ATOM = "{http://www.w3.org/2005/Atom}"


def get(url: str, timeout: float = 35.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def remotive() -> list[dict]:
    data = json.loads(get("https://remotive.com/api/remote-jobs?limit=200"))
    return [{"company": j.get("company_name"), "title": j.get("title"),
             "location": j.get("candidate_required_location"), "url": j.get("url"),
             "body": plain(j.get("description") or ""), "source": "remotive"}
            for j in data.get("jobs", [])]


def jobicy() -> list[dict]:
    out = []
    for geo in ("", "&geo=apac", "&geo=anywhere"):
        try:
            data = json.loads(get("https://jobicy.com/api/v2/remote-jobs?count=50" + geo))
        except Exception:  # noqa: BLE001
            continue
        for j in data.get("jobs", []):
            out.append({"company": j.get("companyName"), "title": j.get("jobTitle"),
                        "location": j.get("jobGeo"), "url": j.get("url"),
                        "body": plain(j.get("jobDescription") or j.get("jobExcerpt") or ""),
                        "source": "jobicy"})
    return out


def arbeitnow() -> list[dict]:
    out = []
    for page in (1, 2, 3):
        data = json.loads(get(f"https://www.arbeitnow.com/api/job-board-api?page={page}"))
        for j in data.get("data", []):
            loc = j.get("location", "")
            if j.get("remote"):
                loc = (loc + " remote").strip()
            out.append({"company": j.get("company_name"), "title": j.get("title"),
                        "location": loc, "url": j.get("url"),
                        "body": plain(j.get("description") or ""), "source": "arbeitnow"})
    return out


def remoteok() -> list[dict]:
    data = json.loads(get("https://remoteok.com/api"))
    out = []
    for j in data:
        if not isinstance(j, dict) or "position" not in j:
            continue
        out.append({"company": j.get("company"), "title": j.get("position"),
                    "location": j.get("location"), "url": j.get("url"),
                    "body": plain(j.get("description") or ""), "source": "remoteok"})
    return out


def hasjob() -> list[dict]:
    root = ET.fromstring(get("https://hasjob.co/feed"))
    out = []
    for e in root.findall(f"{ATOM}entry"):
        title = (e.findtext(f"{ATOM}title") or "").strip()
        company = ""
        for cat in e.findall(f"{ATOM}category"):
            company = company or (cat.get("term") or "")
        link = e.find(f"{ATOM}link")
        url = link.get("href") if link is not None else ""
        content = e.findtext(f"{ATOM}content") or e.findtext(f"{ATOM}summary") or ""
        body = plain(content)
        out.append({"company": company or title, "title": title, "location": "India",
                    "url": url, "body": body, "source": "hasjob"})
    return out


FEEDS = {"remotive": remotive, "jobicy": jobicy, "arbeitnow": arbeitnow,
         "remoteok": remoteok, "hasjob": hasjob}


def main() -> int:
    rows, errs = [], []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futs = {pool.submit(fn): name for name, fn in FEEDS.items()}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                got = fut.result()
                rows.extend(got)
                print(f"OK  {name:<10} {len(got)} postings")
            except Exception as exc:  # noqa: BLE001
                errs.append([name, f"{type(exc).__name__}: {exc}"[:150]])
                print(f"ERR {name:<10} {exc}")

    hits = []
    for r in rows:
        ok, _why = is_relevant(r["title"], r["location"], r["body"])
        if not ok:
            continue
        emails = clean_emails(r["body"])
        if not emails:
            continue
        emails.sort(key=rank_email)
        hits.append({"source": r["source"], "company": r["company"], "title": r["title"],
                     "location": r["location"], "email": emails[0], "all_emails": emails,
                     "url": r["url"], "proof": snippet_around(r["body"], emails[0]),
                     "india": bool(INDIA.search((r["location"] or "") + " " + r["body"][:800]))})

    best: dict[tuple[str, str], dict] = {}
    for h in hits:
        key = ((h["company"] or h["source"]).lower().strip(), h["email"])
        best.setdefault(key, h)
    out = sorted(best.values(), key=lambda r: (not r["india"], r["company"].lower()))

    OUT_JSON.write_text(json.dumps({"count": len(out), "errors": errs,
                                    "candidates": out}, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["company", "title", "location", "email", "india", "source", "url", "proof"])
        for r in out:
            w.writerow([r["company"], r["title"], r["location"], r["email"], r["india"],
                        r["source"], r["url"], r["proof"]])
    print(f"\n{len(rows)} postings -> {len(out)} email-apply candidates")
    print(f"India-flagged: {sum(1 for r in out if r['india'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
