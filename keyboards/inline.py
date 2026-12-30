"""Kumpulan Inline Keyboard modern untuk seluruh navigasi bot."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

# Callback data
HOME = "menu:home"
CONVERT = "menu:convert"
GUIDE = "menu:guide"
STATUS = "menu:status"
REFRESH = "status:refresh"
COPY_PREFIX = "copy:"
HD_PREFIX = "hd:"
DUP_GO_PREFIX = "dup:go:"
DUP_NO_PREFIX = "dup:no:"
VERIFY = "menu:verify"
VERIFY_START = "verify:start"
VERIFY_GO_PREFIX = "verify:go:"
VERIFY_COPY_PREFIX = "verify:copy:"
ARTIFACT_VERIFY_PREFIX = "verify:data:"
CLOSE = "ui:close"


def _keyboard(*rows: tuple[tuple[str, str], ...]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
            for row in rows
        ]
    )


def main_menu_kb() -> InlineKeyboardMarkup:
    return _keyboard(
        (("📄 Mulai Convert PDF NIB", CONVERT),),
        (("🔎 Cek Keaslian NIB", VERIFY),),
        (("📖 Cara Penggunaan", GUIDE),),
        (("📊 Status Server", STATUS),),
    )


def back_kb() -> InlineKeyboardMarkup:
    return _keyboard((("🔙 Kembali", HOME),))


def status_kb() -> InlineKeyboardMarkup:
    return _keyboard(
        (("🔄 Refresh", REFRESH),),
        (("🔙 Kembali", HOME),),
    )


def result_kb(token: str) -> InlineKeyboardMarkup:
    return _keyboard(
        (("📋 Salin Teks Data", f"{COPY_PREFIX}{token}"),),
        (("🖼️ Unduh JPEG Asli (HD)", f"{HD_PREFIX}{token}"),),
        (("🏠 Menu Utama", HOME),),
    )


def copy_text_kb() -> InlineKeyboardMarkup:
    return _keyboard((("🗑️ Tutup", CLOSE),))


def duplicate_kb(token: str) -> InlineKeyboardMarkup:
    return _keyboard(
        (("✅ Lanjut Konversi", f"{DUP_GO_PREFIX}{token}"),),
        (("❌ Batal", f"{DUP_NO_PREFIX}{token}"),),
    )


def verify_intro_kb() -> InlineKeyboardMarkup:
    return _keyboard(
        (("📄 Kirim PDF untuk Dicek", VERIFY_START),),
        (("🔙 Kembali", HOME),),
    )


def verify_report_kb(token: str, oss_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Salin Laporan", callback_data=f"{VERIFY_COPY_PREFIX}{token}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📄 Konversi PDF Ini ke JPEG",
                    callback_data=f"{VERIFY_GO_PREFIX}{token}",
                )
            ],
            [InlineKeyboardButton(text="🌐 Cek Resmi di OSS", url=oss_url)],
            [InlineKeyboardButton(text="🏠 Menu Utama", callback_data=HOME)],
        ]
    )


def gate_report_kb(token: str, oss_url: str, can_force: bool) -> InlineKeyboardMarkup:
    """Tombol untuk PDF yang ditahan/ditolak cek keaslian otomatis."""
    rows: list[tuple[tuple[str, str], ...]] = [
        (("📋 Salin Laporan", f"{VERIFY_COPY_PREFIX}{token}"),),
    ]
    if can_force:
        rows.append((("📄 Tetap Konversi ke JPEG", f"{VERIFY_GO_PREFIX}{token}"),))
    rows.append((("🌐 Cek Resmi di OSS", oss_url),))
    rows.append((("🏠 Menu Utama", HOME),))
    return _keyboard(*rows)


def photo_result_kb(token: str) -> InlineKeyboardMarkup:
    return _keyboard(
        (("📋 Salin Teks Data", f"{COPY_PREFIX}{token}"),),
        (("🔎 Cek Keaslian Hasil OCR", f"{ARTIFACT_VERIFY_PREFIX}{token}"),),
        (("🏠 Menu Utama", HOME),),
    )


def photo_report_kb(token: str, oss_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Salin Laporan", callback_data=f"{VERIFY_COPY_PREFIX}{token}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📄 Kirim PDF Asli (Cek Data)", callback_data=VERIFY_START
                )
            ],
            [InlineKeyboardButton(text="🌐 Cek Resmi di OSS", url=oss_url)],
            [InlineKeyboardButton(text="🏠 Menu Utama", callback_data=HOME)],
        ]
    )


def home_only_kb() -> InlineKeyboardMarkup:
    return _keyboard((("🏠 Menu Utama", HOME),))
