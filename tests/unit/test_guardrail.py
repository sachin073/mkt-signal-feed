import unittest

from signalfeed.guardrail import (
    REDACTED,
    SecretLeakError,
    find_secrets,
    prepare_llm_text,
    redact_secrets,
)


class GuardrailTest(unittest.TestCase):
    def test_blocks_telegram_token_and_env_lines(self) -> None:
        text = (
            "TELEGRAM_BOT_TOKEN=123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw\n"
            "summary: Q4 profit up"
        )
        self.assertTrue(find_secrets(text))
        with self.assertRaises(SecretLeakError):
            prepare_llm_text(text)

    def test_blocks_known_secret_value_from_config(self) -> None:
        text = "Bearer my-secret-value-123 please summarise"
        with self.assertRaises(SecretLeakError):
            prepare_llm_text(text, secret_values=["my-secret-value-123"])

    def test_redacts_secrets_and_keeps_post_text(self) -> None:
        text = "Draft: key sk-abcdefghijklmnopqrstuvwx and RELIANCE results"
        clean = redact_secrets(text)
        self.assertIn(REDACTED, clean)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwx", clean)
        self.assertIn("RELIANCE results", clean)
        self.assertEqual(find_secrets(clean), [])

    def test_approved_text_passes(self) -> None:
        text = "hf_abcdefghijklmnopqrstuvwx"
        self.assertEqual(prepare_llm_text(text, approved=True), text)

    def test_normal_post_text_passes(self) -> None:
        text = "RELIANCE Q4 results beat estimates. Target: 1450."
        self.assertEqual(prepare_llm_text(text), text)


if __name__ == "__main__":
    unittest.main()
