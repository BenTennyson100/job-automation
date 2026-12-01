"""NVIDIA NIM hosted LLM client for job-specific application messages.

Endpoint: https://integrate.api.nvidia.com/v1/chat/completions (OpenAI-compatible).
Key: read from the NVIDIA_API_KEY environment variable, or from a local
project .env file (NVIDIA_API_KEY=...). The key is never printed, logged,
embedded in source, or written into any report.

Configuration:
- settings.json -> "nim_model": model id string. Empty string means
  auto-select at runtime from the models the endpoint reports, preferring
  Nemotron instruction models.
- settings.json -> "message_generation": "llm" | "template" (default llm
  when a key is available; always falls back to template, clearly logged).

Facts policy: generation receives verified profile facts only, and the
output is validated (see validate_pitch). Nothing is invented by code and
claimed as LLM output unless the API call succeeded.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"

# No alternate model is reachable for this account (others 404 per-account /
# EOL); when the primary still returns empty, the in-chat budget doubling
# handles it and the caller falls back to the template.
FALLBACK_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"

# Preference order for auto-selection (user prefers Nemotron family).
MODEL_PREFERENCE = [
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/llama-3.3-nemotron-super-49b-v1.5",
    "nvidia/usf.reasoning-high-10b-a1b",
    "meta/llama-3.3-70b-instruct",
]
_MODEL_PATTERNS = [
    re.compile(r"nemotron-3\.5.*(?:lightning|super)", re.I),
    re.compile(r"nemotron.*(?:super|lightning)", re.I),
    re.compile(r"llama-3\.[0-9].*instruct", re.I),
    re.compile(r"^meta/llama.*instruct$", re.I),
]


class NimError(Exception):
    pass


def api_key() -> str:
    """Key from the process environment or a local .env file. Value never leaves here."""
    key = ""  # placeholder: real value read below, never echoed
    import os

    key = (os.environ.get("NVIDIA_API_KEY") or "").strip()
    if key:
        return key
    # local .env next to the project root (parent of wf_agent/)
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("NVIDIA_API_KEY") and "=" in line:
                value = line.split("=", 1)[1].strip().strip("\"'")
                if value:
                    return value
    return ""


def is_configured() -> bool:
    return bool(api_key())


def fetch_models(key: str, timeout: float = 20.0) -> list[str]:
    req = urllib.request.Request(
        f"{NIM_BASE_URL}/models",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise NimError(f"NIM /models failed with HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise NimError(f"NIM /models request failed: {type(exc).__name__}") from exc
    ids = []
    for item in payload.get("data", []):
        mid = item.get("id") if isinstance(item, dict) else item
        if isinstance(mid, str):
            ids.append(mid)
    return ids


def choose_model(models: list[str], configured: str = "") -> str:
    if configured:
        if configured in models or not models:
            return configured
        if any(configured == m or configured.rsplit("/", 1)[-1] in m for m in models):
            for m in models:
                if configured.rsplit("/", 1)[-1] in m:
                    return m
        return configured
    if not models:
        return MODEL_PREFERENCE[0]
    for pat in _MODEL_PATTERNS:
        for m in models:
            if pat.search(m):
                return m
    return models[0]


def chat(key: str, model: str, system: str, user: str, *, max_tokens: int = 1200, timeout: float = 150.0, temperature: float = 0.4) -> str:
    """One chat completion, with one retry at a larger budget when empty.

    Nemotron reasoning models can spend the whole completion budget on
    thinking tokens and return empty `content`; the retry doubles the budget.
    """
    budgets = [max_tokens, int(max_tokens * 2.5) + 1000]
    last_error: Exception | None = None
    for budget in budgets:
        payload = json.dumps(
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": temperature,
                "max_tokens": budget,
            }
        ).encode("utf-8")
        # Nemotron 3.5 reasoning variants burn the completion budget on
        # thinking tokens and return empty content unless thinking is off.
        if "nemotron" in model.lower():
            payload_obj = json.loads(payload)
            payload_obj["chat_template_kwargs"] = {"thinking": False}
            payload = json.dumps(payload_obj).encode("utf-8")
        req = urllib.request.Request(
            f"{NIM_BASE_URL}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise NimError(f"NIM chat/completions failed with HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise NimError(f"NIM chat/completions request failed: {type(exc).__name__}") from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise NimError(f"NIM reply had no message content: {json.dumps(data)[:200]}") from exc
        if isinstance(content, str) and content.strip():
            return content.strip()
        last_error = NimError("NIM returned an empty message (completion budget exhausted by reasoning tokens)")
    raise last_error  # type: ignore[misc]


def test_connection(settings: dict) -> dict:
    """Harmless probe ('Only echo the word OK.'), returns metadata minus the key."""
    if not is_configured():
        return {"ok": False, "reason": "NVIDIA_API_KEY not set", "called_api": False}
    key = api_key()
    out: dict = {"called_api": False}
    try:
        models = fetch_models(key)
    except NimError as exc:
        out["reason"] = str(exc)
        return out
    out["model_count"] = len(models)
    model = choose_model(models, str(settings.get("nim_model", "")))
    out["model"] = model
    try:
        reply = chat(key, model, "You are a test harness. Reply with exactly one word.", "Reply with the single word: OK", max_tokens=512)
    except NimError as exc:
        out["reason"] = f"{exc} (tried model {model})"
        return out
    out["called_api"] = True
    out["sample_reply"] = reply[:40]
    out["ok"] = reply.strip().upper() == "OK"
    if not out["ok"]:
        out["reason"] = "unexpected sample reply"
    return out


PITCH_SYSTEM = (
    "You write short job-application messages for a real candidate. "
    "Rules you must never break: "
    "1) Use ONLY the facts supplied in the user message. "
    "2) Never invent years of experience, achievements, employers, "
    "degrees, certifications, or technologies not listed in the facts. "
    "3) Never claim the candidate is a 'perfect fit' or make superlatives "
    "the evidence does not support. "
    "4) Length: 3-5 short sentences, professional, warm, concrete. "
    "5) HIGHLY RELEVANT messages: pick one or two specific stated duties or "
    "requirements from THIS job's description, and tie each to a concrete "
    "named item from the candidate's real work (a named system, pipeline, "
    "or project with its actual technology). Quote the duty in your own "
    "words so any recruiter sees the message was written for THIS posting. "
    "6) Output only the message text, no greeting-by-name of the recipient, "
    "no subject line, no markdown, no quotation marks around it."
)


def build_pitch_prompt(job: dict, profile: dict) -> tuple[str, str, dict]:
    """Return (system, user, facts_used) with only verified profile facts."""
    skills = list(profile.get("verified_skills", []))
    experience = list(profile.get("experience", []))
    projects = list(profile.get("projects", []))
    edu = profile.get("education", {})
    facts = {
        "name": profile.get("name", ""),
        "headline": profile.get("headline", ""),
        "city": profile.get("city", ""),
        "country": profile.get("country", ""),
        "education": f"{edu.get('degree', '')} from {edu.get('institution', '')} ({edu.get('period', '')})",
        "experience": [
            f"{e.get('role', '')} at {e.get('company', '')} ({e.get('period', '')}); "
            + "; ".join(e.get("highlights", []))
            for e in experience
        ],
        "projects": projects,
        "skills": skills,
        "job_title": job.get("title", ""),
        "job_company": job.get("company", ""),
        "job_description_excerpt": (job.get("description", "") or "")[:2500],
        "years_experience_claimed": profile.get("years_experience_claimed"),
    }
    user = (
        "Candidate facts (verified resume/profile data):\n"
        f"Name: {facts['name']}\n"
        f"Headline: {facts['headline']}\n"
        f"Location: {facts['city']}, {facts['country']}\n"
        f"Education: {facts['education']}\n"
        "Experience:\n" + "\n".join(f"- {e}" for e in facts["experience"]) + "\n"
        "Projects:\n" + "\n".join(f"- {p}" for p in facts["projects"]) + "\n"
        f"Skills: {', '.join(skills)}\n"
        "(years_experience_claimed is deliberately None: do NOT mention a number of years)\n\n"
        f"Job applied for:\nTitle: {facts['job_title']}\n"
        f"Company: {facts['job_company']}\n"
        f"Description excerpt:\n{facts['job_description_excerpt']}\n\n"
        "Write the application message now."
    )
    return PITCH_SYSTEM, user, facts


_VAGUE_SUPERLATIVE = re.compile(r"\b(perfect fit|ideal candidate|exactly what[^.]*looking for)\b", re.I)
_YEARS_CLAIM = re.compile(r"\b\d+(?:\+|-\d+)?\s*(?:\+\s*)?years?\b", re.I)


def validate_pitch(text: str, profile: dict, job: dict) -> list[str]:
    """Check the generated message stays inside verified facts. Empty list = OK."""
    issues: list[str] = []
    if not text or not text.strip():
        return ["empty message"]
    if len(text) > 2200:
        issues.append("message too long (>2200 chars)")
    if _VAGUE_SUPERLATIVE.search(text):
        issues.append("unsupported superlative claim")
    if _YEARS_CLAIM.search(text):
        issues.append("mentions a number of years (profile claims none)")
    # employer claims must come from the resume
    corpus = " ".join(
        [profile.get("name", ""), profile.get("headline", ""), str(profile.get("education", {}).get("institution", ""))]
        + [f"{e.get('role')} {e.get('company')}" for e in profile.get("experience", [])]
        + list(profile.get("projects", []))
        + [job.get("company", "")]  # mentioning the applied-to company is always legitimate
        + [job.get("title", "")]     # role-title fragments (e.g. 'Stack AI') are not employers
    ).lower()
    title_words = set((job.get("title") or "").lower().split())
    job_company = (job.get("company") or "").lower()
    # any employer-like named entity in the message must exist in verified data
    for name in re.findall(r"\b([A-Z][A-Za-z0-9]+(?:\s+(?:Health|Technologies|Labs|Analytics|Systems|AI|Bot)))\b", text):
        name_l = name.lower()
        # part of the job title (e.g. 'Stack AI' inside 'Full Stack AI Developer')
        # or inside the target company name is never an employer claim
        if set(name_l.split()) <= title_words or name_l in (job.get("title") or "").lower():
            continue
        if name_l not in corpus and not (job_company and job_company.startswith(name_l)):
            issues.append(f"mentions employer-like name not in resume data: {name!r}")
    return issues
