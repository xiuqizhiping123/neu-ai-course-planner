from typing import Any

import pytest

from course_planner import planning_tools

BOSTON_SES = {"program": "ms-ses", "campus": "Boston"}


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    def rule(course: str, grade: str | None = None) -> dict[str, Any]:
        return {"course": course, "min_grade": grade, "allow_concurrent": False}

    def course(
        code: str, credits: float,
        prerequisite: dict[str, Any] | None = None,
        corequisite: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "course_code": code, "credits_min": credits, "credits_max": credits,
            "prerequisites": {
                "status": "parsed" if prerequisite else "none", "expression": prerequisite,
            },
            "corequisites": {
                "status": "parsed" if corequisite else "none", "expression": corequisite,
            },
        }

    def section(
        code: str, crn: str, campus: str, start: str, end: str
    ) -> dict[str, Any]:
        return {
            "course_code": code, "crn": crn, "campus": campus, "credits": None,
            "term": "202730", "term_name": "Spring 2027 Semester",
            "credits_min": None, "credits_max": None, "seats_available": 1,
            "meetings": [{
                "days": ["monday"], "start_time": start, "end_time": end,
                "start_date": "2027-01-13", "end_date": "2027-05-02",
            }],
        }

    data = {
        "courses": [
            course("INFO 5100", 4, corequisite=rule("INFO 5101")),
            course("INFO 5101", 0, corequisite=rule("INFO 5100")),
            course("CSYE 6200", 4),
            course("CSYE 6225", 4, {
                "op": "OR", "requirements": [
                    rule("INFO 5100", "B-"), rule("CSYE 6200", "B-")
                ]
            }),
        ],
        "sections": [
            section("INFO 5100", "10001", "Boston", "10:00", "11:00"),
            section("INFO 5101", "10002", "Online", "10:00", "11:00"),
            section("INFO 5101", "10003", "Online", "11:00", "12:00"),
            section("INFO 5101", "10004", "Seattle, WA", "12:00", "13:00"),
            section("CSYE 6200", "10005", "Boston", "13:00", "14:00"),
        ],
        "programs": [{
            "program_id": "ms-ses-boston", "campus": "Boston", "option": "coursework",
            "total_required_credits": 32, "minimum_core_grade": "C", "minimum_gpa": 3,
            "required_courses": [{"course_code": "CSYE 6200", "credits": 4}],
            "electives": {
                "subjects": ["CSYE", "INFO"], "excluded_courses": [],
                "minimum_credits": 28, "minimum_credits_by_subject": {"CSYE": 8},
            },
        }],
    }
    monkeypatch.setattr(planning_tools, "load_runtime_data", lambda: data)
    return data


def test_advising_matches_program_campus_and_entry_cohort(catalog: dict[str, Any]):
    catalog["programs"].extend([
        {"program_id": "ms-ses-toronto-project", "campus": "Toronto", "option": "project"},
        {"program_id": "ms-is-seattle", "campus": "Seattle", "option": "coursework"},
        {"program_id": "ms-is-arlington", "campus": "Arlington", "option": "coursework"},
    ])
    tool = next(
        tool for tool in planning_tools.PLANNING_TOOLS
        if tool.name == "get_first_semester_guidance"
    )
    advising = tool.invoke
    toronto = advising({"program": "ms-ses", "campus": "Toronto", "entry_term": "202730"})
    assert toronto["first_semester_guidance"]["required_courses"] == ["CSYE 6200"]
    assert toronto["first_semester_guidance"]["source_pdf"].endswith(
        "ses-welcome-toronto.pdf"
    )

    seattle = advising({"program": "ms-is", "campus": "Seattle", "entry_term": "202730"})
    assert "MS Information Systems" in seattle["program_guidance"]
    assert seattle["first_semester_guidance"]["required_courses"] == [
        "INFO 5100", "INFO 5101",
    ]
    assert "INFO 6215" in seattle["first_semester_guidance"]["recommended_electives"]

    boston = advising({**BOSTON_SES, "entry_term": "202730"})
    assert boston["program_guidance"] == toronto["program_guidance"]
    assert boston.keys() == toronto.keys()
    assert boston["first_semester_guidance"]["source_pdf"] == "docs/ses-welcome.pdf"
    assert advising(BOSTON_SES)["first_semester_guidance"] is None
    assert advising({**BOSTON_SES, "entry_term": "202830"})["first_semester_guidance"] is None
    assert advising({
        "program": "ms-is", "campus": "Arlington", "entry_term": "202730",
    })["first_semester_guidance"] is None


def test_prerequisite_or_distinguishes_unknown_grade_from_failure(catalog: dict[str, Any]):
    check = planning_tools.check_prerequisites.invoke
    request = {"completed_courses": ["info 5100"], "target_course": "CSYE 6225"}
    assert check(request)["eligible"] is None
    assert check({**request, "grades": {"INFO 5100": "C+"}})["eligible"] is False
    result = check({
        **request,
        "completed_courses": ["INFO 5100", "CSYE 6200"],
        "grades": {"INFO 5100": "B-"},
    })
    assert result["eligible"] is True
    assert result["satisfied"] == ["INFO 5100"]
    assert result["missing"] == []


def test_requirements_and_search_show_degree_options_without_selecting_one(catalog):
    coursework = catalog["programs"][0]
    project_course = {"course_code": "CSYE 7945", "credits": 4}
    catalog["programs"].append({
        **coursework, "program_id": "ms-ses-boston-project", "option": "project",
        "required_courses": [*coursework["required_courses"], project_course],
        "electives": {**coursework["electives"], "minimum_credits": 24},
    })
    requirements = planning_tools.get_program_requirements.invoke(BOSTON_SES)
    assert requirements["common_required_courses"] == coursework["required_courses"]
    assert requirements["total_required_credits"] == 32
    assert requirements["options"]["coursework"]["electives"]["minimum_credits"] == 28
    assert requirements["options"]["project"]["additional_required_courses"] == [project_course]

    for row in catalog["courses"]:
        row.update(title="Application Engineering", description="Application design.")
    catalog["courses"][0]["description"] = "Design data pipelines using SQL."
    catalog["courses"][2]["title"] = "Engineering with SQL"
    catalog["courses"].append({
        "course_code": "OTHER 5000", "title": "SQL", "description": "Database design."
    })
    catalog["courses"][0]["catalog_only"] = True

    matches = planning_tools.search_courses.invoke({
        **BOSTON_SES, "keywords": ["SQL", "Airflow"]
    })
    assert [row["course_code"] for row in matches] == ["CSYE 6200", "INFO 5100"]
    assert [row["degree_categories_by_option"] for row in matches] == [
        {"coursework": ["required"], "project": ["required"]},
        {"coursework": ["elective"], "project": ["elective"]},
    ]
    lookup = planning_tools.search_courses.invoke({"course_codes": [" other  5000 "]})
    assert lookup == [catalog["courses"][-1]]


def test_list_sections_filters_by_course_term_and_campus(catalog: dict[str, Any]):
    row = catalog["sections"][0]
    catalog["sections"].extend([
        {**row, "crn": "20001", "term": "202810", "term_name": "Fall 2027 Semester"},
        {**row, "crn": "10007", "section_attributes": ["EDGE"]},
    ])
    args = {"course_codes": ["info 5100", "INFO 5101"], "term": "Spring 2027", "campus": "Boston"}
    tool = planning_tools.list_sections
    assert [row["crn"] for row in tool.invoke(args)["sections"]] == ["10001"]
    result = tool.invoke({**args, "include_online": True})
    assert [row["crn"] for row in result["sections"]] == ["10001", "10002", "10003"]
    assert [row["credits_min"] for row in result["sections"]] == [4, 0, 0]
    assert [row["term"] for row in result["snapshot_terms"]] == ["202730", "202810"]
    assert tool.invoke({**args, "term": "202830"})["sections"] == []
    assert [row["crn"] for row in tool.invoke({**args, "term": "latest"})["sections"]] == [
        "20001",
    ]


def test_plan_finds_online_corequisite_without_conflicts(catalog: dict[str, Any]):
    request = {
        "student_profile": {**BOSTON_SES, "max_credits": 8, "degree_option": "coursework"},
        "proposed_courses": ["INFO 5100", "INFO 5101", "CSYE 6200"],
        "target_term": "202730",
    }
    validate = planning_tools.validate_course_plan.invoke
    result = validate(request)
    assert result["valid"]
    assert result["academic_valid"] is True
    assert result["schedule_status"] == "complete"
    assert [row["crn"] for row in result["sections"]] == ["10001", "10003", "10005"]
    assert result["credits_max"] == 8
    assert result["graduation_progress"]["coursework"]["remaining_total_credits"] == 24
    assert not validate({**request, "student_profile": {**BOSTON_SES, "max_credits": 7}})["valid"]
    conflict = validate({**request, "section_crns": {"INFO 5101": "10002"}})
    assert conflict["valid"] is False
    assert conflict["academic_valid"] is True
    assert conflict["schedule_status"] == "incomplete"
    assert "No section combination avoids time conflicts." in conflict["issues"]
    assert not validate({**request, "proposed_courses": ["INFO 5100"]})["valid"]
    assert not validate({**request, "proposed_courses": ["CSYE 6200", "csye 6200"]})[
        "valid"
    ]


def test_plan_validates_only_the_target_term_and_computes_progress_when_published(catalog):
    request = {
        "student_profile": BOSTON_SES, "proposed_courses": ["CSYE 6200"],
        "target_term": "Fall 2027", "section_crns": {"CSYE 6200": "10005"},
    }
    validate = planning_tools.validate_course_plan.invoke
    result = validate(request)
    assert result["valid"] is False
    assert result["academic_valid"] is True
    assert result["schedule_status"] == "term_unavailable"
    assert result["schedule_complete"] is False
    assert "Spring 2027 Semester (202730)" in result["warnings"][0]
    assert result["sections"] == []
    assert result["checks"]["CSYE 6200"]["eligible"] is True
    assert result["credits_min"] == result["credits_max"] == 4
    assert result["graduation_progress"] is None

    catalog["sections"].append({
        **catalog["sections"][-1], "crn": "20005", "term": "202810",
        "term_name": "Fall 2027 Semester",
    })
    assert not validate(request)["valid"]
    result = validate({**request, "section_crns": {"CSYE 6200": "20005"}})
    assert result["valid"] is True
    assert result["target_term"] == "202810"
    assert set(result["graduation_progress"]) == {"coursework"}
    assert result["graduation_progress"]["coursework"]["remaining_total_credits"] == 28


def test_unpublished_term_checks_requirements_and_catalog_credit_range(catalog):
    advanced_course = next(
        row for row in catalog["courses"] if row["course_code"] == "CSYE 6225"
    )
    advanced_course["credits_min"] = 3
    request = {
        "student_profile": {**BOSTON_SES, "max_credits": 2},
        "proposed_courses": ["CSYE 6225"], "target_term": "Fall 2027",
    }
    validate = planning_tools.validate_course_plan.invoke
    result = validate(request)
    assert result["academic_valid"] is False
    assert result["checks"]["CSYE 6225"]["eligible"] is False
    assert result["credits_min"] == 3
    assert result["credits_max"] == 4
    assert "Minimum planned credits (3) exceed the 2-credit limit." in result["issues"]

    result = validate({
        **request,
        "student_profile": {
            **BOSTON_SES, "max_credits": 3,
            "completed_courses": ["CSYE 6200"], "grades": {"CSYE 6200": "B"},
        },
    })
    assert result["academic_valid"] is True
    assert result["schedule_status"] == "term_unavailable"
    assert "Confirm variable credits within the 3-credit limit." in result["warnings"]


def test_tool_argument_validation(catalog: dict[str, Any]):
    check = planning_tools.check_prerequisites.invoke
    validate = planning_tools.validate_course_plan.invoke

    with pytest.raises(ValueError, match="target_course"):
        check({"completed_courses": [], "target_course": "   "})

    with pytest.raises(ValueError, match="Invalid grade"):
        check({
            "completed_courses": ["INFO 5100"],
            "target_course": "CSYE 6225",
            "grades": {"INFO 5100": "85"},
        })

    request = {"student_profile": BOSTON_SES, "target_term": "202730"}
    with pytest.raises(ValueError, match="proposed_courses"):
        validate({**request, "proposed_courses": []})

    with pytest.raises(ValueError):
        validate({
            **request, "student_profile": {**BOSTON_SES, "max_credits": True},
            "proposed_courses": ["CSYE 6200"],
        })

    with pytest.raises(ValueError):
        validate({
            **request, "student_profile": {**BOSTON_SES, "unknown_field": 1},
            "proposed_courses": ["CSYE 6200"],
        })


def test_msis_sections_and_electives_follow_program_campus(catalog: dict[str, Any]):
    course = next(row for row in catalog["courses"] if row["course_code"] == "CSYE 6200")
    catalog["courses"].extend({**course, "course_code": code} for code in (
        "INFO 5200", "MUST 5510", "MUST 5973",
    ))
    boston = catalog["sections"][0]
    catalog["sections"].extend([
        {**boston, "campus": "Arlington", "crn": "10006"},
        {**boston, "campus": "Online", "crn": "10007", "section_attributes": ["EDGE"]},
    ])
    for campus in ("Boston", "Arlington"):
        catalog["programs"].append({
            "program_id": f"ms-is-{campus.lower()}", "campus": campus, "option": "coursework",
            "total_required_credits": 32, "minimum_core_grade": "C", "minimum_gpa": 3,
            "required_courses": [
                {"course_code": "INFO 5100", "credits": 4},
                {"course_code": "INFO 5101", "credits": 0},
            ],
            "electives": {
                "subjects": ["CSYE", "INFO"], "minimum_credits": 28,
                "minimum_credits_by_subject": {"INFO": 16},
                "excluded_courses": ["INFO 5200"] if campus == "Boston" else [],
                "included_courses": ["MUST 5510"] if campus == "Boston" else [],
            },
        })
    request = {"proposed_courses": ["INFO 5100", "INFO 5101"], "target_term": "202730"}
    validate = planning_tools.validate_course_plan.invoke
    for campus, expected_crn, other_crn, remaining_info in (
        ("Boston", "10001", "10006", 16),
        ("Arlington", "10006", "10001", 12),
    ):
        profile = {
            "program": "ms-is", "campus": campus, "degree_option": "coursework",
            "completed_courses": ["INFO 5200", "MUST 5510", "MUST 5973"],
        }
        result = validate({**request, "student_profile": profile})
        assert result["valid"]
        assert result["sections"][0]["crn"] == expected_crn
        progress = result["graduation_progress"]["coursework"]
        assert progress["remaining_elective_credits"] == 24
        assert progress["remaining_elective_credits_by_subject"] == {"INFO": remaining_info}
        for unavailable in (other_crn, "10007"):
            assert not validate({
                **request, "student_profile": profile,
                "section_crns": {"INFO 5100": unavailable},
            })["valid"]


def test_toronto_ses_project_does_not_double_count_restricted_credits(catalog: dict[str, Any]):
    course = next(row for row in catalog["courses"] if row["course_code"] == "CSYE 6200")
    catalog["courses"].extend({**course, "course_code": code} for code in (
        "CSYE 7200", "CSYE 7215", "CSYE 7220",
    ))
    catalog["programs"].append({
        **catalog["programs"][0], "program_id": "ms-ses-toronto-project",
        "campus": "Toronto", "option": "project",
        "total_required_credits": 20,
        "electives": {
            "subjects": [], "excluded_courses": [],
            "included_courses": ["CSYE 7220"],
            "minimum_credits": 16, "minimum_credits_by_subject": {},
            "restricted_electives": {
                "minimum_credits": 4,
                "courses": ["CSYE 7200", "CSYE 7215", "CSYE 7220"],
            },
        },
    })
    catalog["sections"].append({**catalog["sections"][-1], "campus": "Toronto"})
    toronto = {"program": "ms-ses", "campus": "Toronto"}
    requirements = planning_tools.get_program_requirements.invoke(toronto)
    assert requirements["options"]["project"]["electives"]["restricted_electives"][
        "minimum_credits"
    ] == 4
    matches = planning_tools.search_courses.invoke({
        **toronto, "degree_option": "project", "course_codes": ["CSYE 7200", "CSYE 7220"],
    })
    assert [row["degree_categories_by_option"] for row in matches] == [
        {"project": ["restricted_elective"]}, {"project": ["elective", "restricted_elective"]},
    ]
    for completed, remaining, restricted in (
        ([], 16, 4),
        (["CSYE 7220"], 12, 0),
        (["CSYE 7200", "CSYE 7215"], 12, 0),
        (["CSYE 7200", "CSYE 7220"], 8, 0),
    ):
        result = planning_tools.validate_course_plan.invoke({
            "student_profile": {**toronto, "degree_option": "project", "completed_courses": completed},
            "proposed_courses": ["CSYE 6200"],
            "target_term": "202730",
        })
        assert result["valid"]
        progress = result["graduation_progress"]["project"]
        assert progress["remaining_elective_credits"] == remaining
        assert progress["remaining_total_credits"] == remaining
        assert progress["remaining_restricted_elective_credits"] == restricted


def test_plan_computes_graduation_progress_for_all_options_when_unconfirmed(
    catalog: dict[str, Any],
):
    course = next(row for row in catalog["courses"] if row["course_code"] == "CSYE 6200")
    catalog["courses"].extend({**course, "course_code": code} for code in (
        "CSYE 7945", "CSYE 7990",
    ))
    base = catalog["programs"][0]
    catalog["programs"].extend([
        {
            **base, "program_id": "ms-ses-boston-project", "option": "project",
            "required_courses": [*base["required_courses"], {"course_code": "CSYE 7945", "credits": 4}],
            "electives": {**base["electives"], "minimum_credits": 24},
        },
        {
            **base, "program_id": "ms-ses-boston-thesis", "option": "thesis",
            "required_courses": [*base["required_courses"], {"course_code": "CSYE 7990", "credits": 4}],
            "electives": {**base["electives"], "minimum_credits": 24, "minimum_credits_by_subject": {}},
        },
    ])
    validate = planning_tools.validate_course_plan.invoke
    result = validate({
        "student_profile": BOSTON_SES,
        "proposed_courses": ["CSYE 6200"],
        "target_term": "202730",
    })
    assert result["valid"]
    progress = result["graduation_progress"]
    assert set(progress) == {"coursework", "project", "thesis"}
    assert progress["coursework"]["missing_core_courses"] == []
    assert progress["coursework"]["remaining_total_credits"] == 28
    assert progress["coursework"]["remaining_elective_credits"] == 28
    assert progress["project"]["missing_core_courses"] == ["CSYE 7945"]
    assert progress["project"]["remaining_elective_credits"] == 24
    assert progress["thesis"]["missing_core_courses"] == ["CSYE 7990"]
    assert progress["thesis"]["remaining_elective_credits_by_subject"] == {}

    confirmed = validate({
        "student_profile": {**BOSTON_SES, "degree_option": "project"},
        "proposed_courses": ["CSYE 6200"],
        "target_term": "202730",
    })
    assert set(confirmed["graduation_progress"]) == {"project"}
