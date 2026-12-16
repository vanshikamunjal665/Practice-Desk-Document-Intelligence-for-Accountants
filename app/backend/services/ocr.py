"""Tesseract OCR wrapper with Pillow preprocessing and bounded rotation checks.

Only invoked when a page has little or no selectable text, or an image is
uploaded. Low-confidence words are returned as review warnings; text is never
guessed or "corrected".
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pytesseract import Output

from .. import config

pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_CMD

MIN_CONFIDENCE = 55
BAD_CONFIDENCE = 35


def tesseract_available() -> bool:
    try:
        version = pytesseract.get_tesseract_version()
        return bool(version)
    except Exception:
        return False


def preprocess(image: Image.Image) -> Image.Image:
    """Cheap, deterministic improvements: grayscale, contrast, slight sharpen."""
    grey = ImageOps.grayscale(image)
    grey = ImageOps.autocontrast(grey, cutoff=1)
    if grey.width < 1400:
        scale = min(2.0, 1600 / max(grey.width, 1))
        grey = grey.resize(
            (max(1, int(grey.width * scale)), max(1, int(grey.height * scale))),
            Image.Resampling.LANCZOS,
        )
    grey = grey.filter(ImageFilter.MedianFilter(size=3))
    grey = ImageEnhance.Sharpness(grey).enhance(1.2)
    return grey.filter(ImageFilter.UnsharpMask(radius=1, percent=120, threshold=3))


def _rotate(image: Image.Image, degrees: int) -> Image.Image:
    if degrees % 360 == 0:
        return image
    return image.rotate(degrees, expand=True, fillcolor="white")


def detect_rotation(image: Image.Image) -> int:
    """Use Tesseract OSD when available; otherwise return 0 (fallback tries 90s)."""
    try:
        osd = pytesseract.image_to_osd(image, output_type=Output.DICT)
        angle = int(osd.get("rotate", 0))
        return angle if angle in (0, 90, 180, 270) else 0
    except Exception:
        return 0


def _data(image: Image.Image) -> dict[str, Any]:
    return pytesseract.image_to_data(
        image, config="--psm 6", output_type=Output.DICT, lang="eng"
    )


def _line_confidence(words: list[dict[str, Any]]) -> float:
    scores = [w["conf"] for w in words if w["conf"] > 0]
    return sum(scores) / len(scores) if scores else 0.0


def ocr_image(
    image: Image.Image,
    page_number: int,
    document_id: int,
    page_width: float | None = None,
    page_height: float | None = None,
    try_rotations: bool = True,
) -> dict[str, Any]:
    """OCR one image and return lines, bboxes, warnings and full text.

    Bboxes are in image pixels; callers can scale them to PDF points using the
    page dimensions. Rotations are limited to the four right angles.
    """
    image = preprocess(image)
    candidates: list[tuple[float, int, Image.Image, dict[str, Any]]] = []

    angles = [detect_rotation(image)]
    primary = _rotate(image, angles[0])
    data = _data(primary)
    primary_words = [
        {
            "text": str(data["text"][i]).strip(),
            "conf": float(data["conf"][i]),
            "bbox": [
                int(data["left"][i]),
                int(data["top"][i]),
                int(data["left"][i] + data["width"][i]),
                int(data["top"][i] + data["height"][i]),
            ],
            "key": f"{data['block_num'][i]}-{data['par_num'][i]}-{data['line_num'][i]}",
        }
        for i in range(len(data["text"]))
        if str(data["text"][i]).strip()
    ]
    candidates.append((_line_confidence(primary_words), angles[0], primary, data))

    # If the detected orientation looks unreliable, try the other right angles.
    # This is bounded to at most three extra passes per page.
    if try_rotations and _line_confidence(primary_words) < BAD_CONFIDENCE:
        for angle in (90, 180, 270):
            if angle == angles[0]:
                continue
            rotated = _rotate(image, angle)
            rotated_data = _data(rotated)
            words = [
                float(rotated_data["conf"][i])
                for i in range(len(rotated_data["text"]))
                if str(rotated_data["text"][i]).strip()
                and float(rotated_data["conf"][i]) > 0
            ]
            score = sum(words) / len(words) if words else 0.0
            candidates.append((score, angle, rotated, rotated_data))
            if score >= 65:
                break

    score, angle, chosen, data = max(candidates, key=lambda item: item[0])
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for i in range(len(data["text"])):
        text = str(data["text"][i]).strip()
        if not text:
            continue
        conf = float(data["conf"][i])
        key = f"{data['block_num'][i]}-{data['par_num'][i]}-{data['line_num'][i]}"
        groups[key].append(
            {
                "text": text,
                "conf": conf,
                "bbox": [
                    int(data["left"][i]),
                    int(data["top"][i]),
                    int(data["left"][i] + data["width"][i]),
                    int(data["top"][i] + data["height"][i]),
                ],
            }
        )

    lines: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for key in groups:
        words = groups[key]
        words.sort(key=lambda w: w["bbox"][0])
        text = " ".join(w["text"] for w in words)
        bbox = [
            min(w["bbox"][0] for w in words),
            min(w["bbox"][1] for w in words),
            max(w["bbox"][2] for w in words),
            max(w["bbox"][3] for w in words),
        ]
        if page_width and page_height and chosen.width and chosen.height:
            sx, sy = page_width / chosen.width, page_height / chosen.height
            bbox = [
                round(bbox[0] * sx),
                round(bbox[1] * sy),
                round(bbox[2] * sx),
                round(bbox[3] * sy),
            ]
        lines.append({"text": text, "bbox": bbox, "source": "ocr"})
        low = [w for w in words if 0 < w["conf"] < MIN_CONFIDENCE]
        if low:
            warnings.append(
                {
                    "code": "AMBIGUOUS_OCR_REGION",
                    "message": "Low-confidence OCR words; review the source image.",
                    "page": page_number,
                    "bbox": bbox,
                    "sample": " ".join(w["text"] for w in low[:6]),
                }
            )

    if not lines:
        warnings.append(
            {
                "code": "UNREADABLE_PAGE",
                "message": "No legible text was detected by OCR.",
                "page": page_number,
                "bbox": [],
            }
        )

    if angle:
        warnings.append(
            {
                "code": "ROTATION_CORRECTED",
                "message": f"Page was rotated {angle} degrees before OCR.",
                "page": page_number,
                "bbox": [],
            }
        )

    lines.sort(key=lambda line: (line["bbox"][1], line["bbox"][0]))
    return {
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
        "warnings": warnings,
        "source_type": "ocr",
        "rotation": angle,
        "mean_confidence": round(score, 1),
    }
