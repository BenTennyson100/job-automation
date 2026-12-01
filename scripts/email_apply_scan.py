#!/usr/bin/env python3
"""Find job postings whose own description publishes an application email.

The point: an email to the address the company itself printed in the posting
IS the application channel, not cold outreach. Sources (all public, no login):

  * HN "Ask HN: Who is hiring?" comments (state/hn_harvest.json)
  * Lever, Ashby and Greenhouse board postings WITH their full descriptions

Every candidate keeps the email, the posting URL and a snippet of the text that
contains the address, so the claim "this role accepts email applications" is
verifiable.

Output: state/email_apply_candidates.json
        state/email_apply_candidates.csv
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

STATE = ROOT / "state"
HN_FILE = STATE / "hn_harvest.json"
OUT_JSON = STATE / "email_apply_candidates.json"
OUT_CSV = STATE / "email_apply_candidates.csv"

from india_boards import BOARDS, AI_BOARDS  # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

EMAIL_RE = re.compile(r"(?<![\w.+-])([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})(?![\w-])")
TAG_RE = re.compile(r"<[^>]+>")

BAD_LOCAL = {
    "noreply", "no-reply", "donotreply", "do-not-reply", "privacy", "legal",
    "support", "press", "abuse", "security", "unsubscribe", "billing",
    "webmaster", "postmaster", "dmca", "spam",
}
BAD_DOMAIN = ("example.com", "example.org", "sentry.io", "sentry-next.wixpress.com",
              "wixpress.com", "google.com", "gmail.com.png", "yourcompany.com",
              "company.com", "email.com", "domain.com", "acme.com", "test.com")

GOOD_LOCAL = ("career", "careers", "job", "jobs", "hiring", "hire", "hr", "talent",
              "recruit", "recruiting", "people", "apply", "work", "resume", "cv",
              "hello", "contact", "team", "founder", "info", "admin", "office")

TITLE_OK = re.compile(
    r"\b(intern|internship|junior|jr\.?|entry[- ]level|graduate|new grad|fresher|"
    r"trainee|associate|apprentice|founding|"
    r"software engineer|software developer|swe|sde|python developer|"
    r"backend|back-end|full.?stack|full stack|frontend|front-end|"
    r"ai engineer|ml engineer|machine learning|ai/ml|data analyst|data engineer|"
    r"data scientist|data science|llm|nlp|agentic|genai|gen ai|generative ai|"
    r"automation engineer|devops|platform engineer|api developer|web developer|"
    r"qa engineer|test engineer|chatbot|mlops|computer vision)\b", re.I)

TITLE_BAD = re.compile(
    r"\b(senior|sr\.?\b|staff|principal|lead|manager|director|head of|vp|"
    r"vice president|architect|distinguished|sales|account executive|"
    r"recruiter|counsel|paralegal|marketing|designer|product manager|"
    r"customer support|success manager|solutions engineer|"
    r"\b(ii|iii|iv)\b|sde ?2|sde ?3)\b", re.I)

LOC_BAD = re.compile(
    r"(us[- ]only|usa[- ]only|united states only|canada[- ]only|uk[- ]only|"
    r"eu[- ]only|europe[- ]only|onsite only|on-site only|in[- ]office only|"
    r"must (?:be|live|reside) in (?:the )?(?:us|usa|united states|canada|uk|"
    r"europe|germany|australia)|"
    r"\b(usa|u\.s\.|united states|new york|san francisco|bay area|seattle|austin|"
    r"boston|los angeles|toronto|london|berlin|paris|amsterdam|dublin|"
    r"singapore|sydney|tokyo|dubai)\b)", re.I)
LOC_OK = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|noida|gurgaon|"
    r"gurugram|delhi|kolkata|ahmedabad|jaipur|indore|kochi|trivandrum|remote|"
    r"worldwide|anywhere|global|apac|asia|anywhere in the world)\b", re.I)
INDIA = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|noida|gurgaon|"
    r"gurugram|delhi|kolkata|ahmedabad|jaipur|indore|kochi|trivandrum)\b", re.I)


def get_json(url: str, timeout: float = 25.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def plain(markup: str) -> str:
    txt = TAG_RE.sub(" ", html.unescape(markup or ""))
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"[ \t\u00a0]+", " ", txt).strip()


def clean_emails(text: str) -> list[str]:
    out: list[str] = []
    for raw in EMAIL_RE.findall(text or ""):
        email = raw.strip(".").lower()
        if email.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")):
            continue
        local, _, dom = email.partition("@")
        if not dom or "." not in dom:
            continue
        if any(b in dom for b in BAD_DOMAIN):
            continue
        if local in BAD_LOCAL or local.startswith(("noreply", "no-reply", "donotreply")):
            continue
        if len(local) > 40:
            continue
        if email not in out:
            out.append(email)
    return out


def rank_email(email: str) -> int:
    local = email.split("@")[0]
    if any(g in local for g in GOOD_LOCAL):
        return 0
    if "." in local or local.isdigit():
        return 2
    return 1


def snippet_around(text: str, email: str, width: int = 220) -> str:
    i = text.lower().find(email.lower())
    if i < 0:
        return text[:width]
    a = max(0, i - width // 2)
    return re.sub(r"\s+", " ", text[a:i + width // 2]).strip()


def is_relevant(title: str, location: str, body: str) -> tuple[bool, str]:
    if TITLE_BAD.search(title or ""):
        return False, "senior/non-technical title"
    if not TITLE_OK.search(title or ""):
        return False, "title not in target set"
    loc = location or ""
    if LOC_BAD.search(loc) and not INDIA.search(loc) and "remote" not in loc.lower():
        return False, "location outside India"
    if loc and not LOC_OK.search(loc) and not INDIA.search(body[:1500]):
        return False, "no India/remote signal"
    if re.search(r"\b(5\+|6\+|7\+|8\+|10\+)\s*years", body[:4000], re.I):
        return False, "asks 5+ years"
    return True, ""


def from_hn() -> list[dict]:
    if not HN_FILE.exists():
        return []
    data = json.loads(HN_FILE.read_text(encoding="utf-8"))
    found = []
    for e in data.get("entries", []):
        text = e.get("excerpt") or ""
        emails = [x for x in (e.get("emails") or []) if clean_emails(x)]
        if not emails:
            continue
        # first line of an HN hiring comment is "Company | Role | Location | ..."
        head = text.splitlines()[0] if text else ""
        parts = [p.strip() for p in head.split("|")]
        company = e.get("company") or (parts[0] if parts else "")
        title = " / ".join(parts[1:2]) if len(parts) > 1 else head
        location = " | ".join(parts[2:4]) if len(parts) > 2 else ""
        ok, why = is_relevant(parts[1] if len(parts) > 1 else head, location, text)
        if not ok:
            continue
        emails.sort(key=rank_email)
        found.append({
            "source": "hn_whoishiring",
            "company": company,
            "title": title.strip("* "),
            "location": location.strip("* "),
            "email": emails[0],
            "all_emails": emails,
            "url": (e.get("urls") or [""])[0],
            "proof": snippet_around(text, emails[0]),
            "india": bool(INDIA.search(text)),
        })
    return found


def from_lever(handle: str, label: str) -> list[dict]:
    rows = []
    try:
        posts = get_json(f"https://api.lever.co/v0/postings/{handle}?mode=json")
    except Exception:
        return rows
    for p in posts or []:
        title = p.get("text") or ""
        cats = p.get("categories") or {}
        location = cats.get("location") or ""
        body = plain(p.get("description") or "") + "\n" + plain(p.get("additional") or "")
        for lst in p.get("lists") or []:
            body += "\n" + plain(lst.get("text") or "") + "\n" + plain(lst.get("content") or "")
        ok, _ = is_relevant(title, location, body)
        if not ok:
            continue
        emails = clean_emails(body)
        if not emails:
            continue
        emails.sort(key=rank_email)
        rows.append({
            "source": f"lever:{handle}", "company": label, "title": title,
            "location": location, "email": emails[0], "all_emails": emails,
            "url": p.get("hostedUrl") or "", "proof": snippet_around(body, emails[0]),
            "india": bool(INDIA.search(location) or INDIA.search(body[:1500])),
        })
    return rows


def from_ashby(handle: str, label: str) -> list[dict]:
    rows = []
    try:
        data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{handle}"
                        "?includeCompensation=true")
    except Exception:
        return rows
    for p in data.get("jobs") or []:
        title = p.get("title") or ""
        location = p.get("location") or ""
        if p.get("isRemote") and "remote" not in location.lower():
            location = (location + " / Remote").strip(" /")
        body = plain(p.get("descriptionHtml") or "") + "\n" + plain(p.get("descriptionPlain") or "")
        ok, _ = is_relevant(title, location, body)
        if not ok:
            continue
        emails = clean_emails(body)
        if not emails:
            continue
        emails.sort(key=rank_email)
        rows.append({
            "source": f"ashby:{handle}", "company": label, "title": title,
            "location": location, "email": emails[0], "all_emails": emails,
            "url": p.get("jobUrl") or p.get("applyUrl") or "",
            "proof": snippet_around(body, emails[0]),
            "india": bool(INDIA.search(location) or INDIA.search(body[:1500])),
        })
    return rows


def from_greenhouse(handle: str, label: str) -> list[dict]:
    rows = []
    try:
        data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{handle}/jobs?content=true")
    except Exception:
        return rows
    for p in data.get("jobs") or []:
        title = p.get("title") or ""
        location = ((p.get("location") or {}).get("name") or "")
        body = plain(p.get("content") or "")
        ok, _ = is_relevant(title, location, body)
        if not ok:
            continue
        emails = clean_emails(body)
        if not emails:
            continue
        emails.sort(key=rank_email)
        rows.append({
            "source": f"greenhouse:{handle}", "company": label, "title": title,
            "location": location, "email": emails[0], "all_emails": emails,
            "url": p.get("absolute_url") or "",
            "proof": snippet_around(body, emails[0]),
            "india": bool(INDIA.search(location) or INDIA.search(body[:1500])),
        })
    return rows


def main() -> int:
    boards = dict(BOARDS)
    boards.update({f"ai_{k}": v for k, v in AI_BOARDS.items()})
    rows = from_hn()
    print(f"HN: {len(rows)} email-apply candidates")

    tasks = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for handle, (label, kind) in boards.items():
            real = handle[3:] if handle.startswith("ai_") else handle
            fn = {"lever": from_lever, "ashby": from_ashby,
                  "greenhouse": from_greenhouse}.get(kind)
            if fn:
                tasks.append(ex.submit(fn, real, label))
        for fut in as_completed(tasks):
            try:
                rows.extend(fut.result())
            except Exception as exc:  # noqa: BLE001
                print("  board failed:", exc)
    print(f"total raw candidates: {len(rows)}")

    # one row per (company, email); keep the most entry-level looking title
    best: dict[tuple[str, str], dict] = {}
    for r in rows:
        key = ((r["company"] or r["source"]).lower().strip(), r["email"])
        cur = best.get(key)
        score = (1 if r["india"] else 0,
                 1 if re.search(r"intern|junior|entry|graduate|fresher", r["title"], re.I) else 0)
        if cur is None or score > cur["_score"]:
            r["_score"] = score
            best[key] = r
    out = sorted(best.values(),
                 key=lambda r: (-r["_score"][0], -r["_score"][1], r["company"].lower()))
    for r in out:
        r.pop("_score", None)

    OUT_JSON.write_text(json.dumps({"count": len(out), "candidates": out},
                                   indent=2, ensure_ascii=False), encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["company", "title", "location", "email", "india", "source", "url", "proof"])
        for r in out:
            w.writerow([r["company"], r["title"], r["location"], r["email"],
                        r["india"], r["source"], r["url"], r["proof"]])
    print(f"{len(out)} unique company+email candidates -> {OUT_JSON}")
    print(f"India-flagged: {sum(1 for r in out if r['india'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
