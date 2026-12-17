"""Read locally converted syllabi for sections in the active Banner release."""

import json
import re
from typing import Any, Literal

from langchain_core.tools import tool

from course_planner.catalog_data import DEFAULT_DATA_ROOT, load_runtime_sections

SYLLABUS_ROOT = DEFAULT_DATA_ROOT.parent / "syllabi" / "raw"
PARAGRAPH_BREAK = re.compile(r"\n(?:[^\S\n]*\n)+")
MAX_EXCERPTS = 4
EXCERPT_CHARS = 600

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
def read_syllabus(crn: str, keywords: list[str] | None = None) -> dict[str, Any]:
    """Read a current section's syllabus or find short excerpts by keyword.

    Args:
        crn: Banner CRN from a section in the active release, for example '35332'.
        keywords: Up to eight short skills or topic phrases. Returns up to four
            coursework excerpts. Omit when the question requires the full text.

    Includes the Banner term and PDF page references when available. A no_matches
    result means the wording did not appear in the searchable coursework text.
    """
    if keywords is None:
        return _read_syllabus(crn, "full")
    return _search_excerpts(crn, keywords)


def _search_excerpts(crn: str, keywords: list[str]) -> dict[str, Any]:
    phrases = list(dict.fromkeys(
        " ".join(keyword.split()) for keyword in keywords if keyword.strip()
    ))
    if not phrases or len(phrases) > 8 or any(len(phrase) > 80 for phrase in phrases):
        raise ValueError("Enter one to eight keyword phrases of up to 80 characters each.")
    patterns = [
        re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", re.IGNORECASE)
        for phrase in phrases
    ]
    result = _read_syllabus(crn, "coursework")
    if result["status"] != "available":
        return result

    pages = result.pop("pages")
    # The coursework reader falls back to full text when only templates remain.
    paragraphs = [
        (page["page"], " ".join(paragraph.split()))
        for page in pages if result["view"] == "coursework"
        for paragraph in PARAGRAPH_BREAK.split(page["text"])
    ]
    excerpts: list[dict[str, Any]] = []
    for pattern in patterns:
        if any(pattern.search(excerpt["text"]) for excerpt in excerpts):
            continue
        for page, text in paragraphs:
            match = pattern.search(text)
            if match:
                start = min(max(0, match.start() - 160), max(0, len(text) - EXCERPT_CHARS))
                excerpts.append({"page": page, "text": text[start:start + EXCERPT_CHARS]})
                break
        if len(excerpts) == MAX_EXCERPTS:
            break

    return {
        **result,
        "view": "excerpts",
        "status": "available" if excerpts else "no_matches",
        "excerpts": excerpts,
    }


def _read_syllabus(
    crn: str, view: Literal["full", "coursework"]
) -> dict[str, Any]:
    crn = crn.strip()
    if not re.fullmatch(r"[0-9]+", crn):
        raise ValueError("Use the section's numeric Banner CRN.")

    try:
        sections = load_runtime_sections()
    except FileNotFoundError:
        return {"crn": crn, "status": "no_runtime_snapshot"}
    terms = {section["term"] for section in sections}
    if not terms:
        return {"crn": crn, "status": "no_runtime_snapshot"}
    if len(terms) > 1:
        return {"crn": crn, "status": "ambiguous_term"}

    (term,) = terms
    result = {"term": term, "crn": crn}
    if not any(section["crn"] == crn for section in sections):
        return {**result, "status": "section_not_found"}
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
