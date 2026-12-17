"""Download Newton's Spring 2027 syllabi for sections in the local course release."""

import argparse
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from course_planner.catalog_data import DEFAULT_DATA_ROOT, load_runtime_data

if __package__:
    from scripts.fetch_neu_data import Snapshot
else:
    from fetch_neu_data import Snapshot


INDEX_URL = "http://newton.neu.edu:8080/spring2027/"
BANNER_TERM = "202730"
SOURCE = "syllabus"
PDF_PATH = re.compile(r"/syllabusrepo/([0-9]+)\.pdf", re.IGNORECASE)


class SyllabusIndex(HTMLParser):
    def __init__(self, html: bytes) -> None:
        super().__init__()
        self.links: dict[str, str] = {}
        self.feed(html.decode("cp1252", errors="replace"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a" or not (href := dict(attrs).get("href")):
            return
        url = urljoin(INDEX_URL, href)
        target = urlsplit(url)
        match = PDF_PATH.fullmatch(target.path)
        if target.scheme == "http" and target.netloc == "newton.neu.edu:8080" and match:
            self.links.setdefault(match[1], url)


def validate_pdf(data: bytes) -> None:
    if not data.startswith(b"%PDF-"):
        raise ValueError("The syllabus response does not start with a PDF header")


def fetch_syllabi(snapshot: Snapshot, sections: list[dict[str, Any]]) -> int:
    records = [
        {
            "crn": section["crn"], "course_code": section["course_code"],
            "campus": section["campus"], "status": "pending",
        }
        for section in sections
    ]
    unmatched: list[str] = []
    complete = False
    try:
        html = snapshot.download(SOURCE, "index.html", INDEX_URL)
        links = SyllabusIndex(html).links
        if not links:
            raise ValueError("No syllabus PDF links found in the Newton index")
        unmatched = sorted(links.keys() - {record["crn"] for record in records})
        for record in records:
            crn = record["crn"]
            if crn not in links:
                record["status"] = "not_listed"
                continue
            url = links[crn]
            path = f"pdf/{crn}.pdf"
            record["url"] = url
            try:
                snapshot.download(SOURCE, path, url, validate=validate_pdf)
            except (OSError, HTTPException, ValueError) as error:
                record["status"] = "failed"
                snapshot.record_error(SOURCE, crn, error)
                continue
            record.update(status="downloaded", path=path)
        complete = not snapshot.errors
    except (OSError, HTTPException, ValueError) as error:
        snapshot.record_error(SOURCE, INDEX_URL, error)
    except KeyboardInterrupt:
        snapshot.record_error(SOURCE, "all", ValueError("Interrupted"))
        return 130
    finally:
        report = {"term": BANNER_TERM, "sections": records, "unmatched_crns": unmatched}
        (snapshot.directory / "syllabi.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        snapshot.write_manifest(complete=complete)

    downloaded = sum(record["status"] == "downloaded" for record in records)
    not_listed = sum(record["status"] == "not_listed" for record in records)
    print(
        f"Downloaded {downloaded} PDFs; {not_listed} sections without a link; "
        f"{len(unmatched)} unmatched Newton CRNs; {len(snapshot.errors)} errors."
    )
    return 0 if complete else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--output-dir", type=Path, default=Path("data/syllabi/raw"))
    args = parser.parse_args()
    try:
        sections = [
            row for row in load_runtime_data(args.runtime_root)["sections"]
            if row["term"] == BANNER_TERM
        ]
        if not sections:
            raise ValueError("The active release contains no Spring 2027 sections")
        snapshot_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        snapshot = Snapshot(args.output_dir / snapshot_id, BANNER_TERM, [SOURCE])
        print(f"Writing syllabus snapshot to {snapshot.directory}", flush=True)
        return fetch_syllabi(snapshot, sections)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Syllabus collection failed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
