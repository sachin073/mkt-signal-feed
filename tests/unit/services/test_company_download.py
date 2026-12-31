import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.config import ExecutionConfig, StockDownloadConfig
from signalfeed.services.batch_download import run_download_cycle

FIXED_NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)

SAMPLE_HTML = """
<html><body>
<section id="documents">
  <h2>Documents</h2>
  <h3>Announcements</h3>
  <ul>
    <li data-attachments="https://files.example.com/annex.pdf">
      <a href="https://files.example.com/order.pdf">
        Announcement under Regulation 30 (LODR)-Award of Order 10 Dec 2026 - Order received from client
      </a>
    </li>
    <li>
      <a href="https://files.example.com/window.pdf">
        Closure of Trading Window 09 Dec 2026 - Trading window
      </a>
    </li>
  </ul>
  <h3>Concalls</h3>
  <ul>
    <li>Nov 2026
      <a href="https://files.example.com/q2-transcript.pdf">Transcript</a>
      <a href="https://files.example.com/q2-ppt.pdf">PPT</a>
    </li>
  </ul>
</section>
<section id="shareholding">
  <h3>Shareholding Pattern</h3>
  <a href="https://files.example.com/shareholding-q2.xlsx">
    Shareholding pattern Sep 2026
  </a>
</section>
</body></html>
"""


class FakeClient:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.downloaded_urls: list[str] = []

    def search_company(self, name: str) -> str | None:
        return f"https://www.screener.in/company/{name.replace(' ', '')}/"

    def fetch_text(self, url: str) -> str:
        if url not in self.pages:
            raise RuntimeError("HTTP 503")
        return self.pages[url]

    def download(self, url: str) -> bytes:
        self.downloaded_urls.append(url)
        return b"content:" + url.encode("utf-8")


class CompanyDownloadTest(unittest.TestCase):
    def _sample_html(self, doc_date: str) -> str:
        return SAMPLE_HTML.replace("Nov 2026", doc_date)

    def _config(
        self,
        tmp: str,
        stocks_text: str = "stock\nTata Chemicals\n",
        **overrides: int,
    ) -> StockDownloadConfig:
        root = Path(tmp)
        stocks = root / "stocks.csv"
        stocks.write_text(stocks_text, encoding="utf-8")
        rules = root / "rules.yaml"
        rules.write_text(
            "default_action: SKIP\n\n"
            "exclusions:\n"
            "  - name: trading_window\n"
            "    keywords:\n"
            "      - trading window\n\n"
            "inclusions:\n"
            "  - name: order_received\n"
            "    keywords:\n"
            "      - order received\n",
            encoding="utf-8",
        )
        return StockDownloadConfig(
            stocks_file=stocks,
            rules_file=rules,
            data_dir=root / "data/company",
            status_log=root / "logs/batch-job-status.log",
            **overrides,
        )

    def test_cycle_downloads_filtered_documents_and_logs_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp)
            company_url = "https://www.screener.in/company/TataChemicals/"
            client = FakeClient({company_url: SAMPLE_HTML})
            result = run_download_cycle(
                config,
                ExecutionConfig(batch_size=5, parallel_processing=True),
                client=client,
            )
            self.assertEqual(result.stocks, 1)
            self.assertEqual(result.batches, 1)
            self.assertEqual(result.failed_categories, 0)

            folder = Path(tmp) / "data/company/Tata_Chemicals"
            names = sorted(path.name for path in folder.iterdir())
            self.assertIn(
                "Tata_Chemicals_announcement_order_received_order.pdf",
                names,
            )
            self.assertIn(
                "Tata_Chemicals_announcement_order_received_annex.pdf",
                names,
            )
            self.assertIn(
                "Tata_Chemicals_investor_presentation_q2-ppt.pdf",
                names,
            )
            self.assertIn(
                "Tata_Chemicals_concall_transcript_q2-transcript.pdf",
                names,
            )
            self.assertIn(
                "Tata_Chemicals_shareholding_shareholding-q2.xlsx",
                names,
            )
            self.assertNotIn(
                "Tata_Chemicals_announcement_trading_window_window.pdf",
                names,
            )
            self.assertNotIn("https://files.example.com/window.pdf", client.downloaded_urls)

            lines = [
                json.loads(line)
                for line in Path(config.status_log)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            announcement_log = next(
                line
                for line in lines
                if line.get("type") == "ANNOUNCEMENT"
                and line.get("stock") == "Tata Chemicals"
            )
            self.assertEqual(announcement_log["status"], "SUCCESS")
            self.assertEqual(announcement_log["downloaded"], 2)
            self.assertEqual(announcement_log["skipped"], 1)
            self.assertIn("order_received", announcement_log["rules"])
            self.assertIn("excluded:trading_window", announcement_log["rules"])
            events = [line.get("event") for line in lines if line.get("type") == "BATCH"]
            self.assertEqual(events, ["START", "COMPLETE"])

            second = run_download_cycle(
                config,
                ExecutionConfig(batch_size=5, parallel_processing=True),
                client=client,
            )
            self.assertEqual(second.failed_categories, 0)
            self.assertEqual(
                len(list(folder.iterdir())), len(names)
            )
            second_lines = [
                json.loads(line)
                for line in Path(config.status_log)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            latest_announcement = [
                line
                for line in second_lines
                if line.get("type") == "ANNOUNCEMENT"
            ][-1]
            self.assertEqual(latest_announcement["downloaded"], 0)
            self.assertEqual(latest_announcement["existing"], 2)

    def test_announcement_inside_lookback_days_is_downloaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp, lookback_days=30)
            company_url = "https://www.screener.in/company/TataChemicals/"
            client = FakeClient({company_url: SAMPLE_HTML})
            run_download_cycle(
                config,
                ExecutionConfig(batch_size=5, parallel_processing=True),
                client=client,
                now=FIXED_NOW,
            )
            self.assertIn(
                "https://files.example.com/order.pdf", client.downloaded_urls
            )

    def test_announcement_outside_lookback_days_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp, lookback_days=5)
            company_url = "https://www.screener.in/company/TataChemicals/"
            client = FakeClient({company_url: SAMPLE_HTML})
            run_download_cycle(
                config,
                ExecutionConfig(batch_size=5, parallel_processing=True),
                client=client,
                now=FIXED_NOW,
            )
            self.assertNotIn(
                "https://files.example.com/order.pdf", client.downloaded_urls
            )
            lines = [
                json.loads(line)
                for line in Path(config.status_log)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            announcement_log = next(
                line
                for line in lines
                if line.get("type") == "ANNOUNCEMENT"
                and line.get("stock") == "Tata Chemicals"
            )
            self.assertEqual(announcement_log["downloaded"], 0)
            self.assertGreaterEqual(announcement_log["rules"].get("lookback", 0), 1)

    def test_document_inside_quarter_lookback_is_downloaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp, document_lookback_quarters=1)
            company_url = "https://www.screener.in/company/TataChemicals/"
            client = FakeClient({company_url: self._sample_html("Nov 2026")})
            run_download_cycle(
                config,
                ExecutionConfig(batch_size=5, parallel_processing=True),
                client=client,
                now=FIXED_NOW,
            )
            self.assertIn(
                "https://files.example.com/q2-ppt.pdf", client.downloaded_urls
            )
            self.assertIn(
                "https://files.example.com/q2-transcript.pdf",
                client.downloaded_urls,
            )

    def test_document_outside_quarter_lookback_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp, document_lookback_quarters=1)
            company_url = "https://www.screener.in/company/TataChemicals/"
            client = FakeClient({company_url: self._sample_html("Nov 2025")})
            run_download_cycle(
                config,
                ExecutionConfig(batch_size=5, parallel_processing=True),
                client=client,
                now=FIXED_NOW,
            )
            self.assertNotIn(
                "https://files.example.com/q2-ppt.pdf", client.downloaded_urls
            )
            self.assertNotIn(
                "https://files.example.com/q2-transcript.pdf",
                client.downloaded_urls,
            )
            lines = [
                json.loads(line)
                for line in Path(config.status_log)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            presentation_log = next(
                line
                for line in lines
                if line.get("type") == "PRESENTATION"
                and line.get("stock") == "Tata Chemicals"
            )
            self.assertEqual(presentation_log["skipped"], 1)
            self.assertEqual(presentation_log["downloaded"], 0)

    def test_batch_failure_is_isolated_from_other_companies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp, "stock\nGood Company\nBroken Company\n")
            good_url = "https://www.screener.in/company/GoodCompany/"
            broken_url = "https://www.screener.in/company/BrokenCompany/"
            client = FakeClient({good_url: SAMPLE_HTML})
            result = run_download_cycle(
                config,
                ExecutionConfig(batch_size=2, parallel_processing=True),
                client=client,
            )
            self.assertEqual(result.stocks, 2)
            self.assertEqual(result.batches, 1)
            self.assertGreaterEqual(result.failed_categories, 1)
            good_folder = Path(tmp) / "data/company/Good_Company"
            self.assertTrue(good_folder.is_dir())
            self.assertTrue(any(good_folder.iterdir()))
            lines = [
                json.loads(line)
                for line in Path(config.status_log)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            failed = [
                line
                for line in lines
                if line.get("stock") == "Broken Company"
                and line.get("status") == "FAILED"
            ]
            self.assertTrue(failed)


if __name__ == "__main__":
    unittest.main()
