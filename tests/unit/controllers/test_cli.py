import unittest
from unittest import mock

from signalfeed.config import (
    AppConfig,
    OcrConfig,
    ScheduleConfig,
    StorageConfig,
    TelegramConfig,
)
from signalfeed.controllers.cli import _cmd_ocr, _cmd_run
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

    def test_run_command_starts_poll_and_download_schedulers(self) -> None:
        config = AppConfig(
            telegram=TelegramConfig(bot_token="test-token"),
            schedule=ScheduleConfig(),
            storage=StorageConfig(),
        )
        started: list[str] = []
        poll_scheduler = mock.Mock()
        download_scheduler = mock.Mock()

        def fake_start_download_scheduler(*args: object, **kwargs: object) -> object:
            started.append("download")
            return download_scheduler

        def fake_wait(schedulers: object) -> None:
            started.append("wait")

        with mock.patch(
            "signalfeed.controllers.cli.load_config", return_value=config
        ), mock.patch(
            "signalfeed.controllers.cli.PollScheduler", return_value=poll_scheduler
        ), mock.patch(
            "signalfeed.controllers.cli.start_download_scheduler",
            side_effect=fake_start_download_scheduler,
        ), mock.patch(
            "signalfeed.controllers.cli._run_schedulers_until_stop",
            side_effect=fake_wait,
        ):
            rc = _cmd_run("config.toml")

        self.assertEqual(rc, 0)
        poll_scheduler.start.assert_called_once()
        self.assertEqual(started, ["download", "wait"])


if __name__ == "__main__":
    unittest.main()
