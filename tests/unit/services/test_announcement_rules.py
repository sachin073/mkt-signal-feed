import tempfile
import unittest
from pathlib import Path

from signalfeed.services.announcement_rules import (
    ACTION_DOWNLOAD,
    ACTION_SKIP,
    evaluate_announcement,
    load_announcement_rules,
)

SAMPLE_RULES = """
default_action: SKIP

exclusions:
  - name: trading_window
    keywords:
      - trading window

inclusions:
  - name: order_received
    keywords:
      - order received
      - purchase order

  - name: acquisition
    keywords:
      - acquisition
"""


class AnnouncementRulesTest(unittest.TestCase):
    def _rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.yaml"
            path.write_text(SAMPLE_RULES, encoding="utf-8")
            return load_announcement_rules(path)

    def test_exclusion_wins_over_inclusion(self) -> None:
        rules = self._rules()
        decision = evaluate_announcement(
            rules,
            "Acquisition update",
            "Closure of Trading Window",
        )
        self.assertEqual(decision.action, ACTION_SKIP)
        self.assertEqual(decision.rule, "excluded:trading_window")

    def test_inclusion_matches_title_and_category(self) -> None:
        rules = self._rules()
        decision = evaluate_announcement(
            rules,
            "Receipt of Purchase Order from client",
            "Announcement under Regulation 30",
        )
        self.assertEqual(decision.action, ACTION_DOWNLOAD)
        self.assertEqual(decision.rule, "order_received")

    def test_unmatched_announcement_uses_default_skip(self) -> None:
        rules = self._rules()
        decision = evaluate_announcement(
            rules, "Newspaper advertisement", "Routine compliance"
        )
        self.assertEqual(decision.action, ACTION_SKIP)
        self.assertEqual(decision.rule, "default")


if __name__ == "__main__":
    unittest.main()
