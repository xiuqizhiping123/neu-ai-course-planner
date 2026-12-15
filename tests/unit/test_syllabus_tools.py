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
    (snapshot / "syllabi.json").write_text(
        json.dumps({"term": "202730", "sections": rows}), encoding="utf-8"
    )
    return snapshot


def test_coursework_omits_recognized_template_and_keeps_project_and_pages(snapshot):
    path = snapshot / "text" / "35409.txt"
    path.write_text(
        "Course Description\nBuild Java applications.\n\f\n\n\f\n"
        "Library Services\nThe Northeastern University Library is a resource.\n\n"
        "Studio Deliverable\nWeek    Topic\n3       API demo\n\f\n",
        encoding="utf-8",
    )
    tool = next(tool for tool in PLANNING_TOOLS if tool.name == "read_syllabus")
    args = {"term": "202730", "crn": "35409"}
    full = tool.invoke(args)
    coursework = tool.invoke({**args, "view": "coursework"})

    assert "Library Services" in full["pages"][1]["text"]
    assert coursework["source_url"].endswith("/35409.pdf")
    assert coursework["omitted_blocks"] == 1
    assert coursework["pages"] == [
        {"page": 1, "text": "Course Description\nBuild Java applications."},
        {"page": 3, "text": "Studio Deliverable\nWeek    Topic\n3       API demo"},
    ]


def test_missing_syllabus_statuses_and_legacy_text(snapshot):
    tool = syllabus_tools.read_syllabus
    for term, crn, status in (
        ("202830", "35409", "no_snapshot"),
        ("202730", "99999", "section_not_found"),
        ("202730", "35412", "text_unavailable"),
        ("202730", "35417", "failed"),
        ("202730", "35418", "not_listed"),
    ):
        assert tool.invoke({"term": term, "crn": crn})["status"] == status

    (snapshot / "text" / "35412.txt").write_text(
        "Course Description\nBuild Java applications.\n", encoding="utf-8"
    )
    result = tool.invoke({"term": "202730", "crn": "35412", "view": "coursework"})
    assert result["status"] == "available"
    assert result["pages"] == [
        {"page": None, "text": "Course Description\nBuild Java applications."},
    ]
