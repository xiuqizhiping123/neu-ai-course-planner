import json
from pathlib import Path
from unittest.mock import MagicMock
from urllib.request import Request

from scripts.fetch_neu_data import Snapshot
from scripts.fetch_syllabi import BANNER_TERM, INDEX_URL, SOURCE, fetch_syllabi


def test_fetch_syllabi_matches_crns_and_records_missing_and_failed_pdfs(tmp_path: Path):
    snapshot = Snapshot(tmp_path / "snapshot", BANNER_TERM, [SOURCE])
    pdf_prefix = "http://newton.neu.edu:8080/syllabusrepo/"
    files = {
        INDEX_URL: b"""
            <a href='/syllabusrepo/35409.pdf?t=1'>syllabus</a>
            <a href='/syllabusrepo/35409.pdf?t=2'>duplicate</a>
            <a href='/syllabusrepo/35410.pdf'>broken</a>
            <a href='/syllabusrepo/99999.pdf'>outside the release</a>
            <a href='http://example.invalid/syllabusrepo/35411.pdf'>external</a>
        """,
        f"{pdf_prefix}35409.pdf?t=1": b"%PDF-1.7\nsyllabus fixture",
        f"{pdf_prefix}35410.pdf": b"<html>File unavailable</html>",
    }
    requested = []

    def open_url(request: Request, **_kwargs: object) -> MagicMock:
        url = request.full_url
        requested.append(url)
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = url
        response.status = 200
        response.headers = {"Content-Type": "text/html"}
        response.read.return_value = files[url]
        return response

    opener = MagicMock()
    opener.open.side_effect = open_url
    snapshot.opener = opener
    sections = [
        {"crn": crn, "course_code": "INFO 5100", "campus": "Boston"}
        for crn in ("35409", "35410", "35411")
    ]

    assert fetch_syllabi(snapshot, sections) == 1
    report = json.loads((snapshot.directory / "syllabi.json").read_bytes())
    assert [record["status"] for record in report["sections"]] == [
        "downloaded", "failed", "not_listed",
    ]
    assert report["unmatched_crns"] == ["99999"]
    manifest = json.loads((snapshot.directory / "manifest.json").read_bytes())
    assert manifest["complete"] is False
    assert [entry["path"] for entry in manifest["files"]] == ["index.html", "pdf/35409.pdf"]
    assert manifest["errors"][0]["target"] == "35410"
    assert requested == list(files)
