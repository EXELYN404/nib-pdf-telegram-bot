"""Tes modul cek keaslian NIB (aturan deterministik, tanpa AI)."""

from __future__ import annotations

import unittest

from parser.nib_parser import parse_nib_text
from services.authenticity import (
    DOC_LICENSE,
    DOC_NIB,
    FAIL,
    OK,
    VERDICT_OFFICIAL,
    VERDICT_OFFICIAL_OTHER,
    VERDICT_SUSPICIOUS,
    VERDICT_UNKNOWN,
    NibHistory,
    analyze,
    doc_kind,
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
        self.assertEqual(report.doc_type, DOC_NIB)
        self.assertIn("dokumen NIB", report.title)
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


SIUP_TEXT = """PEMERINTAH REPUBLIK INDONESIA
IZIN USAHA
(Surat Izin Usaha Perdagangan (SIUP))
Berdasarkan ketentuan Pasal 19 ayat (2), Lembaga OSS menerbitkan Izin Usaha
Surat Izin Usaha Perdagangan (SIUP) kepada:
Nama Usaha : PT JASA KELISTRIKAN INDONESIA
Nomor Induk Berusaha : 0220206152206
Alamat Kantor / : JALAN RS. FATMAWATI NO.15, Kel. Gandaria Selatan,
Korespondensi Kec. Cilandak, Kota Adm. Jakarta Selatan, Prov. DKI Jakarta
Kode KBLI : Lihat Lampiran
"""

SERTIFIKAT_TEXT = """PEMERINTAH REPUBLIK INDONESIA
PERIZINAN BERUSAHA BERBASIS RISIKO
SERTIFIKAT STANDAR : 91201013208830009
Berdasarkan Undang-Undang Nomor 6 Tahun 2023 tentang Cipta Kerja, Pemerintah
Republik Indonesia menerbitkan Sertifikat Standar kepada Pelaku Usaha:
1. Nama Pelaku Usaha : PT WIDE DAN PIN
2. Nomor Induk Berusaha (NIB) : 9120101320883
3. Alamat Kantor : Sentra Menteng Blok MN/71, Kec. Pondok Aren, Provinsi Banten,
Kode Pos: 15424
4. Status Penanaman Modal : PMDN
5. No. Telepon : 0217459434
6. Kode Klasifikasi Baku Lapangan Usaha Indonesia : 78421 (KBLI)
"""


class RealWorldFormatTest(unittest.TestCase):
    def test_nib_without_parenthesis_is_found(self) -> None:
        self.assertEqual(find_nib_occurrences(SIUP_TEXT), ["0220206152206"])

    def test_siup_is_classified_as_other_oss_document(self) -> None:
        report = report_of(SIUP_TEXT)
        self.assertEqual(report.doc_type, DOC_LICENSE)
        self.assertEqual(report.doc_label, "SIUP")
        self.assertEqual(report.verdict, VERDICT_OFFICIAL_OTHER)
        self.assertGreaterEqual(report.score, 75)
        self.assertTrue(any("bukan halaman NIB" in check.text for check in report.checks))

    def test_single_nib_occurrence_is_not_penalized(self) -> None:
        report = report_of(SERTIFIKAT_TEXT)
        self.assertEqual(report.doc_type, DOC_LICENSE)
        self.assertEqual(report.score, 100)
        self.assertTrue(
            any(check.level == OK and "tercetak sekali" in check.text for check in report.checks)
        )

    def test_document_kind_detection(self) -> None:
        self.assertEqual(doc_kind(OSS_TEXT)[0], DOC_NIB)
        self.assertEqual(doc_kind(SIUP_TEXT)[1], "SIUP")
        self.assertEqual(doc_kind("IZIN : 02200032108830001\nNama : PT X")[1], "Izin Berusaha")
        self.assertEqual(doc_kind("teks biasa tanpa penanda")[0], "unknown")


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
