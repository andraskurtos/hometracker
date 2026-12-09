import math
from pathlib import Path
import statistics
import subprocess
import time
import urllib.request
import cv2
import numpy as np
from PIL import Image, ImageOps
import pytesseract

from config import DEFAULT_OCR_ENGINE, OCR_LANG, logger

MAX_OCR_DIMENSION = 2400
TESSERACT_CONFIG = "--psm 6"
SUPPORTED_OCR_ENGINES = ("rapidocr", "tesseract")

_MODEL_DIR = Path(__file__).resolve().parent / "models" / "rapidocr"
_HF_MODEL_BASE = "https://huggingface.co/ogkalu/ppocr-v5-onnx/resolve/main"
_RAPIDOCR_FILES = {
    "det": "ch_PP-OCRv5_mobile_det.onnx",
    "rec": "latin_PP-OCRv5_rec_mobile_infer.onnx",
    "dict": "ppocrv5_latin_dict.txt",
}

_rapidocr_engine = None


class OCRError(Exception):
    """Base error for receipt OCR extraction failures."""


class EmptyOCRError(OCRError):
    """Raised when OCR completes but extracts no readable text."""


class MissingOCRLanguageError(OCRError):
    """Raised when Tesseract is missing a requested language data pack."""


def _ensure_rapidocr_models() -> dict[str, Path]:
    """Ensure PP-OCRv5 Latin ONNX weights exist locally, downloading from HuggingFace if missing."""
    _MODEL_DIR.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for key, filename in _RAPIDOCR_FILES.items():
        target = _MODEL_DIR / filename
        if not target.exists() or target.stat().st_size == 0:
            url = f"{_HF_MODEL_BASE}/{filename}"
            logger.info(f"[ocr:rapidocr] Downloading {filename} from HuggingFace...")
            tmp_path = target.with_suffix(target.suffix + ".part")
            try:
                urllib.request.urlretrieve(url, tmp_path)
                tmp_path.replace(target)
            except Exception as exc:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise OCRError(f"Failed to download RapidOCR model '{filename}' from {url}: {exc}") from exc
        paths[key] = target
    return paths


def _get_rapidocr_engine():
    """Lazily initialize and cache the RapidOCR PP-OCRv5 Latin ONNX engine."""
    global _rapidocr_engine
    if _rapidocr_engine is not None:
        return _rapidocr_engine

    from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

    model_paths = _ensure_rapidocr_models()
    _rapidocr_engine = RapidOCR(
        params={
            "Global.use_cls": False,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Det.model_path": str(model_paths["det"]),
            "Det.limit_side_len": 1600,
            "Det.box_thresh": 0.45,
            "Det.unclip_ratio": 1.6,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.LATIN,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.model_path": str(model_paths["rec"]),
            "Rec.rec_keys_path": str(model_paths["dict"]),
        }
    )
    return _rapidocr_engine


def reconstruct_spatial_layout(boxes, texts) -> str:
    """Reconstruct aligned 2D receipt rows and columns from OCR polygon bounding boxes.

    Estimates global receipt tilt from the median text-line baseline angle, rotates
    all polygon coordinates into a deskewed frame so tilted/curved photos never shift
    right-aligned prices onto neighboring rows, clusters into visual rows, and pads
    horizontal column gaps.
    """
    if boxes is None or texts is None:
        return ""

    raw_items = []
    baseline_angles: list[float] = []
    for box, text in zip(boxes, texts):
        cleaned = str(text).strip()
        if not cleaned:
            continue
        pts = [(float(pt[0]), float(pt[1])) for pt in box]
        if len(pts) >= 4:
            dx = pts[1][0] - pts[0][0]
            dy = pts[1][1] - pts[0][1]
            top_len = math.hypot(dx, dy)
            side_len = max(1.0, math.hypot(pts[3][0] - pts[0][0], pts[3][1] - pts[0][1]))
            if top_len >= 2.2 * side_len and top_len > 20.0:
                angle = math.atan2(dy, dx)
                if abs(angle) <= math.radians(25.0):
                    baseline_angles.append(angle)
        raw_items.append((pts, cleaned))

    if not raw_items:
        return ""

    skew_angle = statistics.median(baseline_angles) if baseline_angles else 0.0
    cos_t = math.cos(-skew_angle)
    sin_t = math.sin(-skew_angle)

    detections = []
    for pts, cleaned in raw_items:
        rot_pts = [(x * cos_t - y * sin_t, x * sin_t + y * cos_t) for x, y in pts]
        xs = [p[0] for p in rot_pts]
        ys = [p[1] for p in rot_pts]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        height = max(1.0, y_max - y_min)
        width = max(1.0, x_max - x_min)
        detections.append({
            "x_min": x_min,
            "x_max": x_max,
            "y_min": y_min,
            "y_max": y_max,
            "y_center": (y_min + y_max) / 2.0,
            "height": height,
            "width": width,
            "text": cleaned,
        })

    median_height = statistics.median(d["height"] for d in detections)
    char_widths = [d["width"] / len(d["text"]) for d in detections if len(d["text"]) > 0]
    char_w = max(1.0, statistics.median(char_widths) if char_widths else median_height * 0.5)

    # Sort top-to-bottom, then cluster into visual lines
    detections.sort(key=lambda d: (d["y_center"], d["x_min"]))
    rows: list[list[dict]] = []
    for det in detections:
        if not rows:
            rows.append([det])
            continue
        last_row = rows[-1]
        row_y = sum(item["y_center"] for item in last_row) / len(last_row)
        row_h = max(median_height, statistics.median(item["height"] for item in last_row))
        if abs(det["y_center"] - row_y) <= 0.55 * row_h:
            last_row.append(det)
        else:
            rows.append([det])

    global_x_min = min(d["x_min"] for d in detections)
    lines: list[str] = []
    for row in rows:
        row.sort(key=lambda d: d["x_min"])
        parts: list[str] = []
        cursor_col = 0
        for idx, item in enumerate(row):
            target_col = max(0, int(round((item["x_min"] - global_x_min) / char_w)))
            if idx == 0:
                # Avoid huge leading indent; preserve slight visual indent only if small
                lead = min(target_col, 4)
                if lead > 0:
                    parts.append(" " * lead)
                    cursor_col = lead
            else:
                prev = row[idx - 1]
                pixel_gap = item["x_min"] - prev["x_max"]
                if pixel_gap <= 1.6 * char_w:
                    pad = 1
                else:
                    gap_cols = max(2, target_col - cursor_col, int(round(pixel_gap / char_w)))
                    pad = min(gap_cols, 24)
                parts.append(" " * pad)
                cursor_col += pad
            parts.append(item["text"])
            cursor_col += len(item["text"])
        lines.append("".join(parts).rstrip())

    return "\n".join(line for line in lines if line.strip())


def _preprocess_for_rapidocr(image_file_object) -> np.ndarray:
    if hasattr(image_file_object, "seek"):
        image_file_object.seek(0)

    img = Image.open(image_file_object)
    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        img = img.convert("RGB")
    if max(img.size) > MAX_OCR_DIMENSION:
        img.thumbnail((MAX_OCR_DIMENSION, MAX_OCR_DIMENSION))

    # Gentle local contrast normalization (LAB CLAHE) rescues uneven phone shadows
    # on thermal receipts without destroying faint strokes like global binarization.
    rgb = np.array(img)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_norm = clahe.apply(l_chan)
    enhanced_bgr = cv2.cvtColor(cv2.merge((l_norm, a_chan, b_chan)), cv2.COLOR_LAB2BGR)
    return enhanced_bgr


def _extract_with_rapidocr(image_file_object) -> tuple[str, int]:
    img_bgr = _preprocess_for_rapidocr(image_file_object)
    engine = _get_rapidocr_engine()

    start = time.perf_counter()
    try:
        result = engine(img_bgr)
    except Exception as exc:
        raise OCRError(f"RapidOCR failed: {exc}") from exc
    duration_ms = int(round((time.perf_counter() - start) * 1000))

    boxes = getattr(result, "boxes", None)
    txts = getattr(result, "txts", None)
    layout_text = reconstruct_spatial_layout(boxes, txts).strip()
    if not layout_text:
        raise EmptyOCRError("OCR extracted no readable text from the image.")

    return layout_text, duration_ms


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


def _extract_with_tesseract(image_file_object, lang: str) -> tuple[str, int]:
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


def extract_text(
    image_file_object,
    lang: str = OCR_LANG,
    engine: str | None = None,
) -> tuple[str, int]:
    """Extract receipt text using the selected OCR engine ('rapidocr' or 'tesseract').

    Returns a tuple of (text, ocr_duration_ms).
    """
    selected = (engine or DEFAULT_OCR_ENGINE).strip().lower()
    if selected == "rapidocr":
        return _extract_with_rapidocr(image_file_object)
    if selected == "tesseract":
        return _extract_with_tesseract(image_file_object, lang=lang)
    raise ValueError(f"Unsupported OCR engine '{selected}'. Expected one of: {', '.join(SUPPORTED_OCR_ENGINES)}")
