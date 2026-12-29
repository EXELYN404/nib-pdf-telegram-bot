"""Uji alur bot end-to-end memakai server Bot API tiruan (tanpa Telegram).

Semua request HTTP yang biasanya menuju api.telegram.org dialihkan ke server
lokal, sehingga handler, keyboard, caption, dan tombol dapat diuji nyata.
"""

from __future__ import annotations

import email
import email.policy
import json
import tempfile
import time
import unittest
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


def make_pdf_bytes(pages: int = 1) -> bytes:
    document = fitz.open()
    lines = [
        "NOMOR INDUK BERUSAHA (NIB) : 1234567890123",
        "Nama Pelaku Usaha : PT BOT UJI",
        "Alamat Kantor : Jl. Bot No. 1, Jakarta Pusat 10110",
        "No. Telepon : 021-1112223",
        "Email : bot@uji.co.id",
    ]
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 18
    data = document.tobytes()
    document.close()
    return data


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

    async def asyncTearDown(self) -> None:
        await self.bot.session.close()
        self.server.shutdown()
        self.server.server_close()
        self.bot_module.ARTIFACTS.clear()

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

    def user_message(self, message_id: int, text: str | None = None, document: dict | None = None) -> dict:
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
        return payload

    async def test_full_flow(self) -> None:
        # 1. /start -> menu utama dengan tiga tombol
        await self.feed(self.message_update(self.user_message(1, text="/start")))
        start = self.fake.last("sendMessage")
        self.assertIsNotNone(start)
        markup = json.loads(start["reply_markup"])
        labels = [button["text"] for row in markup["inline_keyboard"] for button in row]
        self.assertEqual(
            labels,
            ["📄 Mulai Convert PDF NIB", "📖 Cara Penggunaan", "📊 Status Server"],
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
        self.assertEqual(
            photo["caption"],
            "Nama Perusahaan | PT BOT UJI\n"
            "Alamat Kantor | Jl. Bot No. 1, Jakarta Pusat 10110\n"
            "Nomor Telepon | 021-1112223\n"
            "Email | bot@uji.co.id\n"
            "NOMOR INDUK BERUSAHA (NIB) 1234567890123",
        )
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
                        "file_name": "foto.jpg",
                        "mime_type": "image/jpeg",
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
        self.assertEqual(
            photos[0]["caption"].splitlines()[-1],
            "NOMOR INDUK BERUSAHA (NIB) 1234567890123",
        )
        note = self.fake.last("sendMessage")
        self.assertIn("Hanya halaman 1 dari 3", note["text"])

    async def test_expired_token_callback(self) -> None:
        await self.feed(self.callback_update("copy:tidakada"))
        expired = self.fake.last("sendMessage")
        self.assertIn("kedaluwarsa", expired["text"])


if __name__ == "__main__":
    unittest.main()
