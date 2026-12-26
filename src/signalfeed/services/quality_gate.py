"""Zero-LLM quality gate: measure page image + extracted text, flag weak pages.

This is a fast extraction-completeness detector, not a semantic checker.
It uses Python and OpenCV only. No LLM or VLM is called here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from signalfeed.config import QualityGateConfig

GATE_PASS = "PASS"
GATE_RETRY = "RETRY"
GATE_BLANK = "BLANK"
GATE_OFF = "OFF"
GATE_UNAVAILABLE = "UNAVAILABLE"

RENDER_DPI = 120
MAX_IMAGE_SIDE = 1600
DARK_PIXEL_MAX = 128
WHITE_PIXEL_MIN = 245
NON_WHITE_MAX = 240
MIN_COMPONENT_AREA = 4
GRAPHIC_AREA_RATIO = 0.01
IMAGE_RE = re.compile(r"<!--\s*image\s*-->|!\[[^\]]*\]\([^)]*\)", re.I)
WORD_RE = re.compile(r"\b\w+\b")
ALNUM_RE = re.compile(r"\w")
SEPARATOR_CELL_RE = re.compile(r":?-{2,}:?")


@dataclass(frozen=True, slots=True)
class ImageMetrics:
    dark_pixel_ratio: float
    white_pixel_ratio: float
    connected_component_count: int
    estimated_text_region_count: int
    number_of_detected_images: int
    large_graphic_area_ratio: float


@dataclass(frozen=True, slots=True)
class TextMetrics:
    meaningful_text_lines: int
    extracted_character_count: int
    extracted_word_count: int
    number_of_detected_tables: int
    extracted_table_rows: int
    empty_table_cell_ratio: float
    number_of_extracted_figures: int


@dataclass(frozen=True, slots=True)
class GateResult:
    status: str
    triggered_rules: tuple[str, ...] = ()
    measurements: dict[str, float] = field(default_factory=dict)

    def reply(self) -> str:
        """Return a short gate reply for the page report."""
        if self.status == GATE_RETRY and self.triggered_rules:
            return f"gate: RETRY [{', '.join(self.triggered_rules)}]"
        if self.status == GATE_OFF:
            return "gate: off"
        if self.status == GATE_UNAVAILABLE:
            return "gate: unavailable"
        return f"gate: {self.status}"


def load_page_image(page_path: Path) -> Image.Image:
    """Load the page image. PDF pages are rendered, image files are opened."""
    if page_path.suffix.lower() == ".pdf":
        import pypdfium2 as pdfium

        source = pdfium.PdfDocument(str(page_path))
        try:
            page = source[0]
            bitmap = page.render(scale=RENDER_DPI / 72.0)
            try:
                image = bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
        finally:
            source.close()
    else:
        with Image.open(page_path) as opened:
            image = opened.convert("RGB")
    width, height = image.size
    longest = max(width, height)
    if longest > MAX_IMAGE_SIDE:
        scale = MAX_IMAGE_SIDE / float(longest)
        image = image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale)))
        )
    return image


def measure_image(image: Image.Image) -> ImageMetrics:
    """Measure pixel ratios and text-like / graphic regions with OpenCV."""
    gray = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    height, width = gray.shape[:2]
    image_area = float(height * width)
    dark_ratio = float(np.count_nonzero(gray < DARK_PIXEL_MAX) / image_area)
    white_ratio = float(np.count_nonzero(gray > WHITE_PIXEL_MIN) / image_area)

    binary = cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_MEAN_C,
        cv2.THRESH_BINARY_INV,
        15,
        10,
    )
    # Adaptive threshold keeps edges. Solid dark shapes (charts, photos) need
    # a plain non-white mask so connected components cover the full shape.
    non_white = np.where(gray < NON_WHITE_MAX, 255, 0).astype(np.uint8)
    binary = cv2.bitwise_or(binary, non_white)
    margin = max(2, int(0.01 * min(height, width)))
    if margin * 2 < min(height, width):
        binary[:margin, :] = 0
        binary[height - margin :, :] = 0
        binary[:, :margin] = 0
        binary[:, width - margin :] = 0

    count, _, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    components = 0
    text_regions = 0
    graphic_regions = 0
    graphic_area = 0.0
    for index in range(1, count):
        x, y, comp_width, comp_height, area = (
            int(value) for value in stats[index]
        )
        if area < MIN_COMPONENT_AREA:
            continue
        area_ratio = area / image_area
        aspect = comp_width / float(max(comp_height, 1))
        touches_border = (
            x <= margin and y <= margin
        ) or (
            x + comp_width >= width - margin and y + comp_height >= height - margin
        )
        if touches_border and area_ratio > 0.5:
            continue
        components += 1
        is_text_like = (
            3 <= comp_height <= int(0.08 * height)
            and 3 <= comp_width <= int(0.95 * width)
            and 0.02 <= aspect <= 120
            and area_ratio <= GRAPHIC_AREA_RATIO
        )
        if is_text_like:
            text_regions += 1
        elif area_ratio >= GRAPHIC_AREA_RATIO:
            graphic_regions += 1
            graphic_area += area_ratio
    return ImageMetrics(
        dark_pixel_ratio=round(dark_ratio, 4),
        white_pixel_ratio=round(white_ratio, 4),
        connected_component_count=components,
        estimated_text_region_count=text_regions,
        number_of_detected_images=graphic_regions,
        large_graphic_area_ratio=round(min(graphic_area, 1.0), 4),
    )


def _table_stats(lines: list[str]) -> tuple[int, int, float]:
    """Return (tables, rows, empty_cell_ratio) from Markdown pipe tables."""
    tables = 0
    rows = 0
    empty_cells = 0
    total_cells = 0
    in_table = False
    for line in lines:
        stripped = line.strip()
        is_row = stripped.startswith("|") and stripped.endswith("|")
        if not is_row or len(stripped) <= 2:
            in_table = False
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        filled = [cell for cell in cells if cell]
        if filled and all(
            SEPARATOR_CELL_RE.fullmatch(cell.replace(" ", "")) for cell in filled
        ):
            continue
        if not in_table:
            in_table = True
            tables += 1
        rows += 1
        for cell in cells:
            total_cells += 1
            if not cell or cell.lower() in {"-", "n/a"}:
                empty_cells += 1
    ratio = empty_cells / total_cells if total_cells else 0.0
    return tables, rows, round(ratio, 4)


def measure_text(text: str) -> TextMetrics:
    """Measure the extracted text: lines, words, tables and figures."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    meaningful_lines = sum(
        1 for line in lines if len(ALNUM_RE.findall(line)) >= 2
    )
    characters = len(re.sub(r"\s+", "", text))
    words = len(WORD_RE.findall(text))
    tables, table_rows, empty_ratio = _table_stats(lines)
    figures = len(IMAGE_RE.findall(text))
    return TextMetrics(
        meaningful_text_lines=meaningful_lines,
        extracted_character_count=characters,
        extracted_word_count=words,
        number_of_detected_tables=tables,
        extracted_table_rows=table_rows,
        empty_table_cell_ratio=empty_ratio,
        number_of_extracted_figures=figures,
    )


def evaluate_gate(
    text: str,
    image_metrics: ImageMetrics,
    config: QualityGateConfig,
) -> GateResult:
    """Apply the configured rules and return the gate status and reply."""
    if not config.enabled:
        return GateResult(GATE_OFF)
    text_metrics = measure_text(text)
    measurements: dict[str, float] = {
        "meaningful_text_lines": float(text_metrics.meaningful_text_lines),
        "extracted_character_count": float(
            text_metrics.extracted_character_count
        ),
        "extracted_word_count": float(text_metrics.extracted_word_count),
        "dark_pixel_ratio": image_metrics.dark_pixel_ratio,
        "white_pixel_ratio": image_metrics.white_pixel_ratio,
        "connected_component_count": float(
            image_metrics.connected_component_count
        ),
        "estimated_text_region_count": float(
            image_metrics.estimated_text_region_count
        ),
        "number_of_detected_images": float(
            image_metrics.number_of_detected_images
        ),
        "number_of_detected_tables": float(
            text_metrics.number_of_detected_tables
        ),
        "extracted_table_rows": float(text_metrics.extracted_table_rows),
        "number_of_extracted_figures": float(
            text_metrics.number_of_extracted_figures
        ),
        "empty_table_cell_ratio": text_metrics.empty_table_cell_ratio,
    }
    if (
        text_metrics.extracted_character_count == 0
        and image_metrics.dark_pixel_ratio < config.blank_dark_pixel_ratio
    ):
        return GateResult(GATE_BLANK, measurements=measurements)

    rules: list[str] = []
    if text_metrics.extracted_character_count == 0:
        rules.append("zero_characters")
    if text_metrics.meaningful_text_lines < config.min_text_lines:
        rules.append("low_text_lines")
    if (
        image_metrics.dark_pixel_ratio >= config.high_dark_pixel_ratio
        and text_metrics.extracted_word_count < config.high_visual_max_words
    ):
        rules.append("high_visual_density_low_text")
    if (
        text_metrics.number_of_detected_tables > 0
        and text_metrics.extracted_table_rows < config.min_table_rows
    ):
        rules.append("table_without_rows")
    if (
        text_metrics.number_of_detected_tables > 0
        and text_metrics.empty_table_cell_ratio
        > config.max_empty_table_cell_ratio
    ):
        rules.append("empty_table_cells")
    if (
        image_metrics.large_graphic_area_ratio
        >= config.large_graphic_area_ratio
        and text_metrics.extracted_character_count
        < config.low_chars_for_visual
    ):
        rules.append("dark_regions_low_text")
    status = GATE_RETRY if rules else GATE_PASS
    return GateResult(status, tuple(rules), measurements)
