import unittest
from unittest import mock

from signalfeed.config import (
    AppConfig,
    OcrConfig,
    ScheduleConfig,
    StorageConfig,
    TelegramConfig,
)
from signalfeed.controllers.cli import (
    _cmd_ocr,
    _cmd_run,
    _make_poll_runner,
    _make_process_runner,
)
from signalfeed.services.company_ocr import CompanyOcrResult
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

        def fake_poll(config: object) -> tuple[int, int, list[object]]:
            calls.append("poll")
            return 0, 0, []

        def fake_ocr(*args: object, **kwargs: object) -> OcrResult:
            calls.append("ocr")
            return OcrResult(processed=0, failed=0, lines=())

        def fake_company_ocr(*args: object, **kwargs: object) -> CompanyOcrResult:
            return CompanyOcrResult(processed=0, failed=0, skipped=0, review=0)

        with mock.patch(
            "signalfeed.controllers.cli.load_config", return_value=config
        ), mock.patch(
            "signalfeed.controllers.cli._poll_sources", side_effect=fake_poll
        ), mock.patch(
            "signalfeed.controllers.cli.Store"
        ), mock.patch(
            "signalfeed.controllers.cli.run_ocr", side_effect=fake_ocr
        ), mock.patch(
            "signalfeed.controllers.cli.run_company_ocr",
            side_effect=fake_company_ocr,
        ):
            rc = _cmd_ocr("config.toml")

        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["poll", "ocr"])

    def test_poll_runner_polls_then_wakes_process_worker(self) -> None:
        calls: list[str] = []
        worker = mock.Mock()
        worker.trigger.side_effect = lambda fresh=False: calls.append("process")

        def fake_poll(config_path: str) -> int:
            calls.append("poll")
            return 0

        poll = _make_poll_runner("config.toml", None, worker)
        with mock.patch(
            "signalfeed.controllers.cli._cmd_poll", side_effect=fake_poll
        ):
            poll()
        self.assertEqual(calls, ["poll", "process"])

    def test_process_runner_does_ocr_digest_and_send(self) -> None:
        config = AppConfig(
            telegram=TelegramConfig(bot_token="test-token"),
            schedule=ScheduleConfig(),
            storage=StorageConfig(),
            ocr=OcrConfig(enabled=True),
        )
        calls: list[str] = []
        ocr_result = OcrResult(processed=0, failed=0, lines=())

        def fake_ocr(*args: object, **kwargs: object) -> OcrResult:
            calls.append("ocr")
            return ocr_result

        def fake_digest(*args: object, **kwargs: object) -> int:
            calls.append("digest")
            return 0

        def fake_send(*args: object, **kwargs: object) -> int:
            calls.append("send")
            return 0

        run_process = _make_process_runner("config.toml")
        with mock.patch(
            "signalfeed.controllers.cli.load_config", return_value=config
        ), mock.patch(
            "signalfeed.controllers.cli._run_telegram_ocr", side_effect=fake_ocr
        ), mock.patch(
            "signalfeed.controllers.cli._cmd_digest", side_effect=fake_digest
        ), mock.patch(
            "signalfeed.controllers.cli._cmd_send", side_effect=fake_send
        ):
            run_process(fresh=True)
        self.assertEqual(calls, ["ocr", "digest", "send"])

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
