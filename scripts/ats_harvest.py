#!/usr/bin/env python3
"""Harvest ATS board handles from the Remote Companies Directory career pages.

Reads state/directory_shortlist.json career_links, fetches each careers page,
and extracts Lever / Greenhouse / Ashby / Workable board slugs, which unlock
each ATS's public JSON postings API (no login, no key needed).

Output: state/ats_handles.json  {ats_type: {handle: [company names]}}
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
SHORTLIST = ROOT / "state" / "directory_shortlist.json"
OUT = ROOT / "state" / "ats_handles.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

PATTERNS = {
    "lever": re.compile(r"jobs\.lever\.co/([A-Za-z0-9_-]{2,60})"),
    "greenhouse": re.compile(r"(?:boards|job-boards)\.greenhouse\.io/([A-Za-z0-9_-]{2,60})"),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_-]{2,60})"),
    "workable": re.compile(r"apply\.workable\.com/([A-Za-z0-9_-]{2,60})"),
    "workday": re.compile(r"myworkdayjobs\.com/(?:en-US|en_US|global|en|x0)/([A-Za-z0-9_-]{2,60})"),
    "smartrecruiters": re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]{2,60})"),
    "recruitee": re.compile(r"([A-Za-z0-9_-]{2,60})\.recruitee\.com"),
    "personio": re.compile(r"([A-Za-z0-9_-]{2,60})\.jobs\.personio\.de"),
    "teamtailor": re.compile(r"([A-Za-z0-9_-]{2,60})\.teamtailor\.com"),
}


def resolve(entry: str) -> str | None:
    if entry is None:
        return None
    entry = entry.strip()
    if entry.startswith("http"):
        return entry
    return None  # relative entries need the company origin; handled by caller


def fetch(url: str, timeout: float = 12.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def main() -> int:
    data = json.loads(SHORTLIST.read_text(encoding="utf-8"))
    career_links: dict[str, str] = data.get("career_links", {})
    print(f"{len(career_links)} career links stored")

    handles: dict[str, dict[str, list[str]]] = {}

    def probe(name: str, raw: str):
        url = resolve(raw)
        if not url:
            return name, {}
        try:
            html = fetch(url)
        except Exception as exc:  # noqa: BLE001
            return name, {"_error": f"{type(exc).__name__}: {exc}"[:120]}
        found: dict[str, list[str]] = {}
        for kind, pat in PATTERNS.items():
            for handle in pat.findall(html):
                h = handle.rstrip("/")
                if h and h not in (".html", "www"):
                    found.setdefault(kind, [])
                    if h not in found[kind]:
                        found[kind].append(h)
        # last segment of careers pages that redirect to a well-known board
        if "/jobs/" in url and "lever.co" in url:
            pass
        return name, found

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(probe, name, raw) for name, raw in career_links.items()]
        done = 0
        for fut in as_completed(futures):
            name, found = fut.result()
            done += 1
            if done % 15 == 0:
                print(f"  {done}/{len(career_links)} pages probed", flush=True)
            for kind, hs in found.items():
                if kind == "_error":
                    continue
                for h in hs:
                    bucket = handles.setdefault(kind, {})
                    bucket.setdefault(h, [])
                    if name not in bucket[h]:
                        bucket[h].append(name)

    OUT.write_text(json.dumps(handles, indent=2, ensure_ascii=False), encoding="utf-8")
    total = sum(len(bs) for k, bs in handles.items())
    print(f"saved {OUT} — {total} unique handles across {len(handles)} ATS families")
    for kind, bucket in sorted(handles.items()):
        print(f"  {kind:<16} {len(bucket)} handles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
