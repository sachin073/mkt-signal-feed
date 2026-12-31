import unittest

from signalfeed.services.markdown_clean import (
    clean_markdown,
    front_matter_fields,
    is_short_passed_page,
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


    def test_presentation_pages_get_horizontal_rule(self) -> None:
        pages = [
            "## Q3 FY25 Highlights\n\nRevenue rose 18 percent this quarter.\n",
            "## Growth Drivers\n\nNew plants start in the next quarter.\n",
        ]
        text = clean_markdown(
            pages, file_name="POLYMED_investor_presentation.pdf"
        )
        fields = front_matter_fields(
            "POLYMED_investor_presentation.pdf", text
        )
        self.assertEqual(fields["doc_type"], "ppt")
        self.assertIn(
            "Revenue rose 18 percent this quarter.\n\n---\n\n## Growth Drivers",
            text,
        )
        self.assertEqual(text.count("\n\n---\n\n"), 1)

    def test_presentation_keeps_table_and_line_breaks(self) -> None:
        page = (
            "## Segmental Revenue Mix\n\n"
            "| Particulars | FY23 | FY24 |\n"
            "|-------------|------|------|\n"
            "| Renal | 76 | 94 |\n"
            "\n"
            "Owner: slide team\n\n"
            "Presenter: sales head\n\n"
            "Safety IV Cannula\n"
            "Prefilled Saline Syringe\n"
        )
        text = clean_markdown(
            [page], file_name="POLYMED_investor_presentation.pdf"
        )
        self.assertIn(
            "| Particulars | FY23 | FY24 |\n"
            "|-------------|------|------|\n"
            "| Renal | 76 | 94 |",
            text,
        )
        self.assertIn("Owner: slide team", text)
        self.assertIn("Safety IV Cannula\n\nPrefilled Saline Syringe", text)
        self.assertNotIn("**Owner:**", text)

    def test_presentation_fixes_glued_numbers_and_repeats(self) -> None:
        page = (
            "## Moving up the value Chain\n\n"
            "Launched DES in India in2025\n\n"
            "a2000 patient clinical trial\n\n"
            "Employees R&D (5) & KOL (50+)\n\n"
            "Employees R&amp;D (5) & KOL (50+)\n\n"
            "# basis consolidated financial statements\n"
        )
        text = clean_markdown(
            [page], file_name="POLYMED_investor_presentation.pdf"
        )
        self.assertIn("Launched DES in India in 2025", text)
        self.assertIn("a 2000 patient clinical trial", text)
        self.assertEqual(
            text.count("Employees R&D (5) & KOL (50+)"), 1
        )
        self.assertIn("basis consolidated financial statements", text)
        self.assertNotIn("# basis", text)

    def test_short_passed_page_is_flagged(self) -> None:
        self.assertTrue(
            is_short_passed_page("Logo slide with five words", "PASS")
        )
        self.assertFalse(
            is_short_passed_page(
                "one two three four five six seven eight nine ten", "PASS"
            )
        )
        self.assertFalse(
            is_short_passed_page("Logo slide with five words", "OFF")
        )


if __name__ == "__main__":
    unittest.main()
