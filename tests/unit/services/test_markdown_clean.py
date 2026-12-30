import unittest

from signalfeed.services.markdown_clean import (
    clean_markdown,
    front_matter_fields,
)


class MarkdownCleanTest(unittest.TestCase):
    def test_transcript_turns_noise_duplicates_and_page_break(self) -> None:
        pages = [
            (
                "Poly Medicure Limited February 03, 2025\n"
                "|POLYMED\n"
                "Page 1 of 2\n"
                "Margins improved by 120 basis points this quarter.\n"
                "\n"
                "Moderator: Ladies and gentlemen, good day. "
                "Himanshu Baid: Thank you for hosting this call. "
                "The company reported strong\n"
            ),
            (
                "Poly Medicure Limited February 03, 2025\n"
                "|POLYMED\n"
                "Page 2 of 2\n"
                "growth in the quarter.\n"
                "\n"
                "Margins improved by 120 basis points this quarter.\n"
            ),
        ]
        text = clean_markdown(
            pages, file_name="POLYMED_concall_transcript.pdf"
        )
        self.assertIn("**Moderator:** Ladies and gentlemen, good day.", text)
        self.assertIn(
            "**Himanshu Baid:** Thank you for hosting this call. "
            "The company reported strong growth in the quarter.",
            text,
        )
        self.assertNotIn("Page 1 of 2", text)
        self.assertNotIn("|POLYMED", text)
        self.assertNotIn("Poly Medicure Limited February 03, 2025", text)
        self.assertEqual(
            text.count("Margins improved by 120 basis points this quarter."), 1
        )
        fields = front_matter_fields("POLYMED_concall_transcript.pdf", text)
        self.assertEqual(fields["doc_type"], "concall")
        self.assertEqual(fields["source_type"], "concall")

    def test_transcript_has_no_heading_or_table_markup(self) -> None:
        page = (
            "## Poly Medicure Limited\n\n"
            "Moderator: Welcome to the call.\n\n"
            "| Rahul Gautam: | Margins improved this quarter. |\n"
            "|---------------|---------------------------------|\n"
            "| Rashmi: | What drove the change? |\n"
        )
        text = clean_markdown(
            [page], file_name="POLYMED_concall_transcript.pdf"
        )
        self.assertNotIn("#", text)
        self.assertNotIn("|", text)
        self.assertIn("**Moderator:** Welcome to the call.", text)
        self.assertIn("**Rahul Gautam:** Margins improved this quarter.", text)
        self.assertIn("**Rashmi:** What drove the change?", text)

    def test_page_text_twice_with_entity_and_name_prefix(self) -> None:
        copy_a = (
            "Moderator: Welcome to the call. Mr. Gautam. "
            "Rahul Gautam: Thank you, operator. "
            "We see value in R&amp;D and sales. "
            "This is the final line of the call."
        )
        copy_b = (
            "Moderator: Welcome to the call. Mr. Gautam. "
            "Rahul Gautam: Thank you, operator. "
            "We see value in R&D and sales. "
            "This is the final line of the call."
        )
        pages = [
            "<!-- image -->\n\n" + copy_a + "\n\nPoly Medicure October 01, 2025\n\nPOLYMED\n\n<!-- image -->\n\n" + copy_b
        ]
        text = clean_markdown(
            pages, file_name="POLYMED_concall_transcript.pdf"
        )
        self.assertIn("**Rahul Gautam:** Thank you, operator.", text)
        self.assertNotIn("Mr. Gautam. Rahul Gautam:", text)
        self.assertEqual(text.count("final line of the call"), 1)
        self.assertEqual(text.count("**Rahul Gautam:**"), 1)

    def test_plain_report_keeps_prose_and_splits_long_paragraph(self) -> None:
        long_line = " ".join(["Net profit rose 12 percent."] * 80)
        text = clean_markdown(
            [f"# Q3 FY25 Results\n\nQ3 FY25: net profit rose 12 percent.\n\n{long_line}"],
            file_name="POLYMED_Q3_FY25_report.pdf",
        )
        self.assertNotIn("**Q3 FY25:**", text)
        self.assertIn("Q3 FY25: net profit rose 12 percent.", text)
        blocks = text.split("\n\n")
        self.assertTrue(all(len(block) <= 1200 for block in blocks))
        fields = front_matter_fields("POLYMED_Q3_FY25_report.pdf", text)
        self.assertEqual(fields["doc_type"], "report")
        self.assertEqual(fields["source_type"], "research_report")
        self.assertEqual(fields["quarter"], "Q3 FY25")
        self.assertEqual(fields["title"], "Q3 FY25 Results")


if __name__ == "__main__":
    unittest.main()
