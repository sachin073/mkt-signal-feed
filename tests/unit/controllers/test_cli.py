import unittest
from unittest import mock

from signalfeed.config import (
    AppConfig,
    OcrConfig,
    ScheduleConfig,
    StorageConfig,
    TelegramConfig,
)
from signalfeed.controllers.cli import _cmd_ocr
from signalfeed.services.ocr import OcrResult


class OcrCommandTest(unittest.TestCase):
    def test_ocr_command_runs_poll_before_ocr(self) -> None:
        calls: list[str] = []
        config = AppConfig(
            telegram=TelegramConfig(bot_token="test-token"),
            schedule=ScheduleConfig(),
            storage=StorageConfig(),
            ocr=OcrConfig(enabled=True),
        )

        def fake_poll(config_path: str) -> int:
            calls.append("poll")
            return 0

        def fake_ocr(*args: object, **kwargs: object) -> OcrResult:
            calls.append("ocr")
            return OcrResult(processed=0, failed=0, lines=())

        with mock.patch(
            "signalfeed.controllers.cli.load_config", return_value=config
        ), mock.patch(
            "signalfeed.controllers.cli._cmd_poll", side_effect=fake_poll
        ), mock.patch(
            "signalfeed.controllers.cli.TelegramBotClient"
        ), mock.patch(
            "signalfeed.controllers.cli.Store"
        ), mock.patch(
            "signalfeed.controllers.cli.run_ocr", side_effect=fake_ocr
        ):
            rc = _cmd_ocr("config.toml")

        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["poll", "ocr"])


if __name__ == "__main__":
    unittest.main()
