"""Deterministic tools for published Coursework programs and their sections."""

import json
import re
from collections import Counter, defaultdict
from datetime import date
from typing import Any, Literal

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from course_planner.catalog_data import DEFAULT_DATA_ROOT, is_elective, load_runtime_data
from course_planner.job_posting_tools import search_job_postings
from course_planner.syllabus_tools import read_syllabus

ProgramName = Literal["ms-is", "ms-ses"]
DegreeOption = Literal["coursework", "project", "thesis"]
ADVISING_ROOT = DEFAULT_DATA_ROOT.parent / "advising"
GRADE_RANK = {
    grade: index
    for index, grade in enumerate(
        ("F", "D-", "D", "D+", "C-", "C", "C+", "B-", "B", "B+", "A-", "A", "A+")
    )
}
WEEKDAYS = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
)


class StudentProfile(BaseModel):
    """Student academic context used to validate a proposed term schedule."""

    model_config = ConfigDict(extra="forbid")

    completed_courses: list[str] = Field(
        default_factory=list,
        description="Course codes already completed, e.g. ['CSYE 6200', 'INFO 6205'].",
    )
    grades: dict[str, str] = Field(
        default_factory=dict,
        description="Optional mapping from course code to letter grade (F through A+).",
    )
    max_credits: StrictInt | StrictFloat | None = Field(
        default=9,
        ge=0,
        description="Optional maximum credit limit for the term (nonnegative number).",
    )
    program: ProgramName
    campus: str
    degree_option: DegreeOption | None = Field(
        default=None, description="Student's confirmed degree option, if known."
    )


def _code(value: str) -> str:
    return " ".join(value.upper().split())


def _transcript(
    completed_courses: list[str], grades: dict[str, str] | None
) -> dict[str, str | None]:
    normalized_grades: dict[str, str] = {}
    for code, grade in (grades or {}).items():
        norm_code = _code(code)
        if not norm_code:
            raise ValueError("Course codes in grades must be non-empty.")
        norm_grade = grade.strip().upper()
        if norm_grade not in GRADE_RANK:
            valid = ", ".join(GRADE_RANK)
            raise ValueError(
                f"Invalid grade {grade!r} for {norm_code}; expected one of: {valid}."
            )
        normalized_grades[norm_code] = norm_grade
    codes = []
    for raw in completed_courses:
        norm = _code(raw)
        if not norm:
            raise ValueError("completed_courses must not contain empty course codes.")
        codes.append(norm)
    return {code: normalized_grades.get(code) for code in codes}


def _program_options(
    data: dict[str, Any], program: ProgramName, campus: str
) -> dict[str, dict[str, Any]]:
    base_id = f"{program}-{'-'.join(campus.casefold().split())}"
    option_ids = {base_id, f"{base_id}-project", f"{base_id}-thesis"}
    options = {row["option"]: row for row in data["programs"] if row["program_id"] in option_ids}
    if not options:
        raise ValueError(f"No published requirements for {program} at {campus!r}.")
    return options


def _select_options(
    options: dict[str, dict[str, Any]], degree_option: DegreeOption | None
) -> dict[str, dict[str, Any]]:
    if degree_option is None:
        return options
    if degree_option not in options:
        available = ", ".join(sorted(options))
        raise ValueError(f"Degree option {degree_option!r} is unavailable. Options: {available}.")
    return {degree_option: options[degree_option]}


def _common_required_courses(options: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    first = next(iter(options.values()))
    return [
        course for course in first["required_courses"]
        if all(course in row["required_courses"] for row in options.values())
    ]


def _credit_range(
    course: dict[str, Any], section: dict[str, Any] | None = None
) -> tuple[float, float]:
    if section is None:
        return course["credits_min"], course["credits_max"]
    if section["credits"] is not None:
        return section["credits"], section["credits"]
    low, high = section["credits_min"], section["credits_max"]
    if low is None:
        low = course["credits_min"]
    if high is None:
        high = max(low, course["credits_max"])
    return low, high


def _sections(
    data: dict[str, Any], campus: str, include_online: bool = True
) -> list[dict[str, Any]]:
    campuses = {campus.strip().casefold()}
    if include_online:
        campuses.add("online")
    return [
        row for row in data["sections"]
        if row["campus"].casefold() in campuses
        and "EDGE" not in row.get("section_attributes", [])
    ]


def _term_key(term: str) -> str:
    return " ".join(term.casefold().split()).removesuffix(" semester")


def _matching_term_codes(terms: dict[str, str | None], term: str) -> set[str]:
    key = _term_key(term)
    return {code for code, name in terms.items() if key in (code, _term_key(name or ""))}


def _degree_categories(
    code: str, core: set[str], electives: dict[str, Any]
) -> list[str]:
    if code in core:
        return ["required"]
    categories = []
    if is_elective(code, electives):
        categories.append("elective")
    restricted = electives.get("restricted_electives")
    if restricted is not None and code in restricted["courses"]:
        categories.append("restricted_elective")
    return categories


@tool
def get_program_requirements(program: ProgramName, campus: str) -> dict[str, Any]:
    """Return shared requirements and the rules for every published degree option.

    Args:
        program: 'ms-is' for MSIS or 'ms-ses' for MS-SES.
        campus: Home campus, such as 'Boston' or 'Toronto'.

    Each option's requirements combine the shared requirements with its additional
    required courses and option-specific rules. The result describes all options.
    """
    options = _program_options(load_runtime_data(), program, campus)
    first = next(iter(options.values()))
    common_required = _common_required_courses(options)
    option_fields = {"program_id", "option", "required_courses", "electives"}
    shared = {
        key: value for key, value in first.items() if key not in option_fields
        and all(key in row and row[key] == value for row in options.values())
    }
    return {
        "program": program,
        "common_required_courses": common_required,
        **shared,
        "options": {
            option: {
                **{
                    key: value for key, value in row.items()
                    if key not in shared and key not in {"program_id", "option", "required_courses"}
                },
                "additional_required_courses": [
                    course for course in row["required_courses"] if course not in common_required
                ],
            }
            for option, row in options.items()
        },
    }


@tool
def search_courses(
    keywords: list[str] | None = None,
    course_codes: list[str] | None = None,
    program: ProgramName | None = None,
    campus: str | None = None,
    degree_option: DegreeOption | None = None,
) -> list[dict[str, Any]]:
    """Look up catalog courses by topic or exact course code.

    Supply either keywords or course codes. Keyword searches return up to eight
    courses. With a program and campus, results include eligibility by degree
    option. Supply degree_option only when the student has confirmed it.

    Args:
        keywords: Short English skills, topics, or course codes. Any can match.
        course_codes: Exact catalog course codes, such as ['CSYE 6200'].
        program: Optional 'ms-is' or 'ms-ses'.
        campus: Home campus. Supply together with program.
        degree_option: Optional confirmed option: 'coursework', 'project', or 'thesis'.
    """
    phrases = {" ".join(term.casefold().split()) for term in keywords or [] if term.strip()}
    codes = {_code(code) for code in course_codes or []}
    if "" in codes or bool(phrases) == bool(codes):
        raise ValueError("Provide either non-empty keywords or non-empty course codes.")
    if (program is None) != (campus is None) or (program is None and degree_option is not None):
        raise ValueError("Provide program and campus together for degree eligibility.")
    patterns = [
        re.compile(
            r"(?<!\w)" + r"[\s-]+".join(map(re.escape, phrase.split())) + r"(?!\w)"
        )
        for phrase in sorted(phrases)
    ]
    data = load_runtime_data()
    options = (
        _select_options(_program_options(data, program, campus), degree_option)
        if program is not None and campus is not None else {}
    )
    rules = {
        option: ({course["course_code"] for course in row["required_courses"]}, row["electives"])
        for option, row in options.items()
    }
    ranked: list[tuple[int, dict[str, Any]]] = []
    for course in data["courses"]:
        code = course["course_code"]
        score = int(code in codes)
        if patterns:
            title_and_code = f"{code} {course['title']}".casefold()
            description = (course.get("description") or "").casefold()
            for pattern in patterns:
                if pattern.search(title_and_code):
                    score += 2
                elif pattern.search(description):
                    score += 1
        if not score:
            continue
        if rules:
            eligibility = {
                option: categories for option, (core, electives) in rules.items()
                if (categories := _degree_categories(code, core, electives))
            }
            if not eligibility:
                continue
            course = {**course, "degree_categories_by_option": eligibility}
        ranked.append((score, course))
    ranked.sort(key=lambda item: (-item[0], item[1]["course_code"]))
    return [course for _, course in (ranked[:8] if patterns else ranked)]


@tool
def list_sections(
    course_codes: list[str], term: str, campus: str, include_online: bool = False
) -> dict[str, Any]:
    """List published sections for specific courses, one term, and one campus.

    The result includes snapshot_terms so callers can distinguish an unpublished
    term from a published term with no matching sections. Seats reflect the snapshot.

    Args:
        course_codes: Exact course codes for the selected courses.
        term: Banner term code or name, e.g. '202730' or 'Spring 2027'. Use
            'latest' to find sections for syllabus reference when no term is known.
        campus: Published campus name, e.g. 'Boston'.
        include_online: Include Online sections alongside the selected campus.
    """
    codes = {_code(code) for code in course_codes}
    if not codes or "" in codes or not term.strip() or not campus.strip():
        raise ValueError("Provide course codes, a term, and a campus.")
    data = load_runtime_data()
    terms = {row["term"]: row.get("term_name") for row in data["sections"]}
    term_codes = sorted(terms)
    if _term_key(term) == "latest":
        matching_terms = set(term_codes[-1:])
    else:
        matching_terms = _matching_term_codes(terms, term)
    catalog = {row["course_code"]: row for row in data["courses"]}
    sections = []
    for row in _sections(data, campus, include_online):
        code = row["course_code"]
        if code in codes and row["term"] in matching_terms:
            low, high = _credit_range(catalog[code], row)
            sections.append({**row, "credits_min": low, "credits_max": high})
    return {
        "sections": sections,
        "snapshot_terms": [
            {"term": code, "term_name": terms[code]} for code in term_codes
        ],
    }


@tool
def get_first_semester_guidance(
    program: ProgramName, campus: str, entry_term: str | None = None
) -> dict[str, Any]:
    """Read first-semester course recommendations for a specific intake.

    Args:
        program: 'ms-is' for MSIS or 'ms-ses' for MS-SES.
        campus: Home campus, such as 'Boston' or 'Toronto'.
        entry_term: Six-digit Banner term when the student entered the program.
            Omit when unknown. Spring 2027 is '202730'.
    """
    if entry_term is not None:
        entry_term = entry_term.strip()
        if not re.fullmatch(r"[0-9]{6}", entry_term):
            raise ValueError("Use a six-digit Banner entry term, e.g. '202730'.")
    options = _program_options(load_runtime_data(), program, campus)
    program_row = next(iter(options.values()))
    base_id = program_row["program_id"].removesuffix("-project").removesuffix("-thesis")
    template = "ses-advising.txt" if program == "ms-ses" else "info-advising.txt"
    guides = json.loads((ADVISING_ROOT / "campus-advising.json").read_bytes())
    cohort = guides["entry_terms"].get(entry_term, {}).get(base_id)
    return {
        "program": program,
        "campus": program_row["campus"],
        "entry_term": entry_term,
        "program_guidance": (ADVISING_ROOT / template).read_text(encoding="utf-8"),
        "first_semester_guidance": cohort,
    }


def _evaluate(
    expression: dict[str, Any],
    transcript: dict[str, str | None],
    planned: set[str],
    corequisite: bool,
) -> dict[str, Any]:
    if "op" in expression:
        children = [
            _evaluate(child, transcript, planned, corequisite)
            for child in expression["requirements"]
        ]
        outcomes = [child["eligible"] for child in children]
        if expression["op"] == "AND":
            eligible = False if False in outcomes else (
                None if None in outcomes else True)
        else:
            eligible = True if True in outcomes else None if None in outcomes else False
        return {"op": expression["op"], "eligible": eligible, "requirements": children}

    course, minimum = expression["course"], expression["min_grade"]
    grade = transcript.get(course)
    if (
        course in transcript
        and grade != "F"
        and (
        minimum is None
        or (grade in GRADE_RANK and GRADE_RANK[grade] >= GRADE_RANK[minimum])
    )
    ):
        return {**expression, "eligible": True, "status": "completed"}
    if course in planned and (corequisite or expression["allow_concurrent"]):
        return {**expression, "eligible": True, "status": "concurrent"}
    if course in transcript and grade not in GRADE_RANK and minimum is not None:
        return {**expression, "eligible": None, "status": "grade_required"}
    status = "grade_too_low" if course in transcript else "missing_course"
    return {**expression, "eligible": False, "status": status}


def _leaves(result: dict[str, Any]) -> list[dict[str, Any]]:
    if "requirements" not in result:
        return [result] if "course" in result else []
    children = result["requirements"]
    if result["op"] == "OR" and result["eligible"] is not False:
        eligible = result["eligible"]
        children = [child for child in children if child["eligible"] == eligible]
    return [leaf for child in children for leaf in _leaves(child)]


def _check(
    course: dict[str, Any],
    transcript: dict[str, str | None],
    planned: set[str],
) -> dict[str, Any]:
    rules = {}
    for key in ("prerequisites", "corequisites"):
        rule = course[key]
        if rule["status"] == "none":
            rules[key] = {"eligible": True}
        elif rule["status"] == "parsed":
            rules[key] = _evaluate(
                rule["expression"], transcript, planned, key == "corequisites"
            )
        else:
            rules[key] = {
                "eligible": None, "status": "needs_review", "raw": rule["raw"],
            }
    outcomes = [rule["eligible"] for rule in rules.values()]
    eligible = False if False in outcomes else None if None in outcomes else True
    leaves = [leaf for rule in rules.values() for leaf in _leaves(rule)]
    return {
        "eligible": eligible,
        "reason": {
            True: "Course requirements are satisfied or permitted concurrently.",
            False: "One or more course requirements are unmet.",
            None: "More information is needed to verify course requirements.",
        }[eligible],
        "satisfied": sorted({
            leaf["course"] for leaf in leaves if leaf["eligible"] is True
        }),
        "missing": sorted({
            leaf["course"] for leaf in leaves if leaf["eligible"] is not True
        }),
        "rules": rules,
    }


@tool
def check_prerequisites(
    completed_courses: list[str],
    target_course: str,
    grades: dict[str, str] | None = None,
    planned_courses: list[str] | None = None,
) -> dict[str, Any]:
    """Check prerequisite and corequisite eligibility for a single target course.

    Args:
        completed_courses: Course codes already completed (e.g., ``['INFO 5100']``).
        target_course: Target course code to check (e.g., ``'CSYE 6225'``).
        grades: Optional mapping from course code to letter grade (``F`` through ``A+``).
        planned_courses: Optional list of courses planned concurrently this term.

    Returns:
        Dictionary containing ``eligible`` (``True``, ``False``, or ``None`` when
        a required grade or manual review is missing), ``reason``, ``satisfied``,
        ``missing``, and detailed ``rules`` breakdown.
    """
    code = _code(target_course)
    if not code:
        raise ValueError("target_course must be a non-empty course code.")
    data = load_runtime_data()
    transcript = _transcript(completed_courses, grades)
    planned = set()
    for course in planned_courses or []:
        norm = _code(course)
        if not norm:
            raise ValueError("planned_courses must not contain empty course codes.")
        if norm != code:
            planned.add(norm)
    for course in data["courses"]:
        if course["course_code"] == code:
            return _check(course, transcript, planned)
    return {
        "eligible": None, "satisfied": [], "missing": [],
        "reason": f"No published course rules for {code}.", "rules": {},
    }


def _timed(meeting: dict[str, Any]) -> bool:
    return bool(meeting["days"] and meeting["start_time"] and meeting["end_time"])


def _conflict(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if not _timed(left) or not _timed(right):
        return False
    days = set(left["days"]) & set(right["days"])
    if not days or max(left["start_time"], right["start_time"]) >= min(
        left["end_time"], right["end_time"]
    ):
        return False
    starts = [row["start_date"] for row in (left, right) if row["start_date"]]
    ends = [row["end_date"] for row in (left, right) if row["end_date"]]
    if not starts or not ends:
        return True
    start, end = date.fromisoformat(max(starts)), date.fromisoformat(min(ends))
    span = (end - start).days
    return any((WEEKDAYS.index(day) - start.weekday()) % 7 <= span for day in days)


def _schedule(
    choices: list[list[dict[str, Any]]],
    chosen: list[dict[str, Any]],
    courses: dict[str, dict[str, Any]],
    remaining_credits: float | None = None,
) -> list[dict[str, Any]] | None:
    if not choices:
        return chosen
    for section in choices[0]:
        _, maximum = _credit_range(courses[section["course_code"]], section)
        if remaining_credits is not None and maximum > remaining_credits:
            continue
        if any(
            _conflict(left, right)
            for other in chosen
            for left in section["meetings"] for right in other["meetings"]
        ):
            continue
        budget = remaining_credits - maximum if remaining_credits is not None else None
        result = _schedule(choices[1:], [*chosen, section], courses, budget)
        if result is not None:
            return result
    return None


def _select_plan_sections(
    sections: list[dict[str, Any]], course_codes: list[str],
    courses: dict[str, dict[str, Any]], pinned: dict[str, str], cap: float | None,
) -> tuple[list[dict[str, Any]] | None, list[str]]:
    issues = [
        f"{code}: section specified for a course outside the plan."
        for code in sorted(pinned.keys() - set(course_codes))
    ]
    choices = []
    for code in course_codes:
        if code not in courses:
            continue
        available = [
            row for row in sections if row["course_code"] == code
            and (code not in pinned or row["crn"] == pinned[code])
        ]
        if not available:
            detail = f"no matching section ({pinned[code]})" if code in pinned else "no section"
            issues.append(f"{code}: {detail} in the published term.")
        choices.append(available)

    if len(choices) != len(course_codes) or not all(choices):
        return None, issues
    selected = _schedule(choices, [], courses, cap)
    if selected is None and cap is not None:
        selected = _schedule(choices, [], courses)
    if selected is None:
        issues.append("No section combination avoids time conflicts.")
    return selected, issues


def _degree_progress(
    program: dict[str, Any], courses: dict[str, dict[str, Any]],
    transcript: dict[str, str | None], selected: list[dict[str, Any]],
) -> dict[str, Any]:
    core = {row["course_code"] for row in program["required_courses"]}
    electives = program["electives"]
    restricted = electives.get("restricted_electives")
    core_grade = program["minimum_core_grade"]
    sections = {row["course_code"]: row for row in selected}
    subject_credits: dict[str, float] = defaultdict(float)
    restricted_only_credits = 0.0
    overlapping_credits = 0.0
    core_credits = 0.0
    pending_core_grades = []
    missing_core = []
    unverified_transcript = []
    for code in sorted(core | transcript.keys() | sections.keys()):
        grade = transcript.get(code)
        planned = code in sections
        passed = code in transcript and grade != "F"
        if code in core:
            meets_grade = core_grade is None or GRADE_RANK.get(grade or "", -1) >= (
                GRADE_RANK[core_grade]
            )
            if passed and core_grade and grade not in GRADE_RANK and not planned:
                pending_core_grades.append(code)
            if not planned and (not passed or not meets_grade):
                missing_core.append(code)
                continue
            core_credits += _credit_range(courses[code], sections.get(code))[0]
        elif passed or planned:
            if code not in courses:
                unverified_transcript.append(code)
                continue
            categories = _degree_categories(code, core, electives)
            counts_as_other = "elective" in categories
            counts_as_restricted = "restricted_elective" in categories
            if not counts_as_other and not counts_as_restricted:
                continue
            minimum, _ = _credit_range(courses[code], sections.get(code))
            if counts_as_other:
                subject = code.split()[0]
                subject_credits[subject] += minimum
                if counts_as_restricted:
                    overlapping_credits += minimum
            elif counts_as_restricted:
                restricted_only_credits += minimum
    elective_credits = sum(subject_credits.values())
    remaining_restricted = 0.0
    if restricted is not None:
        restricted_minimum = restricted["minimum_credits"]
        restricted_applied = min(restricted_minimum, restricted_only_credits + overlapping_credits)
        remaining_restricted = restricted_minimum - restricted_applied
        # Fill the restricted quota with restricted-only credits first.
        other_used_for_restricted = max(0, restricted_applied - restricted_only_credits)
        other_minimum = electives["minimum_credits"] - restricted_minimum
        elective_credits = restricted_applied + min(
            other_minimum, elective_credits - other_used_for_restricted
        )
    progress = {
        "missing_core_courses": missing_core,
        "core_grades_needed": pending_core_grades,
        "unverified_transcript_courses": unverified_transcript,
        "minimum_core_grade": core_grade,
        "minimum_gpa": program["minimum_gpa"],
        "remaining_total_credits": max(
            0, program["total_required_credits"] - core_credits - elective_credits
        ),
        "remaining_elective_credits": max(
            0, electives["minimum_credits"] - elective_credits
        ),
        "remaining_elective_credits_by_subject": {
            subject: max(0, minimum - subject_credits[subject])
            for subject, minimum in electives["minimum_credits_by_subject"].items()
        },
    }
    if restricted is not None:
        progress["remaining_restricted_elective_credits"] = remaining_restricted
    return progress


@tool
def validate_course_plan(
    student_profile: StudentProfile,
    proposed_courses: list[str],
    target_term: str,
    section_crns: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Validate a single-term course plan and report projected degree progress.

    Academic checks cover prerequisites, corequisites, duplicate/already-completed
    courses, and the credit limit. Section and time checks require a term snapshot.

    Args:
        student_profile: Academic profile with program, campus, completed courses,
            grades, credit limit, and degree option if the student confirmed it.
        proposed_courses: Non-empty list of course codes proposed for this term.
        target_term: The student's intended Banner term code or name, such as '202730'
            or 'Spring 2027'. Pass the intended term even when the snapshot is older.
        section_crns: Optional mapping from course code to CRN to pin specific sections.

    Returns:
        ``academic_valid`` reports the course and credit checks. ``schedule_status``
        is 'complete', 'incomplete', or 'term_unavailable'. When the target term
        is unavailable, ``valid`` and ``schedule_complete`` are false, and credit
        totals use catalog ranges. Graduation progress requires a published
        target term and is keyed by degree option (all published options when
        ``degree_option`` is omitted, or only the confirmed option).
    """
    if not proposed_courses:
        raise ValueError("proposed_courses must contain at least one course code.")
    normalized_proposed = [_code(course) for course in proposed_courses]
    if any(not code for code in normalized_proposed):
        raise ValueError("proposed_courses must not contain empty course codes.")
    target_term = target_term.strip()
    if not target_term:
        raise ValueError("Provide the student's target term.")

    data = load_runtime_data()
    terms = {row["term"]: row.get("term_name") for row in data["sections"]}
    matching_terms = _matching_term_codes(terms, target_term)
    term_code = next(iter(matching_terms)) if len(matching_terms) == 1 else None
    degree_options = _select_options(
        _program_options(data, student_profile.program, student_profile.campus),
        student_profile.degree_option,
    )
    first = next(iter(degree_options.values()))
    common_core = {row["course_code"] for row in _common_required_courses(degree_options)}
    core_grades = {row["minimum_core_grade"] for row in degree_options.values()}
    core_minimum = first["minimum_core_grade"] if len(core_grades) == 1 else None
    courses = {row["course_code"]: row for row in data["courses"]}
    transcript = _transcript(student_profile.completed_courses, student_profile.grades)
    counts = Counter(normalized_proposed)
    cap = student_profile.max_credits
    academic_issues = []
    warnings = []
    checks = {}
    for code, count in counts.items():
        if count > 1:
            academic_issues.append(f"{code}: duplicate course in the plan.")
        if code in transcript and transcript[code] != "F":
            grade = transcript[code]
            retaking_core = (
                code in common_core and core_minimum is not None and grade in GRADE_RANK
                and GRADE_RANK[grade] < GRADE_RANK[core_minimum]
            )
            if not retaking_core:
                academic_issues.append(f"{code}: already completed.")
        if code not in courses:
            academic_issues.append(f"{code}: no published course rules.")
            continue
        check = _check(courses[code], transcript, set(counts) - {code})
        checks[code] = check
        if check["eligible"] is not True:
            academic_issues.append(f"{code}: {check['reason']}")

    selected = None
    section_issues = []
    if term_code is None:
        available = ", ".join(
            f"{name} ({code})" if name else code for code, name in sorted(terms.items())
        ) or "none"
        warnings.append(
            f"Section checks are unavailable for {target_term!r}. "
            f"Published snapshot terms: {available}."
        )
    else:
        sections = [row for row in _sections(data, first["campus"]) if row["term"] == term_code]
        pinned = {_code(code): crn.strip() for code, crn in (section_crns or {}).items()}
        selected, section_issues = _select_plan_sections(
            sections, list(counts), courses, pinned, cap
        )
    planned = selected or []
    low = high = None
    if all(code in courses for code in counts):
        selected_by_code = {row["course_code"]: row for row in planned}
        ranges = [_credit_range(courses[code], selected_by_code.get(code)) for code in counts]
        low, high = sum(value[0] for value in ranges), sum(value[1] for value in ranges)
        if cap is not None and low > cap:
            academic_issues.append(
                f"Minimum planned credits ({low:g}) exceed the {cap:g}-credit limit."
            )
        elif cap is not None and high > cap:
            credit_note = f"Confirm variable credits within the {cap:g}-credit limit."
            if term_code is None:
                warnings.append(credit_note)
            else:
                academic_issues.append(credit_note)
    for row in planned:
        meetings = row["meetings"]
        if not meetings or not all(map(_timed, meetings)):
            warnings.append(f"{row['crn']}: at least one meeting time is unavailable.")
    schedule_complete = selected is not None and not section_issues and not warnings
    schedule_status = "complete" if schedule_complete else "incomplete"
    if term_code is None:
        schedule_status = "term_unavailable"
    return {
        "target_term": term_code or target_term,
        "valid": term_code is not None and not academic_issues and not section_issues,
        "academic_valid": not academic_issues,
        "schedule_status": schedule_status,
        "issues": [*academic_issues, *section_issues],
        "warnings": warnings,
        "schedule_complete": schedule_complete,
        "checks": checks,
        "sections": planned,
        "credits_min": low,
        "credits_max": high,
        "graduation_progress": (
            {
                option: _degree_progress(row, courses, transcript, planned)
                for option, row in degree_options.items()
            }
            if term_code is not None else None
        ),
    }


PLANNING_TOOLS = [
    get_program_requirements,
    search_courses,
    list_sections,
    get_first_semester_guidance,
    check_prerequisites,
    validate_course_plan,
    read_syllabus,
    search_job_postings,
]
