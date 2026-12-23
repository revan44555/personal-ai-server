"""Bounded text extraction for user-provided RAG documents."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

MAX_FILE_BYTES = 250_000
MAX_TEXT_CHARS = 250_000
MAX_PDF_PAGES = 100
MAX_OFFICE_ENTRIES = 2_000
MAX_OFFICE_UNCOMPRESSED = 20 * 1024 * 1024
MAX_OFFICE_RATIO = 100
MAX_XLSX_SHEETS = 20
MAX_XLSX_ROWS = 10_000
MAX_XLSX_COLUMNS = 100
SUPPORTED_SUFFIXES = {".txt", ".md", ".csv", ".pdf", ".docx", ".xlsx"}


class DocumentParseError(ValueError):
    """A document is unsupported, malformed, or exceeds extraction limits."""


def _bounded_text(value: str) -> str:
    value = value.replace("\\x00", "").strip()
    if not value:
        raise DocumentParseError("Document contains no extractable text.")
    if len(value) > MAX_TEXT_CHARS:
        raise DocumentParseError("Extracted text exceeds the 250,000-character limit.")
    return value


def _check_office_archive(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_OFFICE_ENTRIES:
                raise DocumentParseError("Office document contains too many archive entries.")
            total = 0
            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise DocumentParseError("Encrypted Office documents are not supported.")
                total += entry.file_size
                if entry.file_size and entry.compress_size == 0:
                    raise DocumentParseError("Office document has an invalid compressed entry.")
                if entry.compress_size and entry.file_size / entry.compress_size > MAX_OFFICE_RATIO:
                    raise DocumentParseError("Office document compression ratio exceeds the safety limit.")
                if total > MAX_OFFICE_UNCOMPRESSED:
                    raise DocumentParseError("Office document expands beyond the 20 MiB safety limit.")
    except zipfile.BadZipFile as exc:
        raise DocumentParseError("Office document is not a valid ZIP-based file.") from exc


def extract_document_text(name: str, data: bytes) -> str:
    if not isinstance(name, str) or not name.strip():
        raise DocumentParseError("Document name is invalid.")
    if not isinstance(data, bytes) or not data:
        raise DocumentParseError("Document file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise DocumentParseError("File exceeds the 250 KB upload limit.")
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise DocumentParseError("Supported formats: .txt, .md, .csv, .pdf, .docx and .xlsx.")

    if suffix in {".txt", ".md", ".csv"}:
        try:
            return _bounded_text(data.decode("utf-8-sig"))
        except UnicodeDecodeError as exc:
            raise DocumentParseError("Text files must use UTF-8 encoding.") from exc

    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise DocumentParseError("PDF signature is missing.")
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise DocumentParseError("Password-protected PDF files are not supported.")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise DocumentParseError("PDF exceeds the 100-page limit.")
            parts = []
            total = 0
            for page in reader.pages:
                contents = page.get_contents()
                if contents is not None and len(contents.get_data()) > 5 * 1024 * 1024:
                    raise DocumentParseError("A PDF page content stream exceeds the 5 MiB processing limit.")
                text = page.extract_text() or ""
                total += len(text)
                if total > MAX_TEXT_CHARS:
                    raise DocumentParseError("Extracted text exceeds the 250,000-character limit.")
                if text.strip():
                    parts.append(text)
            return _bounded_text("\\n\\n".join(parts))
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError("PDF could not be parsed safely.") from exc

    _check_office_archive(data)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile as exc:
        raise DocumentParseError("Office document is not a valid ZIP-based file.") from exc
    required_member = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
    if "[Content_Types].xml" not in names or required_member not in names:
        raise DocumentParseError("File contents do not match the selected Office format.")
    if suffix == ".docx":
        try:
            from docx import Document
            document = Document(io.BytesIO(data))
            parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
                    if sum(map(len, parts)) > MAX_TEXT_CHARS:
                        raise DocumentParseError("Extracted text exceeds the 250,000-character limit.")
            return _bounded_text("\\n".join(parts))
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError("DOCX could not be parsed safely.") from exc

    try:
        from openpyxl import load_workbook
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            if len(workbook.worksheets) > MAX_XLSX_SHEETS:
                raise DocumentParseError("XLSX exceeds the 20-sheet limit.")
            parts = []
            total = 0
            for sheet in workbook.worksheets:
                if sheet.max_row > MAX_XLSX_ROWS or sheet.max_column > MAX_XLSX_COLUMNS:
                    raise DocumentParseError("XLSX sheet dimensions exceed the 10,000-row by 100-column limit.")
                parts.append(f"[Sheet: {sheet.title}]")
                for row_index, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    if row_index > MAX_XLSX_ROWS:
                        raise DocumentParseError("XLSX sheet exceeds the 10,000-row limit.")
                    values = []
                    for value in row[:MAX_XLSX_COLUMNS]:
                        cell = "" if value is None else str(value)
                        values.append(cell[:2_000])
                        total += len(values[-1])
                        if total > MAX_TEXT_CHARS:
                            raise DocumentParseError("Extracted text exceeds the 250,000-character limit.")
                    if any(values):
                        parts.append(" | ".join(values))
            return _bounded_text("\\n".join(parts))
        finally:
            workbook.close()
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError("XLSX could not be parsed safely.") from exc
