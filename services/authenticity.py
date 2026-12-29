"""Pemeriksaan keaslian dokumen NIB tanpa AI dan tanpa jaringan.

Semua aturan bersifat deterministik: pola NIB, konsistensi kemunculan NIB,
kelengkapan penanda dokumen OSS, kelengkapan field, kewajaran kontak, dan
deteksi placeholder. Hasilnya bukan bukti registrasi di OSS — verifikasi
resmi tetap di oss.go.id.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from parser.nib_parser import EMPTY, NIBData, normalize_text

OK = "ok"
WARN = "warn"
FAIL = "fail"
INFO = "info"

VERDICT_OFFICIAL = "official"
VERDICT_REVIEW = "review"
VERDICT_SUSPICIOUS = "suspicious"
VERDICT_UNKNOWN = "unknown"

VERDICT_TITLES = {
    VERDICT_OFFICIAL: "✅ Sesuai format dokumen OSS",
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

# Penanda yang selalu muncul pada dokumen NIB terbitan OSS.
OFFICIAL_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("NOMOR INDUK BERUSAHA", ("nomor induk berusaha",)),
    (
        "Lembaga OSS / BKPM",
        (
            "badan koordinasi penanaman modal",
            "kementerian investasi",
            "lembaga oss",
        ),
    ),
    ("Dasar hukum Cipta Kerja", ("cipta kerja",)),
    ("Kode dan Nama KBLI", ("kbli", "klasifikasi baku lapangan usaha")),
    ("Status Penanaman Modal", ("status penanaman modal", "pmdn", "pma")),
    ("Skala Usaha", ("skala usaha",)),
    ("Tanggal penerbitan", ("diterbitkan", "tanggal diterbitkan")),
    (
        "Kalimat berlaku seluruh Indonesia",
        ("seluruh wilayah republik indonesia", "berlaku di seluruh wilayah"),
    ),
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

LEGAL_FORMS = (
    "pt",
    "cv",
    "yayasan",
    "koperasi",
    "ud",
    "firma",
    "perum",
    "perumda",
    "persero",
    "pt perseorangan",
)

NIB_NEAR_RE = re.compile(r"NIB\b[^\d]{0,40}(\d{13})", re.IGNORECASE)
DIGITS_RE = re.compile(r"\D")
POSTAL_RE = re.compile(r"\b(\d{5})\b")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

# Bobot tiap kelompok pemeriksaan (total 100).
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

    @property
    def title(self) -> str:
        return VERDICT_TITLES[self.verdict]

    def as_text(self) -> str:
        icons = {OK: "✅", WARN: "⚠️", FAIL: "❌", INFO: "ℹ️"}
        lines = [
            "CEK KEASLIAN DOKUMEN NIB",
            f"Status: {self.title}",
            f"Skor: {self.score}/100",
            f"NIB: {self.nib or '-'}",
            "",
        ]
        lines.extend(f"{icons.get(check.level, '-')} {check.text}" for check in self.checks)
        lines.append("")
        lines.append("Verifikasi resmi: https://oss.go.id/id/pencarian-nib")
        return "\n".join(lines)


def find_nib_occurrences(text: str) -> list[str]:
    """Ambil semua angka 13 digit yang tercetak setelah kata NIB."""
    return NIB_NEAR_RE.findall(text)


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


def _verdict(score: int, has_fail: bool) -> str:
    if has_fail:
        return VERDICT_SUSPICIOUS
    if score >= 80:
        return VERDICT_OFFICIAL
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
    """Nilai satu dokumen NIB. `conflict_name` diisi bila NIB yang sama pernah
    muncul dengan nama perusahaan berbeda di perangkat ini."""
    raw = normalize_text(text or "")
    if not raw.strip():
        return Report(
            score=0,
            verdict=VERDICT_UNKNOWN,
            nib=data.nib,
            checks=[
                Check(
                    WARN,
                    "PDF tidak punya lapisan teks (hasil scan/foto). "
                    "Kirim PDF asli unduhan OSS agar bisa dianalisis.",
                )
            ],
        )

    lower = raw.lower()
    checks: list[Check] = []
    score = 0
    has_fail = False

    # 1. Format NIB.
    nib = (data.nib or "").strip()
    if re.fullmatch(r"\d{13}", nib):
        score += WEIGHTS["nib_format"]
        checks.append(Check(OK, f"NIB 13 digit: {nib}"))
    else:
        has_fail = True
        checks.append(
            Check(FAIL, f"Field NIB tidak berisi 13 digit angka (terbaca: {nib or 'kosong'})")
        )

    # 2. Konsistensi NIB di seluruh dokumen.
    occurrences = find_nib_occurrences(raw)
    unique = sorted(set(occurrences))
    if not occurrences:
        checks.append(Check(WARN, "NIB tidak ditemukan pada teks dokumen"))
    elif len(unique) > 1:
        has_fail = True
        checks.append(
            Check(FAIL, "NIB tidak konsisten di dokumen: " + ", ".join(unique[:3]))
        )
    elif nib and unique[0] != nib:
        has_fail = True
        checks.append(Check(FAIL, f"NIB tercetak {unique[0]} tapi field berisi {nib}"))
    elif len(occurrences) == 1:
        score += WEIGHTS["nib_consistency"] // 3
        checks.append(Check(WARN, "NIB hanya tercetak sekali (dokumen OSS biasanya dua kali)"))
    else:
        score += WEIGHTS["nib_consistency"]
        checks.append(Check(OK, f"NIB konsisten di {len(occurrences)} kemunculan"))

    # 3. Penanda dokumen OSS.
    found = [label for label, alternatives in OFFICIAL_MARKERS if any(a in lower for a in alternatives)]
    missing = [label for label, _ in OFFICIAL_MARKERS if label not in found]
    score += round(WEIGHTS["markers"] * len(found) / len(OFFICIAL_MARKERS))
    if len(found) == len(OFFICIAL_MARKERS):
        checks.append(Check(OK, f"Semua {len(OFFICIAL_MARKERS)} penanda dokumen OSS ditemukan"))
    elif len(found) >= 5:
        checks.append(Check(WARN, f"Penanda OSS {len(found)}/{len(OFFICIAL_MARKERS)}; hilang: {', '.join(missing)}"))
    else:
        has_fail = True
        checks.append(
            Check(
                FAIL,
                f"Hanya {len(found)}/{len(OFFICIAL_MARKERS)} penanda dokumen OSS; "
                f"hilang: {', '.join(missing)}",
            )
        )

    # 4. Kelengkapan lima field.
    values = {
        "Nama Perusahaan": data.nama_perusahaan,
        "Alamat Kantor": data.alamat_kantor,
        "Nomor Telepon": data.nomor_telepon,
        "Email": data.email,
        "NIB": data.nib,
    }
    missing_fields = [name for name, value in values.items() if not _present(value)]
    score += round(WEIGHTS["fields"] * (len(values) - len(missing_fields)) / len(values))
    if missing_fields:
        checks.append(Check(WARN, "Field kosong: " + ", ".join(missing_fields)))
    else:
        checks.append(Check(OK, "Lima field utama lengkap"))

    # 5. Wilayah: provinsi + kode pos.
    address = data.alamat_kantor if _present(data.alamat_kantor) else ""
    province = province_in(address)
    if province:
        score += 6
        checks.append(Check(OK, f"Provinsi dikenali: {province}"))
    else:
        checks.append(Check(WARN, "Provinsi tidak dikenali di alamat"))
    if POSTAL_RE.search(address):
        score += 4
    else:
        checks.append(Check(WARN, "Kode pos 5 digit tidak ditemukan di alamat"))

    # 6. Kewajaran kontak.
    phone = data.nomor_telepon if _present(data.nomor_telepon) else ""
    email = data.email if _present(data.email) else ""
    if phone and _phone_ok(phone):
        score += 5
    else:
        checks.append(Check(WARN, f"Nomor telepon tidak lazim: {phone or 'kosong'}"))
    if email and EMAIL_RE.match(email):
        score += 5
    else:
        checks.append(Check(WARN, f"Email tidak lazim: {email or 'kosong'}"))

    # 7. Placeholder.
    haystack = f"{data.nama_perusahaan} {data.alamat_kantor}".lower()
    hit = next((token for token in PLACEHOLDER_TOKENS if token in haystack), None)
    if hit:
        has_fail = True
        checks.append(Check(FAIL, f"Dokumen memakai kata placeholder: “{hit}”"))
    else:
        score += WEIGHTS["placeholder"]

    # 8. Sinyal tambahan (tanpa bobot).
    name_lower = (data.nama_perusahaan or "").lower()
    if any(name_lower.startswith(form) for form in LEGAL_FORMS):
        checks.append(Check(INFO, "Nama memakai bentuk badan usaha yang lazim"))
    if producer or creator:
        checks.append(Check(INFO, f"Metadata PDF: {producer or '-'} / {creator or '-'}"))
    if conflict_name:
        has_fail = True
        checks.append(
            Check(
                FAIL,
                f"NIB ini pernah muncul dengan nama berbeda: “{conflict_name}”",
            )
        )

    score = max(0, min(100, score))
    return Report(score=score, verdict=_verdict(score, has_fail), checks=checks, nib=nib)
