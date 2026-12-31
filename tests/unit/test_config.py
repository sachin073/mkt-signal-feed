import tempfile
import unittest
from pathlib import Path

from signalfeed.config import VisionModelConfig, load_config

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

    def test_stock_download_uses_quarter_lookback_by_default(self) -> None:
        sample = SAMPLE_CONFIG + """
[stocks]
lookback_days = 10
"""
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(sample, encoding="utf-8")
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={"TELEGRAM_BOT_TOKEN": "test-token"},
            )
        self.assertEqual(config.stocks.document_lookback_quarters, 4)

    def test_loads_quality_gate_structure_settings(self) -> None:
        sample = SAMPLE_CONFIG + """
[ocr.quality]
min_words = 80
min_table_rows = 4
max_empty_table_cell_ratio = 0.25
max_short_line_ratio = 0.5
max_repeated_line_ratio = 0.2
"""
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(sample, encoding="utf-8")
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={"TELEGRAM_BOT_TOKEN": "test-token"},
            )
        quality = config.ocr.quality
        self.assertEqual(quality.min_words, 80)
        self.assertEqual(quality.min_table_rows, 4)
        self.assertEqual(quality.max_empty_table_cell_ratio, 0.25)
        self.assertEqual(quality.max_short_line_ratio, 0.5)
        self.assertEqual(quality.max_repeated_line_ratio, 0.2)

    def test_loads_google_fallback_settings(self) -> None:
        sample = SAMPLE_CONFIG + """
[ocr.fallback_google]
enabled = true
models = [
  { name = "gemma-4-31b-it", requests_per_minute = 25, parallel_requests = 10 },
  { name = "gemma-4-26b-a4b-it", requests_per_minute = 10 },
]
api_key_env = "GOOGLE_AI_API_KEY"
requests_per_minute = 10
prompt = "Read the slide. No Mermaid diagrams."
max_attempts = 3
error_wait_seconds = 30
"""
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(sample, encoding="utf-8")
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={
                    "TELEGRAM_BOT_TOKEN": "test-token",
                    "GOOGLE_AI_API_KEY": "test-google-key",
                },
            )
        google = config.ocr.fallback_google
        self.assertTrue(google.enabled)
        self.assertEqual(
            google.models,
            (
                VisionModelConfig("gemma-4-31b-it", 25, 10),
                VisionModelConfig("gemma-4-26b-a4b-it", 10),
            ),
        )
        self.assertEqual(google.api_key, "test-google-key")
        self.assertEqual(google.requests_per_minute, 10)
        self.assertEqual(google.prompt, "Read the slide. No Mermaid diagrams.")
        self.assertEqual(google.max_attempts, 3)
        self.assertEqual(google.error_wait_seconds, 30)

    def test_loads_llamaparse_tier(self) -> None:
        sample = SAMPLE_CONFIG + """
[ocr.fallback_llamaparse]
tier = "agentic"
"""
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(sample, encoding="utf-8")
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={"TELEGRAM_BOT_TOKEN": "test-token"},
            )
        llamaparse = config.ocr.fallback_llamaparse
        self.assertEqual(llamaparse.tier, "agentic")

    def test_loads_stock_download_settings(self) -> None:
        sample = SAMPLE_CONFIG + """
[stocks]
file = "config/my-stocks.csv"
rules_file = "config/my-rules.yaml"
data_dir = "data/my-company"
status_log = "logs/my-status.log"
lookback_days = 90
document_lookback_quarters = 2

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
        self.assertEqual(config.stocks.document_lookback_quarters, 2)
        self.assertEqual(config.execution.batch_size, 3)
        self.assertFalse(config.execution.parallel_processing)
        self.assertFalse(config.download_scheduler.run_on_startup)
        self.assertEqual(config.download_scheduler.interval_minutes, 30)


if __name__ == "__main__":
    unittest.main()
