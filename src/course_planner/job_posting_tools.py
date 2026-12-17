"""Search U.S. job postings via Headcount Labs API with local JSON fallback."""

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Literal, TypedDict

from langchain_core.tools import tool

from course_planner.catalog_data import DEFAULT_DATA_ROOT
from course_planner.config import JobSearchSettings

logger = logging.getLogger("course_planner")

POSTINGS_PATH = DEFAULT_DATA_ROOT.parent / "jobs" / "job_postings.json"
MAX_SUMMARY_CHARS = 2500
_SKILL_SECTION_RE = re.compile(
    r"\b(?:requirements|qualifications|required\s+skills|preferred\s+skills|"
    r"technical\s+skills|what\s+you(?:'ll|\s+will)\s+(?:do|bring)|responsibilities)\b",
    re.IGNORECASE,
)
EmploymentType = Literal["co-op", "internship", "new-grad"]
KEYWORD_ALIASES = {
    "agents": "agent",
    "applications": "application",
    "engineering": "engineer",
    "engineers": "engineer",
    "internship": "intern",
    "internships": "intern",
    "pipelines": "pipeline",
    "scientist": "science",
    "scientists": "science",
}


class JobPosting(TypedDict):
    id: str
    title: str
    company: str
    location: str
    employment_type: EmploymentType
    url: str
    posted_at: str
    summary: str


def _keywords(text: str) -> set[str]:
    normalized = re.sub(r"\bco[\s-]?ops?\b", "coop", text.casefold())
    words = (match.group() for match in re.finditer(r"[^\W_]+(?:\+\+|#)?", normalized))
    return {KEYWORD_ALIASES.get(word, word) for word in words}


def _truncate_summary(text: str, max_chars: int = MAX_SUMMARY_CHARS) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_chars:
        return compact
    match = _SKILL_SECTION_RE.search(compact)
    if match and match.start() > 200:
        # Keep a brief intro plus the requirements/skills section when boilerplate is long.
        intro_budget = min(220, max_chars // 6)
        intro = compact[:intro_budget].rstrip()
        tail_budget = max_chars - len(intro) - 8
        tail_start = max(intro_budget, match.start() - 40)
        tail = compact[tail_start : tail_start + tail_budget].rstrip()
        if len(compact) > tail_start + tail_budget:
            tail = tail[:-3].rstrip() + "..."
        return f"{intro}... {tail}"
    return compact[: max_chars - 3].rstrip() + "..."


def _infer_employment_type(title: str, raw_type: str | None) -> EmploymentType:
    combined = f"{title} {raw_type or ''}"
    tokens = _keywords(combined)
    if "coop" in tokens:
        return "co-op"
    if "intern" in tokens:
        return "internship"
    return "new-grad"


def _unwrap(field: Any) -> Any:
    if isinstance(field, dict) and "state" in field:
        return field.get("value") if field.get("state") == "known" else None
    return field


def _format_location(raw: dict[str, Any]) -> str:
    locations = raw.get("locations")
    if isinstance(locations, list) and locations:
        formatted = []
        for item in locations[:2]:
            loc = _unwrap(item)
            if not isinstance(loc, dict):
                continue
            parts = [
                str(loc[field]).strip()
                for field in ("city", "region", "state", "country")
                if loc.get(field)
            ]
            if parts:
                formatted.append(", ".join(parts))
        if formatted:
            return "; ".join(formatted)
    fallback = _unwrap(raw.get("location"))
    if fallback:
        return str(fallback).strip()
    return "United States"


def _extract_url(raw: dict[str, Any]) -> str:
    for key in ("posting_url", "application_url", "apply_url", "url"):
        value = _unwrap(raw.get(key))
        if value:
            return str(value).strip()
    postings = raw.get("postings")
    if isinstance(postings, list):
        ordered = sorted(
            (p for p in postings if isinstance(p, dict)),
            key=lambda p: p.get("posting_status") != "listed",
        )
        for posting in ordered:
            for key in ("posting_url", "application_url", "apply_url", "url"):
                value = _unwrap(posting.get(key))
                if value:
                    return str(value).strip()
    return ""


def _normalize_remote_posting(raw: dict[str, Any]) -> JobPosting:
    title = str(_unwrap(raw.get("title")) or "").strip()
    company = str(_unwrap(raw.get("employer_name") or raw.get("company")) or "").strip()
    posted_raw = str(
        _unwrap(
            raw.get("posted_at")
            or raw.get("job_updated_at")
            or raw.get("job_first_seen_at")
            or raw.get("updated_at")
        )
        or ""
    ).strip()
    description = str(_unwrap(raw.get("description") or raw.get("summary")) or "")
    raw_type = _unwrap(raw.get("employment_type"))
    return {
        "id": str(raw.get("job_id") or raw.get("id") or ""),
        "title": title,
        "company": company,
        "location": _format_location(raw),
        "employment_type": _infer_employment_type(
            title, str(raw_type) if raw_type is not None else None
        ),
        "url": _extract_url(raw),
        "posted_at": posted_raw[:10],
        "summary": _truncate_summary(description),
    }


def _search_headcountlabs(
    query: str,
    query_words: set[str],
    employment_type: EmploymentType | None,
    limit: int,
    settings: JobSearchSettings,
) -> list[JobPosting]:
    api_key = settings.headcountlabs_api_key
    if api_key is None or not api_key.get_secret_value().strip():
        raise RuntimeError("Headcount Labs API key is not configured.")

    effective_query = query.strip()
    if employment_type == "co-op" and "coop" not in query_words:
        effective_query = f"{effective_query} co-op"
    elif employment_type == "internship" and "intern" not in query_words:
        effective_query = f"{effective_query} intern"

    fetch_limit = min(max(limit * 3, 20), 50)
    params = urllib.parse.urlencode({
        "q": effective_query,
        "country": "US",
        "currentness": "current",
        "description_format": "text",
        "limit": fetch_limit,
    })
    base = settings.headcountlabs_base_url.rstrip("/")
    url = f"{base}/v1/jobs?{params}"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key.get_secret_value().strip()}",
            "Accept": "application/json",
            "User-Agent": "neu-ai-course-planner/0.1",
        },
    )
    with urllib.request.urlopen(request, timeout=settings.headcountlabs_timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))

    rows = (
        payload.get("data") or payload.get("jobs") or payload.get("results") or []
        if isinstance(payload, dict) else payload
    )
    matches: list[JobPosting] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        posting = _normalize_remote_posting(row)
        if employment_type is not None and posting["employment_type"] != employment_type:
            continue
        matches.append(posting)
        if len(matches) >= limit:
            break
    return matches


def _search_local_postings(
    query_words: set[str],
    employment_type: EmploymentType | None,
    limit: int,
) -> list[JobPosting]:
    try:
        postings: list[JobPosting] = json.loads(
            POSTINGS_PATH.read_text(encoding="utf-8")
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            "The local job posting snapshots are unavailable at data/jobs/job_postings.json."
        ) from exc

    matches: list[tuple[int, JobPosting]] = []
    for posting in postings:
        if employment_type is not None and posting["employment_type"] != employment_type:
            continue
        title_words = _keywords(posting["title"])
        details = " ".join((
            posting["company"], posting["location"],
            posting["employment_type"], posting["summary"],
        ))
        if query_words <= (title_words | _keywords(details)):
            score = 3 * len(query_words & title_words)
            matches.append((score, posting))

    matches.sort(key=lambda match: match[0], reverse=True)
    return [posting for _, posting in matches[:limit]]


@tool
def search_job_postings(
    query: str, employment_type: EmploymentType | None = None, limit: int = 5
) -> list[JobPosting]:
    """Search U.S. job postings in data engineering, software engineering,
    applied AI, and data science. Results include employer links and post dates.

    Uses the Headcount Labs API when HEADCOUNTLABS_API_KEY is configured, and
    falls back to local sample postings otherwise.

    Args:
        query: Short English keywords, such as 'data engineering', 'RAG', or 'data science'.
        employment_type: Optional filter: 'co-op', 'internship', or 'new-grad'.
        limit: Maximum number of matches to return. Must be at least 1.
    """
    query_words = _keywords(query)
    if not query_words:
        raise ValueError("Enter at least one job title, skill, or location keyword.")
    if limit < 1:
        raise ValueError("Set the job posting limit to at least 1.")

    settings = JobSearchSettings()
    if settings.headcountlabs_api_key is not None:
        try:
            return _search_headcountlabs(
                query, query_words, employment_type, limit, settings
            )
        except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
            logger.warning("Headcount Labs search failed, falling back to local data: %s", exc)

    return _search_local_postings(query_words, employment_type, limit)
