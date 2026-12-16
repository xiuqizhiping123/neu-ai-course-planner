"""Load one published course-planning release from the local data directory."""

import json
import re
from pathlib import Path
from typing import Any

DEFAULT_DATA_ROOT = Path(__file__).resolve().parents[2] / "data" / "runtime"


def is_elective(code: str, electives: dict[str, Any]) -> bool:
    subject = code.split()[0]
    return code not in electives.get("excluded_courses", []) and (
        subject in electives["subjects"] or code in electives.get("included_courses", [])
    )


def _runtime_release(root: Path) -> Path:
    pointer = json.loads((root / "current.json").read_bytes())
    release_id = pointer["release"]
    if not isinstance(release_id, str) or not re.fullmatch(r"[0-9a-f]{64}", release_id):
        raise ValueError("Invalid course data release ID")
    return root / "releases" / release_id


def load_runtime_sections(root: Path = DEFAULT_DATA_ROOT) -> list[dict[str, Any]]:
    """Read the section records from the active release."""
    return json.loads((_runtime_release(root) / "sections.json").read_bytes())


def load_runtime_data(root: Path = DEFAULT_DATA_ROOT) -> dict[str, Any]:
    """Read a consistent release, including approved historical course codes."""
    release = _runtime_release(root)
    return {
        name: json.loads((release / f"{name}.json").read_bytes())
        for name in ("courses", "sections", "programs", "external_courses")
    }
