"""End-to-end test: `run` fetches a new post, processes it, and sends it.

Uses a local fake Bot API server. A text-only channel post arrives on the
first poll. The process worker runs OCR (no media to process), builds the
digest, sends it to target_chat = "source", and updates the dashboard.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from signalfeed.persistence.store import Store

SOURCE_CHANNEL = -1005943641251
POST_TEXT = "RELIANCE Q4 results beat estimates"


def build_updates() -> list[dict[str, Any]]:
    return [
        {
            "update_id": 1,
            "channel_post": {
                "message_id": 10,
                "date": 1797670800,
                "chat": {"id": SOURCE_CHANNEL, "type": "channel"},
                "text": POST_TEXT,
            },
        }
    ]


class FakeTelegramServer:
    """Minimal fake of the official Bot API getUpdates and sendMessage."""

    def __init__(self, updates: list[dict[str, Any]], token: str) -> None:
        self.updates = updates
        self.token = token
        self.messages: list[dict[str, Any]] = []
        self.messages_received = threading.Condition()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw_body or b"{}")
                if self.path == f"/bot{outer.token}/getUpdates":
                    offset = body.get("offset") or 0
                    result = [u for u in outer.updates if u["update_id"] >= offset]
                    self._send(200, {"ok": True, "result": result})
                elif self.path == f"/bot{outer.token}/sendMessage":
                    with outer.messages_received:
                        outer.messages.append(body)
                        outer.messages_received.notify_all()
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

    def wait_for_messages(self, count: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self.messages_received:
            while len(self.messages) < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.messages_received.wait(remaining)
            return True

    def __enter__(self) -> FakeTelegramServer:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class RunEndToEndTest(unittest.TestCase):
    TOKEN = "123456:test-token"

    def test_run_fetches_processes_and_sends_new_post(self) -> None:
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
                "[schedule]\n"
                "poll_interval_seconds = 60\n"
                "digest_interval_minutes = 5\n\n"
                "[storage]\n"
                f'data_dir = "{data_dir.as_posix()}"\n\n'
                "[digest]\n"
                'target_chat = "source"\n'
                "max_items = 10\n"
                "max_messages = 10\n\n"
                "[ignored]\n"
                "enabled = true\n"
                "min_lines = 50\n"
                f'data_dir = "{(tmp_path / "ignored").as_posix()}"\n\n'
                "[ocr]\n"
                "enabled = true\n"
                f'media_dir = "{(tmp_path / "media").as_posix()}"\n\n'
                "[stocks]\n"
                "enabled = false\n"
                f'data_dir = "{(tmp_path / "screener").as_posix()}"\n'
                f'status_log = "{(tmp_path / "batch.log").as_posix()}"\n',
                encoding="utf-8",
            )
            (tmp_path / ".env").write_text(
                f"TELEGRAM_BOT_TOKEN={self.TOKEN}\n", encoding="utf-8"
            )
            env = os.environ.copy()
            env.pop("TELEGRAM_BOT_TOKEN", None)
            env["NO_PROXY"] = "127.0.0.1,localhost"
            env["no_proxy"] = "127.0.0.1,localhost"
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "signalfeed",
                    "--config",
                    str(config_path),
                    "run",
                ],
                cwd=project_root,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                got_messages = server.wait_for_messages(2, timeout=30)
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                try:
                    stdout, stderr = process.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate(timeout=10)
            self.assertTrue(got_messages, f"no send messages; stderr: {stderr}")
            self.assertEqual(process.returncode, 0, stderr)

            digest_message = server.messages[0]
            self.assertEqual(str(digest_message["chat_id"]), str(SOURCE_CHANNEL))
            self.assertIn(POST_TEXT, digest_message["text"])
            self.assertIn(f"https://t.me/c/{abs(SOURCE_CHANNEL)}/10", digest_message["text"])
            reply_message = server.messages[1]
            self.assertIn("processed 1 item(s)", reply_message["text"])

            self.assertIn("new: RELIANCE Q4", stdout)
            self.assertIn("status: sent", stdout)
            self.assertIn("items: 1", stdout)
            self.assertIn("posts: 1", stdout)

            with Store(data_dir) as store:
                self.assertEqual(store.count_raw_posts(), 1)
                self.assertEqual(store.count_digests(), 1)
                self.assertEqual(len(store.list_sent_keys()), 1)


if __name__ == "__main__":
    unittest.main()
