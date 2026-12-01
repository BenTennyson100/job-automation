#!/usr/bin/env python3
"""Expand ATS board discovery to every company in the remote directory.

For each company it probes a small set of likely careers URLs, stops at the
first page that yields an ATS board (Lever / Greenhouse / Ashby / Workable /
Recruitee / SmartRecruiters / Teamtailor / Personio / Workday), and merges the
handles into state/ats_handles.json (existing entries preserved).

The handles unlock each board's public postings API, which needs no login.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
DIRECTORY = ROOT / "state" / "directory_companies.json"
OUT = ROOT / "state" / "ats_handles.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

PATHS = ["/careers", "/careers/", "/jobs", "/about/careers", "/company/careers",
         "/careers/jobs", "/en/careers", "/join-us", "/work-with-us"]

PATTERNS = {
    "lever": re.compile(r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_-]{2,60})"),
    "greenhouse": re.compile(r"(?:boards|job-boards)\.(?:eu\.)?greenhouse\.io/([A-Za-z0-9_-]{2,60})"),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]{2,60})"),
    "workable": re.compile(r"apply\.workable\.com/([A-Za-z0-9_-]{2,60})"),
    "recruitee": re.compile(r"([A-Za-z0-9_-]{2,60})\.recruitee\.com"),
    "smartrecruiters": re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]{2,60})"),
    "teamtailor": re.compile(r"([A-Za-z0-9_-]{2,60})\.teamtailor\.com"),
    "personio": re.compile(r"([A-Za-z0-9_-]{2,60})\.jobs\.personio\.(?:de|com)"),
    "breezy": re.compile(r"([A-Za-z0-9_-]{2,60})\.breezy\.hr"),
    "jobvite": re.compile(r"jobs\.jobvite\.com/([A-Za-z0-9_-]{2,60})"),
}

SKIP_HANDLES = {"www", "boards", "job-boards", "api", "cdn", "assets", "app", "embed"}


def fetch(url: str, timeout: float = 9.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(400_000).decode("utf-8", "replace")
        return resp.geturl(), body


def handles_from(text: str, final_url: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    blob = final_url + "\n" + text
    for kind, pat in PATTERNS.items():
        for raw in pat.findall(blob):
            h = raw.strip("/").split("/")[0]
            if not h or h.lower() in SKIP_HANDLES or len(h) < 2:
                continue
            if h.lower().endswith((".html", ".js", ".css", ".png")):
                continue
            found.setdefault(kind, [])
            if h not in found[kind]:
                found[kind].append(h)
    return found


def probe(name: str, site: str):
    base = site if site.startswith("http") else "https://" + site
    root = "{0.scheme}://{0.netloc}".format(urlparse(base))
    tried = []
    for path in PATHS:
        url = urljoin(root + "/", path.lstrip("/"))
        if url in tried:
            continue
        tried.append(url)
        try:
            final, body = fetch(url)
        except Exception:  # noqa: BLE001 - dead sites are expected
            continue
        found = handles_from(body, final)
        if found:
            return name, found, final
    return name, {}, ""


def main() -> int:
    data = json.loads(DIRECTORY.read_text(encoding="utf-8"))
    companies: list[tuple[str, str]] = []
    for group in ("india", "worldwide"):
        for row in data.get(group, []):
            if len(row) >= 3:
                companies.append((str(row[1]).strip(), str(row[2]).strip()))

    existing = {}
    if OUT.exists():
        existing = json.loads(OUT.read_text(encoding="utf-8"))
    backup = OUT.with_suffix(".bak.json")
    if existing:
        backup.write_text(json.dumps(existing, indent=1, ensure_ascii=False), encoding="utf-8")

    merged: dict[str, dict[str, list[str]]] = {k: dict(v) for k, v in existing.items()}
    before = sum(len(v) for v in merged.values())

    print(f"probing {len(companies)} companies for ATS boards", flush=True)
    done = 0
    hits = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(probe, n, s) for n, s in companies]
        for fut in as_completed(futures):
            done += 1
            if done % 20 == 0:
                print(f"  {done}/{len(companies)} probed, {hits} boards so far", flush=True)
            try:
                name, found, final = fut.result()
            except Exception:  # noqa: BLE001
                continue
            if not found:
                continue
            hits += 1
            for kind, hs in found.items():
                bucket = merged.setdefault(kind, {})
                for h in hs:
                    bucket.setdefault(h, [])
                    if name not in bucket[h]:
                        bucket[h].append(name)

    OUT.write_text(json.dumps(merged, indent=1, ensure_ascii=False), encoding="utf-8")
    after = sum(len(v) for v in merged.values())
    print(f"\n{hits} companies resolved to a board; handles {before} -> {after}")
    for kind, bucket in sorted(merged.items()):
        print(f"  {kind:<16} {len(bucket)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
