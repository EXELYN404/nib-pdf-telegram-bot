"""Parser deterministik teks dokumen NIB OSS (tanpa AI, tanpa API).

Dokumen NIB yang dicetak dari OSS punya dua bentuk umum:

1. Sejajar (satu baris):  ``Nama Pelaku Usaha : PT CONTOH JAYA``
2. Bertumpuk (dua baris): ``Nama Pelaku Usaha`` lalu ``PT CONTOH JAYA``

Parser di bawah bekerja dengan mencari semua label field, lalu mengambil teks
di antara label tersebut dan label berikutnya. Cara ini menangani kedua bentuk
sekaligus, termasuk PDF yang menggabungkan beberapa kolom dalam satu baris.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Iterable

EMPTY = "-"

# (kunci, pola regex). Urutan penting: label yang lebih panjang didahulukan.
_LABELS: tuple[tuple[str, str], ...] = (
    ("nama", r"\bnama\s+(?:pelaku\s+usaha|perusahaan|usaha)\b"),
    (
        "alamat",
        r"\balamat\s+(?:kantor|usaha|perusahaan)(?:\s*/\s*korespondensi)?\b",
    ),
    ("kode_pos", r"\bkode\s+pos\b"),
    ("telepon", r"\b(?:no\.?\s*telepon|nomor\s+telepon|telepon|telp)\b"),
    ("email", r"\b(?:e-?mail|surel)\b"),
    ("nib", r"\bnomor\s+induk\s+berusaha(?:\s*\(\s*nib\s*)?"),
    # Label lain yang menandai akhir nilai field, tapi tidak ikut diambil.
    ("_stop", r"\bnpwp\b"),
    ("_stop", r"\b(?:no\.?\s*fax|nomor\s+fax)\b"),
    ("_stop", r"\bkode\s+dan\s+nama\s+kbli\b"),
    ("_stop", r"\bstatus\s+penanaman\s+modal\b"),
    ("_stop", r"\bskala\s+usaha\b"),
)

# Label OSS sering bernomor ("2. Alamat Kantor"); nomornya ikut dimasukkan agar
# tidak menempel di nilai field sebelumnya.
_LABEL_RE = re.compile(
    "|".join(
        f"(?P<g{i}>(?:\\d{{1,2}}\\s*[.)]\\s*)?{pattern})"
        for i, (_, pattern) in enumerate(_LABELS)
    ),
    re.IGNORECASE,
)
_GROUP_KEYS = {f"g{i}": key for i, (key, _) in enumerate(_LABELS)}

_LEADING_SEPARATORS = re.compile(r"^[\s:：\-–—|./]+")
_SPACES = re.compile(r"[ \t\u00a0\u202f]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?62|0)[\d\s().\-]{5,}")
_NIB_13_RE = re.compile(r"(?<!\d)\d{13}(?!\d)")
_NIB_GROUPED_RE = re.compile(r"(?<!\d)(?:\d[\s\-]?){12,14}\d(?!\d)")
# Baris alamat yang berakhir dengan awalan ini lanjut ke baris berikutnya tanpa koma.
_ADDRESS_PREFIX_RE = re.compile(
    r"(?:^|[\s,/])(?:"
    r"desa/kelurahan|kelurahan|desa|kecamatan|kec|kabupaten|kab|kota\s+adm|kota|"
    r"provinsi\s+dki|provinsi|prov|kel|jl|jalan|nomor|no|rt|rw|blok|komplek|"
    r"gedung|lantai|unit|kavling|kav|dusun|kampung|gang"
    r")\.?$",
    re.IGNORECASE,
)
# Footer halaman yang sering ikut terbaca setelah nilai field.
_FURNITURE_RE = re.compile(
    r"^(?:halaman\b|dokumen\s+ini\b|dicetak\b|sistem\s+oss\b|www\.|\d{1,2}[.)]\s+[A-Z])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NIBData:
    """Lima field utama dokumen NIB."""

    nama_perusahaan: str = EMPTY
    alamat_kantor: str = EMPTY
    nomor_telepon: str = EMPTY
    email: str = EMPTY
    nib: str = EMPTY

    def as_dict(self) -> dict[str, str]:
        return asdict(self)

    @property
    def empty(self) -> bool:
        return all(value == EMPTY for value in self.as_dict().values())


def normalize_text(raw: str) -> str:
    """Samakan line-ending dan rapikan spasi tanpa menghapus struktur baris."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\u202f", " ")
    text = text.replace("\u200b", "")
    return "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))


def _label_spans(text: str) -> list[tuple[int, int, str]]:
    return [
        (match.start(), match.end(), _GROUP_KEYS[match.lastgroup])
        for match in _LABEL_RE.finditer(text)
        if match.lastgroup is not None
    ]


def _strip_block(chunk: str) -> str:
    chunk = chunk.replace("\n", " ")
    chunk = _LEADING_SEPARATORS.sub("", chunk)
    chunk = _SPACES.sub(" ", chunk).strip()
    chunk = re.sub(r"\s+([,.;:])", r"\1", chunk)
    return chunk.strip(" |")


def _join_lines(chunk: str) -> str:
    """Gabungkan baris alamat menjadi satu paragraf rapi."""
    parts: list[str] = []
    for line in chunk.split("\n"):
        line = _LEADING_SEPARATORS.sub("", line)
        line = _SPACES.sub(" ", line).strip(" |")
        if not line:
            continue
        if parts:
            previous = parts[-1]
            # "Kec." + "Rungkut" -> "Kec. Rungkut"; "Desa/Kelurahan" + "Wonorejo"
            # juga menyambung tanpa koma karena barisnya terpotong.
            separator = (
                " "
                if previous.endswith((",", ";", ":", ".", "!", "?"))
                or _ADDRESS_PREFIX_RE.search(previous)
                else ", "
            )
            parts[-1] = previous + separator
        parts.append(line)
    text = "".join(parts)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r",\s*([.;])", r"\1", text)
    text = re.sub(r",\s*,+", ",", text)
    return text.strip(" ,")


def _cut_furniture(chunk: str) -> str:
    """Potong footer halaman (mis. "Halaman 1 dari 3") agar tidak masuk field."""
    lines = chunk.split("\n")
    for index, line in enumerate(lines):
        if _FURNITURE_RE.match(line.strip()):
            return "\n".join(lines[:index])
    return chunk


def _collect_chunks(text: str) -> dict[str, list[str]]:
    spans = _label_spans(text)
    values: dict[str, list[str]] = {}
    for index, (_, end, key) in enumerate(spans):
        if key == "_stop":
            continue
        stop = spans[index + 1][0] if index + 1 < len(spans) else len(text)
        # "Kode Pos" adalah bagian alamat, bukan field terpisah.
        if key == "alamat" and index + 1 < len(spans) and spans[index + 1][2] == "kode_pos":
            stop = spans[index + 2][0] if index + 2 < len(spans) else len(text)
        values.setdefault(key, []).append(_cut_furniture(text[end:stop]))
    return values


def _first(values: dict[str, list[str]], key: str) -> str:
    for chunk in values.get(key, []):
        cleaned = _strip_block(chunk)
        if cleaned:
            return cleaned
    return ""


def _clean_phone(chunk: str) -> str:
    text = _strip_block(chunk)
    match = _PHONE_RE.search(text)
    if not match:
        return text
    phone = match.group(0).strip(" .-")
    return re.sub(r"\s+", " ", phone).strip()


def _clean_email(chunk: str) -> str:
    match = _EMAIL_RE.search(chunk)
    return match.group(0) if match else _strip_block(chunk)


def _clean_nib(chunk: str, full_text: str) -> str:
    digits = re.sub(r"\D", "", chunk)
    if len(digits) >= 13:
        return digits[:13]
    match = _NIB_13_RE.search(full_text)
    if match:
        return match.group(0)
    for match in _NIB_GROUPED_RE.finditer(full_text):
        grouped = re.sub(r"\D", "", match.group(0))
        if len(grouped) == 13:
            return grouped
    return ""


def parse_nib_text(raw: str) -> NIBData:
    """Ekstrak lima field NIB dari teks mentah PDF."""
    if not raw or not raw.strip():
        return NIBData()

    text = normalize_text(raw)
    values = _collect_chunks(text)

    nama = _first(values, "nama")
    alamat = _join_lines("".join(values.get("alamat", []))) if values.get("alamat") else ""
    telepon = _clean_phone(_first(values, "telepon"))
    email = _clean_email(_first(values, "email"))
    nib = _clean_nib(_first(values, "nib"), text)

    return NIBData(
        nama_perusahaan=nama or EMPTY,
        alamat_kantor=alamat or EMPTY,
        nomor_telepon=telepon or EMPTY,
        email=email or EMPTY,
        nib=nib or EMPTY,
    )


def parse_nib_pages(pages: Iterable[str]) -> NIBData:
    """Gabungkan teks semua halaman lalu parse sekali."""
    return parse_nib_text("\n".join(page or "" for page in pages))


def _caption_lines(data: NIBData, alamat: str) -> str:
    return (
        f"Nama Perusahaan | {data.nama_perusahaan or EMPTY}\n"
        f"Alamat Kantor | {alamat or EMPTY}\n"
        f"Nomor Telepon | {data.nomor_telepon or EMPTY}\n"
        f"Email | {data.email or EMPTY}\n"
        f"NOMOR INDUK BERUSAHA (NIB) {data.nib or EMPTY}"
    )


def build_caption(
    data: NIBData,
    soft_limit: int = 1000,
    hard_limit: int = 1024,
) -> str:
    """Susun caption Telegram; alamat dipotong aman bila kepanjangan."""
    alamat = data.alamat_kantor or EMPTY
    caption = _caption_lines(data, alamat)
    if len(caption) <= soft_limit:
        return caption

    overhead = len(caption) - len(alamat)
    budget = soft_limit - overhead - 3  # ruang untuk "..."
    if budget < 8:
        alamat = "..."
    else:
        alamat = alamat[:budget].rstrip(" ,;.") + "..."
    caption = _caption_lines(data, alamat)
    return caption[:hard_limit]


def build_data_text(data: NIBData) -> str:
    """Teks bersih untuk tombol "Salin Teks Data"."""
    return (
        f"Nama Perusahaan: {data.nama_perusahaan or EMPTY}\n"
        f"Alamat Kantor: {data.alamat_kantor or EMPTY}\n"
        f"Nomor Telepon: {data.nomor_telepon or EMPTY}\n"
        f"Email: {data.email or EMPTY}\n"
        f"NIB: {data.nib or EMPTY}"
    )
