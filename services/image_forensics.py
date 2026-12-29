"""Analisis keaslian foto dokumen tanpa OCR dan tanpa AI.

Bot tidak membaca angka NIB dari foto — membaca teks dari gambar butuh OCR
(model), dan itu di luar janji "tanpa AI". Yang diperiksa deterministik:
metadata EXIF/teks PNG, aplikasi penyunting yang meninggalkan jejak, rasio
kertas A4, resolusi, dan indikator kompresi (ELA) yang dilaporkan sebagai
informasi, bukan penentu verdict.

Hasilnya hanya soal metadata dan geometri gambar, bukan bukti keaslian isi.
"""

from __future__ import annotations

import io
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageMath

from services.authenticity import FAIL, INFO, OK, WARN, Check

VERDICT_CLEAN = "clean"
VERDICT_REVIEW = "review"
VERDICT_EDITED = "edited"
VERDICT_UNKNOWN = "unknown"

VERDICT_TITLES = {
    VERDICT_CLEAN: "✅ Tidak ada jejak edit terdeteksi",
    VERDICT_REVIEW: "⚠️ Ada jejak yang perlu dicek",
    VERDICT_EDITED: "❌ Terdeteksi jejak penyuntingan",
    VERDICT_UNKNOWN: "❔ Gambar tidak bisa dibaca",
}

# Aplikasi yang meninggalkan tag Software saat menyimpan gambar.
EDITOR_TOKENS = (
    "photoshop",
    "gimp",
    "canva",
    "snapseed",
    "picsart",
    "lightroom",
    "pixlr",
    "photopea",
    "remini",
    "illustrator",
    "inkscape",
    "figma",
    "paint.net",
)

A4_PORTRAIT = (0.62, 0.80)
A4_LANDSCAPE = (1.25, 1.62)
ELA_QUALITY = 90
ELA_BLOCK = 16
ELA_FLAT_VARIANCE = 36  # blok dianggap "datar" bila varians di bawah ini


@dataclass
class ImageReport:
    score: int
    verdict: str
    checks: list[Check] = field(default_factory=list)
    width: int = 0
    height: int = 0
    fmt: str = ""

    @property
    def title(self) -> str:
        return VERDICT_TITLES[self.verdict]

    def as_text(self) -> str:
        icons = {OK: "✅", WARN: "⚠️", FAIL: "❌", INFO: "ℹ️"}
        lines = [
            "CEK KEASLIAN FOTO NIB",
            f"Status: {self.title}",
            f"Skor: {self.score}/100",
            f"Gambar: {self.width}×{self.height} {self.fmt}",
            "",
        ]
        lines.extend(f"{icons.get(check.level, '-')} {check.text}" for check in self.checks)
        lines.append("")
        lines.append("Verifikasi resmi: https://oss.go.id/id/pencarian-nib")
        return "\n".join(lines)


def ela_blocks(image: Image.Image, block: int = ELA_BLOCK) -> tuple[float, int, int]:
    """Indikator ELA: (rasio blok datar menyimpang, selisih puncak, jumlah blok datar).

    Gambar disimpan ulang JPEG 90 lalu dibandingkan. Hanya blok dengan varians
    rendah yang dinilai, karena tepi huruf memang selalu berubah banyak dan
    akan menenggelamkan sinyal kalau ikut dihitung."""
    rgb = image.convert("RGB")
    buffer = io.BytesIO()
    rgb.save(buffer, "JPEG", quality=ELA_QUALITY)
    buffer.seek(0)
    with Image.open(buffer) as resaved:
        diff = ImageChops.difference(rgb, resaved.convert("RGB")).convert("L")

    width, height = diff.size
    columns, rows = max(1, width // block), max(1, height // block)
    peak = diff.filter(ImageFilter.MaxFilter(9)).resize((columns, rows), Image.BOX)

    gray = rgb.convert("L").convert("F")
    mean = gray.resize((columns, rows), Image.BOX)
    square = ImageMath.unsafe_eval("a*a", a=gray).resize((columns, rows), Image.BOX)

    diffs = list(peak.get_flattened_data())
    means = list(mean.get_flattened_data())
    squares = list(square.get_flattened_data())
    flat = [
        index
        for index in range(len(diffs))
        if squares[index] - means[index] * means[index] < ELA_FLAT_VARIANCE
    ]
    if not flat:
        return 0.0, 0, 0

    values = [diffs[index] for index in flat]
    median = statistics.median(values)
    mad = statistics.median([abs(value - median) for value in values]) or 1
    limit = median + max(4 * mad, 10)
    outliers = sum(1 for value in values if value > limit and value >= 14)
    return outliers / len(flat), max(values), len(flat)


def _software_tag(image: Image.Image) -> str:
    candidates: list[str] = []
    try:
        exif = image.getexif()
        for tag in (305, 306, 271, 272):
            value = exif.get(tag)
            if value:
                candidates.append(str(value))
    except Exception:
        pass
    for key in ("Software", "Comment", "comment"):
        value = image.info.get(key)
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        if value:
            candidates.append(str(value))
    return " | ".join(candidates)


def _ratio_ok(width: int, height: int) -> bool:
    if not width or not height:
        return False
    ratio = width / height
    return A4_PORTRAIT[0] <= ratio <= A4_PORTRAIT[1] or A4_LANDSCAPE[0] <= ratio <= A4_LANDSCAPE[1]


def analyze_image(path: Path, compressed: bool = False) -> ImageReport:
    try:
        with Image.open(path) as image:
            image.load()
            width, height = image.size
            fmt = (image.format or path.suffix.lstrip(".")).upper()
            software = _software_tag(image)
            ela_ratio, ela_peak, flat_blocks = ela_blocks(image)
            histogram = image.convert("L").histogram()
            white = sum(histogram[245:]) / (width * height or 1)
    except Exception:
        return ImageReport(
            score=0,
            verdict=VERDICT_UNKNOWN,
            checks=[Check(FAIL, "File gambar tidak bisa dibuka atau rusak")],
        )

    checks: list[Check] = [Check(INFO, f"Gambar {width}×{height} piksel ({fmt})")]
    score = 100
    has_fail = False

    # 1. Metadata penyunting — satu-satunya sinyal yang tegas.
    lowered = software.lower()
    hit = next((token for token in EDITOR_TOKENS if token in lowered), None)
    if hit:
        score -= 60
        has_fail = True
        checks.append(Check(FAIL, f"Metadata menyebut aplikasi penyunting: “{hit}”"))
    elif software:
        checks.append(Check(INFO, f"Metadata perangkat/aplikasi: {software[:80]}"))
    elif compressed:
        checks.append(
            Check(
                INFO,
                "Foto dikirim sebagai foto Telegram: metadata EXIF dihapus dan gambar "
                "dikompres. Kirim sebagai File/Dokumen agar metadata utuh",
            )
        )
    else:
        checks.append(Check(INFO, "Metadata EXIF tidak ada pada file ini"))

    # 2. Geometri kertas.
    ratio_ok = _ratio_ok(width, height)
    if ratio_ok:
        checks.append(Check(OK, "Rasio mendekati kertas A4"))
    else:
        score -= 15
        checks.append(
            Check(WARN, f"Rasio {width / height:.2f} bukan A4 — mungkin tangkapan layar")
        )

    # 3. Resolusi.
    shortest = min(width, height)
    if shortest >= 900:
        checks.append(Check(OK, f"Resolusi cukup ({shortest} piksel sisi pendek)"))
    elif shortest >= 500:
        score -= 10
        checks.append(Check(WARN, f"Resolusi rendah ({shortest} piksel sisi pendek)"))
    else:
        score -= 25
        checks.append(Check(WARN, f"Resolusi sangat kecil ({shortest} piksel sisi pendek)"))

    # 4. Latar putih: ciri scan/foto dokumen.
    if white >= 0.30:
        checks.append(Check(INFO, f"Latar dominan putih ({white * 100:.0f}%) — mirip hasil scan"))
    else:
        checks.append(Check(INFO, f"Latar putih hanya {white * 100:.0f}% — mungkin foto ruangan"))

    # 5. ELA sebagai indikator lemah, tidak memengaruhi skor.
    if flat_blocks:
        checks.append(
            Check(
                INFO,
                f"Indikator kompresi (ELA): {ela_ratio * 100:.1f}% blok datar menyimpang, "
                f"puncak {ela_peak} — indikator lemah, bukan bukti",
            )
        )
    else:
        checks.append(Check(INFO, "Indikator kompresi (ELA): tidak ada blok datar untuk dinilai"))

    checks.append(
        Check(
            INFO,
            "Tanpa OCR, isi teks tidak diperiksa. Hasil ini hanya soal metadata dan "
            "geometri gambar, bukan bukti keaslian isi dokumen",
        )
    )
    checks.append(Check(INFO, "Kirim PDF asli untuk cek angka NIB dan strukturnya"))

    score = max(0, min(100, score))
    if has_fail:
        verdict = VERDICT_EDITED
    elif score >= 80 and ratio_ok:
        verdict = VERDICT_CLEAN
    elif score >= 50:
        verdict = VERDICT_REVIEW
    else:
        verdict = VERDICT_EDITED
    return ImageReport(score=score, verdict=verdict, checks=checks, width=width, height=height, fmt=fmt)
