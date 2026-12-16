import io
import json
import urllib.error
from pathlib import Path

import pytest

from course_planner import job_posting_tools
from course_planner.config import JobSearchSettings
from course_planner.job_posting_tools import search_job_postings
from course_planner.planning_tools import PLANNING_TOOLS


@pytest.fixture(autouse=True)
def disable_live_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        job_posting_tools,
        "JobSearchSettings",
        lambda: JobSearchSettings(_env_file=None, headcountlabs_api_key=None),  # type: ignore[call-arg]
    )


@pytest.fixture
def postings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "job_postings.json"
    monkeypatch.setattr(job_posting_tools, "POSTINGS_PATH", path)
    postings = [
        {
            "id": "data-co-op", "title": "Data Engineering Co-op",
            "location": "Boston, MA", "employment_type": "co-op",
            "summary": "Build pipelines with SQL. Apache Kafka is preferred.",
        },
        {
            "id": "data-grad", "title": "Data Engineer, New Grad",
            "location": "Seattle, WA", "employment_type": "new-grad",
            "summary": "Build pipelines with SQL and Apache Kafka.",
        },
        {
            "id": "ai-intern", "title": "Applied AI Intern", "location": "New York, NY",
            "employment_type": "internship",
            "summary": "Build software engineering LLM applications with RAG and add evaluations.",
        },
        {
            "id": "science-grad", "title": "Data Scientist, New Grad", "location": "Seattle, WA",
            "employment_type": "new-grad",
            "summary": "Analyze experiments and work with the data engineering team.",
        },
    ]
    for posting in postings:
        posting.update(
            company="Example Co", url=f"https://example.com/jobs/{posting['id']}",
            posted_at="2026-12-15",
        )
    path.write_text(json.dumps(postings), encoding="utf-8")
    return path


def test_registered_search_filters_limits_and_ranks_local_postings(postings_file: Path):
    tool = next(tool for tool in PLANNING_TOOLS if tool.name == "search_job_postings")
    matches = tool.invoke({"query": "DATA ENGINEERING", "limit": 2})
    assert [posting["id"] for posting in matches] == ["data-co-op", "data-grad"]
    assert matches[0]["url"] == "https://example.com/jobs/data-co-op"
    assert matches[0]["posted_at"] == "2026-12-15"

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


def test_headcountlabs_api_normalizes_and_filters_results(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        job_posting_tools,
        "JobSearchSettings",
        lambda: JobSearchSettings(_env_file=None, headcountlabs_api_key="test-key"),  # type: ignore[call-arg]
    )
    captured: dict[str, object] = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["auth"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        payload = {
            "data": [
                {
                    "job_id": "hc-1",
                    "title": {"state": "known", "value": "Data Engineer Co-op (Spring 2027)"},
                    "employer_name": {"state": "known", "value": "Acme Corp"},
                    "locations": [
                        {
                            "state": "known",
                            "value": {"city": "Boston", "region": "MA", "country": "US"},
                        }
                    ],
                    "job_updated_at": "2026-12-10T12:00:00Z",
                    "description": {
                        "state": "known",
                        "value": (
                            "About our company culture and mission. " * 20
                            + "Qualifications: Build SQL and Python ETL pipelines. "
                            + "Additional benefits and EEO details. " * 60
                        ),
                    },
                    "postings": [
                        {
                            "posting_status": "listed",
                            "posting_url": {
                                "state": "known",
                                "value": "https://acme.example/jobs/hc-1",
                            },
                        }
                    ],
                },
                {
                    "job_id": "hc-2",
                    "title": {"state": "known", "value": "Senior Data Engineer"},
                    "employer_name": {"state": "known", "value": "Other Corp"},
                    "locations": [
                        {
                            "state": "known",
                            "value": {"city": "Austin", "region": "TX", "country": "US"},
                        }
                    ],
                    "job_updated_at": "2026-12-11T00:00:00Z",
                    "description": {"state": "known", "value": "Not a co-op."},
                    "postings": [
                        {
                            "posting_status": "listed",
                            "posting_url": {
                                "state": "known",
                                "value": "https://other.example/jobs/hc-2",
                            },
                        }
                    ],
                },
            ]
        }
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(job_posting_tools.urllib.request, "urlopen", fake_urlopen)
    results = search_job_postings.invoke({
        "query": "data engineering", "employment_type": "co-op", "limit": 5,
    })

    assert captured["auth"] == "Bearer test-key"
    assert "country=US" in str(captured["url"])
    assert len(results) == 1
    assert results[0]["id"] == "hc-1"
    assert results[0]["company"] == "Acme Corp"
    assert results[0]["location"] == "Boston, MA, US"
    assert results[0]["employment_type"] == "co-op"
    assert results[0]["url"] == "https://acme.example/jobs/hc-1"
    assert results[0]["posted_at"] == "2026-12-10"
    assert len(results[0]["summary"]) <= job_posting_tools.MAX_SUMMARY_CHARS
    assert "Qualifications: Build SQL and Python ETL pipelines." in results[0]["summary"]
    assert results[0]["summary"].endswith("...")


def test_headcountlabs_api_error_falls_back_to_local_postings(
    postings_file: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        job_posting_tools,
        "JobSearchSettings",
        lambda: JobSearchSettings(_env_file=None, headcountlabs_api_key="test-key"),  # type: ignore[call-arg]
    )

    def failing_urlopen(request, timeout):
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(job_posting_tools.urllib.request, "urlopen", failing_urlopen)
    results = search_job_postings.invoke({"query": "Kafka SQL", "employment_type": "co-op"})
    assert [posting["id"] for posting in results] == ["data-co-op"]


@pytest.mark.parametrize("args", [{"query": " - "}, {"query": "SQL", "limit": 0}])
def test_search_rejects_invalid_query_or_limit(args):
    with pytest.raises(ValueError):
        search_job_postings.invoke(args)
