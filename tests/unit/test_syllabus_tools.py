import json
from pathlib import Path

import pytest

from course_planner import syllabus_tools
from course_planner.planning_tools import PLANNING_TOOLS


@pytest.fixture
def snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(syllabus_tools, "SYLLABUS_ROOT", tmp_path)
    snapshot = tmp_path / "20261214T232203.062474Z"
    (snapshot / "text").mkdir(parents=True)
    rows = [
        {
            "crn": crn, "course_code": "INFO 5100", "campus": "Boston",
            "status": status,
        }
        for crn, status in (
            ("35409", "downloaded"), ("35412", "downloaded"),
            ("35417", "failed"), ("35418", "not_listed"),
        )
    ]
    rows[0]["url"] = "http://newton.neu.edu:8080/syllabusrepo/35409.pdf"
    monkeypatch.setattr(
        syllabus_tools, "load_runtime_sections",
        lambda: [{"term": "202730", "crn": row["crn"]} for row in rows],
    )
    (snapshot / "syllabi.json").write_text(
        json.dumps({"term": "202730", "sections": rows}), encoding="utf-8"
    )
    return snapshot


def test_read_syllabus_without_keywords_reads_full_text_and_keeps_pages(snapshot):
    path = snapshot / "text" / "35409.txt"
    path.write_text(
        "Course Description\nBuild Java applications.\n\f\n\n\f\n"
        "Library Services\nThe Northeastern University Library is a resource.\n\n"
        "Studio Deliverable\nWeek    Topic\n3       API demo\n\f\n",
        encoding="utf-8",
    )
    tool = next(tool for tool in PLANNING_TOOLS if tool.name == "read_syllabus")
    full = tool.invoke({"crn": "35409"})

    assert full["term"] == "202730"
    assert "Library Services" in full["pages"][1]["text"]
    assert full["source_url"].endswith("/35409.pdf")
    assert [page["page"] for page in full["pages"]] == [1, 3]


def test_missing_syllabus_statuses_and_legacy_text(snapshot):
    tool = syllabus_tools.read_syllabus
    for crn, status in (
        ("99999", "section_not_found"),
        ("35412", "text_unavailable"),
        ("35417", "failed"),
        ("35418", "not_listed"),
    ):
        assert tool.invoke({"crn": crn})["status"] == status

    (snapshot / "text" / "35412.txt").write_text(
        "Course Description\nBuild Java applications.\n", encoding="utf-8"
    )
    result = tool.invoke({"crn": "35412"})
    assert result["status"] == "available"
    assert result["pages"] == [
        {"page": None, "text": "Course Description\nBuild Java applications."},
    ]


def test_read_syllabus_with_keywords_returns_bounded_context_on_the_matching_page(snapshot):
    path = snapshot / "text" / "35409.txt"
    path.write_text(
        "Library Services The Northeastern University Library mentions Airflow.\f\n"
        + "Project background. " * 180
        + "The final project uses Apache Spark for event processing. "
        + "Project details. " * 180,
        encoding="utf-8",
    )
    tool = next(tool for tool in PLANNING_TOOLS if tool.name == "read_syllabus")
    args = {"crn": "35409"}
    result = tool.invoke({**args, "keywords": ["Spark", "Airflow"]})
    assert result["status"] == "available"
    assert result["source_url"].endswith("/35409.pdf")
    assert "pages" not in result
    (excerpt,) = result["excerpts"]
    assert excerpt["page"] == 2
    assert "The final project uses Apache Spark" in excerpt["text"]
    assert len(excerpt["text"]) <= 600

    result = tool.invoke({**args, "keywords": ["Airflow"]})
    assert result["status"] == "no_matches"
    assert result["excerpts"] == []


def test_read_syllabus_ignores_other_terms_with_the_same_crn(snapshot, monkeypatch):
    (snapshot / "text" / "35409.txt").write_text("Old syllabus.", encoding="utf-8")
    monkeypatch.setattr(
        syllabus_tools, "load_runtime_sections", lambda: [{"term": "202810", "crn": "35409"}]
    )

    result = syllabus_tools.read_syllabus.invoke({"crn": "35409"})
    assert result == {"crn": "35409", "term": "202810", "status": "no_snapshot"}
