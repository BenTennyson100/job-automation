#!/usr/bin/env python3
"""Query public ATS posting APIs (Lever / Greenhouse / Ashby / Workable).

No login and no key: these are the boards' public endpoints. Filters each
posting to entry-level technology roles that plausibly accept candidates
working from India (remote or named Indian city).

Output: state/ats_matches.json
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "state" / "ats_matches.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"

EXCLUDE_TITLE = re.compile(
    r"\b(senior|\bsr\.?\b|lead|principal|staff|manager|director|head of|"
    r"engineer ii\b|iii|architect|experienced)\b", re.I)
INCLUDE_TITLE = re.compile(
    r"\b(intern|internship|junior|\bjr\.?\b|entry[- ]level|graduate|"
    r"trainee|fellow|early career)\b|"
    r"(software engineer|software developer|backend|back-end|frontend|front-end|"
    r"full.?stack|python|data analyst|data engineer|machine learning|\bai\b|"
    r"\bqa\b|tester|test engineer|developer support|technical support)", re.I)
LOCATION_OK = re.compile(r"(india|bengaluru|bangalore|remote|anywhere|global)", re.I)
LOCATION_BAD = re.compile(r"(new york|london|san francisco|\bny\b|\buk\b|united kingdom|taiwan|japan)", re.I)


def fetch_json(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 20.0):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, headers=headers, data=data, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def lever(handle: str) -> list:
    rows = fetch_json(f"https://api.lever.co/v0/postings/{handle}?mode=json")
    out = []
    for p in rows:
        out.append({
            "company": handle, "title": p.get("text", ""),
            "location": (p.get("categories") or {}).get("location", ""),
            "workplace": (p.get("categories") or {}).get("workplaceType", ""),
            "url": p.get("hostedUrl", ""), "apply_url": p.get("applyUrl", ""),
            "created": p.get("createdAt"), "source": "lever",
        })
    return out


def greenhouse(handle: str) -> list:
    rows = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{handle}/jobs").get("jobs", [])
    out = []
    for p in rows:
        out.append({
            "company": handle, "title": p.get("title", ""),
            "location": p.get("location", {}).get("name", ""),
            "workplace": "",
            "url": p.get("absolute_url", ""), "apply_url": p.get("absolute_url", ""),
            "created": p.get("updated_at"), "source": "greenhouse",
        })
    return out


def ashby(handle: str) -> list:
    data = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{handle}")
    out = []
    for p in (data.get("jobs") or []):
        out.append({
            "company": handle, "title": p.get("title", ""),
            "location": p.get("location", ""),
            "workplace": p.get("workplaceType", ""),
            "url": p.get("jobUrl", ""), "apply_url": p.get("applyUrl", ""),
            "created": p.get("publishedAt"), "source": "ashby",
        })
    return out


def workable(handle: str) -> list:
    rows = fetch_json(
        "https://apply.workable.com/api/v3/accounts/" + handle + "/jobs",
        method="POST",
        payload={"offset": 0, "limit": 50, "title": True, "location": True,
                  "department": True, "url": True},
    )
    out = []
    for p in rows.get("jobs", []):
        loc = p.get("location") or {}
        out.append({
            "company": handle, "title": p.get("title", ""),
            "location": loc.get("city", "") or loc.get("country", ""),
            "workplace": p.get("remote", "") and f"remote:{p.get('remote')}" or "",
            "url": f"https://apply.workable.com/{handle}/j/{p.get('shortlink', '')}/",
            "apply_url": f"https://apply.workable.com/{handle}/j/{p.get('shortlink', '')}",
            "created": p.get("published", ""), "source": "workable",
        })
    return out


def main() -> int:
    handles = json.loads((ROOT / "state" / "ats_handles.json").read_text(encoding="utf-8"))
    attempts = []
    for kind, bucket in handles.items():
        for handle, companies in bucket.items():
            if kind == "greenhouse":
                if handle == "embed":  # crawler artifact; script embeds point to real board
                    continue
            companies_label = companies[0] if companies else handle
            attempts.append((kind, handle, companies_label))

    results = []
    errors = []

    def run(kind: str, handle: str, company: str):
        fn = {"lever": lever, "greenhouse": greenhouse, "ashby": ashby, "workable": workable}.get(kind)
        try:
            postings = fn(handle)
            return "{}/{}".format(kind, handle), postings, None
        except Exception as exc:  # noqa: BLE001
            return "{}/{}".format(kind, handle), None, "{}: {}".format(type(exc).__name__, str(exc)[:150])

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(run, k, h, c) for k, h, c in attempts]
        for fut in as_completed(futures):
            key, postings, err = fut.result()
            if err:
                errors.append((key, err))
                print("ERR ", key, err[:100])
            else:
                print("OK  ", key, len(postings or []), "postings")
                results.extend(postings or [])

    matches = []
    for p in results:
        title, loc = p.get("title", ""), p.get("location", "") or ""
        blob = "{} {}".format(title, loc)
        if EXCLUDE_TITLE.search(title):
            continue
        if not INCLUDE_TITLE.search(title):
            continue
        if not LOCATION_OK.search(blob) or (loc and LOCATION_BAD.search(loc)):
            continue
        p["why_match"] = "entry-level tech + India/remote-eligible location"
        matches.append(p)

    matches.sort(key=lambda x: (x.get("company"), x.get("title")))
    OUT.write_text(json.dumps({"checked": len(results), "all_errors": errors, "matches": matches},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(results)} total postings scanned -> {len(matches)} fresher/India-eligible matches saved to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
