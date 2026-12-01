"""Job history: duplicate protection across runs.

State is stored in state/history.json, kept separate from source code and
never contains credentials.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

TERMINAL_STATES = {"submitted", "awaiting_approval", "blocked", "skipped", "error"}

# Statuses that block future processing of a listing. Merely "viewed" or
# "noted" entries (search-only runs) never block an application run.
BLOCKING_STATUSES = {"submitted", "awaiting_approval", "blocked", "skipped", "error"}


@dataclass
class JobRecord:
    job_id: str
    url: str
    title: str
    company: str
    status: str
    timestamp: str
    run_id: str
    reason: str = ""
    details: dict = field(default_factory=dict)


def normalize_job_url(url: str) -> str:
    """Stable listing identifier: path without query string or trailing slash."""
    url = url.split("#", 1)[0].split("?", 1)[0].strip()
    if url.startswith("https://wellfound.com"):
        url = "https://wellfound.com" + url[url.find("/", len("https://wellfound.com")):] if url.count("/") > 2 else url
    return url.rstrip("/")


def job_id_from_url(url: str) -> str:
    return normalize_job_url(url).rsplit("/", 1)[-1] or normalize_job_url(url)


class History:
    def __init__(self, path: Path):
        self.path = path
        self.records: list[JobRecord] = []
        self._load()

    def _load(self) -> None:
        self.records = []
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"history file {self.path} is unreadable ({exc}); fix or delete it") from exc
        if isinstance(raw, dict):
            raw = raw.get("records", [])
        for item in raw:
            try:
                self.records.append(
                    JobRecord(
                        job_id=item["job_id"],
                        url=item["url"],
                        title=item.get("title", ""),
                        company=item.get("company", ""),
                        status=item.get("status", "error"),
                        timestamp=item.get("timestamp", ""),
                        run_id=item.get("run_id", ""),
                        reason=item.get("reason", ""),
                        details=item.get("details", {}),
                    )
                )
            except KeyError:
                continue

    def was_processed(self, url: str) -> JobRecord | None:
        jid = job_id_from_url(url)
        for rec in reversed(self.records):
            if rec.job_id == jid or rec.url == normalize_job_url(url):
                return rec
        return None

    def should_skip(self, url: str, skip_already_processed: bool = True) -> tuple[bool, str]:
        """Duplicate check; only truly blocking statuses skip a listing.

        'viewed' (from search-only runs) and 'noted' never block an
        application run - looking at a listing is not applying to it.
        """
        if not skip_already_processed:
            return False, ""
        rec = self.was_processed(url)
        if rec is None or rec.status not in BLOCKING_STATUSES:
            return False, ""
        return True, f"already processed in run {rec.run_id} ({rec.status}: {rec.reason or 'no reason given'})"

    def record(
        self,
        url: str,
        status: str,
        run_id: str,
        title: str = "",
        company: str = "",
        reason: str = "",
        details: dict | None = None,
    ) -> JobRecord:
        if status not in TERMINAL_STATES | {"noted"}:
            raise ValueError(f"status {status!r} is not a valid terminal state")
        rec = JobRecord(
            job_id=job_id_from_url(url),
            url=normalize_job_url(url),
            title=title,
            company=company,
            status=status,
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            run_id=run_id,
            reason=reason,
            details=details or {},
        )
        self.records.append(rec)
        self.save()
        return rec

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"records": [rec.__dict__ for rec in self.records]}
        self.path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
