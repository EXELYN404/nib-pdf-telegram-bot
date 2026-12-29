"""Uji parser NIB dan format caption (tanpa jaringan, tanpa AI)."""

from __future__ import annotations

import unittest

from parser.nib_parser import (
    EMPTY,
    NIBData,
    build_caption,
    build_data_text,
    normalize_text,
    parse_nib_pages,
    parse_nib_text,
)

INLINE_TEXT = """\
PEMERINTAH REPUBLIK INDONESIA
NOMOR INDUK BERUSAHA (NIB) : 1234567890123
Nama Pelaku Usaha : PT CONTOH JAYA
Alamat Kantor : Jl. Contoh Raya No. 12, Kel. Menteng, Kec. Menteng, Jakarta Pusat 10310
No. Telepon : 021-1234567
Email : admin@contoh.co.id
"""

STACKED_TEXT = """\
NOMOR INDUK BERUSAHA (NIB)
1234567890123

Nama Pelaku Usaha
PT SUMBER MAKMUR

Alamat Kantor
Jl. Merdeka No. 5
Kelurahan Cikini
Kecamatan Menteng
Jakarta Pusat
Kode Pos 10330

No. Telepon
+62 812 3456 7890

Email
kontak@sumbermakmur.co.id
"""

MERGED_TEXT = (
    "Nama Pelaku Usaha : PT MAJU BERSAMA Alamat Kantor : Jl. Sudirman Kav. 1 "
    "Jakarta Selatan 12190 No. Telepon : 021 555 1234 Email : halo@majubersama.id "
    "NOMOR INDUK BERUSAHA (NIB) : 9876543210987"
)


class ParseInlineLayoutTest(unittest.TestCase):
    def test_inline_fields(self):
        data = parse_nib_text(INLINE_TEXT)
        self.assertEqual(data.nama_perusahaan, "PT CONTOH JAYA")
        self.assertEqual(
            data.alamat_kantor,
            "Jl. Contoh Raya No. 12, Kel. Menteng, Kec. Menteng, Jakarta Pusat 10310",
        )
        self.assertEqual(data.nomor_telepon, "021-1234567")
        self.assertEqual(data.email, "admin@contoh.co.id")
        self.assertEqual(data.nib, "1234567890123")


class ParseStackedLayoutTest(unittest.TestCase):
    def test_stacked_fields(self):
        data = parse_nib_text(STACKED_TEXT)
        self.assertEqual(data.nama_perusahaan, "PT SUMBER MAKMUR")
        self.assertEqual(
            data.alamat_kantor,
            "Jl. Merdeka No. 5, Kelurahan Cikini, Kecamatan Menteng, "
            "Jakarta Pusat, Kode Pos 10330",
        )
        self.assertEqual(data.nomor_telepon, "+62 812 3456 7890")
        self.assertEqual(data.email, "kontak@sumbermakmur.co.id")
        self.assertEqual(data.nib, "1234567890123")

    def test_page_footer_is_not_part_of_value(self):
        raw = (
            "Nama Pelaku Usaha\n"
            "PT SUMBER MAKMUR\n"
            "Halaman 1 dari 3\n"
            "Alamat Kantor\n"
            "Jl. Merdeka No. 5, Jakarta Pusat\n"
            "Halaman 2 dari 3\n"
            "NOMOR INDUK BERUSAHA (NIB) : 1234567890123\n"
        )
        data = parse_nib_text(raw)
        self.assertEqual(data.nama_perusahaan, "PT SUMBER MAKMUR")
        self.assertEqual(data.alamat_kantor, "Jl. Merdeka No. 5, Jakarta Pusat")
        self.assertEqual(data.nib, "1234567890123")


class ParseOssNumberedLayoutTest(unittest.TestCase):
    """Layout OSS nyata: label bernomor, tab, alamat terlipat."""

    TEXT = (
        "NOMOR INDUK BERUSAHA: 8120013201792\n"
        "1. Nama Pelaku Usaha : PT TRISURO ARTHA MEDITECH\n"
        "2. Alamat Kantor : RUKO NIRWANA EKSEKUTIF BLOK RK 75 JL. KENDALSARI\n"
        "WONOREJO RUNGKUT SURABAYA, Desa/Kelurahan Wonorejo, Kec.\n"
        "Rungkut, Kota Surabaya, Provinsi Jawa Timur,\n"
        "Kode Pos: 60296\n"
        "No. Telepon : 03187862622\n"
        "Email : trisuro.arthameditech@gmail.com\n"
        "3. Status Penanaman Modal : PMDN\n"
    )

    def test_numbered_labels_do_not_leak_into_values(self):
        data = parse_nib_text(self.TEXT)
        self.assertEqual(data.nama_perusahaan, "PT TRISURO ARTHA MEDITECH")
        self.assertEqual(data.nomor_telepon, "03187862622")
        self.assertEqual(data.email, "trisuro.arthameditech@gmail.com")
        self.assertEqual(data.nib, "8120013201792")

    def test_wrapped_address_is_joined_neatly(self):
        data = parse_nib_text(self.TEXT)
        self.assertEqual(
            data.alamat_kantor,
            "RUKO NIRWANA EKSEKUTIF BLOK RK 75 JL. KENDALSARI, "
            "WONOREJO RUNGKUT SURABAYA, Desa/Kelurahan Wonorejo, "
            "Kec. Rungkut, Kota Surabaya, Provinsi Jawa Timur, Kode Pos: 60296",
        )
        self.assertNotIn("Kec.,", data.alamat_kantor)

    def test_tab_separated_values(self):
        raw = (
            "1. Nama\tPelaku\tUsaha : PT TAB SEJAHTERA\n"
            "2. Alamat\tKantor : Jl.\tTab\tNo.\t5\n"
            "No.\tTelepon : 021-555\n"
            "Email : tab@contoh.co.id\n"
        )
        data = parse_nib_text(raw)
        self.assertEqual(data.nama_perusahaan, "PT TAB SEJAHTERA")
        self.assertEqual(data.alamat_kantor, "Jl. Tab No. 5")
        self.assertEqual(data.nomor_telepon, "021-555")
        self.assertEqual(data.email, "tab@contoh.co.id")

    def test_wrapped_prefix_words_join_without_comma(self):
        raw = (
            "1. Nama Pelaku Usaha : PT PREFIX\n"
            "2. Alamat Kantor : Menara Cakrawala, Jalan M.H. Thamrin Nomor 5A, Desa/Kelurahan\n"
            "Kebon Sirih, Kec. Menteng, Kota Adm. Jakarta Pusat, Provinsi DKI\n"
            "Jakarta,\n"
            "Kode Pos: 10340\n"
            "No. Telepon : 085710900196\n"
        )
        data = parse_nib_text(raw)
        self.assertEqual(
            data.alamat_kantor,
            "Menara Cakrawala, Jalan M.H. Thamrin Nomor 5A, Desa/Kelurahan Kebon Sirih, "
            "Kec. Menteng, Kota Adm. Jakarta Pusat, Provinsi DKI Jakarta, Kode Pos: 10340",
        )

    def test_korespondensi_label_and_npwp_stop(self):
        raw = (
            "Nama Perusahaan : PT AIZEN INDONESIA\n"
            "Alamat Kantor/Korespondensi : RUKO BOULEVARD BLOK CC 3D NO. 8 JL.\n"
            "NIAGA RAYA, PASIRSARI, Kel.\n"
            "Pasirsari, Kec. Cikarang Selatan, Prov. Jawa Barat\n"
            "NPWP : 31.812.636.4-413.000\n"
            "Nomor Telepon : 02189384292\n"
            "Nomor Fax : -\n"
            "Email : info@contoh.co.id\n"
        )
        data = parse_nib_text(raw)
        self.assertEqual(
            data.alamat_kantor,
            "RUKO BOULEVARD BLOK CC 3D NO. 8 JL. NIAGA RAYA, PASIRSARI, "
            "Kel. Pasirsari, Kec. Cikarang Selatan, Prov. Jawa Barat",
        )
        self.assertNotIn("NPWP", data.alamat_kantor)
        self.assertNotIn("Korespondensi", data.alamat_kantor)
        self.assertEqual(data.nomor_telepon, "02189384292")
        self.assertEqual(data.email, "info@contoh.co.id")

    def test_alias_labels(self):
        raw = (
            "Nama Usaha : PT ALIAS\n"
            "Alamat Usaha : Jl. Alias No. 1\n"
            "Telp : 021-777\n"
        )
        data = parse_nib_text(raw)
        self.assertEqual(data.nama_perusahaan, "PT ALIAS")
        self.assertEqual(data.alamat_kantor, "Jl. Alias No. 1")
        self.assertEqual(data.nomor_telepon, "021-777")


class ParseMergedColumnsTest(unittest.TestCase):
    def test_merged_single_line(self):
        data = parse_nib_text(MERGED_TEXT)
        self.assertEqual(data.nama_perusahaan, "PT MAJU BERSAMA")
        self.assertEqual(data.alamat_kantor, "Jl. Sudirman Kav. 1 Jakarta Selatan 12190")
        self.assertEqual(data.nomor_telepon, "021 555 1234")
        self.assertEqual(data.email, "halo@majubersama.id")
        self.assertEqual(data.nib, "9876543210987")


class ParseEdgeCasesTest(unittest.TestCase):
    def test_missing_fields_become_dash(self):
        data = parse_nib_text("Dokumen tanpa data NIB sama sekali.")
        self.assertTrue(data.empty)
        self.assertEqual(data.as_dict()["nama_perusahaan"], EMPTY)
        self.assertEqual(data.as_dict()["nib"], EMPTY)

    def test_empty_text(self):
        self.assertTrue(parse_nib_text("").empty)
        self.assertTrue(parse_nib_text("   \n\t ").empty)

    def test_nib_grouped_digits(self):
        data = parse_nib_text(
            "NOMOR INDUK BERUSAHA (NIB) : 1234 5678 9012 3\n"
            "Nama Perusahaan : CV KECIL\n"
        )
        self.assertEqual(data.nib, "1234567890123")

    def test_case_and_separator_variants(self):
        data = parse_nib_text(
            "NAMA PELAKU USAHA: PT HURUF BESAR\n"
            "ALAMAT KANTOR : Jl. Mawar No. 7\n"
            "NO TELEPON : 0812-3456-7890\n"
            "E-MAIL : cs@hurufbesar.co.id\n"
            "NOMOR INDUK BERUSAHA : 1111222233334\n"
        )
        self.assertEqual(data.nama_perusahaan, "PT HURUF BESAR")
        self.assertEqual(data.alamat_kantor, "Jl. Mawar No. 7")
        self.assertEqual(data.nomor_telepon, "0812-3456-7890")
        self.assertEqual(data.email, "cs@hurufbesar.co.id")
        self.assertEqual(data.nib, "1111222233334")

    def test_email_in_company_name_is_not_confused(self):
        data = parse_nib_text(
            "Nama Perusahaan : PT MAIL JAYA\n"
            "Email : mail@jaya.co.id\n"
        )
        self.assertEqual(data.nama_perusahaan, "PT MAIL JAYA")
        self.assertEqual(data.email, "mail@jaya.co.id")

    def test_pages_are_joined(self):
        data = parse_nib_pages(
            [
                "NOMOR INDUK BERUSAHA (NIB) : 5555666677778\n",
                "Nama Perusahaan : PT DUA HALAMAN\nEmail : dua@halaman.id\n",
            ]
        )
        self.assertEqual(data.nib, "5555666677778")
        self.assertEqual(data.nama_perusahaan, "PT DUA HALAMAN")
        self.assertEqual(data.email, "dua@halaman.id")

    def test_normalize_text_keeps_line_breaks(self):
        self.assertEqual(normalize_text("a\r\nb\u00a0c"), "a\nb c")


class CaptionTest(unittest.TestCase):
    DATA = NIBData(
        nama_perusahaan="PT CONTOH JAYA",
        alamat_kantor="Jl. Contoh Raya No. 12, Jakarta Pusat 10310",
        nomor_telepon="021-1234567",
        email="admin@contoh.co.id",
        nib="1234567890123",
    )

    def test_exact_format(self):
        expected = (
            "Nama Perusahaan | PT CONTOH JAYA\n"
            "Alamat Kantor | Jl. Contoh Raya No. 12, Jakarta Pusat 10310\n"
            "Nomor Telepon | 021-1234567\n"
            "Email | admin@contoh.co.id\n"
            "NOMOR INDUK BERUSAHA (NIB) 1234567890123"
        )
        self.assertEqual(build_caption(self.DATA), expected)

    def test_missing_fields_use_dash(self):
        caption = build_caption(NIBData())
        self.assertIn("Nama Perusahaan | -", caption)
        self.assertIn("NOMOR INDUK BERUSAHA (NIB) -", caption)

    def test_long_address_is_truncated_safely(self):
        data = NIBData(
            nama_perusahaan="PT ALAMAT PANJANG",
            alamat_kantor="Jl. " + ("Sangat Panjang " * 200),
            nomor_telepon="021-000",
            email="a@b.co",
            nib="9999888877776",
        )
        caption = build_caption(data, soft_limit=1000, hard_limit=1024)
        self.assertLessEqual(len(caption), 1024)
        self.assertLessEqual(len(caption), 1000)
        alamat_line = [line for line in caption.splitlines() if line.startswith("Alamat Kantor | ")][0]
        self.assertTrue(alamat_line.endswith("..."))
        self.assertIn("NOMOR INDUK BERUSAHA (NIB) 9999888877776", caption)

    def test_short_caption_is_not_truncated(self):
        caption = build_caption(self.DATA)
        self.assertNotIn("...", caption)

    def test_data_text(self):
        text = build_data_text(self.DATA)
        self.assertIn("Nama Perusahaan: PT CONTOH JAYA", text)
        self.assertIn("NIB: 1234567890123", text)


if __name__ == "__main__":
    unittest.main()
