"""Uji helper bot: keyboard, rate-limit, status, pembersihan temp."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

try:
    import aiogram  # noqa: F401

    import bot
    import config

    HAVE_BOT = True
except ImportError:  # pragma: no cover
    HAVE_BOT = False


@unittest.skipUnless(HAVE_BOT, "aiogram tidak terpasang")
class KeyboardTest(unittest.TestCase):
    def _labels(self, markup) -> list[str]:
        return [button.text for row in markup.inline_keyboard for button in row]

    def _callbacks(self, markup) -> list[str]:
        return [button.callback_data for row in markup.inline_keyboard for button in row]

    def test_main_menu(self):
        markup = bot.kb.main_menu_kb()
        self.assertEqual(
            self._labels(markup),
            [
                "📄 Mulai Convert PDF NIB",
                "🔎 Cek Keaslian NIB",
                "📖 Cara Penggunaan",
                "📊 Status Server",
            ],
        )
        self.assertEqual(
            self._callbacks(markup),
            ["menu:convert", "menu:verify", "menu:guide", "menu:status"],
        )

    def test_status_buttons(self):
        markup = bot.kb.status_kb()
        self.assertEqual(self._labels(markup), ["🔄 Refresh", "🔙 Kembali"])

    def test_result_buttons(self):
        markup = bot.kb.result_kb("abc123")
        self.assertEqual(
            self._labels(markup),
            ["📋 Salin Teks Data", "🖼️ Unduh JPEG Asli (HD)", "🏠 Menu Utama"],
        )
        self.assertEqual(
            self._callbacks(markup), ["copy:abc123", "hd:abc123", "menu:home"]
        )

    def test_copy_and_home_buttons(self):
        self.assertEqual(self._labels(bot.kb.copy_text_kb()), ["🗑️ Tutup"])
        self.assertEqual(self._labels(bot.kb.home_only_kb()), ["🏠 Menu Utama"])


@unittest.skipUnless(HAVE_BOT, "aiogram tidak terpasang")
class HelperTest(unittest.TestCase):
    def test_looks_like_pdf(self):
        self.assertTrue(bot.looks_like_pdf("NIB.pdf", None))
        self.assertTrue(bot.looks_like_pdf("nib.PDF", "application/octet-stream"))
        self.assertTrue(bot.looks_like_pdf("file.bin", "application/pdf"))
        self.assertFalse(bot.looks_like_pdf("foto.jpg", "image/jpeg"))
        self.assertFalse(bot.looks_like_pdf(None, None))

    def test_format_duration(self):
        self.assertEqual(bot.format_duration(5), "5s")
        self.assertEqual(bot.format_duration(65), "1m 5s")
        self.assertEqual(bot.format_duration(3725), "1j 2m")
        self.assertEqual(bot.format_duration(90000), "1h 1j 0m")

    def test_status_text(self):
        text = bot.build_status_text()
        for fragment in ("Antrean aktif", "RAM proses", "Mesin render", "Status"):
            self.assertIn(fragment, text)

    def test_rate_limit_per_user(self):
        bot.RATE.clear()
        user = 99001
        for _ in range(config.PER_USER_FILES_PER_WINDOW):
            self.assertTrue(bot.rate_limit_ok(user))
        self.assertFalse(bot.rate_limit_ok(user))
        # user lain tidak terpengaruh
        self.assertTrue(bot.rate_limit_ok(99002))

    def test_rate_limit_window_expires(self):
        bot.RATE.clear()
        user = 99003
        for _ in range(config.PER_USER_FILES_PER_WINDOW):
            bot.rate_limit_ok(user)
        self.assertFalse(bot.rate_limit_ok(user))
        bot.RATE[user].extend([time.monotonic() - 3600] * 0)
        bot.RATE[user].clear()
        self.assertTrue(bot.rate_limit_ok(user))

    def test_cleanup_removes_old_files(self):
        old = config.TEMP_DIR / f"uji-lama-{os.getpid()}.jpg"
        old.write_bytes(b"x" * 10)
        os.utime(old, (time.time() - config.TEMP_TTL_SECONDS - 60,) * 2)
        removed, freed = bot.cleanup_temp()
        self.assertFalse(old.exists())
        self.assertGreaterEqual(removed, 1)
        self.assertGreaterEqual(freed, 10)

    def test_cleanup_keeps_fresh_files(self):
        fresh = config.TEMP_DIR / f"uji-baru-{os.getpid()}.jpg"
        fresh.write_bytes(b"y" * 5)
        bot.cleanup_temp()
        self.assertTrue(fresh.exists())
        fresh.unlink()

    def test_cleanup_purges_expired_artifacts(self):
        bot.ARTIFACTS.clear()
        path = config.TEMP_DIR / f"uji-artefak-{os.getpid()}.jpg"
        path.write_bytes(b"z")
        bot.ARTIFACTS["uji"] = bot.Artifact(
            path=path,
            data_text="x",
            nib="1",
            created=time.time() - config.TEMP_TTL_SECONDS - 1,
            user_id=1,
        )
        bot.cleanup_temp()
        self.assertNotIn("uji", bot.ARTIFACTS)
        path.unlink(missing_ok=True)


@unittest.skipUnless(HAVE_BOT, "aiogram tidak terpasang")
class PhotoCaptionTest(unittest.TestCase):
    def _report(self, count: int):
        from services.authenticity import INFO, Check
        from services.image_forensics import VERDICT_CLEAN, ImageReport

        return ImageReport(
            score=100,
            verdict=VERDICT_CLEAN,
            checks=[Check(INFO, "catatan " + "x" * 120) for _ in range(count)],
            width=1240,
            height=1754,
            fmt="JPEG",
        )

    def test_short_report_becomes_full_caption(self):
        caption = bot.build_photo_caption(self._report(3))
        self.assertIn("Hasil Cek Foto NIB", caption)
        self.assertIn("100/100", caption)
        self.assertIn("oss.go.id", caption)

    def test_long_report_caption_is_capped(self):
        caption = bot.build_photo_caption(self._report(40))
        self.assertLessEqual(len(caption), bot.CAPTION_LIMIT)
        self.assertIn("Hasil Cek Foto NIB", caption)

    def test_photo_report_keyboard_offers_pdf_button(self):
        markup = bot.kb.photo_report_kb("tok", config.OSS_CHECK_URL)
        callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
        self.assertIn("verify:start", callbacks)


class MemoryFallbackTest(unittest.TestCase):
    """Status RAM harus tetap jalan tanpa psutil (kasus Termux/Android)."""

    def test_read_rss_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "status"
            status.write_text(
                "Name:\tpython\nVmPeak:\t  90000 kB\nVmRSS:\t  12345 kB\nThreads:\t4\n"
            )
            self.assertEqual(bot.read_rss_bytes(str(status)), 12345 * 1024)

    def test_read_rss_bytes_missing_file(self):
        self.assertIsNone(bot.read_rss_bytes("/proc/tidak-ada-file-ini"))

    def test_read_meminfo(self):
        with tempfile.TemporaryDirectory() as tmp:
            meminfo = Path(tmp) / "meminfo"
            meminfo.write_text(
                "MemTotal:        2000000 kB\n"
                "MemFree:          200000 kB\n"
                "MemAvailable:     500000 kB\n"
            )
            total, available = bot.read_meminfo(str(meminfo))
            self.assertEqual(total, 2000000 * 1024)
            self.assertEqual(available, 500000 * 1024)

    def test_read_meminfo_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            meminfo = Path(tmp) / "meminfo"
            meminfo.write_text("bukan format")
            self.assertIsNone(bot.read_meminfo(str(meminfo)))

    def test_memory_stats_without_psutil(self):
        original = bot.psutil
        bot.psutil = None
        try:
            stats = bot.memory_stats()
            self.assertIn("rss", stats)
            self.assertIsNotNone(stats["rss"])
            self.assertGreater(stats["rss"], 0)
            text = bot.build_status_text()
            self.assertIn("RAM proses", text)
        finally:
            bot.psutil = original


if __name__ == "__main__":
    unittest.main()
