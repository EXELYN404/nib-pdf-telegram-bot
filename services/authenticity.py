"""Pemeriksaan keaslian dokumen NIB tanpa AI dan tanpa jaringan.

Semua aturan deterministik: pola NIB, konsistensi NIB, penanda dokumen OSS,
kelengkapan field, kewajaran kontak, dan deteksi placeholder. Skor dihitung
dari bobot yang benar-benar berlaku untuk jenis dokumen, sehingga sertifikat
OSS lain (Sertifikat Standar, Izin, PB-UMKU, SIUP) tidak dihukum karena tidak
memuat kalimat khusus halaman NIB.

Hasilnya bukan bukti registrasi di OSS — verifikasi resmi tetap di oss.go.id.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from parser.nib_parser import EMPTY, NIBData, normalize_text

OK = "ok"
WARN = "warn"
FAIL = "fail"
INFO = "info"

DOC_NIB = "nib"
DOC_LICENSE = "license"
DOC_UNKNOWN = "unknown"

VERDICT_OFFICIAL = "official"
VERDICT_OFFICIAL_OTHER = "official_other"
VERDICT_REVIEW = "review"
VERDICT_SUSPICIOUS = "suspicious"
VERDICT_UNKNOWN = "unknown"

VERDICT_TITLES = {
    VERDICT_OFFICIAL: "✅ Terlihat resmi (dokumen NIB)",
    VERDICT_OFFICIAL_OTHER: "✅ Terlihat resmi (dokumen OSS lain)",
    VERDICT_REVIEW: "⚠️ Perlu dicek manual",
    VERDICT_SUSPICIOUS: "❌ Tidak seperti dokumen OSS",
    VERDICT_UNKNOWN: "❔ Tidak bisa dinilai",
}

PROVINCES = (
    "Aceh",
    "Sumatera Utara",
    "Sumatera Barat",
    "Riau",
    "Kepulauan Riau",
    "Jambi",
    "Bengkulu",
    "Sumatera Selatan",
    "Kepulauan Bangka Belitung",
    "Lampung",
    "Banten",
    "DKI Jakarta",
    "Jawa Barat",
    "Jawa Tengah",
    "DI Yogyakarta",
    "Jawa Timur",
    "Bali",
    "Nusa Tenggara Barat",
    "Nusa Tenggara Timur",
    "Kalimantan Barat",
    "Kalimantan Tengah",
    "Kalimantan Selatan",
    "Kalimantan Timur",
    "Kalimantan Utara",
    "Sulawesi Utara",
    "Gorontalo",
    "Sulawesi Tengah",
    "Sulawesi Barat",
    "Sulawesi Selatan",
    "Sulawesi Tenggara",
    "Maluku",
    "Maluku Utara",
    "Papua",
    "Papua Barat",
    "Papua Barat Daya",
    "Papua Tengah",
    "Papua Pegunungan",
    "Papua Selatan",
)

PROVINCE_ALIASES = {
    "jakarta": "DKI Jakarta",
    "dki": "DKI Jakarta",
    "yogyakarta": "DI Yogyakarta",
    "jogja": "DI Yogyakarta",
    "diy": "DI Yogyakarta",
    "bangka belitung": "Kepulauan Bangka Belitung",
    "kepulauan bangka": "Kepulauan Bangka Belitung",
    "ntb": "Nusa Tenggara Barat",
    "ntt": "Nusa Tenggara Timur",
    "sumut": "Sumatera Utara",
    "sumbar": "Sumatera Barat",
    "sumsel": "Sumatera Selatan",
    "kalbar": "Kalimantan Barat",
    "kaltim": "Kalimantan Timur",
    "kalsel": "Kalimantan Selatan",
    "kalteng": "Kalimantan Tengah",
    "kaltara": "Kalimantan Utara",
    "sulsel": "Sulawesi Selatan",
    "sulut": "Sulawesi Utara",
    "sulteng": "Sulawesi Tengah",
    "sultra": "Sulawesi Tenggara",
    "sulbar": "Sulawesi Barat",
    "malut": "Maluku Utara",
    "papbar": "Papua Barat",
}

ISSUER_MARKER = (
    "Lembaga penerbit (Pemerintah RI / OSS / BKPM)",
    (
        "pemerintah republik indonesia",
        "lembaga oss",
        "badan koordinasi penanaman modal",
        "kementerian investasi",
    ),
)

# Penanda yang hanya ada pada halaman NIB (bukan pada izin/sertifikat OSS lain).
NIB_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Nomor Induk Berusaha", ("nomor induk berusaha",)),
    ISSUER_MARKER,
    ("Dasar hukum Cipta Kerja", ("cipta kerja",)),
    ("Kode dan Nama KBLI", ("kbli", "klasifikasi baku lapangan usaha")),
    ("Status Penanaman Modal", ("status penanaman modal", "pmdn", "pma")),
    ("Tanggal penerbitan", ("diterbitkan", "menerbitkan")),
    (
        "Kalimat NIB berlaku seluruh Indonesia",
        ("berlaku di seluruh wilayah", "hak akses kepabeanan"),
    ),
)

LICENSE_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Nomor Induk Berusaha", ("nomor induk berusaha",)),
    ISSUER_MARKER,
    ("Kode dan Nama KBLI", ("kbli", "klasifikasi baku lapangan usaha")),
    ("Status Penanaman Modal", ("status penanaman modal", "pmdn", "pma")),
)

LICENSE_LABELS = (
    ("sertifikat standar", "Sertifikat Standar"),
    ("pb-umku", "PB-UMKU"),
    ("menunjang kegiatan usaha", "PB-UMKU"),
    ("surat izin usaha perdagangan", "SIUP"),
    ("izin :", "Izin Berusaha"),
    ("sertifikat", "Sertifikat OSS"),
)

PLACEHOLDER_TOKENS = (
    "contoh",
    "draft",
    "sample",
    "dummy",
    "lorem",
    "placeholder",
    "xxx",
    "nama perusahaan",
    "pt contoh",
)

LEGAL_FORMS = ("pt", "cv", "yayasan", "koperasi", "ud", "firma", "perum", "perumda", "persero")

NIB_NEAR_RE = re.compile(
    r"(?:NIB\b|NOMOR\s+INDUK\s+BERUSAHA\b)[^\d]{0,40}(\d{13})", re.IGNORECASE
)
DIGITS_RE = re.compile(r"\D")
POSTAL_LABEL_RE = re.compile(r"kode\s*pos\s*[:\-]?\s*(\d{5})", re.IGNORECASE)
POSTAL_ANY_RE = re.compile(r"\b(\d{5})\b")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

WEIGHTS = {
    "nib_format": 20,
    "nib_consistency": 15,
    "markers": 20,
    "fields": 15,
    "region": 10,
    "contact": 10,
    "placeholder": 10,
}


@dataclass(frozen=True)
class Check:
    level: str
    text: str


@dataclass
class Report:
    score: int
    verdict: str
    checks: list[Check] = field(default_factory=list)
    nib: str = EMPTY
    doc_type: str = DOC_UNKNOWN
    doc_label: str = "Dokumen tidak dikenali"

    @property
    def title(self) -> str:
        return VERDICT_TITLES[self.verdict]

    def as_text(self) -> str:
        icons = {OK: "✅", WARN: "⚠️", FAIL: "❌", INFO: "ℹ️"}
        lines = [
            "CEK KEASLIAN DOKUMEN NIB",
            f"Status: {self.title}",
            f"Skor: {self.score}/100",
            f"Jenis dokumen: {self.doc_label}",
            f"NIB: {self.nib or '-'}",
            "",
        ]
        lines.extend(f"{icons.get(check.level, '-')} {check.text}" for check in self.checks)
        lines.append("")
        lines.append("Verifikasi resmi: https://oss.go.id/id/pencarian-nib")
        return "\n".join(lines)


def find_nib_occurrences(text: str) -> list[str]:
    """Ambil semua angka 13 digit yang tercetak setelah NIB / Nomor Induk Berusaha."""
    return NIB_NEAR_RE.findall(text)


def doc_kind(text: str) -> tuple[str, str]:
    """Tentukan jenis dokumen: halaman NIB, izin/sertifikat OSS lain, atau tidak jelas."""
    lower = text.lower()
    if "berlaku di seluruh wilayah" in lower or "hak akses kepabeanan" in lower:
        return DOC_NIB, "Dokumen NIB"
    for marker, label in LICENSE_LABELS:
        if marker in lower:
            return DOC_LICENSE, label
    return DOC_UNKNOWN, "Dokumen tidak dikenali"


def province_in(address: str) -> str | None:
    lowered = address.lower()
    # Nama terpanjang lebih dulu agar "Papua Barat" tidak tertangkap "Papua".
    for province in sorted(PROVINCES, key=len, reverse=True):
        if province.lower() in lowered:
            return province
    for alias, province in PROVINCE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", lowered):
            return province
    return None


def _phone_ok(phone: str) -> bool:
    digits = DIGITS_RE.sub("", phone)
    if not 8 <= len(digits) <= 15:
        return False
    return digits.startswith(("0", "62", "8"))


def _present(value: str) -> bool:
    return bool(value and value.strip() and value.strip() != EMPTY)


def _verdict(score: int, has_fail: bool, doc_type: str) -> str:
    if has_fail:
        return VERDICT_SUSPICIOUS
    threshold = 80 if doc_type == DOC_NIB else 75
    if score >= threshold:
        return VERDICT_OFFICIAL if doc_type == DOC_NIB else VERDICT_OFFICIAL_OTHER
    if score >= 50:
        return VERDICT_REVIEW
    return VERDICT_SUSPICIOUS


def analyze(
    text: str,
    data: NIBData,
    producer: str = "",
    creator: str = "",
    conflict_name: str | None = None,
) -> Report:
    """Nilai satu dokumen. `conflict_name` diisi bila NIB yang sama pernah muncul
    dengan nama perusahaan berbeda di perangkat ini."""
    raw = normalize_text(text or "")
    doc_type, doc_label = doc_kind(raw)
    if not raw.strip():
        return Report(
            score=0,
            verdict=VERDICT_UNKNOWN,
            nib=data.nib,
            doc_type=DOC_UNKNOWN,
            doc_label="Tidak ada teks",
            checks=[
                Check(
                    WARN,
                    "PDF tidak punya lapisan teks (hasil scan/foto). "
                    "Kirim PDF asli unduhan OSS agar bisa dianalisis.",
                )
            ],
        )

    lower = raw.lower()
    checks: list[Check] = [Check(INFO, f"Jenis dokumen: {doc_label}")]
    earned = 0.0
    possible = 0.0
    has_fail = False

    def add(points: float, weight: float) -> None:
        nonlocal earned, possible
        earned += points
        possible += weight

    # 1. Format NIB.
    nib = (data.nib or "").strip()
    if re.fullmatch(r"\d{13}", nib):
        add(WEIGHTS["nib_format"], WEIGHTS["nib_format"])
        checks.append(Check(OK, f"NIB 13 digit: {nib}"))
    else:
        has_fail = True
        add(0, WEIGHTS["nib_format"])
        checks.append(
            Check(FAIL, f"Field NIB tidak berisi 13 digit angka (terbaca: {nib or 'kosong'})")
        )

    # 2. Konsistensi NIB di seluruh dokumen.
    occurrences = find_nib_occurrences(raw)
    unique = sorted(set(occurrences))
    if not occurrences:
        add(0, WEIGHTS["nib_consistency"])
        checks.append(Check(WARN, "NIB tidak ditemukan pada teks dokumen"))
    elif len(unique) > 1:
        has_fail = True
        add(0, WEIGHTS["nib_consistency"])
        checks.append(Check(FAIL, "NIB tidak konsisten di dokumen: " + ", ".join(unique[:3])))
    elif nib and unique[0] != nib:
        has_fail = True
        add(0, WEIGHTS["nib_consistency"])
        checks.append(Check(FAIL, f"NIB tercetak {unique[0]} tapi field berisi {nib}"))
    else:
        add(WEIGHTS["nib_consistency"], WEIGHTS["nib_consistency"])
        times = "sekali" if len(occurrences) == 1 else f"{len(occurrences)} kali"
        checks.append(Check(OK, f"NIB tercetak {times} dan cocok dengan field"))

    # 3. Penanda dokumen OSS sesuai jenis dokumen.
    markers = LICENSE_MARKERS if doc_type == DOC_LICENSE else NIB_MARKERS
    found = [label for label, alternatives in markers if any(a in lower for a in alternatives)]
    missing = [label for label, _ in markers if label not in found]
    add(round(WEIGHTS["markers"] * len(found) / len(markers)), WEIGHTS["markers"])
    if not missing:
        checks.append(Check(OK, f"Penanda dokumen OSS lengkap ({len(markers)}/{len(markers)})"))
    elif len(found) * 2 >= len(markers):
        checks.append(
            Check(
                WARN,
                f"Penanda OSS {len(found)}/{len(markers)}; hilang: {', '.join(missing)}",
            )
        )
    else:
        has_fail = True
        checks.append(
            Check(
                FAIL,
                f"Hanya {len(found)}/{len(markers)} penanda dokumen OSS; "
                f"hilang: {', '.join(missing)}",
            )
        )

    # 4. Kelengkapan field utama (dokumen izin hanya wajib memuat tiga field).
    values = {
        "Nama Perusahaan": data.nama_perusahaan,
        "Alamat Kantor": data.alamat_kantor,
        "NIB": data.nib,
    }
    if doc_type == DOC_NIB:
        values["Nomor Telepon"] = data.nomor_telepon
        values["Email"] = data.email
    missing_fields = [name for name, value in values.items() if not _present(value)]
    add(
        round(WEIGHTS["fields"] * (len(values) - len(missing_fields)) / len(values)),
        WEIGHTS["fields"],
    )
    if missing_fields:
        checks.append(Check(WARN, "Field kosong: " + ", ".join(missing_fields)))
    else:
        checks.append(Check(OK, "Field utama lengkap"))

    # 5. Wilayah: provinsi + kode pos.
    address = data.alamat_kantor if _present(data.alamat_kantor) else ""
    province = province_in(address)
    add(6 if province else 0, 6)
    if province:
        checks.append(Check(OK, f"Provinsi dikenali: {province}"))
    else:
        checks.append(Check(WARN, "Provinsi tidak dikenali di alamat"))
    postal = POSTAL_LABEL_RE.search(raw) or POSTAL_ANY_RE.search(address)
    add(4 if postal else 0, 4)
    if not postal:
        checks.append(Check(WARN, "Kode pos 5 digit tidak ditemukan"))

    # 6. Kewajaran kontak. Dokumen izin/sertifikat sering tidak mencantumkan
    # kontak; field yang memang tidak ada tidak dihitung sebagai pelanggaran.
    phone = data.nomor_telepon if _present(data.nomor_telepon) else ""
    email = data.email if _present(data.email) else ""
    if phone or doc_type == DOC_NIB:
        add(5 if phone and _phone_ok(phone) else 0, 5)
        if not (phone and _phone_ok(phone)):
            checks.append(Check(WARN, f"Nomor telepon tidak lazim: {phone or 'kosong'}"))
    if email or doc_type == DOC_NIB:
        add(5 if email and EMAIL_RE.match(email) else 0, 5)
        if not (email and EMAIL_RE.match(email)):
            checks.append(Check(WARN, f"Email tidak lazim: {email or 'kosong'}"))

    # 7. Placeholder.
    haystack = f"{data.nama_perusahaan} {data.alamat_kantor}".lower()
    hit = next((token for token in PLACEHOLDER_TOKENS if token in haystack), None)
    if hit:
        has_fail = True
        add(0, WEIGHTS["placeholder"])
        checks.append(Check(FAIL, f"Dokumen memakai kata placeholder: “{hit}”"))
    else:
        add(WEIGHTS["placeholder"], WEIGHTS["placeholder"])

    # 8. Sinyal tambahan (tanpa bobot).
    if doc_type == DOC_LICENSE:
        checks.append(
            Check(INFO, "Dokumen ini izin/sertifikat OSS, bukan halaman NIB; NIB hanya referensi")
        )
    name_lower = (data.nama_perusahaan or "").lower()
    if any(name_lower.startswith(form) for form in LEGAL_FORMS):
        checks.append(Check(INFO, "Nama memakai bentuk badan usaha yang lazim"))
    if producer or creator:
        checks.append(Check(INFO, f"Metadata PDF: {producer or '-'} / {creator or '-'}"))
    if conflict_name:
        has_fail = True
        checks.append(
            Check(FAIL, f"NIB ini pernah muncul dengan nama berbeda: “{conflict_name}”")
        )

    score = round(100 * earned / possible) if possible else 0
    score = max(0, min(100, score))
    return Report(
        score=score,
        verdict=_verdict(score, has_fail, doc_type),
        checks=checks,
        nib=nib,
        doc_type=doc_type,
        doc_label=doc_label,
    )


class NibHistory:
    """Ingatan nama perusahaan per NIB, untuk mendeteksi NIB yang dipakai ulang
    dengan identitas berbeda. Disimpan di RAM dan berlaku per pengguna."""

    def __init__(self, max_entries: int = 2000) -> None:
        self._seen: dict[tuple[int, str], str] = {}
        self._max_entries = max_entries

    def conflict(self, user_id: int, nib: str, name: str) -> str | None:
        if not nib or not name:
            return None
        previous = self._seen.get((user_id, nib))
        if previous and previous.strip().lower() != name.strip().lower():
            return previous
        return None

    def remember(self, user_id: int, nib: str, name: str) -> None:
        if not nib or not name:
            return
        self._seen[(user_id, nib)] = name
        while len(self._seen) > self._max_entries:
            self._seen.pop(next(iter(self._seen)))

    def clear(self) -> None:
        self._seen.clear()


def read_pdf_metadata(pdf_path) -> tuple[str, str]:
    """Kembalikan (producer, creator) dari metadata PDF; kosong bila tidak ada."""
    try:
        from pypdf import PdfReader

        meta = PdfReader(str(pdf_path)).metadata or {}
        return str(meta.get("/Producer", "") or ""), str(meta.get("/Creator", "") or "")
    except Exception:
        return "", ""
