import unittest
from types import SimpleNamespace

from rich.console import Console

from signalfeed.controllers.dashboard import Dashboard


class DashboardTest(unittest.TestCase):
    def test_download_panel_shows_downloaded_count(self) -> None:
        dashboard = Dashboard()
        result = SimpleNamespace(
            stocks=2,
            batches=1,
            failed_categories=0,
            results=(
                SimpleNamespace(
                    categories=(SimpleNamespace(downloaded=3, failed=0),)
                ),
            ),
        )
        dashboard.download_done(result)
        console = Console(record=True, width=100)
        dashboard._console = console
        dashboard.print_once()
        output = console.export_text()
        self.assertIn("downloaded new: 3", output)

    def test_download_panel_increments_downloaded(self) -> None:
        dashboard = Dashboard()
        dashboard.download_started()
        dashboard.file_saved("VINCOFE", "downloaded")
        console = Console(record=True, width=100)
        dashboard._console = console
        dashboard.print_once()
        self.assertIn("downloaded new: 1", console.export_text())


if __name__ == "__main__":
    unittest.main()
