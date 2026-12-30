"""Konversi PDF NIB -> JPEG 300 DPI + ekstraksi teks lokal.

Urutan strategi:
1. ``pdf2image`` + ``poppler`` (pdftoppm) - paling ringan di Termux.
2. ``PyMuPDF`` (fitz) - fallback murni Python bila poppler tidak tersedia.

Ekstraksi teks:
1. ``pypdf`` (ringan, dependensi kecil)
2. ``pdfplumber`` (bila terpasang)
3. ``fitz`` (bila terpasang)
"""

from __future__ import annotations

import gc
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from parser.nib_parser import NIBData, parse_nib_text

log = logging.getLogger(__name__)


class ConversionError(RuntimeError):
    """PDF tidak valid atau tidak bisa dirender."""


@dataclass
class ConvertedDocument:
    source_name: str
    data: NIBData
    text: str
    pages: list[Path] = field(default_factory=list)
    page_count: int = 0
    engine: str = ""


def is_pdf_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"%PDF-"
    except OSError:
        return False


def _render_with_pdf2image(
    pdf_path: Path, out_dir: Path, dpi: int, quality: int, max_pages: int
) -> list[Path]:
    from pdf2image import convert_from_path

    images = convert_from_path(
        str(pdf_path),
        dpi=dpi,
        fmt="jpeg",
        jpegopt={"quality": quality, "progressive": False, "optimize": False},
        thread_count=1,
        first_page=1,
        last_page=max_pages,
    )
    paths: list[Path] = []
    try:
        for index, image in enumerate(images, start=1):
            target = out_dir / f"page-{index}.jpg"
            image.save(target, "JPEG", quality=quality, dpi=(dpi, dpi), subsampling=0)
            paths.append(target)
            image.close()
    finally:
        for image in images:
            try:
                image.close()
            except Exception:  # pragma: no cover - sudah ditutup
                pass
        del images
        gc.collect()
    return paths


def _render_with_fitz(
    pdf_path: Path, out_dir: Path, dpi: int, quality: int, max_pages: int
) -> list[Path]:
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except ImportError:  # pragma: no cover - versi lama
        import fitz  # type: ignore

    document = fitz.open(str(pdf_path))
    paths: list[Path] = []
    try:
        limit = min(document.page_count, max_pages)
        for index in range(limit):
            page = document.load_page(index)
            pixmap = page.get_pixmap(dpi=dpi, alpha=False)
            target = out_dir / f"page-{index + 1}.jpg"
            pixmap.pil_save(target, format="JPEG", quality=quality, dpi=(dpi, dpi))
            paths.append(target)
            del pixmap
            del page
    finally:
        document.close()
        gc.collect()
    return paths


def render_pdf_to_jpegs(
    pdf_path: Path,
    out_dir: Path,
    dpi: int = 300,
    quality: int = 100,
    max_pages: int = 1,
) -> tuple[list[Path], str]:
    """Render halaman PDF menjadi JPEG. Kembalikan (paths, engine)."""
    if not is_pdf_file(pdf_path):
        raise ConversionError("File bukan PDF yang valid.")
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        return _render_with_pdf2image(pdf_path, out_dir, dpi, quality, max_pages), "poppler"
    except Exception as exc:
        log.warning("pdf2image/poppler gagal: %s", exc)

    try:
        return _render_with_fitz(pdf_path, out_dir, dpi, quality, max_pages), "pymupdf"
    except Exception as exc:
        log.warning("PyMuPDF gagal: %s", exc)
        raise ConversionError(
            "PDF tidak bisa dirender. Pastikan poppler terpasang "
            "(pkg install poppler) atau PyMuPDF terpasang."
        ) from exc


def _text_with_pypdf(pdf_path: Path, max_pages: int) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # pragma: no cover - PDF terenkripsi password
            return ""
    pages = reader.pages[:max_pages]
    try:
        # Mode layout menjaga posisi kolom, jauh lebih akurat untuk dokumen OSS.
        layout = "\n".join(page.extract_text(extraction_mode="layout") or "" for page in pages)
        if layout.strip():
            return layout
    except (TypeError, ValueError, NotImplementedError):
        pass
    return "\n".join(page.extract_text() or "" for page in pages)


def _text_with_pdfplumber(pdf_path: Path, max_pages: int) -> str:
    import pdfplumber  # type: ignore

    parts: list[str] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages[:max_pages]:
            parts.append(page.extract_text() or "")
    return "\n".join(parts)


_LINE_TOLERANCE = 3.0  # jarak vertikal (poin) yang masih dianggap satu baris


def _fitz_page_lines(page) -> str:
    """Susun ulang baris berdasarkan posisi kata, bukan urutan stream PDF."""
    words = page.get_text("words")
    words = [word for word in words if len(word) >= 5 and str(word[4]).strip()]
    words.sort(key=lambda word: ((word[1] + word[3]) / 2, word[0]))

    rows: list[tuple[float, list[tuple[float, str]]]] = []
    for word in words:
        x0, y0, _, y1, text = word[0], word[1], word[2], word[3], word[4]
        center = (y0 + y1) / 2
        if rows and abs(center - rows[-1][0]) <= _LINE_TOLERANCE:
            rows[-1][1].append((x0, text))
        else:
            rows.append((center, [(x0, text)]))
    return "\n".join(
        " ".join(text for _, text in sorted(row)) for _, row in rows
    )


def _text_with_fitz(pdf_path: Path, max_pages: int) -> str:
    try:
        import pymupdf as fitz
    except ImportError:  # pragma: no cover - versi lama
        import fitz  # type: ignore

    document = fitz.open(str(pdf_path))
    try:
        parts = [
            _fitz_page_lines(document.load_page(index))
            for index in range(min(document.page_count, max_pages))
        ]
    finally:
        document.close()
    return "\n".join(parts)


def extract_pdf_text(pdf_path: Path, max_pages: int = 3) -> str:
    """Ambil teks mentah PDF dengan rantai fallback lokal.

    PyMuPDF didahulukan karena baris disusun dari koordinat kata, sehingga
    label dan nilainya tidak tercampur walau PDF-nya multi-kolom.
    """
    for name, extractor in (
        ("pymupdf", _text_with_fitz),
        ("pypdf", _text_with_pypdf),
        ("pdfplumber", _text_with_pdfplumber),
    ):
        try:
            text = extractor(pdf_path, max_pages)
        except Exception as exc:
            log.debug("ekstraksi teks via %s gagal: %s", name, exc)
            continue
        if text and text.strip():
            log.debug("teks PDF diekstrak dengan %s (%d karakter)", name, len(text))
            return text
    return ""


def count_pdf_pages(pdf_path: Path) -> int:
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(pdf_path)).pages)
    except Exception:
        pass
    try:
        try:
            import pymupdf as fitz
        except ImportError:  # pragma: no cover
            import fitz  # type: ignore
        with fitz.open(str(pdf_path)) as document:
            return document.page_count
    except Exception:
        return 0


def convert_pdf(
    pdf_path: Path,
    work_dir: Path,
    dpi: int = 300,
    quality: int = 100,
    max_pages: int = 1,
    text_pages: int = 3,
    source_name: str = "dokumen.pdf",
    text: str | None = None,
    data: NIBData | None = None,
) -> ConvertedDocument:
    """Render + ekstrak teks + parse satu PDF NIB.

    `text` dan `data` boleh diisi bila pemanggil sudah mengekstraknya (mis. saat
    cek keaslian), sehingga PDF tidak dibaca dua kali.
    """
    pages, engine = render_pdf_to_jpegs(pdf_path, work_dir, dpi, quality, max_pages)
    if not pages:
        raise ConversionError("Tidak ada halaman yang bisa dirender dari PDF ini.")

    if text is None:
        text = extract_pdf_text(pdf_path, text_pages)
    if data is None:
        data = parse_nib_text(text)
    page_count = count_pdf_pages(pdf_path) or len(pages)

    gc.collect()
    return ConvertedDocument(
        source_name=source_name,
        data=data,
        text=text,
        pages=pages,
        page_count=page_count,
        engine=engine,
    )


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} GB"


def safe_filename(name: str, fallback: str = "nib") -> str:
    raw = (name or "").replace("\\", "/").replace("/", "_")
    stem = Path(raw).stem or fallback
    stem = re.sub(r"[^\w\- ]+", "_", stem).strip() or fallback
    return stem[:60]
