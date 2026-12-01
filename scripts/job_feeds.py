#!/usr/bin/env python3
"""Harvest public remote job feeds and keep only entry-level roles a
Bangalore-based fresher can actually apply to.

Feeds (all public, no login, no key):
  remotive, jobicy, arbeitnow, remoteok, himalayas

Each feed is normalised to one record shape. Location filtering prefers the
feed's own structured "where can this candidate live" field, so "USA Only"
roles are dropped instead of being mistaken for "Remote".

Output: state/feed_jobs.json  (all normalised records)
        state/feed_matches.json (screened, per-feed counts)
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
STATE = ROOT / "state"
ALL_OUT = STATE / "feed_jobs.json"
MATCH_OUT = STATE / "feed_matches.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

EXCLUDE = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|manager|director|head of|vp|"
    r"architect|engineer (ii|iii|iv)|scientist ii|distinguished|"
    r"sales|account executive|recruiter|marketing manager|"
    r"5\+ years|6\+ years|7\+ years|8\+ years)\b", re.I)
INCLUDE = re.compile(
    r"\b(intern|internship|junior|jr\.?|entry[- ]level|graduate|trainee|"
    r"fresher|associate|apprentice|founding|"
    r"software engineer|software developer|backend|back-end|frontend|"
    r"front-end|full.?stack|python|django|flask|fastapi|node|react|"
    r"data analyst|data engineer|machine learning|ml engineer|ai engineer|"
    r"llm|nlp|qa engineer|test engineer|sdet|devops|cloud engineer|"
    r"web developer|api developer)\b", re.I)

# Where the candidate can legally work: India, or a genuinely global role.
# A named non-India place ("Berlin remote", "London") means remote *within*
# that country, so it is rejected unless the feed also says worldwide/anywhere.
INDIA = re.compile(
    r"(india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|noida|gurgaon)", re.I)
GLOBAL = re.compile(
    r"(worldwide|anywhere in the world|anywhere|global(ly)?|international|"
    r"\bapac\b|asia[- ]pacific|\basia\b|multiple countries)", re.I)
OTHER_COUNTRY = re.compile(
    r"(united states|\busa?\b|\bu\.s\.|america|canada|united kingdom|\buk\b|"
    r"england|london|europe|\beu\b|emea|germany|berlin|munich|zurich|switzerland|"
    r"netherlands|de meern|utrecht|france|paris|poland|spain|portugal|ireland|"
    r"australia|latam|brazil|mexico|argentina|philippines|singapore|japan|korea|"
    r"toronto|ontario|new york|california|texas|seattle|boston|chicago)", re.I)
NON_TECH = re.compile(
    r"(mechanical|electrical|civil|electronics|hardware|finance|accounting|"
    r"sales|marketing|recruit|customer success|market analyst|operations expert|"
    r"architekt|werkstudent|karrierestart|copywrit|designer)\b", re.I)


def loc_ok(location: str, desc: str) -> bool:
    loc = (location or "").strip()
    if loc:
        if INDIA.search(loc):
            return True
        if GLOBAL.search(loc) and not OTHER_COUNTRY.search(loc):
            return True
        return False
    # No structured location: only accept when the text itself is global.
    blob = desc or ""
    return bool(INDIA.search(blob) or GLOBAL.search(blob)) and not OTHER_COUNTRY.search(blob)


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=35) as resp:
        return resp.read()


def rec(source, company, title, location, url, published, tags=None, desc=""):
    return {
        "source": source,
        "company": (company or "").strip(),
        "title": (title or "").strip(),
        "location": (location or "").strip(),
        "url": (url or "").strip(),
        "published": published or "",
        "tags": tags or [],
        "desc_snippet": re.sub(r"<[^>]+>", " ", desc or "")[:400].strip(),
    }


def remotive() -> list[dict]:
    data = json.loads(get("https://remotive.com/api/remote-jobs?limit=200"))
    out = []
    for j in data.get("jobs", []):
        out.append(rec("remotive", j.get("company_name"), j.get("title"),
                       j.get("candidate_required_location"), j.get("url"),
                       j.get("publication_date"), j.get("tags"), j.get("description")))
    return out


def jobicy() -> list[dict]:
    out = []
    for geo in ("", "&geo=apac", "&geo=anywhere"):
        try:
            data = json.loads(get("https://jobicy.com/api/v2/remote-jobs?count=50" + geo))
        except Exception:  # noqa: BLE001 - unsupported geo values return 400
            continue
        for j in data.get("jobs", []):
            out.append(rec("jobicy", j.get("companyName"), j.get("jobTitle"),
                           j.get("jobGeo"), j.get("url"), j.get("pubDate"),
                           j.get("jobIndustry"), j.get("jobExcerpt")))
    return out


def arbeitnow() -> list[dict]:
    out = []
    for page in (1, 2, 3):
        data = json.loads(get(f"https://www.arbeitnow.com/api/job-board-api?page={page}"))
        for j in data.get("data", []):
            loc = j.get("location", "")
            if j.get("remote"):
                loc = (loc + " remote").strip()
            out.append(rec("arbeitnow", j.get("company_name"), j.get("title"),
                           loc, j.get("url"), j.get("created_at"),
                           j.get("tags"), j.get("description")))
    return out


def remoteok() -> list[dict]:
    data = json.loads(get("https://remoteok.com/api"))
    out = []
    for j in data:
        if not isinstance(j, dict) or "position" not in j:
            continue
        out.append(rec("remoteok", j.get("company"), j.get("position"),
                       j.get("location"), j.get("url"), j.get("date"),
                       j.get("tags"), j.get("description")))
    return out


def himalayas() -> list[dict]:
    out, cursor = [], ""
    for _ in range(4):
        url = "https://himalayas.app/jobs/api?limit=100" + (f"&cursor={cursor}" if cursor else "")
        data = json.loads(get(url))
        jobs = data.get("jobs", [])
        if not jobs:
            break
        for j in jobs:
            restrictions = j.get("locationRestrictions") or []
            loc = ", ".join(restrictions) if isinstance(restrictions, list) else str(restrictions)
            out.append(rec("himalayas", j.get("companyName"), j.get("title"), loc,
                           j.get("applicationLink") or j.get("guid"),
                           j.get("pubDate"), j.get("categories"), j.get("excerpt")))
        cursor = data.get("nextCursor") or ""
        if not cursor:
            break
    return out


FEEDS = {"remotive": remotive, "jobicy": jobicy, "arbeitnow": arbeitnow,
         "remoteok": remoteok, "himalayas": himalayas}


def screen(jobs: list[dict]) -> list[dict]:
    kept, seen = [], set()
    for j in jobs:
        url = j["url"]
        if not url or url in seen:
            continue
        title = j["title"]
        if not title or EXCLUDE.search(title) or not INCLUDE.search(title):
            continue
        if NON_TECH.search(title):
            continue
        if not loc_ok(j["location"], j["desc_snippet"]):
            continue
        seen.add(url)
        kept.append(j)
    return kept


def main() -> int:
    jobs, errors = [], []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(fn): name for name, fn in FEEDS.items()}
        for fut in as_completed(futures):
            name = futures[fut]
            try:
                rows = fut.result()
                jobs.extend(rows)
                print(f"OK  {name:<10} {len(rows)} postings")
            except Exception as exc:  # noqa: BLE001
                errors.append([name, f"{type(exc).__name__}: {exc}"[:160]])
                print(f"ERR {name:<10} {exc}")

    ALL_OUT.write_text(json.dumps(jobs, indent=1, ensure_ascii=False), encoding="utf-8")
    matches = screen(jobs)
    per_source: dict[str, int] = {}
    for m in matches:
        per_source[m["source"]] = per_source.get(m["source"], 0) + 1
    matches.sort(key=lambda x: (x["source"], x["company"]))
    MATCH_OUT.write_text(json.dumps({"fetched": len(jobs), "errors": errors,
                                     "per_source": per_source, "matches": matches},
                                    indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(jobs)} fetched -> {len(matches)} India-eligible entry-level matches")
    for k, v in sorted(per_source.items()):
        print(f"  {k:<10} {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
