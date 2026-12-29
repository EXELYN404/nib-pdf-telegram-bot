"""Tes OCR lokal (Tesseract). Dilewati bila biner/paket tidak terpasang."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from parser.nib_parser import build_caption, parse_nib_text
from services import ocr

LINES = [
    "PEMERINTAH REPUBLIK INDONESIA",
    "NOMOR INDUK BERUSAHA (NIB) : 8120013201792",
    "Nama Perusahaan : PT UJI OCR NUSANTARA",
    "Alamat Kantor : Jl. Uji No. 9, Kel. Sukamaju, Depok, Jawa Barat 16415",
    "Nomor Telepon : 021-8765432",
    "Email : uji@keaslian.co.id",
    "Kode dan Nama KBLI : 46510",
    "Status Penanaman Modal : PMDN",
]

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/system/fonts/Roboto-Regular.ttf",
)


def _font(size: int) -> ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def render(lines: list[str], width: int = 1240, height: int = 1754) -> Image.Image:
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font = _font(26)
    y = 90
    for line in lines:
        draw.text((70, y), line, fill=(15, 15, 20), font=font)
        y += 46
    return image


class OcrTest(unittest.TestCase):
    def test_available_returns_bool(self) -> None:
        self.assertIsInstance(ocr.available(), bool)

    @unittest.skipUnless(ocr.available(), "Tesseract tidak terpasang")
    def test_ocr_reads_nib_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nib.png"
            render(LINES).save(path)
            text = ocr.image_to_text(path)

        data = parse_nib_text(text)
        self.assertEqual(data.nib, "8120013201792")
        self.assertIn("UJI OCR", data.nama_perusahaan.upper())
        self.assertIn("8765432", data.nomor_telepon.replace("-", ""))
        self.assertIn("uji@keaslian.co.id", data.email.lower())

    @unittest.skipUnless(ocr.available(), "Tesseract tidak terpasang")
    def test_ocr_caption_matches_pdf_caption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nib.png"
            render(LINES).save(path)
            ocr_text = ocr.image_to_text(path)

        pdf_caption = build_caption(parse_nib_text("\n".join(LINES)))
        ocr_caption = build_caption(parse_nib_text(ocr_text))
        self.assertEqual(ocr_caption.splitlines()[0], pdf_caption.splitlines()[0])
        self.assertIn("8120013201792", ocr_caption)
        self.assertLessEqual(len(ocr_caption), 1024)

    def test_unavailable_raises(self) -> None:
        original = ocr.available
        ocr.available = lambda: False
        try:
            with self.assertRaises(ocr.OcrUnavailable):
                ocr.image_to_text(Path("tidak-ada.png"))
        finally:
            ocr.available = original


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
