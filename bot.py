"""Bot Telegram publik: PDF NIB -> JPEG 300 DPI + caption data terstruktur.

- aiogram v3, long polling
- 100% tombol inline (tanpa perintah slash)
- antrean asyncio.Semaphore(2) + rate-limit ringan per user
- semua proses lokal: tanpa AI, tanpa API eksternal
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import html
import importlib.util
import logging
import re
import shutil
import sys
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

try:  # psutil tidak bisa dikompilasi di Termux/Android; status tetap jalan tanpa itu
    import psutil  # type: ignore
except ImportError:  # pragma: no cover - tergantung platform
    psutil = None  # type: ignore[assignment]

from PIL import Image

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, ErrorEvent, FSInputFile, Message

import config
from keyboards import inline as kb
from parser.nib_parser import (
    NIBData,
    build_caption,
    build_data_text,
    EMPTY,
    parse_nib_text,
)
from services import ocr
from services.authenticity import (
    FAIL,
    INFO,
    OK,
    VERDICT_OFFICIAL,
    VERDICT_OFFICIAL_OTHER,
    VERDICT_REVIEW,
    VERDICT_UNKNOWN,
    WARN,
    Check,
    NibHistory,
    Report,
    analyze,
    read_pdf_metadata,
)
from services.duplicates import DuplicateTracker, SeenDocument, file_digest
from services.image_forensics import analyze_image
from services.pdf_converter import (
    ConversionError,
    convert_pdf,
    extract_pdf_text,
    human_size,
    safe_filename,
)

log = logging.getLogger("nib-bot")

router = Router()

SEMAPHORE = asyncio.Semaphore(config.MAX_CONCURRENT_JOBS)
USER_LOCKS: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
RATE: dict[int, deque[float]] = defaultdict(deque)
USER_PENDING: dict[int, int] = defaultdict(int)
ARTIFACTS: dict[str, "Artifact"] = {}
DUPLICATES = DuplicateTracker(config.DUPLICATE_WINDOW_SECONDS)
PENDING: dict[str, "PendingJob"] = {}
VMODE: dict[int, float] = {}
VJOBS: dict[str, "VerifyJob"] = {}
NAME_HISTORY = NibHistory()
BATCHES: dict[str, "BatchState"] = {}
BATCH_TASKS: dict[str, asyncio.Task] = {}
START_TIME = time.monotonic()


@dataclass
class Stats:
    active: int = 0
    waiting: int = 0
    conversions: int = 0
    failures: int = 0
    duplicates: int = 0
    verifications: int = 0
    rejected: int = 0
    users: set[int] = field(default_factory=set)


STATS = Stats()


@dataclass
class Gate:
    """Hasil cek keaslian otomatis untuk satu PDF sebelum konversi."""

    report: Report
    text: str
    data: NIBData

    @property
    def verdict(self) -> str:
        return self.report.verdict

    @property
    def verified(self) -> bool:
        return self.verdict in (VERDICT_OFFICIAL, VERDICT_OFFICIAL_OTHER)

    @property
    def accepted(self) -> bool:
        return self.verified or self.verdict == VERDICT_UNKNOWN

    @property
    def forced(self) -> bool:
        """Hanya dokumen "perlu dicek manual" yang boleh dikonversi paksa."""
        return self.verdict == VERDICT_REVIEW

    def note(self) -> str:
        if self.verdict in (VERDICT_OFFICIAL, VERDICT_OFFICIAL_OTHER):
            label = "resmi" if self.verdict == VERDICT_OFFICIAL else "resmi, dokumen OSS lain"
            return f"✅ Keaslian: {label} (skor {self.report.score}/100)"
        return (
            "⚠️ Keaslian: tidak bisa diverifikasi otomatis "
            "(PDF tanpa lapisan teks)"
        )


@dataclass
class BatchState:
    """Rekap satu kiriman album (media group) agar user dapat satu ringkasan."""

    chat_id: int
    user_id: int
    created: float
    converted: int = 0
    warned: int = 0
    held: int = 0
    rejected: int = 0
    notes: list[str] = field(default_factory=list)
    bot: Bot | None = None
    pending: int = 0


@dataclass
class Artifact:
    path: Path
    data_text: str
    nib: str
    created: float
    user_id: int
    raw_text: str = ""


@dataclass
class PendingJob:
    """PDF duplikat yang menunggu keputusan Lanjut/Batal dari pengguna."""

    token: str
    user_id: int
    chat_id: int
    job_dir: Path
    pdf_path: Path
    file_name: str
    digest: str
    created: float
    batch_key: str | None = None


@dataclass
class VerifyJob:
    """PDF yang sudah dicek; disimpan agar bisa dikonversi dari laporan."""

    token: str
    user_id: int
    chat_id: int
    job_dir: Path
    pdf_path: Path
    file_name: str
    digest: str
    report_text: str
    created: float
    kind: str = "pdf"


# ---------------------------------------------------------------------------
# Teks statis
# ---------------------------------------------------------------------------
HOME_TEXT = (
    "<b>🏠 Menu Utama</b>\n\n"
    "Bot publik pengonversi <b>PDF NIB (OSS)</b> menjadi gambar "
    "<b>JPEG 300 DPI</b> lengkap dengan data terstruktur di bawah gambar.\n\n"
    "Setiap PDF dicek keasliannya <b>otomatis</b> dulu; hanya yang lolos yang "
    "dikonversi. Semua proses berjalan lokal tanpa AI. Pilih menu di bawah, "
    "atau langsung kirim file PDF NIB Anda sekarang 👇"
)

CONVERT_TEXT = (
    "<b>📄 Mulai Convert PDF NIB</b>\n\n"
    "1. Ketuk ikon lampiran 📎 lalu pilih <b>Dokumen</b>.\n"
    "2. Pilih satu atau beberapa file <b>.pdf</b> sekaligus (batch).\n"
    "3. Bot <b>mengecek keaslian</b> dulu, lalu mengirim foto JPEG 300 DPI + "
    "caption data NIB untuk PDF yang lolos.\n\n"
    "PDF yang tidak lolos cek tidak dirender: bot membalas laporan alasannya. "
    "PDF scan tanpa lapisan teks tetap dikonversi dengan catatan "
    "<i>tidak bisa diverifikasi otomatis</i>.\n\n"
    "Foto NIB juga bisa: kirim sebagai foto atau Dokumen gambar. Bot membaca "
    "teksnya dengan OCR lokal (Tesseract) lalu menyusun caption yang sama "
    "persis seperti dari PDF. Bila OCR belum terpasang, bot meminta PDF.\n\n"
    "Setiap file diproses berurutan agar RAM server tetap aman. "
    "Anda tidak perlu menekan tombol apa pun — cukup kirim dokumennya."
)

GUIDE_TEXT = (
    "<b>📖 Cara Penggunaan</b>\n\n"
    "1. Kirim file PDF NIB dari OSS ke chat ini (bisa banyak sekaligus), "
    "atau kirim foto NIB — caption-nya sama.\n"
    "2. Bot otomatis mengecek keaslian tiap PDF sebelum render. "
    "PDF yang lolos dikonversi; yang tidak lolos hanya dapat laporan dan "
    "tidak dikonversi.\n"
    "3. Tunggu status <i>Memproses dokumen NIB…</i>.\n"
    "4. Hasil berupa <b>foto JPEG 300 DPI</b> dengan caption:\n"
    "<blockquote>Nama Perusahaan | PT CONTOH JAYA\n"
    "Alamat Kantor | Jl. Contoh No. 1, Jakarta Selatan, Kode Pos 12345\n"
    "Nomor Telepon | 021-1234567\n"
    "Email | admin@contoh.co.id\n"
    "NOMOR INDUK BERUSAHA (NIB) 1234567890123</blockquote>\n"
    "5. Gunakan tombol di bawah foto:\n"
    "• <b>📋 Salin Teks Data</b> — data bersih siap copy.\n"
    "• <b>🖼️ Unduh JPEG Asli (HD)</b> — file 300 DPI tanpa kompresi.\n"
    "• <b>🏠 Menu Utama</b> — kembali ke dashboard.\n"
    "Pada foto, tombol <b>🔎 Cek Keaslian Hasil OCR</b> langsung menilai "
    "dokumen dari teks yang terbaca.\n\n"
    "Field yang tidak ada di PDF akan ditulis <code>-</code>. "
    "Hanya halaman 1 yang dikonversi; data tetap dibaca dari tiga halaman "
    "pertama.\n\n"
    "Kalau PDF yang sama dikirim lagi dalam satu jam, bot minta konfirmasi "
    "<b>Lanjut</b> atau <b>Batal</b> agar tidak terkonversi dua kali.\n\n"
    "Bila beberapa PDF dikirim sebagai album, bot menutup dengan satu pesan "
    "<b>Ringkasan batch</b> berisi jumlah dikonversi, ditahan, dan ditolak."
)

PROCESSING_TEXT = "⏳ Memproses dokumen NIB..."
ERROR_TEXT = (
    "⚠️ <b>Terjadi kesalahan</b>\n\n"
    "Silakan coba lagi beberapa saat. Jika terus berulang, kirim PDF "
    "yang lebih kecil atau hubungi admin."
)
NOT_PDF_TEXT = (
    "⚠️ <b>File bukan PDF</b>\n\n"
    "Kirim dokumen <b>.pdf</b> NIB dari OSS. File lain tidak dapat "
    "diproses."
)
TOO_BIG_TEXT = (
    "⚠️ <b>File terlalu besar</b>\n\n"
    "Batas unduhan Bot API adalah 20 MB. Kirim PDF NIB yang lebih kecil."
)
RATE_TEXT = (
    "⏳ <b>Terlalu banyak permintaan</b>\n\n"
    "Tunggu sekitar satu menit lalu kirim PDF lagi, ya."
)
HINT_TEXT = (
    "ℹ️ <b>Kirim file PDF NIB</b>\n\n"
    "Bot ini hanya memproses dokumen PDF. Ketuk ikon lampiran 📎 lalu "
    "pilih <b>Dokumen</b>, atau buka menu utama."
)
EXPIRED_TEXT = (
    "⌛ <b>Data sudah kedaluwarsa</b>\n\n"
    "File sementara hanya disimpan 15 menit. Kirim ulang PDF NIB untuk "
    "mendapatkan tombol baru."
)
DUPLICATE_TEXT = (
    "⚠️ <b>PDF ini sudah pernah dikonversi</b>\n\n"
    "Nama file: <i>{file_name}</i>\n"
    "Dikonversi: {ago}\n\n"
    "Mau konversi ulang atau batalkan?"
)
DUPLICATE_CANCELLED_TEXT = (
    "❌ <b>Konversi dibatalkan</b>\n\n"
    "PDF ini tidak diproses ulang. Kirim PDF lain kapan saja."
)
VERIFY_TEXT = (
    "<b>🔎 Cek Keaslian NIB</b>\n\n"
    "Mode ini memeriksa dokumen NIB, tanpa AI dan tanpa model apa pun. "
    "Dua jenis masukan:\n\n"
    "<b>📄 PDF</b> — diperiksa penuh: NIB 13 digit, konsistensi NIB, penanda "
    "dokumen OSS, field, provinsi, kode pos, telepon, email, placeholder, "
    "dan riwayat NIB dengan nama berbeda.\n\n"
    "<b>🖼️ Foto</b> — bila OCR lokal (Tesseract) terpasang, teks foto dibaca "
    "dan diperiksa sama seperti PDF. Bila tidak, bot hanya memeriksa metadata "
    "EXIF, aplikasi penyunting, rasio A4, resolusi, dan indikator kompresi.\n\n"
    "Pemeriksaan ini juga berjalan <b>otomatis</b> setiap Anda mengirim PDF: "
    "PDF yang skornya rendah tidak dikonversi. Menu ini khusus untuk "
    "memeriksa <b>tanpa</b> mengonversi, termasuk foto.\n\n"
    "Hasilnya <b>bukan bukti registrasi</b> di OSS. Verifikasi resmi tetap "
    "di oss.go.id (tombol tersedia di laporan).\n\n"
    "Tekan tombol di bawah, lalu kirim PDF atau foto NIB."
)
VERIFY_ARMED_TEXT = (
    "<b>📥 Menunggu PDF atau foto NIB</b>\n\n"
    "Kirim file <b>.pdf</b>, foto langsung, atau gambar sebagai Dokumen. "
    "Mode ini aktif 10 menit dan hanya untuk satu dokumen; setelah laporan "
    "keluar, file berikutnya kembali dikonversi seperti biasa."
)
VERIFY_EXPIRED_TEXT = (
    "⌛ <b>Data verifikasi kedaluwarsa</b>\n\n"
    "PDF sementara hanya disimpan 15 menit. Kirim ulang PDF lewat menu "
    "<b>🔎 Cek Keaslian NIB</b>."
)
PHOTO_NO_OCR_TEXT = (
    "<b>🖼️ Foto butuh OCR lokal</b>\n\n"
    "Caption data dibaca dari teks dokumen. Untuk foto, bot memakai OCR lokal "
    "(Tesseract) yang berjalan tanpa jaringan dan tanpa layanan AI, dan di "
    "server ini OCR belum terpasang:\n"
    "<code>pkg install tesseract tesseract-data-ind</code> — Termux\n"
    "<code>apt install tesseract-ocr tesseract-ocr-ind</code> — Debian\n"
    "<code>pip install pytesseract</code>\n\n"
    "Sementara itu kirim <b>PDF</b> NIB, atau buka <b>🔎 Cek Keaslian NIB</b> "
    "untuk memeriksa metadata foto."
)
PHOTO_UNREADABLE_TEXT = (
    "<b>⚠️ Data NIB tidak terbaca dari foto</b>\n\n"
    "Coba foto yang lebih terang, tegak, dan memenuhi bingkai, atau kirim PDF "
    "NIB aslinya. Caption data hanya bisa disusun dari teks yang terbaca."
)
PHOTO_CHECKING_TEXT = "⏳ Memeriksa foto NIB..."
PHOTO_ERROR_TEXT = (
    "⚠️ <b>Foto tidak bisa dibaca</b>\n\n"
    "Kirim foto JPG/PNG biasa, atau kirim PDF NIB aslinya."
)
VERIFY_SCAN_TEXT = (
    "❔ <b>Tidak bisa dinilai</b>\n\n"
    "PDF ini tidak punya lapisan teks (hasil scan/foto), jadi tidak ada "
    "yang bisa diperiksa. Kirim PDF asli unduhan OSS."
)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------
def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f"{days}h {hours}j {minutes}m"
    if hours:
        return f"{hours}j {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def format_ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "baru saja"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} menit lalu"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} jam lalu"
    return f"{hours // 24} hari lalu"


def module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def render_engine() -> str:
    if shutil.which("pdftoppm"):
        return "poppler (pdf2image)"
    if module_available("pymupdf") or module_available("fitz"):
        return "PyMuPDF (fallback)"
    return "❌ tidak tersedia"


def temp_usage() -> tuple[int, int]:
    files = 0
    size = 0
    for path in config.TEMP_DIR.rglob("*"):
        if path.is_file():
            files += 1
            with contextlib.suppress(OSError):
                size += path.stat().st_size
    return files, size


def read_rss_bytes(path: str = "/proc/self/status") -> int | None:
    """Baca VmRSS dari /proc sebagai fallback tanpa psutil."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def read_meminfo(path: str = "/proc/meminfo") -> tuple[int, int] | None:
    """Kembalikan (total, tersedia) byte dari /proc/meminfo."""
    total = available = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) < 2:
                    continue
                if parts[0] == "MemTotal:":
                    total = int(parts[1]) * 1024
                elif parts[0] == "MemAvailable:":
                    available = int(parts[1]) * 1024
                if total and available:
                    break
    except (OSError, ValueError, IndexError):
        return None
    if total <= 0:
        return None
    return total, available


def memory_stats() -> dict[str, float | None]:
    """RAM proses + sistem; pakai psutil bila ada, kalau tidak baca /proc."""
    rss = percent = total = used = None
    if psutil is not None:
        try:
            process = psutil.Process()
            rss = float(process.memory_info().rss)
            percent = float(process.memory_percent())
            vm = psutil.virtual_memory()
            total, used = float(vm.total), float(vm.used)
        except Exception:
            rss = percent = total = used = None
    if rss is None:
        rss = read_rss_bytes()
    if total is None:
        meminfo = read_meminfo()
        if meminfo:
            total = meminfo[0]
            used = max(total - meminfo[1], 0)
    if percent is None and rss and total:
        percent = rss / total * 100
    return {"rss": rss, "percent": percent, "total": total, "used": used}


def build_status_text() -> str:
    mem = memory_stats()
    rss, percent = mem["rss"], mem["percent"]
    total, used = mem["total"], mem["used"]
    files, size = temp_usage()
    uptime = format_duration(time.monotonic() - START_TIME)
    ready = "✅ Siap" if render_engine() != "❌ tidak tersedia" else "⚠️ Perlu poppler"

    if rss is not None:
        ram_line = f"<b>RAM proses</b>: {rss / 1024 / 1024:.1f} MB"
        if percent is not None:
            ram_line += f" ({percent:.0f}%)"
    else:
        ram_line = "<b>RAM proses</b>: n/a"
    if total:
        ram_line += (
            f"\n<b>RAM sistem</b>: {used / 1024**3:.1f}/{total / 1024**3:.1f} GB"
            f" ({used / total * 100:.0f}%)"
        )
    else:
        ram_line += "\n<b>RAM sistem</b>: n/a"

    return (
        "<b>📊 Status Server</b>\n\n"
        f"<b>Antrean aktif</b>: {STATS.active}/{config.MAX_CONCURRENT_JOBS}\n"
        f"<b>Menunggu</b>: {STATS.waiting}\n"
        f"{ram_line}\n"
        f"<b>Uptime</b>: {uptime}\n"
        f"<b>Mesin render</b>: {render_engine()}\n"
        f"<b>Total konversi</b>: {STATS.conversions}\n"
        f"<b>Gagal</b>: {STATS.failures}\n"
        f"<b>Duplikat dicegah</b>: {STATS.duplicates}\n"
        f"<b>Verifikasi NIB</b>: {STATS.verifications}\n"
        f"<b>Ditolak cek keaslian</b>: {STATS.rejected}\n"
        f"<b>Pengguna dilayani</b>: {len(STATS.users)}\n"
        f"<b>File sementara</b>: {files} ({human_size(size)})\n\n"
        f"<b>Status</b>: {ready}"
    )


def rate_limit_ok(user_id: int) -> bool:
    now = time.monotonic()
    bucket = RATE[user_id]
    while bucket and now - bucket[0] > config.RATE_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= config.PER_USER_FILES_PER_WINDOW:
        return False
    bucket.append(now)
    return True


def cleanup_temp(force: bool = False) -> tuple[int, int]:
    """Hapus file sementara lebih tua dari TTL. Kembalikan (jumlah, byte)."""
    now = time.time()
    removed = 0
    freed = 0
    for path in config.TEMP_DIR.rglob("*"):
        try:
            if not path.is_file():
                continue
            if force or now - path.stat().st_mtime > config.TEMP_TTL_SECONDS:
                size = path.stat().st_size
                path.unlink()
                removed += 1
                freed += size
        except OSError:
            continue
    for directory in sorted(config.TEMP_DIR.glob("*"), reverse=True):
        if directory.is_dir():
            with contextlib.suppress(OSError):
                directory.rmdir()
    for token in [
        token
        for token, artifact in ARTIFACTS.items()
        if now - artifact.created > config.TEMP_TTL_SECONDS or not artifact.path.exists()
    ]:
        ARTIFACTS.pop(token, None)
    for token, job in list(PENDING.items()):
        if now - job.created > config.DUPLICATE_CONFIRM_TTL or not job.pdf_path.exists():
            PENDING.pop(token, None)
            shutil.rmtree(job.job_dir, ignore_errors=True)
    for user_id, expiry in list(VMODE.items()):
        if expiry <= now:
            VMODE.pop(user_id, None)
    for token, vjob in list(VJOBS.items()):
        if now - vjob.created > config.VERIFY_JOB_TTL or not vjob.pdf_path.exists():
            VJOBS.pop(token, None)
            shutil.rmtree(vjob.job_dir, ignore_errors=True)
    for key, batch in list(BATCHES.items()):
        if now - batch.created > config.BATCH_TTL_SECONDS:
            BATCHES.pop(key, None)
            task = BATCH_TASKS.pop(key, None)
            if task is not None and not task.done():
                task.cancel()
    return removed, freed


async def cleanup_loop() -> None:
    while True:
        await asyncio.sleep(config.CLEANUP_INTERVAL_SECONDS)
        removed, freed = cleanup_temp()
        if removed:
            log.info("bersih-bersih: %s file (%s) dihapus", removed, human_size(freed))


def looks_like_pdf(name: str | None, mime: str | None) -> bool:
    name = (name or "").lower()
    mime = (mime or "").lower()
    return name.endswith(".pdf") or mime in {"application/pdf", "application/x-pdf"}


def looks_like_image(name: str | None, mime: str | None) -> bool:
    name = (name or "").lower()
    mime = (mime or "").lower()
    return mime.startswith("image/") or name.endswith((".jpg", ".jpeg", ".png", ".webp"))


def chat_id_of(callback: CallbackQuery) -> int:
    if callback.message is not None:
        return callback.message.chat.id
    return callback.from_user.id


async def render_menu(
    callback: CallbackQuery,
    text: str,
    markup,
) -> None:
    """Tampilkan menu dengan mengedit pesan agar chat tidak menumpuk."""
    message = callback.message
    if message is not None:
        try:
            await message.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc):
                return
            log.debug("edit_text ditolak: %s", exc)
        except Exception as exc:  # pesan foto tidak bisa diedit menjadi teks
            log.debug("edit_text gagal: %s", exc)
        with contextlib.suppress(Exception):
            await message.delete()
    with contextlib.suppress(Exception):
        await callback.bot.send_message(
            chat_id_of(callback), text, reply_markup=markup, parse_mode=ParseMode.HTML
        )


async def send_page(bot: Bot, chat_id: int, path: Path, caption: str, markup=None) -> None:
    try:
        await bot.send_photo(chat_id, FSInputFile(path), caption=caption, reply_markup=markup)
    except TelegramBadRequest as exc:
        # Telegram menolak foto >10 MB atau dimensi ekstrem; kirim sebagai dokumen.
        log.warning("send_photo ditolak (%s), mengirim sebagai dokumen", exc)
        await bot.send_document(chat_id, FSInputFile(path), caption=caption, reply_markup=markup)


async def send_results(
    bot: Bot,
    chat_id: int,
    user_id: int,
    result,
    note: str = "",
) -> None:
    data: NIBData = result.data
    caption = build_caption(
        data,
        soft_limit=config.CAPTION_SOFT_LIMIT,
        hard_limit=config.CAPTION_HARD_LIMIT,
    )
    if note:
        combined = f"{caption}\n\n{note}"
        if len(combined) <= config.CAPTION_HARD_LIMIT:
            caption = combined
    token = uuid.uuid4().hex[:12]
    ARTIFACTS[token] = Artifact(
        path=result.pages[0],
        data_text=build_data_text(data),
        nib=data.nib,
        created=time.time(),
        user_id=user_id,
    )

    await send_page(bot, chat_id, result.pages[0], caption, kb.result_kb(token))
    if result.page_count > 1:
        await bot.send_message(
            chat_id,
            f"ℹ️ Hanya halaman 1 dari {result.page_count} yang dikonversi.",
        )


# ---------------------------------------------------------------------------
# Ringkasan batch (album Telegram = beberapa pesan berurutan)
# ---------------------------------------------------------------------------
def batch_state(bot: Bot, key: str, chat_id: int, user_id: int) -> BatchState:
    state = BATCHES.get(key)
    if state is None:
        state = BatchState(chat_id=chat_id, user_id=user_id, created=time.time(), bot=bot)
        BATCHES[key] = state
    return state


def register_batch_file(bot: Bot, key: str | None, chat_id: int, user_id: int) -> None:
    """Tandai satu file album sedang diproses agar ringkasan tidak terburu-buru."""
    if not key:
        return
    batch_state(bot, key, chat_id, user_id).pending += 1


def release_batch_file(key: str | None) -> None:
    """File selesai tanpa hasil yang perlu dihitung (gagal/duplikat)."""
    if not key:
        return
    state = BATCHES.get(key)
    if state is None:
        return
    state.pending = max(0, state.pending - 1)
    schedule_batch_summary(key)


def record_batch(
    bot: Bot,
    key: str | None,
    chat_id: int,
    user_id: int,
    outcome: str,
    detail: str = "",
) -> None:
    """Catat satu hasil file ke rekap album, lalu jadwalkan ringkasannya."""
    if not key:
        return
    state = batch_state(bot, key, chat_id, user_id)
    state.pending = max(0, state.pending - 1)
    setattr(state, outcome, getattr(state, outcome) + 1)
    if detail:
        state.notes.append(detail)
    schedule_batch_summary(key)


def schedule_batch_summary(key: str) -> None:
    state = BATCHES.get(key)
    if state is None or state.pending > 0:
        return
    task = BATCH_TASKS.pop(key, None)
    if task is not None and not task.done():
        task.cancel()
    BATCH_TASKS[key] = asyncio.create_task(send_batch_summary_later(key))


async def send_batch_summary_later(key: str) -> None:
    try:
        await asyncio.sleep(config.BATCH_SUMMARY_DELAY)
    except asyncio.CancelledError:
        return
    state = BATCHES.get(key)
    if state is not None and state.pending > 0:
        schedule_batch_summary(key)
        return
    BATCH_TASKS.pop(key, None)
    await send_batch_summary(key)


def build_batch_summary(state: BatchState) -> str:
    total = state.converted + state.warned + state.held + state.rejected
    lines = [f"<b>📦 Ringkasan batch — {total} PDF</b>", ""]
    lines.append(f"✅ Dikonversi: <b>{state.converted}</b>")
    if state.warned:
        lines.append(f"⚠️ Dikonversi tanpa verifikasi otomatis (PDF scan): <b>{state.warned}</b>")
    if state.held:
        lines.append(f"⏸️ Ditahan, perlu dicek manual: <b>{state.held}</b>")
    if state.rejected:
        lines.append(f"🚫 Tidak dikonversi: <b>{state.rejected}</b>")
    if state.notes:
        lines.append("")
        lines.extend(f"• {html.escape(note)}" for note in state.notes[:15])
    lines.append("")
    lines.append("Cek resmi: oss.go.id")
    return "\n".join(lines)[:4000]


async def send_batch_summary(key: str) -> None:
    state = BATCHES.pop(key, None)
    if state is None or state.bot is None:
        return
    await state.bot.send_message(
        state.chat_id,
        build_batch_summary(state),
        reply_markup=kb.home_only_kb(),
        parse_mode=ParseMode.HTML,
    )


async def flush_batches() -> None:
    """Kirim semua ringkasan yang tertunda (dipakai saat uji dan shutdown)."""
    for key, task in list(BATCH_TASKS.items()):
        if not task.done():
            task.cancel()
        BATCH_TASKS.pop(key, None)
    for key in list(BATCHES):
        with contextlib.suppress(Exception):
            await send_batch_summary(key)


# ---------------------------------------------------------------------------
# Handler: /start sebagai pemicu awal saja
# ---------------------------------------------------------------------------
@router.message(CommandStart())
async def on_start(message: Message) -> None:
    await message.answer(HOME_TEXT, reply_markup=kb.main_menu_kb(), parse_mode=ParseMode.HTML)


# ---------------------------------------------------------------------------
# Handler: navigasi tombol inline
# ---------------------------------------------------------------------------
@router.callback_query(F.data == kb.HOME)
async def on_home(callback: CallbackQuery) -> None:
    await callback.answer()
    await render_menu(callback, HOME_TEXT, kb.main_menu_kb())


@router.callback_query(F.data == kb.CONVERT)
async def on_convert(callback: CallbackQuery) -> None:
    await callback.answer()
    await render_menu(callback, CONVERT_TEXT, kb.back_kb())


@router.callback_query(F.data == kb.GUIDE)
async def on_guide(callback: CallbackQuery) -> None:
    await callback.answer()
    await render_menu(callback, GUIDE_TEXT, kb.back_kb())


@router.callback_query(F.data == kb.STATUS)
async def on_status(callback: CallbackQuery) -> None:
    await callback.answer("Memuat status...")
    await render_menu(callback, build_status_text(), kb.status_kb())


@router.callback_query(F.data == kb.REFRESH)
async def on_refresh(callback: CallbackQuery) -> None:
    await callback.answer("Status diperbarui")
    await render_menu(callback, build_status_text(), kb.status_kb())


@router.callback_query(F.data == kb.CLOSE)
async def on_close(callback: CallbackQuery) -> None:
    await callback.answer()
    if callback.message is not None:
        with contextlib.suppress(Exception):
            await callback.message.delete()


@router.callback_query(F.data.startswith(kb.COPY_PREFIX))
async def on_copy_text(callback: CallbackQuery) -> None:
    await callback.answer()
    token = (callback.data or "").removeprefix(kb.COPY_PREFIX)
    artifact = ARTIFACTS.get(token)
    chat_id = chat_id_of(callback)
    if artifact is None or not artifact.path.exists():
        await callback.bot.send_message(
            chat_id, EXPIRED_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML
        )
        return
    await callback.bot.send_message(chat_id, artifact.data_text, reply_markup=kb.copy_text_kb())


@router.callback_query(F.data.startswith(kb.HD_PREFIX))
async def on_download_hd(callback: CallbackQuery) -> None:
    token = (callback.data or "").removeprefix(kb.HD_PREFIX)
    artifact = ARTIFACTS.get(token)
    chat_id = chat_id_of(callback)
    if artifact is None or not artifact.path.exists():
        await callback.answer("File sudah kedaluwarsa", show_alert=True)
        await callback.bot.send_message(
            chat_id, EXPIRED_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML
        )
        return
    await callback.answer("Mengirim file...")
    await callback.bot.send_document(
        chat_id,
        FSInputFile(artifact.path),
        caption=f"JPEG 300 DPI tanpa kompresi — NIB {artifact.nib}",
        reply_markup=kb.home_only_kb(),
    )


# ---------------------------------------------------------------------------
# Handler: dokumen PDF
# ---------------------------------------------------------------------------
async def process_document(
    bot: Bot,
    chat_id: int,
    user_id: int,
    status_message: Message,
    job_dir: Path,
    pdf_path: Path,
    file_name: str,
    gate: Gate | None = None,
    batch_key: str | None = None,
) -> None:
    await bot.send_chat_action(chat_id, ChatAction.UPLOAD_PHOTO)
    result = await asyncio.to_thread(
        convert_pdf,
        pdf_path,
        job_dir,
        dpi=config.RENDER_DPI,
        quality=config.JPEG_QUALITY,
        max_pages=config.PAGES_TO_RENDER,
        text_pages=config.TEXT_PAGES,
        source_name=file_name,
        text=gate.text if gate is not None else None,
        data=gate.data if gate is not None else None,
    )
    await send_results(bot, chat_id, user_id, result, note=gate.note() if gate else "")
    STATS.conversions += 1
    STATS.users.add(user_id)
    if gate is not None:
        NAME_HISTORY.remember(user_id, result.data.nib, result.data.nama_perusahaan)
    record_batch(
        bot,
        batch_key,
        chat_id,
        user_id,
        "converted" if gate is None or gate.verified else "warned",
    )
    log.info(
        "konversi selesai: %s (%s halaman, %s, keaslian %s)",
        file_name,
        result.page_count,
        result.engine,
        gate.verdict if gate else "tidak dicek",
    )
    with contextlib.suppress(Exception):
        await status_message.delete()


async def run_conversion(
    bot: Bot,
    chat_id: int,
    user_id: int,
    status_message: Message,
    job_dir: Path,
    pdf_path: Path,
    file_name: str,
    digest: str,
    gate: Gate | None = None,
    batch_key: str | None = None,
) -> None:
    """Antrekan konversi, kirim hasil, lalu ingat hash PDF sebagai sudah dikonversi."""
    USER_PENDING[user_id] += 1
    STATS.waiting += 1
    try:
        await SEMAPHORE.acquire()
    except BaseException:
        STATS.waiting -= 1
        USER_PENDING[user_id] = max(0, USER_PENDING[user_id] - 1)
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    STATS.waiting -= 1
    STATS.active += 1

    try:
        await process_document(
            bot,
            chat_id,
            user_id,
            status_message,
            job_dir,
            pdf_path,
            file_name,
            gate=gate,
            batch_key=batch_key,
        )
        DUPLICATES.remember(user_id, digest, file_name)
    except ConversionError as exc:
        STATS.failures += 1
        release_batch_file(batch_key)
        log.warning("konversi gagal (%s): %s", file_name, exc)
        with contextlib.suppress(Exception):
            await status_message.delete()
        await bot.send_message(
            chat_id,
            f"⚠️ <b>Gagal memproses PDF</b>\n\n{exc}",
            reply_markup=kb.home_only_kb(),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        STATS.failures += 1
        release_batch_file(batch_key)
        log.exception("error tak terduga saat memproses %s", file_name)
        with contextlib.suppress(Exception):
            await status_message.delete()
        await bot.send_message(
            chat_id, ERROR_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML
        )
    finally:
        STATS.active -= 1
        SEMAPHORE.release()
        USER_PENDING[user_id] = max(0, USER_PENDING[user_id] - 1)
        # JPEG hasil tetap disimpan untuk tombol HD; folder dibersihkan cleanup_temp.
        with contextlib.suppress(OSError):
            pdf_path.unlink(missing_ok=True)
        gc.collect()


def pending_for(user_id: int, digest: str) -> "PendingJob | None":
    for job in PENDING.values():
        if job.user_id == user_id and job.digest == digest:
            return job
    return None


async def ask_duplicate(
    bot: Bot,
    chat_id: int,
    status_message: Message | None,
    user_id: int,
    job_dir: Path,
    pdf_path: Path,
    file_name: str,
    digest: str,
    previous: SeenDocument,
    batch_key: str | None = None,
) -> None:
    """Tahan konversi dan minta pengguna memilih Lanjut atau Batal."""
    existing = pending_for(user_id, digest)
    if existing is not None and existing.pdf_path.exists():
        # Kiriman ulang memakai file dan tombol yang sama agar tidak menumpuk.
        shutil.rmtree(job_dir, ignore_errors=True)
        token = existing.token
    else:
        if existing is not None:
            PENDING.pop(existing.token, None)
            shutil.rmtree(existing.job_dir, ignore_errors=True)
        token = uuid.uuid4().hex[:12]
        PENDING[token] = PendingJob(
            token=token,
            user_id=user_id,
            chat_id=chat_id,
            job_dir=job_dir,
            pdf_path=pdf_path,
            file_name=file_name,
            digest=digest,
            created=time.time(),
            batch_key=batch_key,
        )
    STATS.duplicates += 1
    if status_message is not None:
        with contextlib.suppress(Exception):
            await status_message.delete()
    await bot.send_message(
        chat_id,
        DUPLICATE_TEXT.format(file_name=file_name, ago=format_ago(previous.age_seconds())),
        reply_markup=kb.duplicate_kb(token),
        parse_mode=ParseMode.HTML,
    )


async def hold_for_gate(
    bot: Bot,
    chat_id: int,
    user_id: int,
    status_message: Message,
    job_dir: Path,
    pdf_path: Path,
    file_name: str,
    digest: str,
    gate: Gate,
    batch_key: str | None = None,
) -> None:
    """PDF tidak lolos cek keaslian: kirim laporan, jangan render JPEG."""
    token = uuid.uuid4().hex[:12]
    VJOBS[token] = VerifyJob(
        token=token,
        user_id=user_id,
        chat_id=chat_id,
        job_dir=job_dir,
        pdf_path=pdf_path,
        file_name=file_name,
        digest=digest,
        report_text=gate.report.as_text(),
        created=time.time(),
    )
    STATS.rejected += 1
    STATS.users.add(user_id)
    record_batch(
        bot,
        batch_key,
        chat_id,
        user_id,
        "held" if gate.forced else "rejected",
        detail=f"{file_name} — skor {gate.report.score}, {gate.report.title}",
    )
    with contextlib.suppress(Exception):
        await status_message.delete()
    await bot.send_message(
        chat_id,
        build_gate_html(file_name, gate.report),
        reply_markup=kb.gate_report_kb(token, config.OSS_CHECK_URL, gate.forced),
        parse_mode=ParseMode.HTML,
    )
    log.info(
        "cek keaslian menahan %s (skor %s, %s)", file_name, gate.report.score, gate.verdict
    )


def verify_mode_active(user_id: int) -> bool:
    expiry = VMODE.get(user_id)
    if expiry is None:
        return False
    if expiry <= time.time():
        VMODE.pop(user_id, None)
        return False
    return True


REPORT_ICONS = {"ok": "✅", "warn": "⚠️", "fail": "❌", "info": "ℹ️"}
CAPTION_LIMIT = 1024


def build_report_html(report) -> str:
    lines = [
        "<b>🔎 Hasil Cek NIB</b>",
        f"Status: <b>{html.escape(report.title)}</b>",
        f"Skor: <b>{report.score}/100</b>",
        "",
    ]
    lines.extend(
        f"{REPORT_ICONS.get(check.level, '•')} {html.escape(check.text)}"
        for check in report.checks
    )
    lines.append("")
    lines.append("Pemeriksaan offline tanpa AI. Verifikasi resmi: oss.go.id")
    return "\n".join(lines)[:4000]


def image_size(path: Path) -> tuple[int, int, str]:
    try:
        with Image.open(path) as image:
            return image.width, image.height, (image.format or "")
    except Exception:
        return 0, 0, ""


def build_gate_html(file_name: str, report: Report) -> str:
    """Laporan PDF yang ditahan/ditolak sebelum konversi."""
    if report.verdict == VERDICT_REVIEW:
        head = "⚠️ <b>PDF ditahan — perlu dicek manual</b>"
        footer = (
            "Kalau Anda yakin dokumen ini asli, tekan "
            "<b>📄 Tetap Konversi ke JPEG</b>."
        )
    else:
        head = "🚫 <b>PDF tidak dikonversi</b>"
        footer = (
            "Dokumen ini tidak lolos cek keaslian, jadi tidak dirender ke JPEG. "
            "Kirim PDF asli unduhan OSS bila ada."
        )
    lines = [
        head,
        f"File: <i>{html.escape(file_name)}</i>",
        f"Status: <b>{html.escape(report.title)}</b>",
        f"Skor: <b>{report.score}/100</b>",
        "",
    ]
    lines.extend(
        f"{REPORT_ICONS.get(check.level, '•')} {html.escape(check.text)}"
        for check in report.checks
    )
    lines.extend(["", footer, "Verifikasi resmi: oss.go.id"])
    return "\n".join(lines)[:4000]


def evaluate_pdf(pdf_path: Path, user_id: int) -> Gate:
    """Cek keaslian satu PDF; hasilnya menentukan boleh/tidaknya konversi."""
    text = extract_pdf_text(pdf_path, config.TEXT_PAGES)
    data = parse_nib_text(text)
    try:
        producer, creator = read_pdf_metadata(pdf_path)
    except Exception:
        producer, creator = "", ""
    conflict = NAME_HISTORY.conflict(user_id, data.nib, data.nama_perusahaan)
    report = analyze(text, data, producer, creator, conflict)
    return Gate(report=report, text=text, data=data)


def build_photo_html(report, size: tuple[int, int, str] = (0, 0, "")) -> str:
    width, height, fmt = size or (0, 0, "")
    lines = [
        "<b>🔎 Hasil Cek Foto NIB</b>",
        f"Status: <b>{html.escape(report.title)}</b>",
        f"Skor: <b>{report.score}/100</b>",
    ]
    if width and height:
        lines.append(f"Gambar: {width}×{height} {fmt}")
    lines.append("")
    lines.extend(
        f"{REPORT_ICONS.get(check.level, '•')} {html.escape(check.text)}"
        for check in report.checks
    )
    lines.append("")
    lines.append("Pemeriksaan offline tanpa AI. Verifikasi resmi: oss.go.id")
    return "\n".join(lines)[:4000]


def build_photo_caption(report, size: tuple[int, int, str] = (0, 0, "")) -> str:
    """Caption foto balasan. Bila kepanjangan, baris info dibuang lebih dulu."""
    full = build_photo_html(report, size)
    if len(full) <= CAPTION_LIMIT:
        return full
    width, height, fmt = size or (0, 0, "")
    lines = [
        "<b>🔎 Hasil Cek Foto NIB</b>",
        f"Status: <b>{html.escape(report.title)}</b>",
        f"Skor: <b>{report.score}/100</b>",
    ]
    if width and height:
        lines.append(f"Gambar: {width}×{height} {fmt}")
    lines.append("")
    lines.extend(
        f"{REPORT_ICONS.get(check.level, '•')} {html.escape(check.text)}"
        for check in report.checks
        if check.level in (OK, WARN, FAIL)
    )
    text = "\n".join(lines)
    if len(text) > CAPTION_LIMIT:
        text = text[: CAPTION_LIMIT - 1] + "…"
    return text


async def run_photo_check(
    bot: Bot,
    chat_id: int,
    user_id: int,
    status_message: Message,
    job_dir: Path,
    image_path: Path,
    file_name: str,
    compressed: bool,
    text: str = "",
) -> None:
    """Nilai foto NIB. Teks hasil OCR dipakai bila ada, jika tidak metadata saja."""
    VMODE.pop(user_id, None)
    await bot.send_chat_action(chat_id, ChatAction.TYPING)
    if text.strip():
        data = parse_nib_text(text)
        report = await asyncio.to_thread(analyze, text, data)
        report.checks.insert(0, Check(INFO, "Teks dibaca dari foto dengan OCR lokal (Tesseract)"))
    else:
        report = await asyncio.to_thread(analyze_image, image_path, compressed)
    token = uuid.uuid4().hex[:12]
    VJOBS[token] = VerifyJob(
        token=token,
        user_id=user_id,
        chat_id=chat_id,
        job_dir=job_dir,
        pdf_path=image_path,
        file_name=file_name,
        digest="",
        report_text=report.as_text(),
        created=time.time(),
        kind="photo",
    )
    STATS.verifications += 1
    STATS.users.add(user_id)
    with contextlib.suppress(Exception):
        await status_message.delete()
    size = await asyncio.to_thread(image_size, image_path)
    markup = kb.photo_report_kb(token, config.OSS_CHECK_URL)
    try:
        await bot.send_photo(
            chat_id,
            FSInputFile(image_path),
            caption=build_photo_caption(report, size),
            reply_markup=markup,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        log.warning("send_photo laporan ditolak (%s), mengirim sebagai teks", exc)
        await bot.send_message(
            chat_id,
            build_photo_html(report, size),
            reply_markup=markup,
            parse_mode=ParseMode.HTML,
        )
    log.info("cek foto: %s (skor %s, %s)", file_name, report.score, report.verdict)


async def run_photo_convert(
    bot: Bot,
    chat_id: int,
    user_id: int,
    status_message: Message,
    job_dir: Path,
    image_path: Path,
    file_name: str,
    text: str,
) -> None:
    """Foto -> caption data yang sama persis dengan jalur PDF (butuh OCR)."""
    data = parse_nib_text(text or "")
    nib_ok = bool(re.fullmatch(r"\d{13}", data.nib or ""))
    name_ok = bool(data.nama_perusahaan and data.nama_perusahaan.strip() != EMPTY)
    if not (nib_ok or name_ok):
        STATS.failures += 1
        with contextlib.suppress(Exception):
            await status_message.delete()
        shutil.rmtree(job_dir, ignore_errors=True)
        await bot.send_message(
            chat_id,
            PHOTO_UNREADABLE_TEXT,
            reply_markup=kb.home_only_kb(),
            parse_mode=ParseMode.HTML,
        )
        return

    caption = build_caption(
        data,
        soft_limit=config.CAPTION_SOFT_LIMIT,
        hard_limit=config.CAPTION_HARD_LIMIT,
    )
    token = uuid.uuid4().hex[:12]
    ARTIFACTS[token] = Artifact(
        path=image_path,
        data_text=build_data_text(data),
        nib=data.nib,
        created=time.time(),
        user_id=user_id,
        raw_text=text,
    )
    STATS.conversions += 1
    STATS.users.add(user_id)
    with contextlib.suppress(Exception):
        await status_message.delete()
    await send_page(bot, chat_id, image_path, caption, kb.photo_result_kb(token))
    log.info("konversi foto: %s (NIB %s)", file_name, data.nib or "-")


async def run_verification(
    bot: Bot,
    chat_id: int,
    user_id: int,
    status_message: Message,
    job_dir: Path,
    pdf_path: Path,
    file_name: str,
    digest: str,
) -> None:
    """Analisis keaslian PDF tanpa render JPEG; simpan PDF untuk tombol konversi."""
    VMODE.pop(user_id, None)
    await bot.send_chat_action(chat_id, ChatAction.TYPING)
    try:
        text = await asyncio.to_thread(extract_pdf_text, pdf_path, config.TEXT_PAGES)
        data = await asyncio.to_thread(parse_nib_text, text)
        producer, creator = await asyncio.to_thread(read_pdf_metadata, pdf_path)
    except Exception:
        STATS.failures += 1
        log.exception("verifikasi gagal: %s", file_name)
        shutil.rmtree(job_dir, ignore_errors=True)
        with contextlib.suppress(Exception):
            await status_message.delete()
        await bot.send_message(
            chat_id, ERROR_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML
        )
        return

    conflict = NAME_HISTORY.conflict(user_id, data.nib, data.nama_perusahaan)
    report = analyze(text, data, producer, creator, conflict)
    NAME_HISTORY.remember(user_id, data.nib, data.nama_perusahaan)

    token = uuid.uuid4().hex[:12]
    VJOBS[token] = VerifyJob(
        token=token,
        user_id=user_id,
        chat_id=chat_id,
        job_dir=job_dir,
        pdf_path=pdf_path,
        file_name=file_name,
        digest=digest,
        report_text=report.as_text(),
        created=time.time(),
    )
    STATS.verifications += 1
    STATS.users.add(user_id)
    with contextlib.suppress(Exception):
        await status_message.delete()
    await bot.send_message(
        chat_id,
        build_report_html(report),
        reply_markup=kb.verify_report_kb(token, config.OSS_CHECK_URL),
        parse_mode=ParseMode.HTML,
    )
    log.info("verifikasi NIB: %s (skor %s, %s)", file_name, report.score, report.verdict)


async def handle_image(
    message: Message,
    bot: Bot,
    file,
    file_name: str,
    compressed: bool,
    verify: bool,
) -> None:
    user_id = message.from_user.id
    if not rate_limit_ok(user_id):
        await message.reply(RATE_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return
    if USER_PENDING[user_id] >= config.PER_USER_JOBS:
        await message.reply(RATE_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return
    if not verify and not ocr.available():
        await message.reply(PHOTO_NO_OCR_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return

    status_message = await message.reply(PHOTO_CHECKING_TEXT if verify else PROCESSING_TEXT)
    job_dir = config.TEMP_DIR / uuid.uuid4().hex
    suffix = Path(file_name).suffix.lower() or ".jpg"
    image_path = job_dir / f"foto{suffix}"
    try:
        async with USER_LOCKS[user_id]:
            job_dir.mkdir(parents=True, exist_ok=True)
            await bot.download(file, destination=image_path)
    except Exception:
        STATS.failures += 1
        log.exception("gagal mengunduh gambar %s", file_name)
        shutil.rmtree(job_dir, ignore_errors=True)
        with contextlib.suppress(Exception):
            await status_message.delete()
        await message.reply(PHOTO_ERROR_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return

    text = ""
    if ocr.available():
        try:
            text = await asyncio.to_thread(ocr.image_to_text, image_path)
        except Exception:
            log.exception("OCR gagal untuk %s", file_name)

    if verify:
        await run_photo_check(
            bot,
            message.chat.id,
            user_id,
            status_message,
            job_dir,
            image_path,
            file_name,
            compressed,
            text,
        )
    else:
        await run_photo_convert(
            bot, message.chat.id, user_id, status_message, job_dir, image_path, file_name, text
        )


@router.message(F.photo)
async def on_photo(message: Message, bot: Bot) -> None:
    if message.from_user is None or not message.photo:
        return
    await handle_image(
        message,
        bot,
        message.photo[-1],
        "foto.jpg",
        compressed=True,
        verify=verify_mode_active(message.from_user.id),
    )


@router.message(F.document)
async def on_document(message: Message, bot: Bot) -> None:
    document = message.document
    if document is None or message.from_user is None:
        return

    file_name = document.file_name or "dokumen.pdf"
    user_id = message.from_user.id
    is_pdf = looks_like_pdf(document.file_name, document.mime_type)
    if not is_pdf:
        if looks_like_image(document.file_name, document.mime_type):
            await handle_image(
                message,
                bot,
                document,
                file_name or "foto.jpg",
                compressed=False,
                verify=verify_mode_active(user_id),
            )
            return
        await message.reply(NOT_PDF_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return

    if document.file_size and document.file_size > config.MAX_PDF_BYTES:
        await message.reply(TOO_BIG_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return

    if not rate_limit_ok(user_id):
        await message.reply(RATE_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return
    if USER_PENDING[user_id] >= config.PER_USER_JOBS:
        await message.reply(RATE_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return

    status_message = await message.reply(PROCESSING_TEXT)
    job_dir = config.TEMP_DIR / uuid.uuid4().hex
    pdf_path = job_dir / f"{safe_filename(file_name)}.pdf"
    try:
        async with USER_LOCKS[user_id]:
            job_dir.mkdir(parents=True, exist_ok=True)
            await bot.download(document, destination=pdf_path)
            digest = await asyncio.to_thread(file_digest, pdf_path)
    except Exception:
        STATS.failures += 1
        log.exception("gagal mengunduh %s", file_name)
        shutil.rmtree(job_dir, ignore_errors=True)
        with contextlib.suppress(Exception):
            await status_message.delete()
        await message.reply(ERROR_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)
        return

    if verify_mode_active(user_id):
        await run_verification(
            bot, message.chat.id, user_id, status_message, job_dir, pdf_path, file_name, digest
        )
        return

    batch_key = message.media_group_id
    register_batch_file(bot, batch_key, message.chat.id, user_id)
    gate: Gate | None = None
    if config.AUTO_VERIFY_BEFORE_CONVERT:
        try:
            gate = await asyncio.to_thread(evaluate_pdf, pdf_path, user_id)
        except Exception:
            # Cek keaslian tidak boleh memblokir konversi dokumen yang sah.
            log.exception("cek keaslian gagal: %s", file_name)

    if gate is not None and not gate.accepted:
        await hold_for_gate(
            bot,
            message.chat.id,
            user_id,
            status_message,
            job_dir,
            pdf_path,
            file_name,
            digest,
            gate,
            batch_key,
        )
        return

    previous = DUPLICATES.check(user_id, digest)
    if previous is not None:
        await ask_duplicate(
            bot,
            message.chat.id,
            status_message,
            user_id,
            job_dir,
            pdf_path,
            file_name,
            digest,
            previous,
            batch_key,
        )
        release_batch_file(batch_key)
        return

    await run_conversion(
        bot,
        message.chat.id,
        user_id,
        status_message,
        job_dir,
        pdf_path,
        file_name,
        digest,
        gate,
        batch_key,
    )


@router.callback_query(F.data.startswith(kb.DUP_GO_PREFIX))
async def on_duplicate_continue(callback: CallbackQuery) -> None:
    token = (callback.data or "").removeprefix(kb.DUP_GO_PREFIX)
    job = PENDING.get(token)
    if job is None or job.user_id != callback.from_user.id:
        await callback.answer("Tombol sudah kedaluwarsa", show_alert=True)
        return
    if not job.pdf_path.exists():
        PENDING.pop(token, None)
        shutil.rmtree(job.job_dir, ignore_errors=True)
        await callback.answer("File sementara sudah dihapus", show_alert=True)
        await callback.bot.send_message(
            job.chat_id, EXPIRED_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML
        )
        return

    PENDING.pop(token, None)
    await callback.answer("Melanjutkan konversi...")
    status_message = callback.message
    if status_message is not None:
        with contextlib.suppress(Exception):
            await status_message.edit_text(PROCESSING_TEXT)
    await run_conversion(
        callback.bot,
        job.chat_id,
        job.user_id,
        status_message,
        job.job_dir,
        job.pdf_path,
        job.file_name,
        job.digest,
        batch_key=job.batch_key,
    )


@router.callback_query(F.data.startswith(kb.DUP_NO_PREFIX))
async def on_duplicate_cancel(callback: CallbackQuery) -> None:
    token = (callback.data or "").removeprefix(kb.DUP_NO_PREFIX)
    job = PENDING.pop(token, None)
    if job is None or job.user_id != callback.from_user.id:
        await callback.answer("Tombol sudah kedaluwarsa", show_alert=True)
        return
    shutil.rmtree(job.job_dir, ignore_errors=True)
    await callback.answer("Dibatalkan")
    if callback.message is not None:
        with contextlib.suppress(Exception):
            await callback.message.edit_text(
                DUPLICATE_CANCELLED_TEXT,
                reply_markup=kb.home_only_kb(),
                parse_mode=ParseMode.HTML,
            )


@router.callback_query(F.data == kb.VERIFY)
async def on_verify(callback: CallbackQuery) -> None:
    await callback.answer()
    await render_menu(callback, VERIFY_TEXT, kb.verify_intro_kb())


@router.callback_query(F.data == kb.VERIFY_START)
async def on_verify_start(callback: CallbackQuery) -> None:
    VMODE[callback.from_user.id] = time.time() + config.VERIFY_MODE_TTL
    await callback.answer("Mode verifikasi aktif")
    await render_menu(callback, VERIFY_ARMED_TEXT, kb.back_kb())


@router.callback_query(F.data.startswith(kb.VERIFY_COPY_PREFIX))
async def on_verify_copy(callback: CallbackQuery) -> None:
    token = (callback.data or "").removeprefix(kb.VERIFY_COPY_PREFIX)
    job = VJOBS.get(token)
    if job is None or job.user_id != callback.from_user.id:
        await callback.answer("Laporan sudah kedaluwarsa", show_alert=True)
        return
    await callback.answer()
    await callback.bot.send_message(job.chat_id, job.report_text, reply_markup=kb.copy_text_kb())


@router.callback_query(F.data.startswith(kb.ARTIFACT_VERIFY_PREFIX))
async def on_verify_artifact(callback: CallbackQuery, bot: Bot) -> None:
    token = (callback.data or "").removeprefix(kb.ARTIFACT_VERIFY_PREFIX)
    artifact = ARTIFACTS.get(token)
    if (
        artifact is None
        or artifact.user_id != callback.from_user.id
        or not artifact.raw_text
        or not artifact.path.exists()
    ):
        await callback.answer("Data kedaluwarsa, kirim ulang fotonya", show_alert=True)
        return
    await callback.answer("Memeriksa...")
    data = parse_nib_text(artifact.raw_text)
    report = await asyncio.to_thread(analyze, artifact.raw_text, data)
    report.checks.insert(0, Check(INFO, "Teks dibaca dari foto dengan OCR lokal (Tesseract)"))
    vtoken = uuid.uuid4().hex[:12]
    VJOBS[vtoken] = VerifyJob(
        token=vtoken,
        user_id=callback.from_user.id,
        chat_id=callback.message.chat.id,
        job_dir=artifact.path.parent,
        pdf_path=artifact.path,
        file_name=artifact.path.name,
        digest="",
        report_text=report.as_text(),
        created=time.time(),
        kind="photo",
    )
    STATS.verifications += 1
    await bot.send_message(
        callback.message.chat.id,
        build_report_html(report),
        reply_markup=kb.verify_report_kb(vtoken, config.OSS_CHECK_URL),
        parse_mode=ParseMode.HTML,
    )


@router.callback_query(F.data.startswith(kb.VERIFY_GO_PREFIX))
async def on_verify_convert(callback: CallbackQuery) -> None:
    token = (callback.data or "").removeprefix(kb.VERIFY_GO_PREFIX)
    job = VJOBS.get(token)
    if job is None or job.user_id != callback.from_user.id:
        await callback.answer("Tombol sudah kedaluwarsa", show_alert=True)
        return
    if job.kind != "pdf":
        await callback.answer("Laporan foto tidak bisa dikonversi", show_alert=True)
        return
    if not job.pdf_path.exists():
        VJOBS.pop(token, None)
        shutil.rmtree(job.job_dir, ignore_errors=True)
        await callback.answer("File sementara sudah dihapus", show_alert=True)
        await callback.bot.send_message(
            job.chat_id,
            VERIFY_EXPIRED_TEXT,
            reply_markup=kb.home_only_kb(),
            parse_mode=ParseMode.HTML,
        )
        return

    VJOBS.pop(token, None)
    await callback.answer("Mengonversi...")
    previous = DUPLICATES.check(job.user_id, job.digest)
    if previous is not None:
        await ask_duplicate(
            callback.bot,
            job.chat_id,
            None,
            job.user_id,
            job.job_dir,
            job.pdf_path,
            job.file_name,
            job.digest,
            previous,
        )
        return
    status_message = callback.message
    if status_message is not None:
        with contextlib.suppress(Exception):
            await status_message.edit_text(PROCESSING_TEXT)
    await run_conversion(
        callback.bot,
        job.chat_id,
        job.user_id,
        status_message,
        job.job_dir,
        job.pdf_path,
        job.file_name,
        job.digest,
    )


# ---------------------------------------------------------------------------
# Handler: pesan lain
# ---------------------------------------------------------------------------
@router.message(F.text)
async def on_text(message: Message) -> None:
    await message.reply(HINT_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)


@router.message()
async def on_other(message: Message) -> None:
    await message.reply(HINT_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML)


# ---------------------------------------------------------------------------
# Error handler global
# ---------------------------------------------------------------------------
@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    log.error("update gagal diproses", exc_info=event.exception)
    update = event.update
    try:
        if update.callback_query is not None:
            await update.callback_query.answer(
                "Terjadi kesalahan. Coba lagi.", show_alert=True
            )
        elif update.message is not None:
            await update.message.answer(
                ERROR_TEXT, reply_markup=kb.home_only_kb(), parse_mode=ParseMode.HTML
            )
    except Exception:  # pragma: no cover - jangan sampai loop error
        log.debug("gagal mengirim pesan error ke pengguna")
    return True


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
async def prepare_bot(bot: Bot) -> None:
    try:
        me = await bot.get_me()
        log.info("terhubung sebagai @%s", me.username)
    except Exception as exc:
        log.warning("get_me gagal: %s", exc)
    try:
        await bot.set_my_commands([])
        log.info("menu perintah slash dikosongkan")
    except Exception as exc:
        log.warning("set_my_commands gagal: %s", exc)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not config.BOT_TOKEN or ":" not in config.BOT_TOKEN:
        print(
            "BOT_TOKEN belum diisi.\n"
            '  cp .env.example .env  lalu isi: BOT_TOKEN="123456:ABC..."\n'
            '  atau: BOT_TOKEN="123456:ABC..." ./start.sh',
            file=sys.stderr,
        )
        raise SystemExit(2)

    cleanup_temp(force=True)
    bot = Bot(token=config.BOT_TOKEN)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    await prepare_bot(bot)

    cleaner = asyncio.create_task(cleanup_loop())
    try:
        await dispatcher.start_polling(
            bot, allowed_updates=dispatcher.resolve_used_update_types()
        )
    finally:
        cleaner.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cleaner
        with contextlib.suppress(Exception):
            await flush_batches()
        await bot.session.close()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
