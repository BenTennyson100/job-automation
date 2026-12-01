"""Shared extraction: HTML card text -> Listing objects.

The SAME parser runs in live mode (Playwright feeds us each card's
outer_html) and in dry-run mode (fixtures provide the HTML). One code path
keeps dry-run results representative of live behaviour.
"""
from __future__ import annotations

import re

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .screening import Listing

VALID_JOB_HREF = "/jobs/"


def parse_card_html(html: str, base_url: str = "https://wellfound.com") -> Listing | None:
    """Parse one search-result card.

    Returns None when the block clearly is not a job card (no job link).
    """
    soup = BeautifulSoup(html, "html.parser")
    anchor = None
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if VALID_JOB_HREF in href and not any(x in href for x in ("?", "signup", "login")):
            anchor = a
            break
    if anchor is None:
        return None
    url = urljoin(base_url, anchor["href"])
    title = _clean_title(anchor.get_text(" ", strip=True))
    if not title:
        return None
    text = soup.get_text(" ", strip=True)
    company = _company_guess(soup, anchor, text)
    location_text = _grep_meta(text, ("location", "remote", "india", "bangalore", "bengaluru")) or _after_header(text, "Location")
    salary_text = _salary_guess(text)
    excerpt_text = text[:1500]
    return Listing(
        url=url,
        title=title,
        company=company,
        location_text=location_text,
        salary_text=salary_text,
        description_excerpt=excerpt_text,
        extra=_card_indicators(text),
    )


def _card_indicators(text: str) -> dict:
    """Per-card merchantability indicators: responsiveness + apply channel.

    Wellfound shows company responsiveness on each card ('Top X% of
    responders', 'Responds within ...') and whether applying happens on
    Wellfound ('Apply on Wellfound'). These are evidence used verbatim.
    """
    import re

    low = text.lower()
    extra: dict = {}
    m = re.search(r"top\s*(\d+)\s*%\s*of\s*responders", low)
    if m:
        extra["responsiveness_top_pct"] = int(m.group(1))
        extra["responsiveness_text"] = f"Top {m.group(1)}% of responders"
    m = re.search(r"responds?\s+within\s+(a day|a few days|\d+ days?|\d+ weeks?)", low)
    if m:
        extra["responsiveness_speed"] = "within " + m.group(1)
    extra["recruiter_active"] = "recruiter recently active" in low
    extra["apply_on_wellfound"] = "apply on wellfound" in low
    extra["apply_channel_text"] = "apply on company's website" if "company's website" in low and "apply on wellfound" not in low else ""
    return extra


_TITLE_CUT_MARKERS = (
    " recruiter", " posted ", " icn_", " hot Glassdoor", " hours ago", " days ago",
    " remote", " in office", " in-office", " hybrid", " onsite", " on-site",
    " •", "$", "\u20b9", "\u00a3", "\u20ac", "send us your resume", "onlyindia",
)


def _clean_title(raw: str) -> str:
    """Strip Wellfound card metadata that gets glued onto the anchor text."""
    t = (raw or "").strip()
    low = t.lower()
    cuts = [low.find(m) for m in _TITLE_CUT_MARKERS if low.find(m) > 0]
    if cuts:
        t = t[: min(cuts)]
    return t.strip(" ,-.\u2022-–") or (raw or "").strip()


def _company_guess(soup, anchor, text: str) -> str:
    for cls in ("company-name", "startup-name", "org-name"):
        el = soup.find(class_=lambda c: c and cls in str(c))
        if el:
            return el.get_text(" ", strip=True)
    heading = anchor.find_previous(re.compile(r"^h[1-4]$"))
    if heading is not None:
        return heading.get_text(" ", strip=True)
    return ""


def _salary_guess(text: str) -> str:
    import re

    m = re.search(r"(\$\s?[\d.,]+\s?k?(?:\s?[-–to]+\s?\$?\s?[\d.,]+\s?k?)?)", text)
    if not m:
        return ""
    frag = m.group(1)
    tail = text[m.start():m.start() + 60]
    for tag in ("month", "monthly", "/mo", "year", "annually", "per year", "/yr", "pa"):
        if tag in tail.lower():
            return frag + " " + tail[tail.lower().index(tag):tail.lower().index(tag) + len(tag)]
    return frag


def _after_header(text: str, header: str) -> str:
    import re

    m = re.search(re.escape(header) + r"\s*[:\-]?\s*([^\n\r|$#]{0,80})", text, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _grep_meta(text: str, needles: tuple[str, ...]) -> str:
    low = text.lower()
    for n in needles:
        if n in low:
            idx = low.index(n)
            return text[max(0, idx - 30):idx + 60].strip()
    return ""
