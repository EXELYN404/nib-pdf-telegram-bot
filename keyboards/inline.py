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


def home_only_kb() -> InlineKeyboardMarkup:
    return _keyboard((("🏠 Menu Utama", HOME),))
