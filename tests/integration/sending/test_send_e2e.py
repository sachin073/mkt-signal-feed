"""End-to-end test: poll, then send twice against a local fake Bot API server.

Uses PDF and image posts to prove the full path:
CLI -> poll saves media posts -> digest builds text -> sendMessage posts the
digest -> sent items are saved -> second send sends nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from signalfeed.persistence.store import Store


def build_updates() -> list[dict[str, Any]]:
    return [
        {
            "update_id": 1,
            "channel_post": {
                "message_id": 10,
                "date": 1797670800,
                "chat": {"id": -1001, "username": "alpha_stocks"},
                "caption": "Q4 results beat estimates",
                "document": {
                    "file_id": "doc-1",
                    "file_name": "results.pdf",
                    "mime_type": "application/pdf",
                },
            },
        },
        {
            "update_id": 2,
            "channel_post": {
                "message_id": 11,
                "date": 1797670860,
                "chat": {"id": -1001, "username": "alpha_stocks"},
                "text": "RELIANCE Q4 results beat estimates",
            },
        },
        {
            "update_id": 3,
            "channel_post": {
                "message_id": 12,
                "date": 1797670920,
                "chat": {"id": -1002, "username": "beta_markets"},
                "caption": "NIFTY hits new high",
                "photo": [
                    {"file_id": "small", "width": 90, "height": 90},
                    {"file_id": "large", "width": 1280, "height": 1280},
                ],
            },
        },
    ]


class FakeTelegramServer:
    """Minimal fake of the official Bot API getUpdates and sendMessage."""

    def __init__(self, updates: list[dict[str, Any]], token: str) -> None:
        self.updates = updates
        self.token = token
        self.requests: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw_body or b"{}")
                if self.path == f"/bot{outer.token}/getUpdates":
                    outer.requests.append(body)
                    offset = body.get("offset") or 0
                    result = [u for u in outer.updates if u["update_id"] >= offset]
                    self._send(200, {"ok": True, "result": result})
                elif self.path == f"/bot{outer.token}/sendMessage":
                    outer.messages.append(body)
                    self._send(
                        200,
                        {
                            "ok": True,
                            "result": {
                                "message_id": len(outer.messages),
                                "text": body.get("text", ""),
                            },
                        },
                    )
                else:
                    self._send(
                        401,
                        {
                            "ok": False,
                            "error_code": 401,
                            "description": "Unauthorized",
                        },
                    )

            def _send(self, status: int, payload: dict[str, Any]) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.api_base = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True
        )

    def __enter__(self) -> FakeTelegramServer:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class SendEndToEndTest(unittest.TestCase):
    TOKEN = "123456:test-token"

    def test_send_posts_pdf_and_image_digest_once(self) -> None:
        project_root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as tmp, FakeTelegramServer(
            build_updates(), self.TOKEN
        ) as server:
            tmp_path = Path(tmp)
            config_path = tmp_path / "config.toml"
            data_dir = tmp_path / "store"
            config_path.write_text(
                "[telegram]\n"
                f'api_base = "{server.api_base}"\n\n'
                "[storage]\n"
                f'data_dir = "{data_dir.as_posix()}"\n\n'
                "[digest]\n"
                'target_chat = "@digest_target"\n'
                "max_items = 10\n"
                "window_hours = 876000\n",
                encoding="utf-8",
            )
            (tmp_path / ".env").write_text(
                f"TELEGRAM_BOT_TOKEN={self.TOKEN}\n", encoding="utf-8"
            )
            env = os.environ.copy()
            env.pop("TELEGRAM_BOT_TOKEN", None)
            env["NO_PROXY"] = "127.0.0.1,localhost"
            env["no_proxy"] = "127.0.0.1,localhost"

            def run(command: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "signalfeed",
                        "--config",
                        str(config_path),
                        command,
                    ],
                    cwd=project_root,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )

            polled = run("poll")
            self.assertEqual(polled.returncode, 0, polled.stderr)
            self.assertIn("fetched 3, saved 3 new", polled.stdout)

            first = run("send")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("send done: sent 3 items in 1 message(s)", first.stdout)
            self.assertEqual(len(server.messages), 2)
            sent = server.messages[0]
            self.assertEqual(sent["chat_id"], "@digest_target")
            self.assertIn("[PDF] results.pdf", sent["text"])
            self.assertIn("Q4 results beat estimates", sent["text"])
            self.assertIn("https://t.me/alpha_stocks/10", sent["text"])
            self.assertIn("[image]", sent["text"])
            self.assertIn("https://t.me/beta_markets/12", sent["text"])
            self.assertIn("3 items from 2 channels", sent["text"])
            reply = server.messages[1]
            self.assertEqual(reply["chat_id"], "@digest_target")
            self.assertIn("processed 3 item(s)", reply["text"])
            self.assertIn("OCR: not processed", reply["text"])

            second = run("send")
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("send done: nothing new", second.stdout)
            self.assertEqual(len(server.messages), 2)

            with Store(data_dir) as store:
                self.assertEqual(store.count_digests(), 1)
                self.assertEqual(len(store.list_sent_keys()), 3)
                posts = store.list_raw_posts()
                pdf = next(p for p in posts if p.message_id == 10)
                self.assertEqual(pdf.media_kind, "document")
                self.assertEqual(pdf.file_name, "results.pdf")
                photo = next(p for p in posts if p.message_id == 12)
                self.assertEqual(photo.media_kind, "photo")
                self.assertEqual(photo.file_id, "large")


if __name__ == "__main__":
    unittest.main()
