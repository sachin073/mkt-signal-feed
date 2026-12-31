"""Zero-LLM quality gate: measure page image + extracted text, flag weak pages.

This is a fast extraction-completeness detector, not a semantic checker.
It uses Python and OpenCV only. No LLM or VLM is called here.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from signalfeed.config import QualityGateConfig
from signalfeed.services.document_types import detect_document_type
from signalfeed.services.markdown_clean import detect_presentation
from signalfeed.services.page_structure import analyze_page_structure

GATE_PASS = "PASS"
GATE_RETRY = "RETRY"
GATE_BLANK = "BLANK"
GATE_OFF = "OFF"
GATE_UNAVAILABLE = "UNAVAILABLE"

_RENDER_LOCK = threading.Lock()
RENDER_DPI = 220
MAX_IMAGE_SIDE = 2600
DARK_PIXEL_MAX = 128
WHITE_PIXEL_MIN = 245
NON_WHITE_MAX = 240
MIN_COMPONENT_AREA = 4
GRAPHIC_AREA_RATIO = 0.01
IMAGE_RE = re.compile(r"<!--\s*image\s*-->|!\[[^\]]*\]\([^)]*\)", re.I)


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
    extracted_character_count: int
    extracted_word_count: int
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

        # pypdfium2 is not safe for concurrent renders. Serialize all PDF
        # page renders in this process so worker threads do not crash.
        with _RENDER_LOCK:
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


def measure_text(text: str) -> TextMetrics:
    """Measure the extracted text: characters, words and figures."""
    characters = len(re.sub(r"\s+", "", text))
    words = len(text.split())
    figures = len(IMAGE_RE.findall(text))
    return TextMetrics(
        extracted_character_count=characters,
        extracted_word_count=words,
        number_of_extracted_figures=figures,
    )


def gate_config_for_file(
    config: QualityGateConfig, file_name: str, caption: str = ""
) -> QualityGateConfig:
    """Turn the gate off when the file type is not in config.doc_types.

    Also mark presentation files, because slides can be mostly blank or
    image-only and must not trigger the low_words rule.
    """
    if not config.enabled:
        return config
    if detect_document_type(file_name) not in config.doc_types:
        return replace(config, enabled=False)
    if detect_presentation(file_name, caption):
        return replace(config, presentation=True)
    return config


def evaluate_gate(
    text: str,
    image_metrics: ImageMetrics,
    config: QualityGateConfig,
    page_number: int = 1,
    total_pages: int = 1,
) -> GateResult:
    """Apply the configured rules and return the gate status and reply."""
    if not config.enabled:
        return GateResult(GATE_OFF)
    text_metrics = measure_text(text)
    measurements: dict[str, float] = {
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
        "number_of_extracted_figures": float(
            text_metrics.number_of_extracted_figures
        ),
    }
    if (
        text_metrics.extracted_character_count == 0
        and image_metrics.dark_pixel_ratio < config.blank_dark_pixel_ratio
    ):
        return GateResult(GATE_BLANK, measurements=measurements)

    structure = analyze_page_structure(text)
    measurements.update(
        {
            "table_count": float(structure.table_count),
            "table_rows": float(structure.table_rows),
            "table_empty_cell_ratio": structure.table_empty_cell_ratio,
            "short_line_ratio": structure.short_line_ratio,
            "glued_numbers": float(structure.glued_numbers),
            "repeated_line_ratio": structure.repeated_line_ratio,
        }
    )

    rules: list[str] = []
    if text_metrics.extracted_character_count == 0:
        rules.append("zero_characters")
    is_first_or_last_page = page_number in (1, total_pages)
    if (
        not config.presentation
        and not is_first_or_last_page
        and text_metrics.extracted_word_count < config.min_words
    ):
        rules.append("low_words")
    if (
        image_metrics.dark_pixel_ratio >= config.high_dark_pixel_ratio
        and text_metrics.extracted_word_count < config.high_visual_max_words
    ):
        rules.append("high_visual_density_low_text")
    if (
        image_metrics.large_graphic_area_ratio
        >= config.large_graphic_area_ratio
        and text_metrics.extracted_character_count
        < config.low_chars_for_visual
    ):
        rules.append("dark_regions_low_text")
    if structure.table_count:
        if structure.table_rows < config.min_table_rows:
            rules.append("table_low_rows")
        if structure.table_empty_cell_ratio > config.max_empty_table_cell_ratio:
            rules.append("table_empty_cells")
        if structure.table_bad_numeric:
            rules.append("table_bad_numeric")
        if structure.table_bad_shape:
            rules.append("table_bad_shape")
    if (
        not config.presentation
        and structure.short_line_ratio > config.max_short_line_ratio
    ):
        rules.append("many_short_lines")
    if structure.glued_numbers:
        rules.append("glued_number")
    if (
        structure.repeated_lines >= 2
        and structure.repeated_line_ratio > config.max_repeated_line_ratio
    ):
        rules.append("repeated_lines")
    status = GATE_RETRY if rules else GATE_PASS
    return GateResult(status, tuple(rules), measurements)
