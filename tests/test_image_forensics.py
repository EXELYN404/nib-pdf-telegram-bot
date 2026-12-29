"""Tes analisis foto NIB (metadata, geometri, ELA) tanpa OCR."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, PngImagePlugin

from services.image_forensics import (
    FAIL,
    OK,
    VERDICT_CLEAN,
    VERDICT_EDITED,
    VERDICT_REVIEW,
    VERDICT_UNKNOWN,
    analyze_image,
    ela_blocks,
)


def a4_scan(width: int = 1240, height: int = 1754) -> Image.Image:
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    y = 80
    for _ in range(28):
        draw.rectangle([90, y, 700, y + 14], fill=(20, 20, 25))
        y += 48
    return image


class ImageForensicsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def save(self, name: str, image: Image.Image, **kwargs) -> Path:
        path = self.dir / name
        image.save(path, **kwargs)
        return path

    def test_clean_a4_scan_is_clean(self) -> None:
        report = analyze_image(self.save("scan.jpg", a4_scan(), quality=90))
        self.assertEqual(report.verdict, VERDICT_CLEAN)
        self.assertEqual(report.score, 100)
        self.assertTrue(any(check.level == OK for check in report.checks))

    def test_editor_metadata_is_flagged(self) -> None:
        info = PngImagePlugin.PngInfo()
        info.add_text("Software", "Adobe Photoshop 24.0 (Windows)")
        report = analyze_image(self.save("ps.png", a4_scan(), pnginfo=info))
        self.assertEqual(report.verdict, VERDICT_EDITED)
        self.assertTrue(any(check.level == FAIL for check in report.checks))
        self.assertIn("photoshop", report.as_text().lower())

    def test_screenshot_ratio_is_reviewed(self) -> None:
        report = analyze_image(self.save("screen.jpg", Image.new("RGB", (1080, 2340), "white")))
        self.assertEqual(report.verdict, VERDICT_REVIEW)
        self.assertIn("bukan A4", report.as_text())

    def test_tiny_image_is_reviewed(self) -> None:
        report = analyze_image(self.save("small.jpg", Image.new("RGB", (400, 566), "white")))
        self.assertEqual(report.verdict, VERDICT_REVIEW)
        self.assertIn("Resolusi sangat kecil", report.as_text())

    def test_broken_file_is_unknown(self) -> None:
        path = self.dir / "rusak.jpg"
        path.write_bytes(b"bukan gambar")
        report = analyze_image(path)
        self.assertEqual(report.verdict, VERDICT_UNKNOWN)
        self.assertEqual(report.score, 0)

    def test_compressed_note_mentions_telegram(self) -> None:
        report = analyze_image(self.save("foto.jpg", a4_scan(), quality=85), compressed=True)
        self.assertIn("foto Telegram", report.as_text())

    def test_report_always_disclaims_ocr(self) -> None:
        text = analyze_image(self.save("scan2.jpg", a4_scan(), quality=90)).as_text()
        self.assertIn("Tanpa OCR", text)
        self.assertIn("oss.go.id", text)

    def test_ela_blocks_returns_ratio_peak_and_blocks(self) -> None:
        ratio, peak, blocks = ela_blocks(a4_scan())
        self.assertGreaterEqual(ratio, 0.0)
        self.assertLessEqual(ratio, 1.0)
        self.assertGreaterEqual(peak, 0)
        self.assertGreater(blocks, 0)

    def test_ela_is_reported_as_weak_indicator(self) -> None:
        report = analyze_image(self.save("scan3.jpg", a4_scan(), quality=90))
        self.assertIn("indikator lemah", report.as_text().lower())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
