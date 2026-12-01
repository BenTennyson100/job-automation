"""Phase-5 verification tests: lock, cap, duplicates, screening, timeout, dry-run."""
from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wf_agent import lock, screening, runner  # noqa: E402
from wf_agent import search_run  # noqa: E402
from wf_agent.history import History  # noqa: E402

PROFILE = json.loads((ROOT / "config" / "candidate.json").read_text(encoding="utf-8"))
SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))


@pytest.fixture()
def tmp_root(tmp_path: Path) -> Path:
    return tmp_path


# ---------------------------------------------------------------- lock
def test_lock_blocks_second_run(tmp_root: Path):
    state, path = lock.acquire_lock(tmp_root)
    assert state.acquired
    again, _ = lock.acquire_lock(tmp_root)
    assert not again.acquired
    lock.release_lock(path)
    state3, _ = lock.acquire_lock(tmp_root)
    assert state3.acquired


def test_lock_reclaims_stale_dead_pid(tmp_root: Path):
    path = tmp_root / "state" / "agent.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("999999999")  # realistically-dead PID
    state, _ = lock.acquire_lock(tmp_root)
    assert state.acquired


@contextmanager

def _foreign_holder(tmp_root: Path):
    """Start a separate process that holds the lock, yielding its pid token."""

    import subprocess
    import time as _time

    sys_path = str(ROOT)
    code = (
        "import sys, time; sys.path.insert(0, %r); "
        "from pathlib import Path; from wf_agent.lock import acquire_lock; "
        "st, _p = acquire_lock(Path(%r)); assert st.acquired;"
        "print('HELD', flush=True); time.sleep(20)"
        % (sys_path, str(tmp_root))
    )
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None and proc.stdout.readline().startswith("HELD"), "holder failed to start"
    try:
        yield proc
    finally:
        proc.kill()
        _time.sleep(0.2)


def test_lock_never_removes_foreign_pid(tmp_root: Path):
    with _foreign_holder(tmp_root) as proc:
        state, _ = lock.acquire_lock(tmp_root)
        assert not state.acquired and state.pid == proc.pid


def test_lock_reclaims_after_holder_dies(tmp_root: Path):
    import time as _time

    with _foreign_holder(tmp_root) as proc:
        proc.kill()
    _time.sleep(0.5)
    state, _ = lock.acquire_lock(tmp_root)
    assert state.acquired


# ---------------------------------------------------------------- cap
FIXTURE = ROOT / "fixtures" / "sample_search.html"


def test_hard_limit_ceiling_clamps_requested(tmp_path: Path):
    root = tmp_path
    candidate_total = _candidate_count(FIXTURE)
    assert candidate_total >= 6  # fixture offers more work than the cap
    result = runner.run(root, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                        requested_limit=runner.MAX_JOBS_PER_RUN + 10, max_runtime_minutes=5, assume_skip_prompts=True)
    jobs = result["report"]["jobs"]
    # Only eligible (processed) jobs consume the cap; screened-out ones do not.
    processed = [j for j in jobs if j["status"] in ("awaiting_approval", "skipped", "submitted")]
    assert len(processed) <= runner.MAX_JOBS_PER_RUN


def _candidate_count(fixture: Path) -> int:
    from wf_agent.search import collect_from_fixture

    return len(collect_from_fixture(fixture, want=999))


def test_second_run_does_not_reprocess(tmp_path: Path):
    """Duplicate protection: all previously terminal records block re-application."""
    root = tmp_path
    first = runner.run(root, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                       requested_limit=5, assume_skip_prompts=True)
    assert first["ok"]
    assert (root / "state" / "history.json").exists()
    second = runner.run(root, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                        requested_limit=5, assume_skip_prompts=True)
    fresh_processing = [
        j for j in second["report"]["jobs"]
        if j["status"] in ("awaiting_approval", "submitted")
    ]
    assert len(fresh_processing) == 0, "second run must not re-process prior listings"


# ---------------------------------------------------------------- screening
def _l(title="", company="", location="", salary="", desc="") -> screening.Listing:
    return screening.Listing(url="https://wellfound.com/jobs/9999999-x", title=title, company=company,
                             location_text=location, salary_text=salary, description_excerpt=desc)


def test_inr_salaries_parse_to_monthly_usd():
    # ₹6 LPA annual = ₹50k/mo = ~$600/mo at the 83 reference rate
    assert 550 <= screening.parse_monthly_usd("₹6L PA") <= 650
    # range takes the conservative minimum: ₹5L/12/83 ≈ $502/mo
    assert 470 <= screening.parse_monthly_usd("₹5L - ₹7L") <= 540
    # ₹30,000/mo ≈ $361/mo
    assert 300 <= screening.parse_monthly_usd("₹30k /mo") <= 430
    assert screening.parse_monthly_usd("") is None


def test_remote_unspecified_salary_is_not_a_blocker():
    """Career mode: an unstated remote salary stays eligible (India-market cards
    carry no USD figures); clearly-stated low pay still blocks."""
    d = screening.screen(_l(title="Python Developer", location="Remote", desc="python backend work"),
                         PROFILE)
    assert d.eligible, d.reason


def test_remote_below_minimum_rejected():
    d = screening.screen(_l(title="Python Developer", location="Remote", salary="$300 per month",
                            desc="python work"), PROFILE)
    assert not d.eligible and "below $" in d.reason


def test_remote_meeting_minimum_passes():
    d = screening.screen(_l(title="Python Developer", location="Remote (India)", salary="$1,200 per month",
                            desc="python backend"), PROFILE)
    assert d.eligible, d.reason


def test_non_india_location_rejected():
    d = screening.screen(_l(title="Software Engineer", location="San Francisco, USA", desc="python"),
                         PROFILE)
    assert not d.eligible


def test_unstated_location_stays_eligible_but_is_flagged():
    """Cards with no stated location are kept (ranked last); the apply modal
    then decides India acceptance before anything is submitted."""
    d = screening.screen(_l(title="Python Developer", location="", desc="python"), PROFILE)
    assert d.eligible and "not stated" in d.reason


def test_modal_india_acceptance_needs_positive_evidence():
    """Tightened rule: an unstated-location job may proceed only when the
    apply modal positively shows India-compatible remote scope."""
    from wf_agent.apply_flow import _modal_accepts_india

    assert _modal_accepts_india("Location Delhi • Gurgaon • Noida Hires remotely in India")
    assert _modal_accepts_india("Hires remotely in Everywhere")
    assert _modal_accepts_india("Hires remotely in Worldwide")
    assert not _modal_accepts_india("Hires remotely in United States")
    assert not _modal_accepts_india("Hires remotely in Hong Kong")
    assert not _modal_accepts_india("")
    assert not _modal_accepts_india("not accepting applications from your current location")    
    # A US city followed by an unrelated "Remote work policy" line must not read
    # as remote scope (the live false positive that let Tampa/Florida through).
    assert not _modal_accepts_india(
        "Hires remotely in\nTampa, Florida\nRemote work policy\nRemote only"
    )
    assert _modal_accepts_india("Hires remotely in\nIndia\nJob type\nFull Time")
    # Live shapes seen on Wellfound: value on its own line after a bare "in",
    # and "Hires remotely everywhere" with no "in" at all.
    assert _modal_accepts_india("Location\nIndia\nHires remotely\nin\nIndia")
    assert _modal_accepts_india("Hires remotely everywhere\nJob type\nFull Time")
    assert _modal_accepts_india(
        "Hires remotely\nEverywhere\nVisa sponsorship\nAvailable\nRelocation\nNot Allowed"
    )
    # "Relocation Not Allowed" must not be read as a Location value.
    assert not _modal_accepts_india("Relocation\nNot Allowed\nJob type\nFull Time")
    assert not _modal_accepts_india("Hires remotely\nin\nCanada\nJob type\nFull Time")


def test_seniority_excluded():
    d = screening.screen(_l(title="Senior Software Engineer", location="Remote", salary="$2,000 per month",
                            desc="python"), PROFILE)
    assert not d.eligible and "excluded keyword" in d.reason


def test_experience_barrier():
    d = screening.screen(_l(title="ML Engineer", location="Remote", salary="$2,500 per month",
                            desc="needs 5+ years machine learning"), PROFILE)
    assert not d.eligible and "years" in d.reason


def test_yearly_salary_converted_to_monthly():
    monthly = screening.parse_monthly_usd("$24,000 - $36,000 a year")
    assert monthly == pytest.approx(24_000 / 12)


def test_irrelevant_role_rejected():
    d = screening.screen(_l(title="Sales Development Representative", location="Remote",
                            salary="$2,000 per month", desc="outbound sales"), PROFILE)
    assert not d.eligible and "target roles" in d.reason


def test_vague_title_with_tech_description_rejected():
    """Career relevance must be title-level: a tool mention in the pitch must
    not rescue an off-target title (real-world regression)."""
    d = screening.screen(_l(title="Strategic Partner Management - Internship (Part Time)",
                            location="Remote", desc="comfortable with python and Salesforce CRM"),
                         PROFILE)
    assert not d.eligible and "target roles" in d.reason


def test_unpaid_title_rejected():
    d = screening.screen(_l(title="Unpaid - Mobile Application Engineering Intern",
                            location="Remote", desc="python mobile app work"), PROFILE)
    assert not d.eligible and "excluded keyword" in d.reason


def test_variant_engineering_intern_titles_match():
    d = screening.screen(_l(title="AI Developer Intern (Next.js)", location="Remote",
                            salary="", desc="chatbot work"), PROFILE)
    assert d.eligible, d.reason


def test_game_engine_and_qa_titles_rejected():
    """Broad 'developer intern' matching must not submit game-dev / QA roles."""
    for title in ("Godot Developer Intern", "Unity Developer Intern",
                  "QA Engineer Intern", "Realistic Gameplay Developer"):
        d = screening.screen(_l(title=title, location="Remote", salary="", desc="code"), PROFILE)
        assert not d.eligible and "excluded keyword" in d.reason, f"{title!r} must be excluded"


# ---------------------------------------------------------------- history
def test_history_duplicate_detection(tmp_path: Path):
    h = History(tmp_path / "history.json")
    h.record("https://wellfound.com/jobs/123-ab?source=x", "submitted", "r1", title="A")
    assert h.was_processed("https://wellfound.com/jobs/123-ab") is not None
    skip, reason = h.should_skip("https://wellfound.com/jobs/123-ab")
    assert skip and "r1" in reason


def test_history_survives_reload(tmp_path: Path):
    h = History(tmp_path / "history.json")
    h.record("https://wellfound.com/jobs/5-y", "awaiting_approval", "r1")
    h2 = History(tmp_path / "history.json")
    assert h2.was_processed("https://wellfound.com/jobs/5-y").status == "awaiting_approval"


# ---------------------------------------------------------------- extraction
def test_fixture_cards_parse_with_meta():
    listings = collect_all()
    by_url = {l.url: l for l in listings}
    got = by_url["https://wellfound.com/jobs/4851001-junior-python-developer"]
    assert got.title == "Junior Python Developer"
    assert "Remote" in got.location_text
    remote_india = by_url["https://wellfound.com/jobs/4851006-backend-engineer-india"]
    assert remote_india.company == "Loopback Systems"


def collect_all():
    from wf_agent.search import collect_from_fixture

    return collect_from_fixture(FIXTURE, want=999)


def test_fixture_screening_distribution():
    listings = collect_all()
    decisions = {l.url: screening.screen(l, PROFILE) for l in listings}
    eligible = [u for u, d in decisions.items() if d.eligible]
    ineligible = [u for u, d in decisions.items() if not d.eligible]
    assert 1 <= len(eligible) <= 5
    assert len(ineligible) >= 3


# ---------------------------------------------------------------- deadline
def test_deadline_stops_run_cleanly(tmp_path: Path):
    result = runner.run(tmp_path, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                        requested_limit=5, max_runtime_minutes=0.00005, assume_skip_prompts=True)
    assert "runtime limit" in result["stop_reason"]


def test_single_instance_blocks_concurrent_run(tmp_root: Path):
    with _foreign_holder(tmp_root) as proc:
        result = runner.run(tmp_root, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                            requested_limit=1, assume_skip_prompts=True)
        assert not result["ok"] and "Not started" in result["block_reason"]


# ------------------------------------------------ responsiveness indicators
from wf_agent.screening import Listing, responsiveness_class, screen_minimal  # noqa: E402


def test_responsiveness_high_top5_or_fast():
    l = Listing(url="u", extra={"responsiveness_top_pct": 1, "responsiveness_speed": "within a day"})
    level, evid, why = responsiveness_class(l)
    assert level == "high"


def test_responsiveness_top10_is_high():
    l = Listing(url="u", extra={"responsiveness_top_pct": 10, "responsiveness_speed": "within a few days"})
    level, evid, _why = responsiveness_class(l)
    assert level == "high"


def test_responsiveness_poor_badge_is_low():
    # top-quartile responders count as high since the volume-directive widening;
    # only genuinely lazy responders are 'low'
    l = Listing(url="u", extra={"responsiveness_top_pct": 60})
    level, evid, _why = responsiveness_class(l)
    assert level == "low"


def test_responsiveness_top25_is_high_after_widening():
    l = Listing(url="u", extra={"responsiveness_top_pct": 25})
    level, evid, _why = responsiveness_class(l)
    assert level == "high"


def test_responsiveness_missing():
    level, _evid, why = responsiveness_class(Listing(url="u"))
    assert level == "" and "no responsiveness indicator" in why


def test_screen_minimal_ignores_career_match():
    # authorized responsive mode: no salary/location/seniority/role filtering
    l = Listing(url="u", title="Senior Staff Engineer", location_text="San Francisco, USA",
                salary_text="", description_excerpt="")
    assert screen_minimal(l).eligible


def test_screen_minimal_still_rejects_closed():
    l = Listing(url="u", title="Anything", description_excerpt="this position has been filled")
    assert not screen_minimal(l).eligible and "inactive" in screen_minimal(l).reason


# ------------------------------------------------ LLM message generation
asyncio_run = __import__("asyncio").run


def test_template_fallback_when_no_key(tmp_path, monkeypatch):
    from wf_agent import nim
    from wf_agent.apply_flow import build_answers_async

    monkeypatch.setattr(nim, "api_key", lambda: "", raising=False)
    listing = Listing(url="u", title="ML Engineer", company="X Co", description_excerpt="langchain rag work")
    settings = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    answers, meta = asyncio_run(build_answers_async(listing, PROFILE, settings, lambda *_: None))
    assert meta["generator"] == "template"
    assert answers["Pitch / cover note"]


def test_llm_generation_called_and_used(tmp_path, monkeypatch):
    from wf_agent import nim
    from wf_agent.apply_flow import build_answers_async

    calls = {"chat": 0}

    def fake_chat(*a, **k):
        calls["chat"] += 1
        return "Hi, I am Ranjith Singh, with hands-on RAG and LangChain work at Vidal Health, matching the backend duties listed here."

    monkeypatch.setattr(nim, "is_configured", lambda: True, raising=False)
    monkeypatch.setattr(nim, "api_key", lambda: "dummy", raising=False)
    monkeypatch.setattr(nim, "chat", fake_chat)
    monkeypatch.setattr(nim, "choose_model", lambda models, configured="": "test-model")
    monkeypatch.setattr(nim, "fetch_models", lambda *a, **k: ["test-model"])
    listing = Listing(url="u", title="Backend Engineer", company="X Co", description_excerpt="python backend")
    settings = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    answers, meta = asyncio_run(build_answers_async(listing, PROFILE, settings, lambda *_: None))
    assert calls["chat"] == 1, "model was not actually called"
    assert meta["generator"] == "nvidia-nim"
    assert meta["nim_model"] == "test-model"
    assert "Ranjith Singh" in answers["Pitch / cover note"]


def test_nim_validation_rejects_fabrication(monkeypatch):
    from wf_agent import nim
    from wf_agent.apply_flow import build_answers_async

    monkeypatch.setattr(nim, "is_configured", lambda: True, raising=False)
    monkeypatch.setattr(nim, "api_key", lambda: "dummy", raising=False)
    bad = ("I have 6 years of experience Deepworks Systems and am the perfect fit."
           " I also know Rust, which I would love to lean on.")
    monkeypatch.setattr(nim, "chat", lambda *a, **k: bad)
    monkeypatch.setattr(nim, "choose_model", lambda models, configured="": "test-model")
    monkeypatch.setattr(nim, "fetch_models", lambda *a, **k: ["test-model"])
    listing = Listing(url="u", title="Backend Engineer", company="X Co", description_excerpt="python backend")
    settings = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    answers, meta = asyncio_run(build_answers_async(listing, PROFILE, settings, lambda *_: None))
    assert meta["generator"].startswith("template")
    assert meta["validation_issues"], "fabricated claims must be caught"


def test_nim_validate_direct_patterns():
    from wf_agent import nim

    assert nim.validate_pitch("I have 5 years of experience", PROFILE, {})
    assert nim.validate_pitch("I am the perfect fit for this role", PROFILE, {})
    assert nim.validate_pitch("While at Vidal Health I shipped OCR pipelines", PROFILE, {}) == []
    # role-title fragments must not be flagged as employer claims
    assert nim.validate_pitch(
        "Your Full Stack AI Developer role needs shipping discipline; my ChatbotBuilder work covers it",
        PROFILE, {"title": "Full Stack AI Developer", "company": ""},
    ) == []
    # but a real invented employer still is
    assert nim.validate_pitch(
        "While at Acmedocs Labs I shipped OCR pipelines", PROFILE, {"title": "Data Scientist", "company": ""},
    )


# ------------------------------------------------ responsive run cannot submit
def test_responsive_run_dry_run_cannot_submit(tmp_path, monkeypatch):
    from wf_agent import apply_flow

    def boom_fill(*a, **k):
        raise AssertionError("fill_form must never be called in a dry-run")

    def boom_submit(*a, **k):
        raise AssertionError("confirm_and_submit must never actually submit in a dry-run")

    monkeypatch.setattr(apply_flow, "fill_form", boom_fill)
    monkeypatch.setattr(apply_flow, "confirm_and_submit", boom_submit)
    result = runner.run(tmp_path, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                        requested_limit=5, batch_mode="responsive", assume_skip_prompts=True)
    assert result["ok"]
    assert result["submitted_verified"] == 0


def test_responsive_live_mock_submission_stops_at_cap(tmp_path, monkeypatch):
    """Offline sim: responsive run stops once the verified-submission cap is hit."""
    from wf_agent import runner as rmod
    from wf_agent.search import collect_from_fixture

    async def fake_submit(page, listing, dry_run, want_submit, settings, log, answers=None):
        return {"submitted": True, "verified": True, "note": ""}

    async def fake_fill(page, listing, profile, answers, settings, log, dry_run=False):
        return {"fill_report": {"name": True, "pitch": True}}

    async def fake_open(page, listing, settings, log, dry_run=False):
        return "text", {"active": True}

    monkeypatch.setattr(rmod, "confirm_and_submit", fake_submit)
    monkeypatch.setattr(rmod, "fill_form", fake_fill)
    monkeypatch.setattr(rmod, "open_and_verify", fake_open)
    # keep this simulation fully offline: never call the real NIM API
    from wf_agent import nim

    monkeypatch.setattr(nim, "api_key", lambda: "", raising=False)
    all_listings = collect_from_fixture(FIXTURE, want=99)
    # simulate cards that carry the live high-responsiveness indicator
    all_listings = [
        Listing(url=l.url, title=l.title, company=l.company, location_text=l.location_text,
                salary_text=l.salary_text, description_excerpt=l.description_excerpt,
                extra={**l.extra, "responsiveness_top_pct": 1, "responsiveness_speed": "within a day"})
        for l in all_listings
    ]

    async def fake_collect(page, urls, *, want, settings, log):
        return all_listings

    monkeypatch.setattr(rmod, "collect_live", fake_collect)
    result = rmod.run(tmp_path, SETTINGS, PROFILE, dry_run=False, fixture_search=FIXTURE,
                      requested_limit=5, batch_mode="responsive", skip_login_check=True)
    verified = sum(1 for j in result["report"]["jobs"] if j["status"] == "submitted")
    assert verified <= 5, "responsive mode must never submit more than the cap"
    assert verified >= 1, "mocked submissions should have been recorded"


# ------------------------------------------------------- career (resume match)
def _career_listings() -> list:
    from wf_agent.screening import Listing

    def _relevant(n: int) -> Listing:
        return Listing(
            url=f"https://wellfound.com/jobs/510000{n:02d}-mock-career-{n}",
            title="AI Engineer Intern",
            company=f"Mock Co {n}",
            location_text="Remote (India)",
            salary_text="$90,000 - $110,000",
            description_excerpt="python, LLM and RAG systems; fully remote, candidates in India welcome",
        )

    irrelevant = Listing(
        url="https://wellfound.com/jobs/51000090-mock-career-sales",
        title="Sales Manager",
        company="Sales Manager Co",
        location_text="Remote (India)",
        salary_text="",
        description_excerpt="quota-carrying sales leadership role",
    )
    # irrelevant card placed EARLY so it is evaluated before the cap stops the run
    out = [_relevant(0), irrelevant, _relevant(1), _relevant(2), _relevant(3), _relevant(4)]
    return out


def test_career_mode_filters_by_resume_and_autoapproves(tmp_path, monkeypatch):
    """Career mode: only resume-relevant listings submit; auto-approval active."""
    from wf_agent import nim
    from wf_agent import runner as rmod

    async def fake_submit(page, listing, dry_run, want_submit, settings, log, answers=None):
        return {"submitted": True, "verified": True, "note": ""}

    async def fake_fill(page, listing, profile, answers, settings, log, dry_run=False):
        return {"fill_report": {"name": True, "pitch": True}}

    async def fake_open(page, listing, settings, log, dry_run=False):
        return "text", {"active": True}

    async def fake_collect(page, urls, *, want, settings, log):
        return _career_listings()

    monkeypatch.setattr(rmod, "confirm_and_submit", fake_submit)
    monkeypatch.setattr(rmod, "fill_form", fake_fill)
    monkeypatch.setattr(rmod, "open_and_verify", fake_open)
    monkeypatch.setattr(rmod, "collect_live", fake_collect)
    monkeypatch.setattr(nim, "is_configured", lambda: False, raising=False)

    result = rmod.run(tmp_path, SETTINGS, PROFILE, dry_run=False, fixture_search=FIXTURE,
                      requested_limit=3, batch_mode="career", skip_login_check=True)
    jobs = result["report"]["jobs"]
    verified = [j for j in jobs if j["status"] == "submitted"]
    assert len(verified) == 3, f"career mode should submit exactly the cap: {[j['company'] for j in verified]}"
    assert all(j["company"].startswith("Mock Co") for j in verified), "irrelevant listing must not submit"
    irrelevant = [j for j in jobs if j["company"] == "Sales Manager Co"]
    assert irrelevant and irrelevant[0]["status"] == "ineligible", "sales manager must be screened out"


def test_career_mode_primary_filter_skips_are_not_blocking(tmp_path, monkeypatch):
    """A card skipped earlier only by the responsiveness primary filter must be
    re-decided by career-mode eligibility, not skipped as a duplicate."""
    from wf_agent import nim
    from wf_agent import runner as rmod

    listings = _career_listings()
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    # the source listing itself was recorded as 'viewed-noted/primary filter skip'
    seed = {
        "records": [{
            "job_id": listings[0].url.rsplit("/", 1)[-1],
            "url": listings[0].url, "title": listings[0].title, "company": listings[0].company,
            "status": "skipped", "timestamp": "2026-10-22T00:00:00+00:00", "run_id": "old",
            "reason": "primary filter (high responsiveness): no indicator on card", "details": {},
        }]
    }
    (state / "history.json").write_text(json.dumps(seed), encoding="utf-8")

    async def fake_submit(page, listing, dry_run, want_submit, settings, log, answers=None):
        return {"submitted": True, "verified": True, "note": ""}

    async def fake_fill(page, listing, profile, answers, settings, log, dry_run=False):
        return {"fill_report": {"name": True}}

    async def fake_open(page, listing, settings, log, dry_run=False):
        return "text", {"active": True}

    async def fake_collect(page, urls, *, want, settings, log):
        return listings

    monkeypatch.setattr(rmod, "confirm_and_submit", fake_submit)
    monkeypatch.setattr(rmod, "fill_form", fake_fill)
    monkeypatch.setattr(rmod, "open_and_verify", fake_open)
    monkeypatch.setattr(rmod, "collect_live", fake_collect)
    monkeypatch.setattr(nim, "is_configured", lambda: False, raising=False)

    result = rmod.run(tmp_path, SETTINGS, PROFILE, dry_run=False, fixture_search=FIXTURE,
                      requested_limit=1, batch_mode="career", skip_login_check=True)
    jobs = result["report"]["jobs"]
    first = [j for j in jobs if j["company"] == listings[0].company]
    assert first and first[0]["status"] == "submitted", "primary-filter skip must NOT block career processing"

# ---------------------------------------------------------------- search
SEARCH_CAP = runner.MAX_JOBS_PER_RUN


def test_search_module_never_imports_apply_flow():
    """Static proof: search_run.py cannot reach any application code."""
    src = (ROOT / "wf_agent" / "search_run.py").read_text(encoding="utf-8")
    assert "apply_flow" not in src, "search module must not import from apply_flow"
    for forbidden in ("fill_form", "confirm_and_submit", "submit_application"):
        assert forbidden not in src, f"search module must not reference {forbidden}"


def test_search_cannot_submit_applications(tmp_path: Path, monkeypatch):
    """If any apply/submit function were invoked, its poison-pill would fail the run."""
    import wf_agent.apply_flow as flow

    def _poison(*a, **k):  # any call -> the whole run is recorded as a failure
        raise AssertionError("SEARCH RUN CALLED A FORBIDDEN APPLY/SUBMIT FUNCTION")

    monkeypatch.setattr(flow, "fill_form", _poison)
    monkeypatch.setattr(flow, "confirm_and_submit", _poison)
    result = search_run.run_search(tmp_path, SETTINGS, PROFILE, dry_run=True, requested_limit=5, fixture_search=FIXTURE)
    assert result["ok"] and "FORBIDDEN" not in result["stop_reason"]
    for entry in result["report"]["jobs"]:
        assert set(entry["status"].split(" + ")) <= {"viewed", "skipped", "ineligible"}
        assert entry["status"] not in ("submitted", "awaiting_approval", "filled")


def test_search_respects_five_cap(tmp_path: Path):
    result = search_run.run_search(tmp_path, SETTINGS, PROFILE, dry_run=True, requested_limit=10, fixture_search=FIXTURE)
    viewed = [j for j in result["report"]["jobs"] if j["status"] == "viewed"]
    assert len(viewed) <= SEARCH_CAP


def test_viewed_listings_do_not_block_applications(tmp_path: Path):
    """Search-first then apply: viewed-only history must not skip eligible listings."""
    root = tmp_path
    s = search_run.run_search(root, SETTINGS, PROFILE, dry_run=True, requested_limit=5, fixture_search=FIXTURE)
    assert s["ok"]
    assert (root / "state" / "search_seen.json").exists()
    result = runner.run(root, SETTINGS, PROFILE, dry_run=True, fixture_search=FIXTURE,
                        requested_limit=5, assume_skip_prompts=True)
    assert result["ok"]
    # auto-skip dry-run records applications as 'skipped' (user skip); the key is
    # they were PROCESSED, i.e. not blocked as duplicates by viewed-only history
    processed = [j for j in result["report"]["jobs"]
                 if j["status"] in ("awaiting_approval", "skipped")]
    assert len(processed) >= 2, "viewed-only history must not block an application run"


def test_search_dry_run_skips_seen_listings(tmp_path: Path):
    root = tmp_path
    first = search_run.run_search(root, SETTINGS, PROFILE, dry_run=True, requested_limit=5, fixture_search=FIXTURE)
    second = search_run.run_search(root, SETTINGS, PROFILE, dry_run=True, requested_limit=5, fixture_search=FIXTURE)
    assert first["ok"] and second["ok"]
    first_viewed = {j["url"] for j in first["report"]["jobs"] if j["status"] == "viewed"}
    second_viewed = {j["url"] for j in second["report"]["jobs"] if j["status"] == "viewed"}
    assert len(first_viewed) <= 5
    assert first_viewed.isdisjoint(second_viewed), "no listing may be re-processed across search runs"


def test_search_never_records_blocking_statuses(tmp_path: Path):
    root = tmp_path
    s = search_run.run_search(root, SETTINGS, PROFILE, dry_run=True, requested_limit=5, fixture_search=FIXTURE)
    assert s["ok"]
    assert not (root / "state" / "history.json").exists(), "search must not touch the application history"


def test_search_summary_file_written(tmp_path: Path):
    root = tmp_path
    s = search_run.run_search(root, SETTINGS, PROFILE, dry_run=True, requested_limit=5, fixture_search=FIXTURE)
    assert s["ok"]
    summary = Path(s["summary_path"])
    assert summary.exists() and len(summary.read_text(encoding="utf-8")) > 0
