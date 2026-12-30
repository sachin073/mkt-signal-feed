import unittest

import cv2
import numpy as np
from PIL import Image

from signalfeed.config import QualityGateConfig
from signalfeed.services.quality_gate import (
    GATE_BLANK,
    GATE_PASS,
    GATE_RETRY,
    evaluate_gate,
    gate_config_for_file,
    measure_image,
    measure_text,
)


class QualityGateTest(unittest.TestCase):
    def _page_with_lines(self, count: int) -> Image.Image:
        page = np.full((1400, 1000, 3), 255, dtype=np.uint8)
        for index in range(count):
            y = 120 + index * 60
            cv2.rectangle(page, (90, y), (700, y + 10), (20, 20, 20), -1)
        return Image.fromarray(page)

    def test_gate_passes_page_with_enough_text(self) -> None:
        text = "\n".join(
            f"Line {index}: net interest income grew 12 percent in Q2 FY27"
            for index in range(1, 15)
        )
        image = self._page_with_lines(14)
        gate = evaluate_gate(
            text, measure_image(image), QualityGateConfig()
        )
        self.assertEqual(gate.status, GATE_PASS)
        self.assertEqual(gate.triggered_rules, ())
        self.assertEqual(gate.reply(), "gate: PASS")
        self.assertEqual(measure_text(text).extracted_word_count, 154)

    def test_gate_flags_page_with_dark_graphic_and_low_text(self) -> None:
        page = np.full((1400, 1000, 3), 255, dtype=np.uint8)
        cv2.rectangle(page, (100, 250), (900, 950), (20, 20, 20), -1)
        image = Image.fromarray(page)
        gate = evaluate_gate(
            "Q2 FY27 highlights",
            measure_image(image),
            QualityGateConfig(),
            page_number=2,
            total_pages=3,
        )
        self.assertEqual(gate.status, GATE_RETRY)
        self.assertIn("low_words", gate.triggered_rules)
        self.assertIn("high_visual_density_low_text", gate.triggered_rules)
        self.assertIn("dark_regions_low_text", gate.triggered_rules)
        self.assertIn("gate: RETRY [", gate.reply())

    def test_gate_runs_for_investor_presentation_file(self) -> None:
        config = gate_config_for_file(
            QualityGateConfig(),
            "POLYMED_investor_presentation_q2_ppt.pdf",
        )
        self.assertTrue(config.enabled)

    def test_gate_marks_blank_page(self) -> None:
        image = Image.fromarray(np.full((1400, 1000, 3), 255, dtype=np.uint8))
        gate = evaluate_gate("", measure_image(image), QualityGateConfig())
        self.assertEqual(gate.status, GATE_BLANK)
        self.assertEqual(gate.reply(), "gate: BLANK")


if __name__ == "__main__":
    unittest.main()
