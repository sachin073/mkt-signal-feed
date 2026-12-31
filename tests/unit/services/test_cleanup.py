import tempfile
import unittest
from pathlib import Path

from signalfeed.config import (
    AppConfig,
    IgnoredConfig,
    OcrConfig,
    ScheduleConfig,
    StorageConfig,
    StockDownloadConfig,
    TelegramConfig,
)
from signalfeed.services.cleanup import clean_data


class CleanDataTest(unittest.TestCase):
    def test_clean_removes_stored_files_and_status_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store_dir = root / "data/store"
            media_dir = root / "data/telegram/media"
            ignored_dir = root / "data/ignored"
            company_dir = root / "data/screener/company/POLYMED"
            status_log = root / "logs/batch-job-status.log"
            log_file = root / "data/signalfeed.log"
            for folder in (store_dir, media_dir, ignored_dir, company_dir):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "file.txt").write_text("x", encoding="utf-8")
            status_log.parent.mkdir(parents=True, exist_ok=True)
            status_log.write_text("{}\n", encoding="utf-8")
            log_file.write_text("log line\n", encoding="utf-8")

            config = AppConfig(
                telegram=TelegramConfig(bot_token="test-token"),
                schedule=ScheduleConfig(),
                storage=StorageConfig(data_dir=store_dir),
                ocr=OcrConfig(media_dir=media_dir),
                ignored=IgnoredConfig(data_dir=ignored_dir),
                stocks=StockDownloadConfig(
                    data_dir=root / "data/screener/company",
                    status_log=status_log,
                ),
            )
            result = clean_data(config, log_path=log_file)

            self.assertTrue(result.removed)
            for folder in (store_dir, media_dir, ignored_dir):
                self.assertEqual(list(folder.iterdir()), [])
            self.assertFalse(company_dir.exists())
            self.assertEqual(
                list((root / "data/screener/company").iterdir()), []
            )
            self.assertFalse(status_log.exists())
            self.assertEqual(log_file.read_text(encoding="utf-8"), "")


if __name__ == "__main__":
    unittest.main()
