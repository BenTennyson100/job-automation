#!/usr/bin/env python3
"""Resolve each screened feed listing to the employer's real application URL.

Feed pages (himalayas / jobicy / remotive / remoteok) are aggregator wrappers;
the employer's ATS form or email address is what an application must go to.
This fetches each listing page and extracts outbound apply targets, classifying
them so the Playwright appliers (ashby / greenhouse) can take the ones they can
actually submit.

Output: state/feed_apply_targets.json
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
MATCHES = STATE / "feed_matches.json"
JOBS = STATE / "feed_jobs.json"
OUT = STATE / "feed_apply_targets.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

ATS_PATTERNS = [
    ("ashby", re.compile(r"https://jobs\.ashbyhq\.com/[A-Za-z0-9_.-]+/[0-9a-f-]{36}")),
    ("greenhouse", re.compile(r"https://(?:job-boards|boards)\.greenhouse\.io/[A-Za-z0-9_-]+/jobs/\d+")),
    ("lever", re.compile(r"https://jobs\.(?:eu\.)?lever\.co/[A-Za-z0-9_-]+/[0-9a-f-]{36}")),
    ("workable", re.compile(r"https://apply\.workable\.com/[A-Za-z0-9_-]+/j/[A-Za-z0-9]+/")),
    ("recruitee", re.compile(r"https://[A-Za-z0-9_-]+\.recruitee\.com/o/[A-Za-z0-9_-]+")),
    ("teamtailor", re.compile(r"https://[A-Za-z0-9_-]+\.teamtailor\.com/jobs/\d+")),
    ("smartrecruiters", re.compile(r"https://(?:careers|jobs)\.smartrecruiters\.com/[A-Za-z0-9_-]+/\d+")),
]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def fetch(url: str, timeout: float = 25.0) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.geturl(), resp.read(600_000).decode("utf-8", "replace")


def main() -> int:
    matches = json.loads(MATCHES.read_text(encoding="utf-8"))["matches"]
    all_jobs = {j["url"]: j for j in json.loads(JOBS.read_text(encoding="utf-8"))}

    targets = []
    for m in matches:
        entry = dict(m)
        kind, target = "unknown", ""
        # Himalayas publishes the employer link directly in its API payload.
        raw = all_jobs.get(m["url"], {})
        direct = raw.get("application_link") or ""
        final, html = "", ""
        try:
            final, html = fetch(m["url"])
        except Exception as exc:  # noqa: BLE001
            entry["fetch_error"] = f"{type(exc).__name__}: {exc}"[:160]

        blob = " ".join([direct, final, html])
        for name, pat in ATS_PATTERNS:
            hit = pat.search(blob)
            if hit:
                kind, target = name, hit.group(0)
                break
        if kind == "unknown":
            mailto = re.search(r"mailto:([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})", html)
            if mailto:
                kind, target = "email", mailto.group(1)
            else:
                emails = [e for e in EMAIL_RE.findall(html)
                          if not any(bad in e.lower() for bad in ("example.", "sentry", "domain.com", "@2x"))]
                if emails:
                    kind, target = "email-unverified", emails[0]
                elif "typeform.com" in html:
                    tf = re.search(r"https://[A-Za-z0-9._-]*typeform\.com/to/[A-Za-z0-9]+", html)
                    kind, target = "typeform", (tf.group(0) if tf else "")
                elif "docs.google.com/forms" in html:
                    gf = re.search(r"https://docs\.google\.com/forms/d/[A-Za-z0-9_-]+", html)
                    kind, target = "google-form", (gf.group(0) if gf else "")

        entry.update({"apply_kind": kind, "apply_target": target, "landing_url": m["url"]})
        targets.append(entry)
        print(f"{kind:<16} {m['company'][:22]:<22} {m['title'][:44]:<44} {target[:70]}")

    OUT.write_text(json.dumps(targets, indent=2, ensure_ascii=False), encoding="utf-8")
    counts: dict[str, int] = {}
    for t in targets:
        counts[t["apply_kind"]] = counts.get(t["apply_kind"], 0) + 1
    print("\n" + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
