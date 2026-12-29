"""Konfigurasi terpusat untuk bot NIB PDF -> JPEG.

Token dibaca dari .env lebih dulu. Kalau .env belum dibuat, nilai default di
bawah ini yang dipakai supaya bot langsung bisa jalan setelah token diisi.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# Token TIDAK disimpan di repo publik. Isi lewat .env (disarankan) atau
# variabel environment: BOT_TOKEN="123456:ABC..." ./start.sh
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# ---------------------------------------------------------------------------
# Folder kerja
# ---------------------------------------------------------------------------
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Antrean & anti-spam publik
# ---------------------------------------------------------------------------
MAX_CONCURRENT_JOBS = 2          # asyncio.Semaphore(2) -> RAM HP tetap aman
PER_USER_JOBS = 5                # job per user dalam satu jendela waktu
RATE_WINDOW_SECONDS = 60         # panjang jendela rate-limit
PER_USER_FILES_PER_WINDOW = 8    # maksimal file PDF per user per jendela

# ---------------------------------------------------------------------------
# Deteksi PDF duplikat
# ---------------------------------------------------------------------------
DUPLICATE_WINDOW_SECONDS = 60 * 60   # PDF sama dianggap duplikat selama 1 jam
DUPLICATE_CONFIRM_TTL = 10 * 60      # tombol Lanjut/Batal berlaku 10 menit

# ---------------------------------------------------------------------------
# Cek keaslian NIB (mode verifikasi)
# ---------------------------------------------------------------------------
VERIFY_MODE_TTL = 10 * 60        # jendela "kirim PDF untuk dicek"
VERIFY_JOB_TTL = 15 * 60         # masa simpan PDF hasil verifikasi
OSS_CHECK_URL = "https://oss.go.id/id/pencarian-nib"

# ---------------------------------------------------------------------------
# Konversi PDF
# ---------------------------------------------------------------------------
RENDER_DPI = 300
JPEG_QUALITY = 100
PAGES_TO_RENDER = 1              # hanya halaman pertama yang dikonversi
TEXT_PAGES = 3                   # halaman yang dibaca untuk data NIB
MAX_PDF_BYTES = 20 * 1024 * 1024  # batas unduh file Bot API

# ---------------------------------------------------------------------------
# Caption Telegram
# ---------------------------------------------------------------------------
CAPTION_HARD_LIMIT = 1024
CAPTION_SOFT_LIMIT = 1000

# ---------------------------------------------------------------------------
# File sementara
# ---------------------------------------------------------------------------
TEMP_TTL_SECONDS = 15 * 60
CLEANUP_INTERVAL_SECONDS = 60
