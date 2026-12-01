"""Transparent run reporting (Phase-3 control 9).

Each run writes state/last_run.json plus state/runs/<id>.json with one entry
per job: title, company, URL, eligibility decision, status and reason.
Never logs credentials, cookies or secrets anywhere.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class RunReport:
    def __init__(self, run_id: str, state_dir: Path, mode: str):
        self.run_id = run_id
        self.mode = mode
        self.runs_dir = state_dir / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.data = {
            "run_id": run_id,
            "mode": mode,
            "started_at": _now(),
            "finished_at": None,
            "stop_reason": None,
            "jobs": [],
        }

    def log(self, text: str) -> None:
        try:
            print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {text}", flush=True)
        except UnicodeEncodeError:
            safe = (text or "").encode("ascii", "replace").decode("ascii")
            print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {safe}", flush=True)

    def add_job(
        self,
        url: str,
        status: str,
        decision=None,
        title: str = "",
        company: str = "",
        reason: str = "",
        details: dict | None = None,
    ) -> None:
        entry = {
            "url": url,
            "title": title,
            "company": company,
            "eligibility": None
            if decision is None
            else {"eligible": decision.eligible, "reason": decision.reason, "rank": decision.priority_rank},
            "status": status,
            "reason": reason,
            "details": details or {},
        }
        self.data["jobs"].append(entry)
        self._flush()

    def finish(self, stop_reason: str) -> None:
        self.data["finished_at"] = _now()
        self.data["stop_reason"] = stop_reason
        self._flush()
        print("\n" + "=" * 70)
        print(f"RUN FINISHED ({self.mode}): {stop_reason}")
        submitted = sum(1 for j in self.data["jobs"] if j["status"] == "submitted")
        awaiting = sum(1 for j in self.data["jobs"] if j["status"] == "awaiting_approval")
        skipped = sum(1 for j in self.data["jobs"] if j["status"] == "skipped")
        ineligible = sum(1 for j in self.data["jobs"] if j["status"] == "ineligible")
        blocked = sum(1 for j in self.data["jobs"] if j["status"] == "blocked")
        print(
            f"jobs processed: {len(self.data['jobs'])} | submitted (verified): {submitted} | "
            f"awaiting approval: {awaiting} | skipped: {skipped} | ineligible: {ineligible} | blocked: {blocked}"
        )
        print(f"report saved: {self.runs_dir / (self.run_id + '.json')}")
        print("=" * 70)

    def _flush(self) -> None:
        path = self.runs_dir / (self.run_id + ".json")
        path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        (self.runs_dir.parent / "last_run_preview.txt").write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8"
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
