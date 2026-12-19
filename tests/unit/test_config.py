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
db_path = "data/test.db"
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
        self.assertEqual(config.storage.db_path, Path("data/test.db"))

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


if __name__ == "__main__":
    unittest.main()
