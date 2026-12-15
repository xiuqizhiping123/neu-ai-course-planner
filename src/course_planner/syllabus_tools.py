"""Read locally converted syllabi for a Banner term and section."""

import json
import re
from typing import Any, Literal

from langchain_core.tools import tool

from course_planner.catalog_data import DEFAULT_DATA_ROOT

SYLLABUS_ROOT = DEFAULT_DATA_ROOT.parent / "syllabi" / "raw"
PARAGRAPH_BREAK = re.compile(r"\n(?:[^\S\n]*\n)+")

# Match familiar template text without assuming that later sections are boilerplate.
TEMPLATE_PREFIXES = (
    "course evaluations student feedback on their learning experience",
    "surveys are distributed at both the midterm",
    "seis student feedback students who would like to provide",
    "student feedback students who would like to provide the seis unit",
    "academic integrity a commitment to the principles of academic integrity",
    "as members of the academic community, students must become familiar",
    "the following is a broad overview, but not an all-encompassing definition",
    "cheating: the university defines cheating",
    "fabrication: the university defines fabrication",
    "plagiarism: the university defines plagiarism",
    "unauthorized collaboration: the university defines unauthorized collaboration",
    "participation in academically dishonest activities: the university defines",
    "facilitating academic dishonesty: the university defines",
    "please visit https://osccr.sites.northeastern.edu/academic-integrity-policy/",
    "university health and counseling services as a student enrolled in this course",
    "library services the northeastern university library",
    "for more information and for education specific resources, visit https://library.",
    "24/7 canvas technical help for immediate technical support",
)


@tool
def read_syllabus(
    term: str, crn: str, view: Literal["full", "coursework"] = "full"
) -> dict[str, Any]:
    """Read a section's local syllabus and its available PDF page references.

    Args:
        term: Banner term code from the section record, for example '202730'.
        crn: CRN from the same section record, for example '35332'.
        view: Use 'coursework' for course comparisons or 'full' for all policies.
    """
    term, crn = term.strip(), crn.strip()
    if not re.fullmatch(r"[0-9]{6}", term) or not re.fullmatch(r"[0-9]+", crn):
        raise ValueError("Use the section's six-digit Banner term code and numeric CRN.")

    result = {"term": term, "crn": crn}
    for report_path in sorted(SYLLABUS_ROOT.glob("*/syllabi.json"), reverse=True):
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if report["term"] == term:
            break
    else:
        return {**result, "status": "no_snapshot"}

    section = next((row for row in report["sections"] if row["crn"] == crn), None)
    if section is None:
        return {**result, "status": "section_not_found"}
    result.update(
        course_code=section["course_code"],
        campus=section["campus"],
        snapshot=report_path.parent.name,
    )
    if "url" in section:
        result["source_url"] = section["url"]
    if section["status"] != "downloaded":
        return {**result, "status": section["status"]}

    try:
        content = (report_path.parent / "text" / f"{crn}.txt").read_text(
            encoding="utf-8"
        )
    except (OSError, UnicodeError):
        return {**result, "status": "text_unavailable"}
    if not content.strip():
        return {**result, "status": "text_unavailable"}

    # Legacy and manually edited text may lack explicit PDF page breaks.
    page_numbers_available = "\f" in content
    page_texts = content.rstrip("\n").removesuffix("\f").split("\f")
    pages = []
    omitted_blocks = 0
    for page_number, raw_text in enumerate(page_texts, start=1):
        paragraphs = PARAGRAPH_BREAK.split(raw_text.strip("\n"))
        kept = []
        for paragraph in paragraphs:
            normalized = " ".join(paragraph.casefold().split())
            if view == "coursework" and normalized.startswith(TEMPLATE_PREFIXES):
                omitted_blocks += 1
                continue
            kept.append("\n".join(line.rstrip() for line in paragraph.split("\n")))
        page_text = "\n\n".join(kept).strip("\n")
        if page_text:
            pages.append({
                "page": page_number if page_numbers_available else None,
                "text": page_text,
            })

    if not pages:
        pages = [
            {"page": number if page_numbers_available else None, "text": text.strip()}
            for number, text in enumerate(page_texts, start=1)
            if text.strip()
        ]
        view = "full"
        omitted_blocks = 0

    return {
        **result,
        "status": "available",
        "view": view,
        "omitted_blocks": omitted_blocks,
        "pages": pages,
    }
