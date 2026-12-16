"""Search local snapshots of U.S. job postings for course planning."""

import json
import re
from typing import Literal, TypedDict

from langchain_core.tools import tool

from course_planner.catalog_data import DEFAULT_DATA_ROOT

POSTINGS_PATH = DEFAULT_DATA_ROOT.parent / "jobs" / "job_postings.json"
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
    area: str
    employment_type: EmploymentType
    source_url: str
    captured_on: str
    summary: str


def _keywords(text: str) -> set[str]:
    normalized = re.sub(r"\bco[\s-]?ops?\b", "coop", text.casefold())
    words = (match.group() for match in re.finditer(r"[^\W_]+(?:\+\+|#)?", normalized))
    return {KEYWORD_ALIASES.get(word, word) for word in words}


@tool
def search_job_postings(
    query: str, employment_type: EmploymentType | None = None, limit: int = 5
) -> list[JobPosting]:
    """Search U.S. job snapshots in data engineering, software engineering,
    applied AI, and data science. Results include employer links and capture dates.

    Every query keyword must appear in the searchable text. Title matches rank
    highest. The snapshots describe employer requirements as captured.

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
            posting["company"], posting["location"], posting["area"],
            posting["employment_type"], posting["summary"],
        ))
        if query_words <= (title_words | _keywords(details)):
            score = 3 * len(query_words & title_words)
            matches.append((score, posting))

    matches.sort(key=lambda match: match[0], reverse=True)
    return [posting for _, posting in matches[:limit]]
