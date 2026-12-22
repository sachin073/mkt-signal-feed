import tempfile
import unittest
from pathlib import Path

from signalfeed.services.stock_universe import (
    load_stock_specs,
    resolve_stocks,
)


class FakeResolver:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def search_company(self, name: str) -> str | None:
        self.calls.append(name)
        if name == "Reliance Industries":
            return "https://www.screener.in/company/RELIANCE/"
        if name == "HDFC Bank":
            return "https://www.screener.in/company/HDFCBANK/"
        return None


class StockUniverseTest(unittest.TestCase):
    def test_csv_loads_names_urls_and_drops_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stocks.csv"
            path.write_text(
                "# comment\n\nstock\n"
                "Reliance Industries\n"
                "HDFC Bank\n"
                "https://www.screener.in/company/RELIANCE/consolidated/\n"
                "https://www.screener.in/company/ASIANPAINT/\n",
                encoding="utf-8",
            )
            specs = load_stock_specs(path)
        resolver = FakeResolver()
        companies, unresolved = resolve_stocks(specs, resolver)
        self.assertEqual(
            [company.name for company in companies],
            ["Reliance Industries", "HDFC Bank", "ASIANPAINT"],
        )
        self.assertEqual(
            companies[0].url,
            "https://www.screener.in/company/RELIANCE/",
        )
        self.assertEqual(
            companies[2].url,
            "https://www.screener.in/company/ASIANPAINT/",
        )
        self.assertEqual(unresolved, [])

    def test_markdown_loads_bullet_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stocks.md"
            path.write_text(
                "# Stocks to Monitor\n\n"
                "- Reliance Industries\n"
                "- https://www.screener.in/company/BLU%20JET/\n",
                encoding="utf-8",
            )
            specs = load_stock_specs(path)
        self.assertEqual(specs[0].name, "Reliance Industries")
        self.assertTrue(specs[1].url.endswith("/BLU%20JET/"))


if __name__ == "__main__":
    unittest.main()
