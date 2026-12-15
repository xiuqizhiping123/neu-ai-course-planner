"""Convert one PDF or a directory of PDFs to UTF-8 text."""

import argparse
import re
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytesseract
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdfium2 import PdfDocument, PdfiumError
from pydantic_settings import BaseSettings, SettingsConfigDict

OCR_TIMEOUT_SECONDS = 60


class OCRSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    tesseract_executable: Path | None = None


def extract_text(pdf_path: Path, *, layout: bool = False) -> list[str]:
    with pdf_path.open("rb") as pdf_file:
        reader = PdfReader(pdf_file)
        if not layout:
            return [page.extract_text().strip() for page in reader.pages]

        pages = []
        for page in reader.pages:
            text = page.extract_text(extraction_mode="layout")
            text = "\n".join(line.rstrip() for line in text.split("\n"))
            pages.append(re.sub(r"\n{3,}", "\n\n", text.strip("\n")))
        return pages


def extract_with_ocr(pdf_path: Path, lang: str | None) -> list[str]:
    executable = OCRSettings().tesseract_executable
    if executable is not None:
        pytesseract.pytesseract.tesseract_cmd = str(executable)

    pages = []
    with PdfDocument(pdf_path) as document, TemporaryDirectory() as temp_dir:
        image_path = Path(temp_dir) / "page.png"
        for page in document:
            with (
                closing(page),
                closing(page.render(scale=4)) as bitmap,
                bitmap.to_pil() as image,
            ):
                image.save(image_path)
            text = pytesseract.image_to_string(
                str(image_path), lang=lang, timeout=OCR_TIMEOUT_SECONDS
            )
            pages.append(text.strip())
    return pages


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="Input PDF file or directory of PDFs")
    parser.add_argument(
        "-o", "--output", type=Path, help="Output file or directory (default: beside PDFs)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ocr", action="store_true", help="Run Tesseract on every page")
    mode.add_argument(
        "--layout", action="store_true", help="Preserve text alignment and table columns"
    )
    parser.add_argument("--lang", help="Tesseract language code, e.g. eng+chi_sim")
    parser.add_argument(
        "--page-breaks", action="store_true",
        help="Mark each PDF page with a form feed for syllabus reading",
    )
    args = parser.parse_args()

    if args.lang is not None and not args.ocr:
        parser.error("--lang requires --ocr")

    source = args.pdf
    output = args.output
    batch = source.is_dir()
    if batch:
        pdf_paths = sorted(path for path in source.glob("*.pdf") if path.is_file())
        if not pdf_paths:
            parser.error(f"No PDFs found in {source}")
        output = output or source
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            parser.exit(1, f"{parser.prog}: {error}\n")
    elif source.is_file():
        pdf_paths = [source]
    else:
        parser.error(f"Input PDF or directory not found: {source}")

    converted = 0
    empty_pages = 0
    for pdf_path in pdf_paths:
        text_path = pdf_path.with_suffix(".txt")
        if output is not None:
            text_path = output / text_path.name if batch else output
        try:
            if text_path.exists() and text_path.samefile(pdf_path):
                raise ValueError("The input PDF and output text file must be different")
            pages = (
                extract_with_ocr(pdf_path, args.lang)
                if args.ocr else extract_text(pdf_path, layout=args.layout)
            )
            content = (
                "".join(f"{page}\n\f\n" for page in pages)
                if args.page_breaks else "\n\n".join(pages) + "\n"
            )
            text_path.write_text(content, encoding="utf-8", newline="\n")
        except pytesseract.TesseractNotFoundError as error:
            parser.exit(1, f"{parser.prog}: {error}. Set TESSERACT_EXECUTABLE or PATH.\n")
        except (OSError, PdfReadError, PdfiumError, ValueError, RuntimeError) as error:
            if not batch:
                parser.exit(1, f"{parser.prog}: {error}\n")
            print(f"{pdf_path}: {error}", file=sys.stderr)
            continue
        converted += 1
        empty_pages += pages.count("")

    if batch:
        failed = len(pdf_paths) - converted
        print(f"Converted {converted} PDFs; {failed} failed; {empty_pages} empty pages.")
        if failed:
            parser.exit(1)


if __name__ == "__main__":
    main()
