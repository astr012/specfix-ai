"""Tests for TXT, PDF, and DOCX document parsing."""

from io import BytesIO

from docx import Document
import pytest

from services.document_parser import DocumentParseError, extract_text_from_upload


def _build_minimal_pdf_bytes(text: str) -> bytes:
    """Construct a valid single-page PDF containing ASCII text for pypdf extraction."""
    stream_body = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_body)} >>\nstream\n".encode("ascii")
            + stream_body
            + b"\nendstream\nendobj\n"
        ),
    ]

    buffer = BytesIO()
    buffer.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buffer.tell())
        buffer.write(obj)

    xref_pos = buffer.tell()
    buffer.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buffer.write(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        buffer.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    buffer.write(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return buffer.getvalue()


def test_extract_txt_upload() -> None:
    text = extract_text_from_upload("spec.txt", "REQ-1: User login with MFA.".encode("utf-8"))
    assert "User login with MFA." in text


def test_extract_pdf_upload() -> None:
    pdf_bytes = _build_minimal_pdf_bytes("Checkout cart must validate coupon codes")
    text = extract_text_from_upload("checkout.pdf", pdf_bytes)
    assert "Checkout cart must validate coupon codes" in text


def test_extract_docx_upload() -> None:
    doc = Document()
    doc.add_paragraph("Payment Retry Policy")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "REQ-2"
    table.cell(0, 1).text = "Retry failed charges up to 3 times."

    buf = BytesIO()
    doc.save(buf)

    text = extract_text_from_upload("payments.docx", buf.getvalue())
    assert "Payment Retry Policy" in text
    assert "Retry failed charges up to 3 times." in text


def test_invalid_or_empty_uploads_raise_parse_error() -> None:
    with pytest.raises(DocumentParseError):
        extract_text_from_upload("empty.txt", b"")

    with pytest.raises(DocumentParseError):
        extract_text_from_upload("unsupported.csv", b"a,b,c")

    with pytest.raises(DocumentParseError):
        extract_text_from_upload("corrupt.pdf", b"not-a-pdf")
