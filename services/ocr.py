"""OCR lokal opsional untuk membaca teks dari foto dokumen.

Memakai Tesseract lewat pytesseract: berjalan sepenuhnya di perangkat, tanpa
jaringan dan tanpa layanan AI. Bila biner Tesseract atau pytesseract tidak ada,
`available()` bernilai False dan bot memakai jalur pemeriksaan metadata saja.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageOps

DEFAULT_MIN_WIDTH = 1600
CONFIG = "--oem 3 --psm 4"


class OcrUnavailable(RuntimeError):
    """Dilempar bila Tesseract atau pytesseract tidak terpasang."""


def available() -> bool:
    try:
        import pytesseract
    except ImportError:
        return False
    if shutil.which("tesseract") is None:
        return False
    try:
        pytesseract.get_tesseract_version()
    except Exception:
        return False
    return True


def languages(pytesseract_module) -> str:
    try:
        installed = set(pytesseract_module.get_languages(config=""))
    except Exception:
        return "eng"
    if {"ind", "eng"} <= installed:
        return "ind+eng"
    if "ind" in installed:
        return "ind"
    return "eng"


def _prepare(path: Path, min_width: int) -> Image.Image:
    with Image.open(path) as image:
        gray = image.convert("L")
    if gray.width < min_width:
        factor = max(2, round(min_width / max(1, gray.width)))
        gray = gray.resize((gray.width * factor, gray.height * factor), Image.LANCZOS)
    return ImageOps.autocontrast(gray)


def image_to_text(path: Path, lang: str | None = None, min_width: int = DEFAULT_MIN_WIDTH) -> str:
    if not available():
        raise OcrUnavailable("Tesseract tidak terpasang")
    import pytesseract

    image = _prepare(Path(path), min_width)
    try:
        return pytesseract.image_to_string(
            image, lang=lang or languages(pytesseract), config=CONFIG
        )
    finally:
        image.close()
