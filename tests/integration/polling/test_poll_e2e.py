"""End-to-end test: run `poll` twice against a local fake Bot API server.

Proves the full ingestion path: CLI -> config -> Bot API client (HTTP) ->
update parsing -> SQLite raw_posts -> update offset saved -> second poll adds 0.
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
    text_with_link = "NIFTY hits new high https://example.com/nifty"
    url = "https://example.com/nifty"
    return [
        {
            "update_id": 1,
            "channel_post": {
                "message_id": 10,
                "date": 1797670800,
                "chat": {"id": -1001, "username": "alpha_stocks"},
                "text": "RELIANCE Q4 results beat estimates",
            },
        },
        {
            "update_id": 2,
            "channel_post": {
                "message_id": 11,
                "date": 1797670860,
                "chat": {"id": -1001, "username": "alpha_stocks"},
                "text": text_with_link,
                "entities": [
                    {
                        "type": "url",
                        "offset": text_with_link.index(url),
                        "length": len(url),
                    }
                ],
            },
        },
        {
            "update_id": 3,
            "channel_post": {
                "message_id": 12,
                "date": 1797670920,
                "chat": {"id": -1002, "username": "beta_markets"},
                "text": "TCS announces buyback",
            },
        },
    ]


class FakeTelegramServer:
    """Minimal fake of the official Bot API getUpdates endpoint."""

    def __init__(self, updates: list[dict[str, Any]], token: str) -> None:
        self.updates = updates
        self.token = token
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw_body or b"{}")
                if self.path != f"/bot{outer.token}/getUpdates":
                    self._send(
                        401,
                        {
                            "ok": False,
                            "error_code": 401,
                            "description": "Unauthorized",
                        },
                    )
                    return
                outer.requests.append(body)
                offset = body.get("offset") or 0
                result = [u for u in outer.updates if u["update_id"] >= offset]
                self._send(200, {"ok": True, "result": result})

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


class PollEndToEndTest(unittest.TestCase):
    TOKEN = "123456:test-token"

    def test_poll_stores_three_posts_once(self) -> None:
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
                f'data_dir = "{data_dir.as_posix()}"\n',
                encoding="utf-8",
            )
            (tmp_path / ".env").write_text(
                f"TELEGRAM_BOT_TOKEN={self.TOKEN}\n", encoding="utf-8"
            )
            env = os.environ.copy()
            env.pop("TELEGRAM_BOT_TOKEN", None)
            env["NO_PROXY"] = "127.0.0.1,localhost"
            env["no_proxy"] = "127.0.0.1,localhost"
            command = [
                sys.executable,
                "-m",
                "signalfeed",
                "--config",
                str(config_path),
                "poll",
            ]

            first = subprocess.run(
                command,
                cwd=project_root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("fetched 3, saved 3 new", first.stdout)

            second = subprocess.run(
                command,
                cwd=project_root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("fetched 0, saved 0 new", second.stdout)

            with Store(data_dir) as store:
                self.assertEqual(store.count_raw_posts(), 3)
                posts = store.list_raw_posts()
                self.assertEqual(
                    {p.channel for p in posts}, {"@alpha_stocks", "@beta_markets"}
                )
                self.assertEqual(
                    [p.message_id for p in posts if p.links == ("https://example.com/nifty",)],
                    [11],
                )
                self.assertEqual(store.get_meta("telegram_update_offset"), "4")

            self.assertEqual(len(server.requests), 2)
            self.assertIsNone(server.requests[0].get("offset"))
            self.assertEqual(server.requests[1].get("offset"), 4)


if __name__ == "__main__":
    unittest.main()
