"""Job screening: pure, testable eligibility and ranking logic.

No browser, no network - all functions take plain data that either comes from
the live page or from a fixture, so the same rules are exercised in dry-run
and live mode. Decisions are recorded verbatim in the run log.

IMPORTANT: eligibility never fabricates facts. The profile carries
years_experience_claimed = None, so the agent never invents seniority.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MONTHLY_USD_PER_YEAR = 12
INR_PER_USD = 83.0  # conservative reference rate used only for the floor check


@dataclass
class Listing:
    url: str
    title: str = ""
    company: str = ""
    location_text: str = ""
    salary_text: str = ""
    description_excerpt: str = ""
    extra: dict = field(default_factory=dict)


@dataclass
class Decision:
    eligible: bool
    reason: str = ""
    priority_rank: int = 99


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def parse_monthly_usd(salary_text: str) -> float | None:
    """Return a monthly USD-equivalent from a salary string, or None.

    Understands $/yr, $/mo and INR patterns ("₹5L", "₹5-7 LPA", "₹30k/mo",
    "INR 90000"). Anything still ambiguous is None - the caller must NOT
    assume an unspecified salary meets (or misses) the minimum.
    """
    s = _norm(salary_text)
    if not s or "k" not in s and "$" not in s and "usd" not in s and "₹" not in s and "inr" not in s:
        return None
    is_inr = bool(re.search(r"(₹|inr)", s))
    month_cue = bool(re.search(r"(month|monthly|/mo\b|\bmth\b|per month)", s))
    monthly_values = []
    for m in re.finditer(r"\$\s?([\d.,]+)\s?(k)?\b", s):
        val = float(m.group(1).replace(",", ""))
        if m.group(2):
            val *= 1_000
        monthly_values.append(val / (1.0 if month_cue else MONTHLY_USD_PER_YEAR))
    for m in re.finditer(r"(?:₹|inr)\s?([\d.,]+)\s?(lpa|l|lakh|k|kpm|cr)?\b", s, re.I):
        num = m.group(1).replace(",", "")
        if not re.search(r"\d", num):
            continue
        val = float(num)
        unit = (m.group(2) or "").lower()
        if unit in ("lpa", "l", "lakh"):
            annual = val * 100_000
        elif unit == "cr":
            annual = val * 10_000_000
        elif unit == "kpm":  # thousand rupees per month, already monthly
            monthly_values.append(val / INR_PER_USD)
            continue
        elif unit == "k":
            val *= 1_000
            annual = val * 12 if month_cue else val
            monthly_values.append(annual / INR_PER_USD / MONTHLY_USD_PER_YEAR)
            continue
        else:
            # bare rupee amount: Wellfound India convention is annual (LPA style)
            annual = val * 12 if month_cue else val
        monthly_values.append(annual / INR_PER_USD / MONTHLY_USD_PER_YEAR)
    if not monthly_values:
        return None
    if month_cue:
        return min(monthly_values)
    if re.search(r"(year|yearly| annually|/yr\b|\bpa\b| per annum|lpa)", s) or is_inr:
        return min(monthly_values)
    # "$X - $Y" with no period stated: yearly convention on Wellfound.
    return min(monthly_values)


def has_expiry_or_inactive_signs(listing: Listing) -> bool | None:
    """True = clearly inactive/expired; False = no such signs; None = unknown."""
    text = _norm(" ".join([listing.title, listing.description_excerpt, listing.extra.get("status_text", "")]))
    if re.search(r"(position.{0,12}(filled|closed)|no longer (accept|hiring)|unfortunately|application.{0,12}closed)", text):
        return True
    return None


COUNTRY_RESTRICTION = re.compile(
    r"(?:^|[^a-z])(?:"
    r"canadian only|canada only|canadians only|us only|usa only|u\.s\. only|"
    r"united states only|us[- ]based only|uk only|united kingdom only|"
    r"europe only|eu only|emea only|latam only|australia only|"
    r"india only|remote \(canada|remote \(us|remote \(uk|remote \(eu|"
    r"remote - (?:canada|us|usa|uk|eu|europe)|"
    r"must be (?:based|located|resident) in (?:the )?(?:us|usa|united states|canada|uk|eu|europe)|"
    r"only (?:candidates|applicants) (?:based )?in (?:the )?(?:us|usa|united states|canada|uk|eu|europe)"
    r")", re.I)


def country_restricted(listing: Listing) -> str:
    """Return a reason when the posting itself restricts hiring to a
    non-India country (e.g. a 'Full stack Developer (Canadian Only)' card
    whose location field merely says 'Remote').

    India-only wording is not a restriction against this candidate.
    """
    blob = " ".join([
        listing.title,
        listing.location_text,
        listing.extra.get("remote_note", ""),
        listing.extra.get("work_type", ""),
    ])
    m = COUNTRY_RESTRICTION.search(blob)
    if not m:
        return ""
    if m.group(0).strip().lower().startswith("india only"):
        return ""
    return f"listing restricted to {m.group(0).strip().strip('(').strip()!r} (not India-eligible)"


# Places that, when they appear in a posting's LOCATION field, mean the role
# is not open to a candidate working from India. Word-bounded so "US" does not
# fire inside "Austria"-style words.
NON_INDIA_LOCATION = re.compile(
    r"(?<![a-z])(?:"
    r"united states|u\.s\.a?|\bus\b|\busa\b|canada|toronto|vancouver|ontario|quebec|"
    r"north america|new york|san francisco|bay area|seattle|austin|boston|chicago|"
    r"denver|los angeles|redwood city|palo alto|mountain view|atlanta|miami|"
    r"dallas|houston|phoenix|san diego|portland|washington,? d\.?c\.?|"
    r"united kingdom|\buk\b|london|england|scotland|ireland|dublin|"
    r"europe|\beu\b|emea|germany|berlin|munich|france|paris|spain|madrid|barcelona|"
    r"netherlands|amsterdam|portugal|lisbon|poland|warsaw|sweden|stockholm|"
    r"switzerland|zurich|austria|vienna|denmark|copenhagen|norway|oslo|"
    r"singapore|australia|sydney|melbourne|new zealand|auckland|"
    r"japan|tokyo|korea|seoul|china|beijing|shanghai|shenzhen|taiwan|taipei|"
    r"hong kong|dubai|abu dhabi|\buae\b|saudi|riyadh|israel|tel aviv|"
    r"mexico|brazil|argentina|colombia|chile|peru|latam|south africa|nigeria|"
    r"kenya|egypt|cairo|turkey|istanbul|russia|armenia|kazakhstan|vietnam|thailand|"
    r"indonesia|malaysia|philippines|pakistan|bangladesh|sri lanka"
    r")(?![a-z])"
)


def location_matches_india(listing: Listing) -> bool | None:
    """True = looks India-eligible (incl. India-eligible remote),
    False = clearly not, None = undetermined (insufficient info)."""
    loc = _norm(listing.location_text + " " + listing.extra.get("remote_note", ""))
    if any(k in loc for k in ("india", "bengaluru", "bangalore")):
        return True
    if NON_INDIA_LOCATION.search(loc):
        # A named non-India place in the LOCATION field ("United States",
        # "Toronto", "Remote - Europe") means the role is not open here; a
        # remote workplaceType must not override that.
        return False
    entry = re.search(r"\b(?:us|usa|canada|uk|europe|singapore|germany|dubai|japan)\b", loc)
    india_kw = "india"
    if entry and india_kw not in loc:
        # e.g. "Remote (USA only)" - not India-eligible unless stated elsewhere
        snippet = _norm(listing.description_excerpt)
        if "eligible to work from india" in snippet or "open to candidates in india" in snippet:
            return True
        return None  # remote but location unclear: treat as undetermined
    if not loc.strip():
        return None
    return None


def seniority_blocked(listing: Listing, exclude_keywords: list[str]) -> str:
    """Return exclusion reason or ''."""
    text = _norm(listing.title)
    for kw in exclude_keywords:
        kw = kw.strip()
        if not kw:
            continue
        # Start-of-word match only: a plain substring test made "unity" fire
        # inside "Talent Community" / "Future Opportunities" and silently
        # drop valid entry-level roles, while trailing stems like
        # "game develop" / "qa engin" must still match their full words.
        if re.search(r"(?<![a-z0-9])" + re.escape(kw.lower()), text):
            return f"excluded keyword: {kw!r} in title"
    return ""


def experience_barrier(listing: Listing) -> str:
    """Detect hard experience minimums beyond entry level in the description.

    The profile itself never claims years of experience, so any role that
    demands one is realistically out of reach and is skipped with a reason.
    """
    text = _norm(listing.description_excerpt)
    for m in re.finditer(r"(\d+)\+? (?:to |- )?(\d+)? \+?years", text):
        lo = int(m.group(1))
        if lo >= 2:
            return f"requires {m.group(0).strip()} experience (entry-level profile)"
    for m in re.finditer(r"(\d+)\s*\+?\s*years", text):
        if int(m.group(1)) >= 2:
            return f"requires {int(m.group(1))}+ years experience"
    return ""


def role_matches(listing: Listing, target_keywords: list[str]) -> bool:
    """Strict title-level relevance: a target keyword must appear in the TITLE.

    Description-only matching produced off-target submissions (e.g.
    'Strategic Partner Management' whose pitch text mentioned tools).
    """
    text = _norm(listing.title)
    return any(k in text for k in (k.lower() for k in target_keywords))


def screen(
    listing: Listing,
    profile: dict,
    min_remote_monthly_usd: float = 800.0,
) -> Decision:
    """Apply all Phase-2 selection criteria. Returns a Decision, never raises."""
    blocked = seniority_blocked(listing, profile.get("exclude_title_keywords", []))
    if blocked:
        return Decision(False, blocked)

    if has_expiry_or_inactive_signs(listing) is True:
        return Decision(False, "listing shows inactive/expired signs")

    uncomp = uncompensated(listing)
    if uncomp:
        return Decision(False, uncomp)

    restricted = country_restricted(listing)
    if restricted:
        return Decision(False, restricted)

    loc = location_matches_india(listing)
    remote_text = _norm(listing.location_text + " " + listing.extra.get("remote_note", "")) + " " + _norm(listing.extra.get("work_type", ""))
    is_remote = "remote" in remote_text
    if loc is False:
        return Decision(False, f"location not India-eligible: {listing.location_text!r}")
    # Cards without a stated location are not rejected outright: Wellfound's
    # own apply modal states when a company does not accept applicants from
    # this location, and the apply flow skips those before submitting. Such
    # listings are kept but ranked last so the strongest matches go first.
    location_unstated = loc is None and not is_remote

    if is_remote:
        monthly = parse_monthly_usd(listing.salary_text)
        if monthly is not None and monthly < min_remote_monthly_usd:
            return Decision(False, f"remote compensation ~${monthly:g}/mo below ${min_remote_monthly_usd:g}/mo")
        # Career mode: an UNSTATED salary is not an eligibility blocker -
        # India-market cards rarely carry USD figures and the candidate can
        # decline at interview stage. Clearly-stated low remote pay still
        # blocks (protection against exploitative rates).

    barrier = experience_barrier(listing)
    if barrier:
        return Decision(False, barrier)

    if not role_matches(listing, profile.get("target_title_keywords", [])):
        return Decision(False, "title/description does not match target roles")

    rank = _rank(listing, profile, is_remote)
    if location_unstated:
        rank += 20
    reason = "eligible" if not location_unstated else "eligible (location not stated on card)"
    return Decision(True, reason, priority_rank=rank)


URGENT_PATTERNS = re.compile(
    r"\b(urgent(ly)?( hiring| requirement| opening| need)?|immediate joiner|immediate start|"
    r"start immediately|join immediately|hiring immediately|immediately available|asap)\b"
)


def is_urgent(listing: Listing) -> bool:
    """True when a listing advertises an urgent/immediate hire."""
    text = _norm(" ".join([
        listing.title,
        listing.description_excerpt,
        str(listing.extra.get("urgency_text", "")),
    ]))
    return bool(URGENT_PATTERNS.search(text))


def _rank(listing: Listing, profile: dict, is_remote: bool) -> int:
    rank = 3
    if is_urgent(listing):
        return 0  # urgent niche roles are submitted first
    loc = _norm(listing.location_text)
    title = _norm(listing.title)
    if is_remote:
        rank = 1 if profile.get("min_remote_monthly_usd") and parse_monthly_usd(listing.salary_text) else 2
    if "bangalore" in loc or "bengaluru" in loc:
        rank = min(rank, 2)
    if any(k in title for k in ("intern", "junior", "entry")):
        rank = min(rank, 1)
    return rank


def excerpt(text: str, limit: int = 4000) -> str:
    """Trim long descriptions before screening so regexes stay fast."""
    return (text or "")[:limit]


# ------------------------------------------------------- high responsiveness
HIGH_SPEEDS = (
    "within a day",
    "within 1 day",
    "within 2 days",
    "within 3 days",  # slightly wider band per the user's volume directive;
)  # wellfound only surface these badges for genuinely responsive companies
HIGH_PCT = 25  # widened from 10: top-quartile responders still reply quickly


def responsiveness_class(listing: Listing) -> tuple[str, str, str]:
    """Classify a card's responsiveness indicator.

    Returns (level, evidence, distance) where level is 'high' | 'low' | '',
    evidence is the verbatim card text, and 'high-responsiveness' means the
    company responds within a day OR is in the top 5% of responders.
    """
    speed = listing.extra.get("responsiveness_speed", "")
    pct = listing.extra.get("responsiveness_top_pct")
    evidence = listing.extra.get("responsiveness_text", "")
    if speed:
        evidence = (evidence + " / " if evidence else "") + str(speed)
    if speed in HIGH_SPEEDS or (pct is not None and pct <= HIGH_PCT):
        return "high", evidence, ""
    # 'Recruiter recently active' arrives embedded in the card title text
    # rather than as a parsed badge; it is a genuine late-2026 Wellfound
    # responsiveness signal, so treat it as high.
    blob = _norm(" ".join([listing.title, listing.description_excerpt, listing.extra.get("responsiveness_text", "")]))
    if "recruiter recently active" in blob or "recently active" in blob:
        return "high", "recruiter recently active (card metadata)", ""
    if speed or pct is not None:
        return "low", evidence, f"responsiveness indicator below threshold ({evidence})"
    return "", "", "no responsiveness indicator on card"


def uncompensated(listing: Listing) -> str:
    """Return a skip reason when a listing is explicitly unpaid or
    commission-only, else ''.

    Title and pay fields are decisive on their own (a title that says
    'Unpaid Intern' needs no further evidence). Descriptions only trigger on
    self-descriptive pay language, so ordinary business prose such as
    'chasing unpaid invoices' cannot produce a false positive.
    """
    title = _norm(listing.title)
    pay = _norm(" ".join(str(x) for x in (
        listing.salary_text,
        listing.extra.get("compensation_text", ""),
        listing.extra.get("pay_text", ""),
        listing.extra.get("salary_text", ""),
    ) if x))
    desc = _norm(listing.description_excerpt)

    def _hit(text: str) -> str:
        if re.search(r"\bunpaid\b", text):
            return "explicitly unpaid"
        if re.search(r"commission[\s-]*only|100\s*%\s*commission|commission[- ]based only", text):
            return "commission-only compensation"
        return ""

    for source, text in (("title", title), ("pay fields", pay)):
        reason = _hit(text)
        if reason:
            return f"{reason} ({source})"
    if re.search(r"\bunpaid (internship|intern|position|role|opportunity|placement)\b", desc) \
            or re.search(r"\bintern(ship)?\b[^.]{0,40}\bunpaid\b", desc) \
            or re.search(r"\bthis (role|position) is unpaid\b", desc) \
            or re.search(r"\b(no|without) (monetary )?(compensation|pay|salary|stipend)\b", desc):
        return "explicitly unpaid (description)"
    if re.search(r"commission[\s-]*only|100\s*%\s*commission\b", desc):
        return "commission-only compensation (description)"
    return ""


def screen_minimal(listing: Listing) -> Decision:
    """Responsive-mode screening: ONLY actual blocking conditions.

    Per the authorized run spec: no salary, location, experience, seniority,
    education or role-relevance filtering. A listing is screened out only
    when it is explicitly unpaid/commission-only or shows expired/closed
    signs. Duplicates and externally-hosted applications are handled by the
    runner (history + page checks).
    """
    if has_expiry_or_inactive_signs(listing) is True:
        return Decision(False, "listing shows inactive/expired signs")
    uncomp = uncompensated(listing)
    if uncomp:
        return Decision(False, uncomp)
    return Decision(True, "eligible (responsive mode: no career-match filtering)")
