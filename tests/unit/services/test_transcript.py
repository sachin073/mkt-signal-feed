import unittest

from signalfeed.services.ocr import prepare_page_text
from signalfeed.services.transcript import separate_speaker_turns


class TranscriptTurnsTest(unittest.TestCase):
    def test_inline_speaker_turns_become_paragraphs(self) -> None:
        raw = (
            "Moderator: Ladies and gentlemen good day and welcome to the call. "
            "Sriram Rathi: Thank you. Good afternoon everyone. "
            "Himanshu Baid: Thank you Sriram. Good afternoon friends."
        )
        text = separate_speaker_turns(raw)
        paragraphs = [part for part in text.split("\n\n") if part]
        self.assertEqual(
            paragraphs,
            [
                "Moderator: Ladies and gentlemen good day and welcome to the call.",
                "Sriram Rathi: Thank you. Good afternoon everyone.",
                "Himanshu Baid: Thank you Sriram. Good afternoon friends.",
            ],
        )

    def test_page_text_keeps_table_rows(self) -> None:
        raw = (
            "| Moderator: | Welcome to the call. |\n"
            "| Balakrishna Tati: | Thank you. Good evening. Sriram Rathi: Thank you. |"
        )
        text = prepare_page_text(raw)
        self.assertIn(
            "| Balakrishna Tati: | Thank you. Good evening. Sriram Rathi: Thank you. |",
            text,
        )


if __name__ == "__main__":
    unittest.main()
