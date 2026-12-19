"""Real Docling OCR tests for PDF and image posts (M3).

PDFs are made like slide exports: title + bullets, table, chart, multi-slide,
and a scanned image-only PDF. Images are cards and tables with information.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.digest import build_digest
from signalfeed.services.ocr import extract_text, run_ocr

FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


def _font(size: int) -> ImageFont.ImageFont:
    for path in FONT_PATHS:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def make_slide_pdf(path: Path, title: str, bullets: list[str]) -> Path:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    pdf.setFont("Helvetica-Bold", 26)
    pdf.drawString(72, 760, title)
    pdf.setFont("Helvetica", 16)
    y = 700
    for bullet in bullets:
        pdf.drawString(90, y, f"- {bullet}")
        y -= 32
    pdf.save()
    return path


def make_table_pdf(path: Path) -> Path:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(72, 760, "STOCK SCREEN 19 DEC 2026")
    rows = [
        ("Stock", "Price", "Change"),
        ("RELIANCE", "1450", "+2.5%"),
        ("TCS", "3890", "-0.8%"),
        ("INFY", "1675", "+1.1%"),
    ]
    y = 700
    for row in rows:
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawString(72, y, row[0])
        pdf.drawString(250, y, row[1])
        pdf.drawString(380, y, row[2])
        pdf.line(72, y - 8, 500, y - 8)
        y -= 40
    pdf.save()
    return path


def make_chart_pdf(path: Path) -> Path:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(72, 760, "INDEX PERFORMANCE 2026")
    bars = [("NIFTY 24850", 120), ("SENSEX 81400", 200), ("BANKNIFTY 53120", 160)]
    x = 90
    for label, height in bars:
        pdf.setFillColorRGB(0.2, 0.4, 0.8)
        pdf.rect(x, 420, 90, height, fill=1, stroke=0)
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica", 13)
        pdf.drawString(x, 400, label)
        x += 150
    pdf.save()
    return path


def make_multi_slide_pdf(path: Path) -> Path:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    slides = [
        ("Q1 OUTLOOK ALPHA", ["Auto sales grow 9 percent"]),
        ("Q2 OUTLOOK BETA", ["Exports rise in December"]),
        ("Q3 OUTLOOK GAMMA", ["Capex plan stays on track"]),
    ]
    for title, bullets in slides:
        pdf.setFont("Helvetica-Bold", 26)
        pdf.drawString(72, 760, title)
        pdf.setFont("Helvetica", 16)
        y = 700
        for bullet in bullets:
            pdf.drawString(90, y, f"- {bullet}")
            y -= 32
        pdf.showPage()
    pdf.save()
    return path


def make_news_card_png(path: Path) -> Path:
    image = Image.new("RGB", (1100, 700), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 1100, 180], fill=(20, 40, 90))
    draw.text((50, 50), "MARKET FLASH", fill="white", font=_font(72))
    draw.text((50, 240), "NIFTY HITS NEW HIGH 24850", fill="black", font=_font(56))
    draw.text((50, 340), "RELIANCE UP 3 PERCENT", fill="black", font=_font(56))
    draw.text((50, 440), "BANKING STOCKS LEAD GAINS", fill="black", font=_font(44))
    image.save(path)
    return path


def make_price_table_png(path: Path) -> Path:
    image = Image.new("RGB", (1000, 620), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 30), "TOP GAINERS", fill="black", font=_font(64))
    rows = [
        ("STOCK", "PRICE"),
        ("RELIANCE", "1450"),
        ("TCS", "3890"),
        ("HDFC", "1720"),
    ]
    y = 150
    for left, right in rows:
        draw.text((60, y), left, fill="black", font=_font(56))
        draw.text((620, y), right, fill="black", font=_font(56))
        draw.line([40, y + 76, 960, y + 76], fill="gray", width=3)
        y += 105
    image.save(path)
    return path


def make_scanned_pdf(path: Path, tmp_dir: Path) -> Path:
    """Make an image-only PDF, like a scanned slide. Needs OCR."""
    image_path = tmp_dir / "_scanned_slide.png"
    image = Image.new("RGB", (1100, 800), "white")
    draw = ImageDraw.Draw(image)
    draw.text((50, 60), "QUARTERLY REPORT", fill="black", font=_font(72))
    draw.text((50, 200), "REVENUE 45200 CRORE", fill="black", font=_font(60))
    draw.text((50, 320), "MARGIN EXPANDS TO 18 PERCENT", fill="black", font=_font(52))
    draw.text((50, 440), "DEBT REDUCED THIS YEAR", fill="black", font=_font(52))
    image.save(image_path)
    Image.open(image_path).convert("RGB").save(path, "PDF", resolution=150.0)
    image_path.unlink()
    return path


def normalize(text: str) -> str:
    return " ".join(text.upper().split())


class RealOcrTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def assertOcrContains(self, text: str, *tokens: str) -> None:
        norm = normalize(text)
        for token in tokens:
            self.assertIn(token, norm, f"OCR text: {norm!r}")

    # --- PDF, like slides exported from PowerPoint ---

    def test_pdf_slide_title_and_bullets(self) -> None:
        path = make_slide_pdf(
            self.tmp_dir / "slide_bullets.pdf",
            "RELIANCE Q4 RESULTS",
            [
                "Net profit up 12 percent",
                "Board approves dividend of 8 rupees",
            ],
        )
        text = extract_text(path)
        self.assertOcrContains(
            text, "RELIANCE", "Q4 RESULTS", "NET PROFIT", "12 PERCENT", "DIVIDEND"
        )

    def test_pdf_slide_table(self) -> None:
        path = make_table_pdf(self.tmp_dir / "slide_table.pdf")
        text = extract_text(path)
        self.assertOcrContains(
            text, "STOCK SCREEN", "RELIANCE", "1450", "TCS", "3890", "INFY", "1675"
        )

    def test_pdf_slide_chart(self) -> None:
        path = make_chart_pdf(self.tmp_dir / "slide_chart.pdf")
        text = extract_text(path)
        self.assertOcrContains(
            text, "INDEX PERFORMANCE 2026", "NIFTY", "24850", "SENSEX", "81400"
        )

    def test_pdf_multi_slide(self) -> None:
        path = make_multi_slide_pdf(self.tmp_dir / "slides_multi.pdf")
        text = extract_text(path)
        self.assertOcrContains(
            text,
            "Q1 OUTLOOK ALPHA",
            "AUTO SALES GROW 9 PERCENT",
            "Q2 OUTLOOK BETA",
            "EXPORTS RISE",
            "Q3 OUTLOOK GAMMA",
            "CAPEX PLAN",
        )

    def test_scanned_image_pdf_uses_ocr(self) -> None:
        path = make_scanned_pdf(self.tmp_dir / "scanned_slide.pdf", self.tmp_dir)
        text = extract_text(path)
        self.assertOcrContains(
            text, "QUARTERLY REPORT", "REVENUE", "45200", "MARGIN", "18 PERCENT"
        )

    # --- Images with information ---

    def test_image_news_card(self) -> None:
        path = make_news_card_png(self.tmp_dir / "news_card.png")
        text = extract_text(path)
        self.assertOcrContains(
            text, "MARKET FLASH", "NIFTY", "24850", "RELIANCE", "BANKING"
        )

    def test_image_price_table(self) -> None:
        path = make_price_table_png(self.tmp_dir / "price_table.png")
        text = extract_text(path)
        self.assertOcrContains(
            text, "TOP GAINERS", "STOCK", "PRICE", "RELIANCE", "1450", "TCS", "3890"
        )

    # --- End to end OCR step into store and digest ---

    def test_run_ocr_saves_real_pdf_text_for_digest(self) -> None:
        path = make_slide_pdf(
            self.tmp_dir / "post.pdf",
            "TCS BUYBACK",
            ["Board approves buyback of 10000 crore"],
        )
        payload = path.read_bytes()

        class FakeClient:
            def get_file(self, file_id: str) -> str:
                return "documents/post.pdf"

            def download_file(self, file_path: str, dest: Path) -> Path:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
                return dest

        with Store(Path(self.tmp_dir) / "test.db") as store:
            store.save_raw_posts(
                [
                    RawPost(
                        channel="@alpha_stocks",
                        message_id=1,
                        posted_at=datetime(
                            2026, 12, 19, 8, 0, tzinfo=timezone.utc
                        ),
                        text="",
                        media_kind="document",
                        file_name="post.pdf",
                        file_id="doc-1",
                    )
                ]
            )
            result = run_ocr(store, FakeClient(), self.tmp_dir / "media")
            self.assertEqual(result.processed, 1)
            self.assertEqual(result.failed, 0)
            post = store.list_raw_posts()[0]
            self.assertOcrContains(post.ocr_text, "TCS BUYBACK", "10000 CRORE")
            digest_text = build_digest([post])[0].text
            self.assertIn("[PDF] post.pdf", digest_text)
            self.assertIn("TCS BUYBACK", normalize(digest_text))


if __name__ == "__main__":
    unittest.main()
