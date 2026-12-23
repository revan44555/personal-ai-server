import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from document_parser import DocumentParseError, extract_document_text, extract_zip_documents


class DocumentParserTests(unittest.TestCase):
    def test_utf8_text_formats(self):
        self.assertEqual(extract_document_text("notes.md", "Salam əziz dünya".encode()), "Salam əziz dünya")
        self.assertIn("Bakı", extract_document_text("data.csv", "şəhər\nBakı".encode()))

    def test_docx_text_and_table_extraction(self):
        from docx import Document
        document = Document()
        document.add_paragraph("DOCX mətn nümunəsi")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Ad"
        table.cell(0, 1).text = "Dəyər"
        buffer = io.BytesIO()
        document.save(buffer)
        extracted = extract_document_text("sample.docx", buffer.getvalue())
        self.assertIn("DOCX mətn nümunəsi", extracted)
        self.assertIn("Ad | Dəyər", extracted)

    def test_xlsx_sheet_extraction(self):
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Məlumat"
        sheet.append(["Şəhər", "Əhali"])
        sheet.append(["Gəncə", 335000])
        buffer = io.BytesIO()
        workbook.save(buffer)
        extracted = extract_document_text("sample.xlsx", buffer.getvalue())
        self.assertIn("[Sheet: Məlumat]", extracted)
        self.assertIn("Gəncə | 335000", extracted)

    def test_pdf_page_limit_is_enforced(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        for _ in range(101):
            writer.add_blank_page(width=72, height=72)
        buffer = io.BytesIO()
        writer.write(buffer)
        with self.assertRaisesRegex(DocumentParseError, "100-page"):
            extract_document_text("large.pdf", buffer.getvalue())

    def test_rejects_unsupported_and_oversized_files(self):
        with self.assertRaisesRegex(DocumentParseError, "Supported formats"):
            extract_document_text("image.png", b"data")
        with self.assertRaisesRegex(DocumentParseError, "250 KB"):
            extract_document_text("large.txt", b"x" * 250_001)

    def test_rejects_high_ratio_office_zip(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "0" * 200_000)
        with self.assertRaisesRegex(DocumentParseError, "compression ratio"):
            extract_document_text("bomb.docx", buffer.getvalue())

    def test_rejects_malformed_office_file(self):
        with self.assertRaisesRegex(DocumentParseError, "valid ZIP"):
            extract_document_text("broken.docx", b"not a zip archive")

    def test_zip_extracts_supported_documents_without_disk_extraction(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("notes/hello.txt", "Salam ZIP")
            archive.writestr("table.csv", "name,value\\nBaku,1")
            archive.writestr("ignored.exe", b"not executable")
        documents = extract_zip_documents("bundle.zip", buffer.getvalue())
        self.assertEqual([name for name, _ in documents], ["notes/hello.txt", "table.csv"])
        self.assertEqual(extract_document_text(documents[0][0], documents[0][1]), "Salam ZIP")

    def test_zip_rejects_path_traversal(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("../outside.txt", "unsafe")
        with self.assertRaisesRegex(DocumentParseError, "unsafe path"):
            extract_zip_documents("bundle.zip", buffer.getvalue())

    def test_zip_rejects_high_compression_ratio(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("notes.txt", "0" * 200_000)
        with self.assertRaisesRegex(DocumentParseError, "100:1"):
            extract_zip_documents("bundle.zip", buffer.getvalue())

    def test_zip_rejects_nested_archives(self):
        nested = io.BytesIO()
        with zipfile.ZipFile(nested, "w") as archive:
            archive.writestr("inner.txt", "hello")
        outer = io.BytesIO()
        with zipfile.ZipFile(outer, "w") as archive:
            archive.writestr("inner.zip", nested.getvalue())
        with self.assertRaisesRegex(DocumentParseError, "Nested ZIP"):
            extract_zip_documents("bundle.zip", outer.getvalue())


if __name__ == "__main__":
    unittest.main()
