import tempfile
import unittest
from pathlib import Path

from signalfeed.config import load_config

SAMPLE_CONFIG = """
[telegram]
api_base = "http://127.0.0.1:9999"

[schedule]
poll_interval_seconds = 30
digest_interval_minutes = 60

[storage]
data_dir = "data/test"
"""


class ConfigTest(unittest.TestCase):
    def test_loads_config_and_token_from_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(SAMPLE_CONFIG, encoding="utf-8")
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={"TELEGRAM_BOT_TOKEN": "test-token"},
            )
        self.assertEqual(config.telegram.bot_token, "test-token")
        self.assertEqual(config.telegram.api_base, "http://127.0.0.1:9999")
        self.assertEqual(config.schedule.poll_interval_seconds, 30)
        self.assertEqual(config.schedule.digest_interval_minutes, 60)
        self.assertEqual(config.storage.data_dir, Path("data/test"))

    def test_loads_token_from_dotenv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(SAMPLE_CONFIG, encoding="utf-8")
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "# comment\nTELEGRAM_BOT_TOKEN=dotenv-token\n", encoding="utf-8"
            )
            config = load_config(config_path, env_path=env_path, environ={})
        self.assertEqual(config.telegram.bot_token, "dotenv-token")

    def test_loads_token_from_dotenv_next_to_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(SAMPLE_CONFIG, encoding="utf-8")
            (Path(tmp) / ".env").write_text(
                "TELEGRAM_BOT_TOKEN=next-to-config-token\n", encoding="utf-8"
            )
            config = load_config(config_path, environ={})
        self.assertEqual(config.telegram.bot_token, "next-to-config-token")

    def test_loads_stock_download_settings(self) -> None:
        sample = SAMPLE_CONFIG + """
[stocks]
file = "config/my-stocks.csv"
rules_file = "config/my-rules.yaml"
data_dir = "data/my-company"
status_log = "logs/my-status.log"
lookback_days = 90

[execution]
batch_size = 3
parallel_processing = false

[scheduler]
run_on_startup = false
interval_minutes = 30
"""
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(sample, encoding="utf-8")
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={"TELEGRAM_BOT_TOKEN": "test-token"},
            )
        self.assertEqual(
            config.stocks.stocks_file, Path("config/my-stocks.csv")
        )
        self.assertEqual(
            config.stocks.rules_file, Path("config/my-rules.yaml")
        )
        self.assertEqual(config.stocks.lookback_days, 90)
        self.assertEqual(config.execution.batch_size, 3)
        self.assertFalse(config.execution.parallel_processing)
        self.assertFalse(config.download_scheduler.run_on_startup)
        self.assertEqual(config.download_scheduler.interval_minutes, 30)


if __name__ == "__main__":
    unittest.main()
