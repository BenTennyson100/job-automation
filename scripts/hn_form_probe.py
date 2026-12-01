#!/usr/bin/env python3
"""Probe HN 'Who is hiring' URL-only postings for server-side apply forms.

Reads state/hn_harvest.json, classifies each entry's URLs into known ATS
boards (Ashby, Greenhouse, Workable, Lever), resolves shortlinks, downloads
each apply page once (read-only GET), and reports which pages contain a
classic HTML <form method=... action=...> that can be filled/POSTed without
JavaScript. Writes state/hn_form_probe.json.

No submissions happen here. This is discovery only.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse, urljoin

import requests
from bs4 import BeautifulSoup

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

STATE = Path("state")
OUT = STATE / "hn_form_probe.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml"}
TIMEOUT = 25

resume_candidates = [
    Path(r"C:\Users\heise\Desktop\Resume\Ranjith_Singh_Resume_2026.pdf"),
    Path(r"C:\Users\heise\Desktop\wellfound.com.har"),  # never used
]
RESUME = resume_candidates[0]


def classify(u: str) -> str | None:
    h = urlparse(u).netloc.lower()
    if "grnh.se" in h:
        return "greenhouse-shortlink"
    if "greenhouse" in h:
        return "greenhouse"
    if "ashbyhq.com" in h or "jobs.eu.ashbyhq" in h:
        return "ashby"
    if "workable" in h or h == "wrkbl.ink" or "apply.workable" in h:
        return "workable"
    if "jobs.lever.co" in h:
        return "lever"
    return None


def resolve(url: str) -> str:
    try:
        r = requests.get(url, headers=UA, timeout=TIMEOUT, allow_redirects=True)
        if r.url != url:
            return r.url
    except Exception:
        pass
    return url


def looks_formy(html: str) -> dict:
    """Return what a classic form POST would need, if the page embeds one."""
    soup = BeautifulSoup(html, "html.parser")
    out = {"form_action": None, "fields": [], "file_input": False, "text": len(soup.get_text())}
    forms = soup.find_all("form")
    for f in forms:
        method = (f.get("method") or "").lower()
        action = f.get("action")
        inputs = f.find_all(["input", "textarea", "file", "select"])
        names = []
        file_field = False
        for i in inputs:
            nm = i.get("name")
            if not nm:
                continue
            t = (i.get("type") or "").lower()
            if i.name == "input" and t == "file":
                file_field = True
                names.append(nm)
            else:
                names.append(nm)
        if action and names:
            out["form_action"] = urljoin(f.get("base", ""), action) if f.get("base") else action
            out["fields"] = names[:40]
            out["file_input"] = out["file_input"] or file_field
            break
    # Some boards render forms without <form method=POST> (Ashby iframe)
    if not out["form_action"]:
        marker = re.search(r"ashbyjobs\.postapplication|postApplication|job-boards\.greenhouse", html)
        if marker:
            out["fields"] = ["__js_only__"]
    return out


def probe(entry: dict, url: str, kind: str) -> dict:
    rec = {"url": url, "kind": kind, "ok": False, "post_url": None, "fields": [], "file_input": False, "note": ""}
    try:
        if kind == "greenhouse-shortlink":
            url = resolve(url)
            rec["url"] = url
            kind = "greenhouse"
            rec["kind"] = kind
            # normalize: keep the /jobs/{id} page, not query fragment
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        ctype = r.headers.get("content-type", "")
        if "html" not in ctype:
            rec["note"] = f"non-html {ctype}"
            return rec
        html = r.text
        rec["ok"] = True
        info = looks_formy(html)
        rec["post_url"] = info["form_action"]
        rec["fields"] = info["fields"]
        rec["file_input"] = info["file_input"]
        # extract title for later matching
        t = re.search(r"<title>([^<]{8,140})", html)
        rec["title"] = t.group(1).strip() if t else ""
    except Exception as exc:
        rec["note"] = f"error: {exc}"
    return rec


def main() -> None:
    entries = json.load(open(STATE / "hn_harvest.json", encoding="utf-8"))["entries"]
    probe_results = []
    for e in entries:
        if e.get("emails"):  # already email-applied or skipped; not this channel
            continue
        for u in e.get("urls", []):
            k = classify(u)
            if not k:
                continue
            rec = probe(e, u, k)
            rec["company"] = e.get("company") or ""
            rec["excerpt"] = (e.get("excerpt") or "")[:260]
            probe_results.append(rec)
    OUT.write_text(json.dumps(probe_results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"probed": len(probe_results),
                      "with_form": sum(1 for r in probe_results if r["post_url"]),
                      "with_file_input": sum(1 for r in probe_results if r["file_input"])}, indent=2))


if __name__ == "__main__":
    main()
