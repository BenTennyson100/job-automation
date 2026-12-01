"""Search: collect candidate job cards, strictly bounded.

Live mode navigates Wellfound with the session profile; fixture mode loads an
HTML file. Both feed the same card extractor (extract.py).

Bounded by design (Phase-3 control 3):
- max_search_scrolls scroll rounds, each with a short settle wait
- collection stops as soon as we hold enough candidate cards
- navigation failures stop the run (1 retry max, set in settings)
"""
from __future__ import annotations

from pathlib import Path

from .extract import parse_card_html
from .screening import Listing

CARD_SELECTORS = [
    'div[data-test="JobSearchResult"]',
    'a[data-test="JobListing"]',
    "article.job-card",
    "div.job-card",
    'li[class*="job"]',
    'a[href*="/jobs/"]',
]


async def collect_live(page, search_urls: list[str], *, want: int, settings: dict, log) -> list[Listing]:
    """Scrape candidate cards from the configured search URLs.

    Depth comes from Wellfound's own pagination (?page=N works on /jobs URLs)
    plus bounded scroll rounds. Collection stops as soon as `want` unique
    cards are held.
    """
    max_scrolls = int(settings.get("max_search_scrolls", 16))
    max_pages = max(1, int(settings.get("max_search_pages", 1)))
    collected: dict[str, Listing] = {}

    for url in search_urls:
        for page_no in range(1, max_pages + 1):
            if "?" not in url:
                page_url = url if page_no == 1 else f"{url}?page={page_no}"
            else:
                page_url = url if page_no == 1 else f"{url}&page={page_no}"
            try:
                log(f"navigating search: {page_url}")
                await page.goto(page_url, wait_until="domcontentloaded", timeout=_ms(settings))
            except Exception as exc:
                log(f"search navigation failed for {page_url}: {type(exc).__name__}: {exc}")
                raise RuntimeError(f"search page failed to load: {page_url}") from exc

            for round_no in range(1, max_scrolls + 1):
                cards_blocking = await _cards_on_page(page)
                for html, base in cards_blocking:
                    listing = parse_card_html(html)
                    if listing and listing.url not in collected:
                        collected[listing.url] = listing
                log(f"page {page_no} scroll round {round_no}: {len(collected)} unique cards so far")
                if len(collected) >= want:
                    break
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(2500)
            if len(collected) >= want:
                break
        if len(collected) >= want:
            break

    return list(collected.values())


def collect_from_fixture(path: Path, want: int) -> list[Listing]:
    """Dry-run: read saved search HTML and extract cards identically."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    out: list[Listing] = []
    seen: set[str] = set()
    for block in _iter_blocks(raw):
        listing = parse_card_html(block)
        if listing and listing.url not in seen:
            seen.add(listing.url)
            out.append(listing)
        if len(out) >= want:
            break
    return out


def _iter_blocks(raw: str):
    """Split saved HTML into card-sized chunks around job links."""
    import re

    for match in re.finditer(r'<div[^>]*data-test="JobSearchResult"[^>]*>.*?</div>\s*</div>\s*</div>', raw, re.DOTALL):
        yield match.group(0)
    if not any(match is not None for match in []):
        pass
    # fallback: symptom-free second pass on anchors if the strict split found nothing
    if not re.search(r'data-test="JobSearchResult"', raw):
        for match in re.finditer(r"<a\b[^>]*href=\"/jobs/[^\"]*\"[^>]*>.*?</a>", raw, re.DOTALL):
            yield match.group(0)


async def _cards_on_page(page) -> list[tuple[str, str]]:
    """Collect one HTML block per job card, including the card container.

    Live Wellfound renders responsiveness badges and company info OUTSIDE the
    job-title anchor, so each anchor is expanded to the topmost ancestor that
    still contains only this card (fewer than two /jobs/ links). Only real
    listing links are taken: /jobs/<numeric-id>-slug, never nav items like
    /jobs/home or /jobs/messages.
    """
    base = "https://wellfound.com"
    try:
        anchors = await page.query_selector_all('a[href*="/jobs/"]')
    except Exception:
        anchors = []
    blocks: list[tuple[str, str]] = []
    seen: set[str] = set()
    for el in anchors:
        try:
            href = await el.get_attribute("href") or ""
            seg = href.split("?")[0].rsplit("/jobs/", 1)[-1].split("/")[0]
            if not seg or not seg[:1].isdigit() or href in seen:
                continue
            seen.add(href)
            html = await el.evaluate(
                """(el) => {
                    let card = el;
                    let up = el.parentElement;
                    while (up && !(up instanceof HTMLBodyElement)) {
                        const links = up.querySelectorAll ? up.querySelectorAll('a[href*="/jobs/"]').length : 1;
                        const textLen = ((up.innerText || '') + '').length;
                        if (links >= 2 || textLen > 4000) break;
                        card = up;
                        up = up.parentElement;
                    }
                    return card.outerHTML;
                }"""
            )
        except Exception:
            continue
        if html and ("</a" in html or "/jobs/" in html):
            blocks.append((html, base))
    if not blocks:
        # structural fallback: strict card selectors, at least they parse
        for selector in CARD_SELECTORS[:-1]:
            try:
                elements = await page.query_selector_all(selector)
            except Exception:
                continue
            for el in elements:
                try:
                    html = await el.evaluate("el => el.outerHTML")
                except Exception:
                    continue
                if "</a" in html or "/jobs/" in html:
                    blocks.append((html, base))
            if blocks:
                break
    return blocks


def _ms(settings: dict) -> int:
    return int(float(settings.get("page_timeout_seconds", 45)) * 1000)
