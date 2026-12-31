import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from signalfeed.clients.llamaparse import LlamaParseClient


class FakeLlamaParseHandler(BaseHTTPRequestHandler):
    markdown = "# RELIANCE\n\nQ4 profit up 12 percent"
    paths: list[str] = []
    upload_body = b""

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, body: dict[str, object]) -> None:
        payload = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        self.paths.append(f"POST {self.path}")
        length = int(self.headers.get("Content-Length", "0"))
        FakeLlamaParseHandler.upload_body = self.rfile.read(length)
        self._send_json({"id": "job-1", "status": "PENDING"})

    def do_GET(self) -> None:
        self.paths.append(f"GET {self.path}")
        self._send_json(
            {
                "job": {"id": "job-1", "status": "COMPLETED"},
                "markdown_full": self.markdown,
            }
        )


class LlamaParseClientTest(unittest.TestCase):
    def test_parse_file_uploads_page_and_returns_markdown(self) -> None:
        FakeLlamaParseHandler.paths = []
        FakeLlamaParseHandler.upload_body = b""
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLlamaParseHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "page_001.pdf"
            page.write_bytes(b"%PDF-fake")
            client = LlamaParseClient(
                base_url=f"http://127.0.0.1:{server.server_port}",
                api_key="test-key",
                tier="fast",
                poll_interval_seconds=0.01,
            )
            text = client.parse_file(page)
        server.shutdown()
        server.server_close()
        self.assertEqual(text, FakeLlamaParseHandler.markdown)
        self.assertEqual(FakeLlamaParseHandler.paths[0], "POST /api/v2/parse/upload")
        self.assertIn("/api/v2/parse/job-1", FakeLlamaParseHandler.paths[1])
        upload = FakeLlamaParseHandler.upload_body.decode("utf-8")
        self.assertIn('"tier": "cost_effective"', upload)
        self.assertNotIn('"fast"', upload)
        self.assertNotIn('"agentic_options"', upload)
        self.assertNotIn('"custom_prompt"', upload)


if __name__ == "__main__":
    unittest.main()
