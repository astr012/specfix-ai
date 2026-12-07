"""Document text extraction for TXT, PDF, and DOCX specification uploads."""

from io import BytesIO
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from src.config import MAX_SPEC_INPUT_CHARS, SUPPORTED_SPEC_EXTENSIONS


class DocumentParseError(Exception):
    """Raised when an uploaded specification file cannot be parsed into text."""


def _extract_txt(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentParseError("Unable to decode text file using UTF-8 or Latin-1.")


def _extract_pdf(content: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(content))
    except Exception as exc:
        raise DocumentParseError(f"Failed to read PDF document: {exc}") from exc

    pages: list[str] = []
    for page in reader.pages:
        page_text = (page.extract_text() or "").strip()
        if page_text:
            pages.append(page_text)
    return "\n\n".join(pages)


def _extract_docx(content: bytes) -> str:
    try:
        doc = Document(BytesIO(content))
    except Exception as exc:
        raise DocumentParseError(f"Failed to read DOCX document: {exc}") from exc

    parts: list[str] = []
    for paragraph in doc.paragraphs:
        text = paragraph.text.strip()
        if text:
            parts.append(text)

    for table in doc.tables:
        for row in table.rows:
            row_values = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if row_values:
                parts.append(" | ".join(row_values))

    return "\n".join(parts)


_EXTRACTORS = {
    "txt": _extract_txt,
    "pdf": _extract_pdf,
    "docx": _extract_docx,
}


def extract_text_from_upload(filename: str, content: bytes) -> str:
    """Extract plain text from an uploaded TXT, PDF, or DOCX file."""
    if not filename:
        raise DocumentParseError("Uploaded file is missing a filename.")
    if not content:
        raise DocumentParseError(f"Uploaded file '{filename}' is empty.")

    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in SUPPORTED_SPEC_EXTENSIONS:
        supported = ", ".join(ext.upper() for ext in SUPPORTED_SPEC_EXTENSIONS)
        raise DocumentParseError(
            f"Unsupported file type '.{extension}'. Supported formats: {supported}."
        )

    extracted = _EXTRACTORS[extension](content).strip()
    if not extracted:
        raise DocumentParseError(
            f"No readable text could be extracted from '{filename}'."
        )

    if len(extracted) > MAX_SPEC_INPUT_CHARS:
        return extracted[:MAX_SPEC_INPUT_CHARS]
    return extracted
