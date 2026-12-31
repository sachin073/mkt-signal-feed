import unittest

from rich.console import Console

from signalfeed.controllers.progress import OcrProgress


class OcrProgressTest(unittest.TestCase):
    def test_file_finished_shows_failed_pages(self) -> None:
        progress = OcrProgress()
        progress.start(total_files=1, total_pages=10)
        progress.file_started("VINCOFE concall.pdf")
        progress.file_finished(
            "VINCOFE concall.pdf",
            failed_pages=2,
            total_pages=10,
            failed_calls=3,
        )
        console = Console(record=True, width=120)
        console.print(progress.table())
        text = console.export_text()
        self.assertIn("failed 2/10 pages", text)
        self.assertIn("error calls 3", text)


if __name__ == "__main__":
    unittest.main()
