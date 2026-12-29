"""Uji pipeline PDF -> JPEG 300 DPI memakai PyMuPDF untuk membuat PDF uji."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

import services.pdf_converter as pdf_converter
from parser.nib_parser import parse_nib_text
from services.pdf_converter import (
    ConversionError,
    convert_pdf,
    extract_pdf_text,
    is_pdf_file,
    safe_filename,
)

try:  # PyMuPDF opsional (fallback), dipakai untuk membuat PDF uji
    import pymupdf as fitz

    HAVE_FITZ = True
except ImportError:  # pragma: no cover
    try:
        import fitz  # type: ignore

        HAVE_FITZ = True
    except ImportError:
        HAVE_FITZ = False

NIB_LINES = [
    "PEMERINTAH REPUBLIK INDONESIA",
    "NOMOR INDUK BERUSAHA (NIB) : 1234567890123",
    "Nama Pelaku Usaha : PT PDF NYATA",
    "Alamat Kantor : Jl. Uji Coba No. 9, Jakarta Selatan 12190",
    "No. Telepon : 021-7654321",
    "Email : pdf@nyata.co.id",
]


def make_pdf(path: Path, lines: list[str], pages: int = 1) -> None:
    document = fitz.open()
    for _ in range(pages):
        page = document.new_page(width=595, height=842)  # A4 dalam point
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 18
    document.save(str(path))
    document.close()


class PdfConverterUnitTest(unittest.TestCase):
    def test_is_pdf_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "x.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%fake\n")
            self.assertTrue(is_pdf_file(pdf))
            txt = Path(tmp) / "x.txt"
            txt.write_text("bukan pdf")
            self.assertFalse(is_pdf_file(txt))

    def test_non_pdf_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.pdf"
            bad.write_text("halo")
            with self.assertRaises(ConversionError):
                convert_pdf(bad, Path(tmp) / "out")

    def test_safe_filename(self):
        self.assertEqual(safe_filename("NIB PT A/B.pdf"), "NIB PT A_B")
        self.assertEqual(safe_filename(""), "nib")


@unittest.skipUnless(HAVE_FITZ, "PyMuPDF tidak terpasang")
class PdfPipelineTest(unittest.TestCase):
    def test_render_300_dpi_and_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "nib.pdf"
            make_pdf(pdf, NIB_LINES)
            result = convert_pdf(pdf, root / "out", dpi=300, quality=100)

            self.assertEqual(len(result.pages), 1)
            self.assertIn(result.engine, {"poppler", "pymupdf"})
            self.assertEqual(result.page_count, 1)

            with Image.open(result.pages[0]) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size[0], 2480)  # lebar A4 @ 300 DPI
                self.assertIn(image.size[1], (3508, 3509))
                dpi = image.info.get("dpi", (0, 0))
                self.assertAlmostEqual(float(dpi[0]), 300, delta=1)

            data = result.data
            self.assertEqual(data.nama_perusahaan, "PT PDF NYATA")
            self.assertEqual(
                data.alamat_kantor, "Jl. Uji Coba No. 9, Jakarta Selatan 12190"
            )
            self.assertEqual(data.nomor_telepon, "021-7654321")
            self.assertEqual(data.email, "pdf@nyata.co.id")
            self.assertEqual(data.nib, "1234567890123")

    def test_multi_page_pdf_renders_first_page_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "nib2.pdf"
            make_pdf(pdf, NIB_LINES, pages=3)
            result = convert_pdf(pdf, root / "out", dpi=150)
            self.assertEqual(len(result.pages), 1)
            self.assertEqual(result.page_count, 3)
            self.assertEqual(result.data.nib, "1234567890123")

    def test_text_is_read_from_later_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "nib3.pdf"
            document = fitz.open()
            document.new_page(width=595, height=842)  # halaman 1 kosong
            page = document.new_page(width=595, height=842)
            y = 72
            for line in NIB_LINES:
                page.insert_text((72, y), line, fontsize=11)
                y += 18
            document.save(str(pdf))
            document.close()
            result = convert_pdf(pdf, root / "out", dpi=150)
            self.assertEqual(len(result.pages), 1)
            self.assertEqual(result.data.nama_perusahaan, "PT PDF NYATA")
            self.assertEqual(result.data.nib, "1234567890123")

    def test_layout_text_follows_visual_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "dua-kolom.pdf"
            document = fitz.open()
            page = document.new_page(width=595, height=842)
            # Footer ditulis lebih dulu di stream PDF, tapi posisinya di bawah.
            page.insert_text((72, 780), "Dokumen ini diterbitkan sistem OSS", fontsize=9)
            page.insert_text((72, 72), "NOMOR INDUK BERUSAHA: 1234567890123", fontsize=11)
            page.insert_text((72, 110), "Nama Pelaku Usaha", fontsize=11)
            page.insert_text((320, 110), ": PT DUA KOLOM", fontsize=11)
            document.save(str(pdf))
            document.close()

            text = extract_pdf_text(pdf)
            self.assertEqual(text.splitlines()[0], "NOMOR INDUK BERUSAHA: 1234567890123")
            data = parse_nib_text(text)
            self.assertEqual(data.nama_perusahaan, "PT DUA KOLOM")
            self.assertEqual(data.nib, "1234567890123")

    def test_falls_back_to_pypdf_without_pymupdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "dua-kolom.pdf"
            document = fitz.open()
            page = document.new_page(width=595, height=842)
            page.insert_text((72, 72), "NOMOR INDUK BERUSAHA: 1234567890123", fontsize=11)
            page.insert_text((72, 110), "Nama Pelaku Usaha", fontsize=11)
            page.insert_text((320, 110), ": PT TANPA FITZ", fontsize=11)
            document.save(str(pdf))
            document.close()

            original = pdf_converter._text_with_fitz
            pdf_converter._text_with_fitz = lambda *args, **kwargs: (_ for _ in ()).throw(
                ImportError("pymupdf tidak terpasang")
            )
            try:
                text = pdf_converter.extract_pdf_text(pdf)
            finally:
                pdf_converter._text_with_fitz = original

            data = parse_nib_text(text)
            self.assertEqual(data.nama_perusahaan, "PT TANPA FITZ")
            self.assertEqual(data.nib, "1234567890123")

    def test_text_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "nib.pdf"
            make_pdf(pdf, NIB_LINES)
            text = extract_pdf_text(pdf)
            self.assertIn("PT PDF NYATA", text)
            self.assertIn("1234567890123", text)


if __name__ == "__main__":
    unittest.main()
