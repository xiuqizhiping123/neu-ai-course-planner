import json
from pathlib import Path

import pytest

from course_planner import job_posting_tools
from course_planner.job_posting_tools import search_job_postings
from course_planner.planning_tools import PLANNING_TOOLS


@pytest.fixture
def postings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "job_postings.json"
    monkeypatch.setattr(job_posting_tools, "POSTINGS_PATH", path)
    postings = [
        {
            "id": "data-co-op", "title": "Data Engineering Co-op",
            "location": "Boston, MA", "area": "Data Engineering", "employment_type": "co-op",
            "summary": "Build pipelines with SQL. Apache Kafka is preferred.",
        },
        {
            "id": "data-grad", "title": "Data Engineer, New Grad",
            "location": "Seattle, WA", "area": "Data Engineering", "employment_type": "new-grad",
            "summary": "Build pipelines with SQL and Apache Kafka.",
        },
        {
            "id": "ai-intern", "title": "Applied AI Intern", "location": "New York, NY",
            "area": "Software Engineering", "employment_type": "internship",
            "summary": "Build LLM applications with RAG and add evaluations.",
        },
        {
            "id": "science-grad", "title": "Data Scientist, New Grad", "location": "Seattle, WA",
            "area": "Data Science", "employment_type": "new-grad",
            "summary": "Analyze experiments and work with the data engineering team.",
        },
    ]
    for posting in postings:
        posting.update(
            company="Example Co", source_url=f"https://example.com/jobs/{posting['id']}",
            captured_on="2026-12-15",
        )
    path.write_text(json.dumps(postings), encoding="utf-8")
    return path


def test_registered_search_filters_limits_and_ranks_snapshots(postings_file: Path):
    tool = next(tool for tool in PLANNING_TOOLS if tool.name == "search_job_postings")
    matches = tool.invoke({"query": "DATA ENGINEERING", "limit": 2})
    assert [posting["id"] for posting in matches] == ["data-co-op", "data-grad"]
    assert matches[0]["source_url"] == "https://example.com/jobs/data-co-op"
    assert matches[0]["captured_on"] == "2026-12-15"

    matches = tool.invoke(
        {"query": "Kafka SQL", "employment_type": "co-op"}
    )
    assert len(matches) == 1
    assert matches[0]["employment_type"] == "co-op"
    assert "Apache Kafka is preferred" in matches[0]["summary"]


def test_search_matches_ai_and_data_science_by_skills_and_location(postings_file: Path):
    ai = search_job_postings.invoke({
        "query": "software engineering RAG New York", "employment_type": "internship",
    })
    assert [posting["id"] for posting in ai] == ["ai-intern"]
    science = search_job_postings.invoke({"query": "data science Seattle"})
    assert [posting["id"] for posting in science] == ["science-grad"]


def test_search_returns_no_matches_if_a_keyword_is_missing(postings_file: Path):
    assert search_job_postings.invoke({"query": "SQL Kubernetes"}) == []


def test_missing_local_postings_has_clear_error(postings_file: Path):
    postings_file.unlink()
    with pytest.raises(FileNotFoundError, match="local job posting snapshots are unavailable"):
        search_job_postings.invoke({"query": "data engineering"})


@pytest.mark.parametrize("args", [{"query": " - "}, {"query": "SQL", "limit": 0}])
def test_search_rejects_invalid_query_or_limit(args):
    with pytest.raises(ValueError):
        search_job_postings.invoke(args)
