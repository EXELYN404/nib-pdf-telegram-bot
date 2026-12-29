"""Tes modul cek keaslian NIB (aturan deterministik, tanpa AI)."""

from __future__ import annotations

import unittest

from parser.nib_parser import parse_nib_text
from services.authenticity import (
    FAIL,
    OK,
    VERDICT_OFFICIAL,
    VERDICT_SUSPICIOUS,
    VERDICT_UNKNOWN,
    NibHistory,
    analyze,
    find_nib_occurrences,
    province_in,
)

OSS_TEXT = """NOMOR INDUK BERUSAHA (NIB) 8120013201792
Berdasarkan Undang-Undang Nomor 11 Tahun 2020 tentang Cipta Kerja
Badan Koordinasi Penanaman Modal
Nama Perusahaan : PT UJI KEASLIAN NIB
Alamat Kantor : Jl. Uji No. 9, Kel. Sukamaju, Kota Depok, Jawa Barat 16415
Nomor Telepon : 021-8765432
Email : uji@keaslian.co.id
Kode dan Nama KBLI : 46510
Status Penanaman Modal : PMDN
Skala Usaha : Menengah
Diterbitkan di Jakarta pada tanggal 12 Januari 2024
NIB ini berlaku di seluruh wilayah Republik Indonesia
NOMOR INDUK BERUSAHA (NIB) 8120013201792
"""


def report_of(text: str, **kwargs):
    return analyze(text, parse_nib_text(text), **kwargs)


class AuthenticityTest(unittest.TestCase):
    def test_official_document_scores_full(self) -> None:
        report = report_of(OSS_TEXT)
        self.assertEqual(report.verdict, VERDICT_OFFICIAL)
        self.assertEqual(report.score, 100)
        self.assertEqual(report.nib, "8120013201792")
        self.assertTrue(any(check.level == OK for check in report.checks))

    def test_inconsistent_nib_is_suspicious(self) -> None:
        tampered = OSS_TEXT.replace("(NIB) 8120013201792", "(NIB) 8120013201799", 1)
        report = report_of(tampered)
        self.assertEqual(report.verdict, VERDICT_SUSPICIOUS)
        self.assertTrue(any("tidak konsisten" in check.text for check in report.checks))

    def test_placeholder_name_is_suspicious(self) -> None:
        report = report_of(OSS_TEXT.replace("PT UJI KEASLIAN NIB", "PT CONTOH JAYA"))
        self.assertEqual(report.verdict, VERDICT_SUSPICIOUS)
        self.assertTrue(any("placeholder" in check.text for check in report.checks))

    def test_missing_official_markers_is_suspicious(self) -> None:
        text = (
            "NOMOR INDUK BERUSAHA (NIB) 8120013201792\n"
            "Nama Perusahaan : PT UJI\n"
            "Alamat Kantor : Jl. Uji, Jawa Barat 16415\n"
        )
        report = report_of(text)
        self.assertEqual(report.verdict, VERDICT_SUSPICIOUS)
        self.assertTrue(any(check.level == FAIL for check in report.checks))

    def test_unknown_province_is_warned(self) -> None:
        report = report_of(OSS_TEXT.replace("Jawa Barat 16415", "Negeri Antah 16415"))
        self.assertTrue(any("Provinsi tidak dikenali" in check.text for check in report.checks))

    def test_scan_without_text_is_unknown(self) -> None:
        report = report_of("   \n  ")
        self.assertEqual(report.verdict, VERDICT_UNKNOWN)
        self.assertEqual(report.score, 0)

    def test_history_conflict_marks_fail(self) -> None:
        report = report_of(OSS_TEXT, conflict_name="PT LAIN SEBELUMNYA")
        self.assertEqual(report.verdict, VERDICT_SUSPICIOUS)
        self.assertTrue(any("nama berbeda" in check.text for check in report.checks))

    def test_report_text_mentions_official_link(self) -> None:
        self.assertIn("oss.go.id", report_of(OSS_TEXT).as_text())


class HelperTest(unittest.TestCase):
    def test_find_nib_occurrences(self) -> None:
        self.assertEqual(
            find_nib_occurrences(OSS_TEXT), ["8120013201792", "8120013201792"]
        )

    def test_province_aliases(self) -> None:
        self.assertEqual(province_in("Kota Jakarta Selatan"), "DKI Jakarta")
        self.assertEqual(province_in("Kab. Sleman, DIY"), "DI Yogyakarta")
        self.assertIsNone(province_in("Jl. Tanpa Provinsi"))

    def test_history_tracks_names_per_user(self) -> None:
        history = NibHistory()
        history.remember(1, "8120013201792", "PT SATU")
        self.assertIsNone(history.conflict(1, "8120013201792", "PT SATU"))
        self.assertEqual(history.conflict(1, "8120013201792", "PT DUA"), "PT SATU")
        self.assertIsNone(history.conflict(2, "8120013201792", "PT DUA"))
        history.clear()
        self.assertIsNone(history.conflict(1, "8120013201792", "PT DUA"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
