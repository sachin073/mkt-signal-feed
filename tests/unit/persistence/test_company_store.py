import tempfile
import unittest
from pathlib import Path

from signalfeed.persistence.company_store import (
    STATUS_DOWNLOADED,
    STATUS_EXISTING,
    CompanyDocumentStore,
)


class CompanyStoreTest(unittest.TestCase):
    def test_name_includes_stock_type_and_original_file_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = CompanyDocumentStore(Path(tmp) / "data/company")
            result = store.save(
                "Tata Chemicals",
                "announcement",
                "order_received.pdf",
                b"pdf-content",
            )
            self.assertEqual(result.status, STATUS_DOWNLOADED)
            self.assertEqual(
                result.path.name,
                "Tata_Chemicals_announcement_order_received.pdf",
            )
            self.assertTrue(
                result.path.is_file()
                and result.path.read_bytes() == b"pdf-content"
            )

    def test_identical_file_is_not_downloaded_twice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = CompanyDocumentStore(Path(tmp) / "data/company")
            first = store.save(
                "HDFC Bank",
                "investor_presentation",
                "q2_fy27.pdf",
                b"same-bytes",
            )
            second = store.save(
                "HDFC Bank",
                "investor_presentation",
                "q2_fy27.pdf",
                b"same-bytes",
            )
            self.assertEqual(first.status, STATUS_DOWNLOADED)
            self.assertEqual(second.status, STATUS_EXISTING)
            self.assertEqual(first.path, second.path)
            self.assertEqual(len(list(first.path.parent.iterdir())), 1)

    def test_revised_document_keeps_original_and_adds_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = CompanyDocumentStore(Path(tmp) / "data/company")
            first = store.save(
                "HDFC Bank",
                "shareholding",
                "q2_fy27.xlsx",
                b"version-one",
            )
            second = store.save(
                "HDFC Bank",
                "shareholding",
                "q2_fy27.xlsx",
                b"version-two",
            )
            self.assertEqual(second.status, STATUS_DOWNLOADED)
            self.assertNotEqual(first.path, second.path)
            self.assertEqual(first.path.read_bytes(), b"version-one")
            self.assertEqual(second.path.read_bytes(), b"version-two")


if __name__ == "__main__":
    unittest.main()
