"""Uji alur bot end-to-end memakai server Bot API tiruan (tanpa Telegram).

Semua request HTTP yang biasanya menuju api.telegram.org dialihkan ke server
lokal, sehingga handler, keyboard, caption, dan tombol dapat diuji nyata.
"""

from __future__ import annotations

import email
import email.policy
import io
import json
import tempfile
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs
from threading import Thread

try:
    import aiogram  # noqa: F401
    from aiogram import Bot, Dispatcher
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer
    from aiogram.types import Update

    HAVE_AIOGRAM = True
except ImportError:  # pragma: no cover
    HAVE_AIOGRAM = False

try:
    import pymupdf as fitz

    HAVE_FITZ = True
except ImportError:  # pragma: no cover
    try:
        import fitz  # type: ignore

        HAVE_FITZ = True
    except ImportError:
        HAVE_FITZ = False

CHAT_ID = 424242
USER_ID = 777001
TOKEN = "123456:TEST-TOKEN"

BOT_INFO = {
    "id": 123456,
    "is_bot": True,
    "first_name": "NIB Bot",
    "username": "nib_test_bot",
    "can_join_groups": True,
    "can_read_all_group_messages": False,
    "supports_inline_queries": False,
}


OSS_LINES = [
    "NOMOR INDUK BERUSAHA (NIB) 8120013201792",
    "Berdasarkan Undang-Undang Nomor 11 Tahun 2020 tentang Cipta Kerja",
    "Badan Koordinasi Penanaman Modal",
    "Nama Perusahaan : PT UJI KEASLIAN NIB",
    "Alamat Kantor : Jl. Uji No. 9, Kel. Sukamaju, Kota Depok, Jawa Barat 16415",
    "Nomor Telepon : 021-8765432",
    "Email : uji@keaslian.co.id",
    "Kode dan Nama KBLI : 46510",
    "Status Penanaman Modal : PMDN",
    "Skala Usaha : Menengah",
    "Diterbitkan di Jakarta pada tanggal 12 Januari 2024",
    "NIB ini berlaku di seluruh wilayah Republik Indonesia",
    "NOMOR INDUK BERUSAHA (NIB) 8120013201792",
]


NIB_LINES = [
    "NOMOR INDUK BERUSAHA (NIB) 1234567890123",
    "Berdasarkan Undang-Undang Nomor 11 Tahun 2020 tentang Cipta Kerja",
    "Badan Koordinasi Penanaman Modal",
    "Nama Perusahaan : PT BOT UJI",
    "Alamat Kantor : Jl. Bot No. 1, Jakarta Pusat 10110",
    "Nomor Telepon : 021-1112223",
    "Email : bot@uji.co.id",
    "Kode dan Nama KBLI : 46510",
    "Status Penanaman Modal : PMDN",
    "Diterbitkan di Jakarta pada tanggal 12 Januari 2024",
    "NIB ini berlaku di seluruh wilayah Republik Indonesia",
]

# Tanpa penanda dokumen OSS: lolos format NIB tapi gagal cek keaslian.
FAKE_LINES = [
    "NOMOR INDUK BERUSAHA (NIB) : 1234567890123",
    "Nama Pelaku Usaha : PT BOT UJI",
    "Alamat Kantor : Jl. Bot No. 1, Jakarta Pusat 10110",
    "No. Telepon : 021-1112223",
    "Email : bot@uji.co.id",
]

# Penanda OSS kurang + kontak tidak wajar: skor 74 -> ditahan, boleh konversi paksa.
REVIEW_LINES = [
    "Sertifikat Standar",
    "NOMOR INDUK BERUSAHA (NIB) 9912345678901",
    "Pemerintah Republik Indonesia",
    "Nama Perusahaan : CV UJI MANUAL",
    "Alamat Kantor : Jl. Ragu No. 2, Kota Bandung",
    "Nomor Telepon : 12",
]

CAPTION_DATA = (
    "Nama Perusahaan | PT BOT UJI\n"
    "Alamat Kantor | Jl. Bot No. 1, Jakarta Pusat 10110\n"
    "Nomor Telepon | 021-1112223\n"
    "Email | bot@uji.co.id\n"
    "NOMOR INDUK BERUSAHA (NIB) 1234567890123"
)


def make_pdf_bytes(pages: int = 1, lines: list[str] | None = None) -> bytes:
    document = fitz.open()
    lines = lines or NIB_LINES
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 18
    data = document.tobytes()
    document.close()
    return data


def make_image_bytes(width: int = 1240, height: int = 1754) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    y = 80
    for _ in range(28):
        draw.rectangle([90, y, 700, y + 14], fill=(20, 20, 25))
        y += 48
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def message_json(message_id: int, text: str | None = None, photo: bool = False) -> dict:
    payload = {
        "message_id": message_id,
        "date": int(time.time()),
        "chat": {"id": CHAT_ID, "type": "private"},
        "from": BOT_INFO,
    }
    if text is not None:
        payload["text"] = text
    if photo:
        payload["photo"] = [
            {
                "file_id": "photo-file",
                "file_unique_id": "photo-unique",
                "width": 2480,
                "height": 3508,
                "file_size": 1024,
            }
        ]
    return payload


def parse_fields(content_type: str, body: bytes) -> dict:
    content_type = content_type or ""
    if "multipart/form-data" in content_type:
        raw = (
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + body
        )
        parsed = email.parser.BytesParser(policy=email.policy.default).parsebytes(raw)
        fields: dict[str, str] = {}
        for part in parsed.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            payload = part.get_payload(decode=True) or b""
            fields[name] = payload.decode("utf-8", "replace")
        return fields
    if "x-www-form-urlencoded" in content_type:
        values = parse_qs(body.decode("utf-8"), keep_blank_values=True)
        return {key: items[-1] for key, items in values.items()}
    if not body:
        return {}
    return json.loads(body.decode("utf-8"))


class FakeTelegram:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.pdf_bytes = b""
        self.deleted: list[int] = []

    def last(self, method: str) -> dict | None:
        for name, fields in reversed(self.requests):
            if name == method:
                return fields
        return None

    def calls(self, method: str) -> list[dict]:
        return [fields for name, fields in self.requests if name == method]

    def respond(self, method: str, fields: dict) -> dict:
        if method == "getMe":
            return {"ok": True, "result": BOT_INFO}
        if method in {"setMyCommands", "deleteWebhook", "sendChatAction", "deleteMessage"}:
            if method == "deleteMessage":
                self.deleted.append(int(fields.get("message_id", 0)))
            return {"ok": True, "result": True}
        if method == "getFile":
            return {
                "ok": True,
                "result": {
                    "file_id": "doc-file",
                    "file_unique_id": "doc-unique",
                    "file_size": len(self.pdf_bytes),
                    "file_path": "documents/nib.pdf",
                },
            }
        if method == "sendMessage":
            return {"ok": True, "result": message_json(1000, text=fields.get("text", ""))}
        if method == "sendPhoto":
            return {"ok": True, "result": message_json(1001, photo=True)}
        if method == "sendDocument":
            return {
                "ok": True,
                "result": {
                    "message_id": 1002,
                    "date": int(time.time()),
                    "chat": {"id": CHAT_ID, "type": "private"},
                    "document": {
                        "file_id": "doc-sent",
                        "file_unique_id": "doc-sent-u",
                        "file_name": "page-1.jpg",
                        "mime_type": "image/jpeg",
                        "file_size": 2048,
                    },
                },
            }
        if method == "editMessageText":
            if int(fields.get("message_id", 0)) == 1001:
                return {
                    "ok": False,
                    "error_code": 400,
                    "description": "Bad Request: message can't be edited",
                }
            return {"ok": True, "result": message_json(1001, text=fields.get("text", ""))}
        if method == "answerCallbackQuery":
            return {"ok": True, "result": True}
        return {"ok": True, "result": True}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "_Server"

    def log_message(self, *args):  # noqa: D401 - senyap saat uji
        pass

    def _send(self, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            data = b""
            while True:
                line = self.rfile.readline().strip()
                if not line:
                    break
                size = int(line.split(b";")[0], 16)
                if size == 0:
                    self.rfile.readline()
                    break
                data += self.rfile.read(size)
                self.rfile.read(2)
            return data
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length)

    def do_POST(self) -> None:  # noqa: N802
        body = self._read_body()
        method = self.path.rstrip("/").rsplit("/", 1)[-1]
        fields = parse_fields(self.headers.get("Content-Type", ""), body)
        self.server.fake.requests.append((method, fields))
        self._send(self.server.fake.respond(method, fields))

    def do_GET(self) -> None:  # noqa: N802
        data = self.server.fake.pdf_bytes
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, fake: FakeTelegram) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.fake = fake


@unittest.skipUnless(HAVE_AIOGRAM, "aiogram tidak terpasang")
@unittest.skipUnless(HAVE_FITZ, "PyMuPDF tidak terpasang untuk membuat PDF uji")
class BotFlowTest(unittest.IsolatedAsyncioTestCase):
    dispatcher = None  # satu Dispatcher untuk seluruh kelas (router hanya sekali dipasang)

    async def asyncSetUp(self) -> None:
        self.fake = FakeTelegram()
        self.fake.pdf_bytes = make_pdf_bytes()
        self.server = _Server(self.fake)
        Thread(target=self.server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{self.server.server_address[1]}"

        import bot as bot_module

        self.bot_module = bot_module
        session = AiohttpSession(api=TelegramAPIServer.from_base(base))
        self.bot = Bot(token=TOKEN, session=session)
        if self.__class__.dispatcher is None:
            dispatcher = Dispatcher()
            dispatcher.include_router(bot_module.router)
            self.__class__.dispatcher = dispatcher
        self.dispatcher = self.__class__.dispatcher
        bot_module.ARTIFACTS.clear()
        bot_module.PENDING.clear()
        bot_module.DUPLICATES.clear()
        bot_module.RATE.clear()
        bot_module.USER_PENDING.clear()
        bot_module.VMODE.clear()
        bot_module.VJOBS.clear()
        bot_module.NAME_HISTORY.clear()
        bot_module.BATCHES.clear()
        for task in bot_module.BATCH_TASKS.values():
            task.cancel()
        bot_module.BATCH_TASKS.clear()
        bot_module.STATS.rejected = 0

    async def asyncTearDown(self) -> None:
        await self.bot.session.close()
        self.server.shutdown()
        self.server.server_close()
        self.bot_module.ARTIFACTS.clear()
        self.bot_module.PENDING.clear()
        self.bot_module.DUPLICATES.clear()
        self.bot_module.RATE.clear()
        self.bot_module.USER_PENDING.clear()
        self.bot_module.BATCHES.clear()
        for task in self.bot_module.BATCH_TASKS.values():
            task.cancel()
        self.bot_module.BATCH_TASKS.clear()

    async def feed(self, payload: dict) -> None:
        await self.dispatcher.feed_update(self.bot, Update.model_validate(payload))

    def message_update(self, message: dict, update_id: int = 1) -> dict:
        return {"update_id": update_id, "message": message}

    def callback_update(self, data: str, message_id: int = 1001, text: str | None = "menu") -> dict:
        return {
            "update_id": 2,
            "callback_query": {
                "id": "cb-1",
                "from": {
                    "id": USER_ID,
                    "is_bot": False,
                    "first_name": "Tester",
                    "language_code": "id",
                },
                "chat_instance": "instance",
                "data": data,
                "message": message_json(message_id, text=text),
            },
        }

    def user_message(
        self,
        message_id: int,
        text: str | None = None,
        document: dict | None = None,
        media_group_id: str | None = None,
    ) -> dict:
        payload = {
            "message_id": message_id,
            "date": int(time.time()),
            "chat": {"id": CHAT_ID, "type": "private"},
            "from": {
                "id": USER_ID,
                "is_bot": False,
                "first_name": "Tester",
                "language_code": "id",
            },
        }
        if text is not None:
            payload["text"] = text
        if document is not None:
            payload["document"] = document
        if media_group_id is not None:
            payload["media_group_id"] = media_group_id
        return payload

    async def test_full_flow(self) -> None:
        # 1. /start -> menu utama dengan empat tombol
        await self.feed(self.message_update(self.user_message(1, text="/start")))
        start = self.fake.last("sendMessage")
        self.assertIsNotNone(start)
        markup = json.loads(start["reply_markup"])
        labels = [button["text"] for row in markup["inline_keyboard"] for button in row]
        self.assertEqual(
            labels,
            [
                "📄 Mulai Convert PDF NIB",
                "🔎 Cek Keaslian NIB",
                "📖 Cara Penggunaan",
                "📊 Status Server",
            ],
        )

        # 2. Tombol menu -> edit pesan, bukan kirim baru
        before = len(self.fake.calls("sendMessage"))
        await self.feed(self.callback_update("menu:convert", message_id=2, text="menu"))
        edit = self.fake.last("editMessageText")
        self.assertIn("sekaligus (batch)", edit["text"])
        self.assertEqual(len(self.fake.calls("sendMessage")), before)

        # 3. Status server menampilkan antrean dan RAM
        await self.feed(self.callback_update("menu:status", message_id=2, text="menu"))
        status = self.fake.last("editMessageText")
        self.assertIn("Antrean aktif", status["text"])
        self.assertIn("RAM proses", status["text"])

        # 4. Kirim PDF -> foto + caption + tiga tombol hasil
        document = {
            "file_id": "doc-file",
            "file_unique_id": "doc-unique",
            "file_name": "nib.pdf",
            "mime_type": "application/pdf",
            "file_size": len(self.fake.pdf_bytes),
        }
        await self.feed(self.message_update(self.user_message(3, document=document)))
        photo = self.fake.last("sendPhoto")
        self.assertIsNotNone(photo, "sendPhoto tidak terkirim")
        self.assertTrue(photo["caption"].startswith(CAPTION_DATA), photo["caption"])
        self.assertIn("✅ Keaslian: resmi (skor 100/100)", photo["caption"])
        result_markup = json.loads(photo["reply_markup"])
        callbacks = [
            button["callback_data"]
            for row in result_markup["inline_keyboard"]
            for button in row
        ]
        self.assertEqual(len(callbacks), 3)
        self.assertTrue(callbacks[0].startswith("copy:"))
        self.assertTrue(callbacks[1].startswith("hd:"))
        self.assertEqual(callbacks[2], "menu:home")
        self.assertIn(1000, self.fake.deleted)  # status "memproses" dihapus

        token = callbacks[0].split(":", 1)[1]
        self.assertIn(token, self.bot_module.ARTIFACTS)

        # 5. Tombol salin teks data
        await self.feed(self.callback_update(f"copy:{token}"))
        copy_message = self.fake.last("sendMessage")
        self.assertIn("NIB: 1234567890123", copy_message["text"])
        copy_markup = json.loads(copy_message["reply_markup"])
        self.assertEqual(copy_markup["inline_keyboard"][0][0]["text"], "🗑️ Tutup")

        # 6. Tombol unduh JPEG HD -> sendDocument
        await self.feed(self.callback_update(f"hd:{token}"))
        document_send = self.fake.last("sendDocument")
        self.assertIsNotNone(document_send)
        self.assertIn("JPEG 300 DPI", document_send["caption"])
        self.assertIn("1234567890123", document_send["caption"])

        # 7. Menu utama dari pesan foto -> edit gagal, bot hapus + kirim menu baru
        await self.feed(self.callback_update("menu:home", message_id=1001))
        self.assertIn(1001, self.fake.deleted)
        home = self.fake.last("sendMessage")
        self.assertIn("Menu Utama", home["text"])

        # 8. File bukan PDF -> peringatan ramah
        await self.feed(
            self.message_update(
                self.user_message(
                    4,
                    document={
                        "file_id": "x",
                        "file_unique_id": "y",
                        "file_name": "dokumen.docx",
                        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "file_size": 10,
                    },
                )
            )
        )
        warn = self.fake.last("sendMessage")
        self.assertIn("bukan PDF", warn["text"])
        self.assertIn("Menu Utama", json.loads(warn["reply_markup"])["inline_keyboard"][0][0]["text"])

    async def test_multipage_pdf_sends_first_page_only(self) -> None:
        self.fake.pdf_bytes = make_pdf_bytes(pages=3)
        document = {
            "file_id": "doc-file",
            "file_unique_id": "doc-unique",
            "file_name": "nib-3-halaman.pdf",
            "mime_type": "application/pdf",
            "file_size": len(self.fake.pdf_bytes),
        }
        await self.feed(self.message_update(self.user_message(7, document=document)))

        photos = self.fake.calls("sendPhoto")
        self.assertEqual(len(photos), 1, "hanya halaman 1 yang boleh dikirim")
        caption = photos[0]["caption"]
        self.assertIn("Nama Perusahaan | PT BOT UJI", caption)
        self.assertIn("NOMOR INDUK BERUSAHA (NIB) 1234567890123", caption)
        self.assertIn("✅ Keaslian: resmi (skor 100/100)", caption)
        note = self.fake.last("sendMessage")
        self.assertIn("Hanya halaman 1 dari 3", note["text"])

    def pdf_document(self) -> dict:
        return {
            "file_id": "doc-file",
            "file_unique_id": "doc-unique",
            "file_name": "nib.pdf",
            "mime_type": "application/pdf",
            "file_size": len(self.fake.pdf_bytes),
        }

    async def test_duplicate_pdf_asks_confirmation_then_continue(self) -> None:
        await self.feed(self.message_update(self.user_message(10, document=self.pdf_document())))
        self.assertEqual(len(self.fake.calls("sendPhoto")), 1)

        await self.feed(self.message_update(self.user_message(11, document=self.pdf_document())))
        self.assertEqual(len(self.fake.calls("sendPhoto")), 1, "duplikat tidak boleh langsung dikonversi")
        prompts = [
            fields
            for fields in self.fake.calls("sendMessage")
            if "sudah pernah dikonversi" in fields.get("text", "")
        ]
        self.assertEqual(len(prompts), 1)
        self.assertIn("nib.pdf", prompts[0]["text"])
        markup = json.loads(prompts[0]["reply_markup"])
        buttons = [button for row in markup["inline_keyboard"] for button in row]
        self.assertEqual([b["text"] for b in buttons], ["✅ Lanjut Konversi", "❌ Batal"])
        self.assertTrue(buttons[0]["callback_data"].startswith("dup:go:"))
        self.assertTrue(buttons[1]["callback_data"].startswith("dup:no:"))

        token = buttons[0]["callback_data"].removeprefix("dup:go:")
        self.assertIn(token, self.bot_module.PENDING)
        await self.feed(self.callback_update(f"dup:go:{token}", message_id=1000))
        self.assertEqual(len(self.fake.calls("sendPhoto")), 2)
        self.assertEqual(self.bot_module.PENDING, {})
        self.assertIn(1000, self.fake.deleted)

    async def test_duplicate_cancel_stops_conversion(self) -> None:
        await self.feed(self.message_update(self.user_message(12, document=self.pdf_document())))
        await self.feed(self.message_update(self.user_message(13, document=self.pdf_document())))
        prompt = next(
            fields
            for fields in self.fake.calls("sendMessage")
            if "sudah pernah dikonversi" in fields.get("text", "")
        )
        buttons = [
            button
            for row in json.loads(prompt["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        token = buttons[1]["callback_data"].removeprefix("dup:no:")
        photos_before = len(self.fake.calls("sendPhoto"))

        await self.feed(self.callback_update(f"dup:no:{token}", message_id=1000))
        self.assertEqual(len(self.fake.calls("sendPhoto")), photos_before)
        self.assertEqual(self.bot_module.PENDING, {})
        cancelled = self.fake.last("editMessageText")
        self.assertIn("dibatalkan", cancelled["text"])

    async def test_duplicate_pending_prompt_is_reused(self) -> None:
        document = self.pdf_document()
        await self.feed(self.message_update(self.user_message(20, document=document)))
        await self.feed(self.message_update(self.user_message(21, document=document)))
        first = [
            fields
            for fields in self.fake.calls("sendMessage")
            if "sudah pernah dikonversi" in fields.get("text", "")
        ]
        self.assertEqual(len(first), 1)

        await self.feed(self.message_update(self.user_message(22, document=document)))
        prompts = [
            fields
            for fields in self.fake.calls("sendMessage")
            if "sudah pernah dikonversi" in fields.get("text", "")
        ]
        self.assertEqual(len(prompts), 2)
        first_token = json.loads(first[0]["reply_markup"])["inline_keyboard"][0][0][
            "callback_data"
        ]
        second_token = json.loads(prompts[-1]["reply_markup"])["inline_keyboard"][0][0][
            "callback_data"
        ]
        self.assertEqual(first_token, second_token, "tombol lama dan baru harus sama")
        self.assertEqual(len(self.bot_module.PENDING), 1)

    async def test_cleanup_removes_expired_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job"
            job_dir.mkdir()
            job = self.bot_module.PendingJob(
                token="lama",
                user_id=USER_ID,
                chat_id=CHAT_ID,
                job_dir=job_dir,
                pdf_path=job_dir / "nib.pdf",
                file_name="nib.pdf",
                digest="abc",
                created=0.0,
            )
            self.bot_module.PENDING["lama"] = job
            self.bot_module.cleanup_temp()
            self.assertNotIn("lama", self.bot_module.PENDING)
            self.assertFalse(job_dir.exists())

    async def test_verify_mode_reports_and_converts(self) -> None:
        self.fake.pdf_bytes = make_pdf_bytes(lines=OSS_LINES)

        await self.feed(self.callback_update("menu:verify", message_id=60, text="menu"))
        self.assertIn("Cek Keaslian NIB", self.fake.last("editMessageText")["text"])

        await self.feed(self.callback_update("verify:start", message_id=60, text="menu"))
        self.assertIn("Menunggu PDF atau foto NIB", self.fake.last("editMessageText")["text"])
        self.assertIn(USER_ID, self.bot_module.VMODE)

        await self.feed(
            self.message_update(self.user_message(61, document=self.pdf_document()))
        )
        report = next(
            fields
            for fields in self.fake.calls("sendMessage")
            if "Hasil Cek NIB" in fields.get("text", "")
        )
        self.assertIn("Terlihat resmi (dokumen NIB)", report["text"])
        self.assertIn("100/100", report["text"])
        self.assertNotIn(USER_ID, self.bot_module.VMODE, "mode verifikasi sekali pakai")
        self.assertEqual(len(self.fake.calls("sendPhoto")), 0, "verifikasi tanpa render JPEG")

        buttons = [
            button
            for row in json.loads(report["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        oss_button = next(button for button in buttons if button.get("url"))
        self.assertEqual(oss_button["url"], self.bot_module.config.OSS_CHECK_URL)
        go_token = next(
            button["callback_data"]
            for button in buttons
            if button["callback_data"].startswith("verify:go:")
        )

        await self.feed(self.callback_update(go_token, message_id=61, text="laporan"))
        self.assertEqual(len(self.fake.calls("sendPhoto")), 1, "tombol konversi harus kirim JPEG")

    async def test_photo_check_in_verify_mode(self) -> None:
        self.fake.pdf_bytes = make_image_bytes()
        patcher = mock.patch.object(self.bot_module.ocr, "available", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        await self.feed(self.callback_update("verify:start", message_id=70, text="menu"))

        photo_message = self.user_message(71)
        photo_message["photo"] = [
            {
                "file_id": "photo-file",
                "file_unique_id": "photo-unique",
                "width": 1240,
                "height": 1754,
                "file_size": len(self.fake.pdf_bytes),
            }
        ]
        await self.feed(self.message_update(photo_message))

        report = next(
            fields
            for fields in self.fake.calls("sendPhoto")
            if "Hasil Cek Foto NIB" in fields.get("caption", "")
        )
        self.assertIn("Tanpa OCR", report["caption"])
        self.assertLessEqual(len(report["caption"]), 1024)
        self.assertNotIn(USER_ID, self.bot_module.VMODE, "mode verifikasi sekali pakai")

        buttons = [
            button
            for row in json.loads(report["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        self.assertTrue(any(button["callback_data"] == "verify:start" for button in buttons))
        self.assertTrue(any(button.get("url") for button in buttons))

    async def test_photo_convert_uses_same_caption_as_pdf(self) -> None:
        text = "\n".join(OSS_LINES)
        self.fake.pdf_bytes = make_image_bytes()
        for target, value in (
            ("available", lambda: True),
            ("image_to_text", lambda path, *a, **k: text),
        ):
            patcher = mock.patch.object(
                self.bot_module.ocr, target, value if target == "available" else value
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        photo_message = self.user_message(72)
        photo_message["photo"] = [
            {
                "file_id": "photo-file",
                "file_unique_id": "photo-unique",
                "width": 1240,
                "height": 1754,
                "file_size": 1000,
            }
        ]
        await self.feed(self.message_update(photo_message))

        sent = next(f for f in self.fake.calls("sendPhoto") if f.get("caption"))
        expected = self.bot_module.build_caption(
            self.bot_module.parse_nib_text(text),
            soft_limit=self.bot_module.config.CAPTION_SOFT_LIMIT,
            hard_limit=self.bot_module.config.CAPTION_HARD_LIMIT,
        )
        self.assertEqual(sent["caption"], expected)
        self.assertIn("8120013201792", sent["caption"])

        buttons = [
            button
            for row in json.loads(sent["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        self.assertTrue(any((b.get("callback_data") or "").startswith("verify:data:") for b in buttons))

    async def test_photo_convert_without_ocr_explains_install(self) -> None:
        patcher = mock.patch.object(self.bot_module.ocr, "available", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fake.pdf_bytes = make_image_bytes()

        photo_message = self.user_message(75)
        photo_message["photo"] = [
            {
                "file_id": "photo-file",
                "file_unique_id": "photo-unique",
                "width": 1240,
                "height": 1754,
                "file_size": 1000,
            }
        ]
        await self.feed(self.message_update(photo_message))
        reply = self.fake.last("sendMessage")
        self.assertIn("butuh OCR lokal", reply["text"])
        self.assertIn("tesseract", reply["text"])

    async def test_photo_convert_unreadable_text(self) -> None:
        self.fake.pdf_bytes = make_image_bytes()
        patchers = [
            mock.patch.object(self.bot_module.ocr, "available", return_value=True),
            mock.patch.object(
                self.bot_module.ocr, "image_to_text", lambda path, *a, **k: "teks acak"
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        photo_message = self.user_message(76)
        photo_message["photo"] = [
            {
                "file_id": "photo-file",
                "file_unique_id": "photo-unique",
                "width": 1240,
                "height": 1754,
                "file_size": 1000,
            }
        ]
        await self.feed(self.message_update(photo_message))
        reply = self.fake.last("sendMessage")
        self.assertIn("tidak terbaca dari foto", reply["text"])

    async def test_photo_verify_uses_ocr_text(self) -> None:
        text = "\n".join(OSS_LINES)
        self.fake.pdf_bytes = make_image_bytes()
        patchers = [
            mock.patch.object(self.bot_module.ocr, "available", return_value=True),
            mock.patch.object(
                self.bot_module.ocr, "image_to_text", lambda path, *a, **k: text
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        await self.feed(self.callback_update("verify:start", message_id=77, text="menu"))
        photo_message = self.user_message(78)
        photo_message["photo"] = [
            {
                "file_id": "photo-file",
                "file_unique_id": "photo-unique",
                "width": 1240,
                "height": 1754,
                "file_size": 1000,
            }
        ]
        await self.feed(self.message_update(photo_message))

        report = next(
            f for f in self.fake.calls("sendPhoto") if "Hasil Cek Foto NIB" in f.get("caption", "")
        )
        self.assertIn("NIB 13 digit: 8120013201792", report["caption"])
        self.assertIn("OCR lokal", report["caption"])

    async def test_image_document_in_verify_mode_is_checked(self) -> None:
        self.fake.pdf_bytes = make_image_bytes()
        patcher = mock.patch.object(self.bot_module.ocr, "available", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        await self.feed(self.callback_update("verify:start", message_id=73, text="menu"))
        document = {
            "file_id": "img-file",
            "file_unique_id": "img-unique",
            "file_name": "nib.png",
            "mime_type": "image/png",
            "file_size": len(self.fake.pdf_bytes),
        }
        await self.feed(self.message_update(self.user_message(74, document=document)))
        report = next(
            fields
            for fields in self.fake.calls("sendPhoto")
            if "Hasil Cek Foto NIB" in fields.get("caption", "")
        )
        self.assertIn("Tanpa OCR", report["caption"])

    async def test_verify_copy_sends_plain_report(self) -> None:
        self.fake.pdf_bytes = make_pdf_bytes(lines=OSS_LINES)
        await self.feed(self.callback_update("verify:start", message_id=62, text="menu"))
        await self.feed(
            self.message_update(self.user_message(63, document=self.pdf_document()))
        )
        report = next(
            fields
            for fields in self.fake.calls("sendMessage")
            if "Hasil Cek NIB" in fields.get("text", "")
        )
        buttons = [
            button
            for row in json.loads(report["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        copy_token = next(
            button["callback_data"]
            for button in buttons
            if button["callback_data"].startswith("verify:copy:")
        )
        await self.feed(self.callback_update(copy_token, message_id=63, text="laporan"))
        plain = self.fake.last("sendMessage")
        self.assertIn("CEK KEASLIAN DOKUMEN NIB", plain["text"])
        self.assertIn("8120013201792", plain["text"])

    async def test_fake_pdf_is_rejected_before_conversion(self) -> None:
        self.fake.pdf_bytes = make_pdf_bytes(lines=FAKE_LINES)
        await self.feed(self.message_update(self.user_message(20, document=self.pdf_document())))

        self.assertEqual(self.fake.calls("sendPhoto"), [], "PDF gagal cek tidak boleh dirender")
        report = next(
            fields
            for fields in self.fake.calls("sendMessage")
            if "tidak dikonversi" in fields.get("text", "")
        )
        self.assertIn("Tidak seperti dokumen OSS", report["text"])
        self.assertIn("nib.pdf", report["text"])
        buttons = [
            button
            for row in json.loads(report["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        labels = [button["text"] for button in buttons]
        self.assertIn("📋 Salin Laporan", labels)
        self.assertIn("🌐 Cek Resmi di OSS", labels)
        self.assertNotIn("📄 Tetap Konversi ke JPEG", labels)
        self.assertTrue(any(button["callback_data"].startswith("verify:copy:") for button in buttons))
        self.assertEqual(self.bot_module.STATS.rejected, 1)
        self.assertEqual(len(self.bot_module.VJOBS), 1, "laporan tetap bisa disalin")

    async def test_review_pdf_is_held_then_forced(self) -> None:
        self.fake.pdf_bytes = make_pdf_bytes(lines=REVIEW_LINES)
        await self.feed(self.message_update(self.user_message(21, document=self.pdf_document())))

        self.assertEqual(self.fake.calls("sendPhoto"), [], "skor 74 harus ditahan dulu")
        report = next(
            fields
            for fields in self.fake.calls("sendMessage")
            if "ditahan" in fields.get("text", "")
        )
        self.assertIn("74/100", report["text"])
        buttons = [
            button
            for row in json.loads(report["reply_markup"])["inline_keyboard"]
            for button in row
        ]
        force = next(
            button
            for button in buttons
            if button["text"] == "📄 Tetap Konversi ke JPEG"
        )
        self.assertTrue(force["callback_data"].startswith("verify:go:"))

        await self.feed(self.callback_update(force["callback_data"], message_id=1000))
        photos = self.fake.calls("sendPhoto")
        self.assertEqual(len(photos), 1, "tombol paksa harus mengirim JPEG")
        self.assertIn("CV UJI MANUAL", photos[0]["caption"])

    async def test_scan_pdf_without_text_still_converts_with_warning(self) -> None:
        self.fake.pdf_bytes = make_pdf_bytes(lines=[" "])
        await self.feed(self.message_update(self.user_message(22, document=self.pdf_document())))

        photos = self.fake.calls("sendPhoto")
        self.assertEqual(len(photos), 1, "PDF scan tidak boleh diblokir")
        self.assertIn("tidak bisa diverifikasi otomatis", photos[0]["caption"])
        self.assertEqual(self.bot_module.STATS.rejected, 0)

    async def test_batch_summary_reports_converted_and_rejected(self) -> None:
        await self.feed(
            self.message_update(
                self.user_message(23, document=self.pdf_document(), media_group_id="album-1")
            )
        )
        self.fake.pdf_bytes = make_pdf_bytes(lines=FAKE_LINES)
        fake_document = dict(self.pdf_document(), file_unique_id="doc-unique-2")
        await self.feed(
            self.message_update(
                self.user_message(24, document=fake_document, media_group_id="album-1")
            )
        )
        await self.bot_module.flush_batches()

        summary = next(
            fields
            for fields in self.fake.calls("sendMessage")
            if "Ringkasan batch" in fields.get("text", "")
        )
        self.assertIn("2 PDF", summary["text"])
        self.assertIn("✅ Dikonversi: <b>1</b>", summary["text"])
        self.assertIn("🚫 Tidak dikonversi: <b>1</b>", summary["text"])
        self.assertIn("nib.pdf — skor 83", summary["text"])
        self.assertEqual(self.bot_module.BATCHES, {})

    async def test_verify_mode_expires(self) -> None:
        self.bot_module.VMODE[USER_ID] = 0.0
        self.assertFalse(self.bot_module.verify_mode_active(USER_ID))
        self.assertNotIn(USER_ID, self.bot_module.VMODE)

    async def test_duplicate_prompt_expired_token(self) -> None:
        await self.feed(self.callback_update("dup:go:tidakada", message_id=1000))
        answer = self.fake.last("answerCallbackQuery")
        self.assertIn("kedaluwarsa", answer["text"])

    async def test_expired_token_callback(self) -> None:
        await self.feed(self.callback_update("copy:tidakada"))
        expired = self.fake.last("sendMessage")
        self.assertIn("kedaluwarsa", expired["text"])


if __name__ == "__main__":
    unittest.main()
