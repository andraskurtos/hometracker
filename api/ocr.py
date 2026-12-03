import subprocess
import time
from PIL import Image, ImageOps
import pytesseract

from config import OCR_LANG

MAX_OCR_DIMENSION = 2400
TESSERACT_CONFIG = "--psm 6"


class OCRError(Exception):
    """Base error for receipt OCR extraction failures."""


class EmptyOCRError(OCRError):
    """Raised when OCR completes but extracts no readable text."""


class MissingOCRLanguageError(OCRError):
    """Raised when Tesseract is missing a requested language data pack."""


def _get_installed_languages() -> set[str]:
    """Query Tesseract for currently installed language packs without stale caching."""
    cmd = [pytesseract.pytesseract.tesseract_cmd, "--list-langs"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise OCRError(
            "Tesseract binary not found. Install tesseract-ocr (and tesseract-ocr-hun for Hungarian receipts)."
        ) from exc

    if result.returncode != 0:
        details = (result.stderr or result.stdout or "").strip()
        raise OCRError(f"Failed to list Tesseract languages: {details}")

    combined = f"{result.stdout or ''}\n{result.stderr or ''}"
    languages: set[str] = set()
    for line in combined.splitlines():
        token = line.strip()
        if not token or token.lower().startswith("list of available languages"):
            continue
        languages.add(token)
    return languages


def _ensure_languages_installed(lang: str) -> None:
    requested = [part.strip() for part in lang.split("+") if part.strip()]
    if not requested:
        return
    installed = _get_installed_languages()
    missing = [code for code in requested if code not in installed]
    if missing:
        missing_str = ", ".join(missing)
        raise MissingOCRLanguageError(
            f"Tesseract language data missing for: {missing_str} (requested '{lang}'). "
            f"Install tesseract-ocr-hun on the host or Docker image."
        )


def extract_text(image_file_object, lang: str = OCR_LANG) -> tuple[str, int]:
    """Extract receipt text using local Tesseract OCR with light preprocessing.

    Returns a tuple of (cleaned_text, ocr_duration_ms).
    """
    _ensure_languages_installed(lang)

    if hasattr(image_file_object, "seek"):
        image_file_object.seek(0)

    img = Image.open(image_file_object)
    img = ImageOps.exif_transpose(img)
    img = img.convert("L")
    img = ImageOps.autocontrast(img)
    if max(img.size) > MAX_OCR_DIMENSION:
        img.thumbnail((MAX_OCR_DIMENSION, MAX_OCR_DIMENSION))

    start = time.perf_counter()
    try:
        raw_text = pytesseract.image_to_string(img, lang=lang, config=TESSERACT_CONFIG)
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRError(
            "Tesseract binary not found. Install tesseract-ocr (and tesseract-ocr-hun for Hungarian receipts)."
        ) from exc
    except pytesseract.TesseractError as exc:
        message = str(exc)
        lowered = message.lower()
        if "traineddata" in lowered or "failed loading language" in lowered:
            raise MissingOCRLanguageError(
                f"Tesseract language data for '{lang}' is missing. Install tesseract-ocr-hun on the host or Docker image. Details: {message}"
            ) from exc
        raise OCRError(f"Tesseract OCR failed: {message}") from exc
    duration_ms = int(round((time.perf_counter() - start) * 1000))

    cleaned = raw_text.strip()
    if not cleaned:
        raise EmptyOCRError("OCR extracted no readable text from the image.")

    return cleaned, duration_ms
