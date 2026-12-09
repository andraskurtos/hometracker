import io
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import pytesseract

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("DB_USER", "test_user")
os.environ.setdefault("DB_PASSWORD", "test_pass")
os.environ.setdefault("UPLOAD_DIR", "/tmp/hometracker_test_uploads")

import ocr


def _make_jpeg_bytes(size=(3000, 1000)) -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", size, color=(255, 255, 255)).save(buf, format="JPEG")
    buf.seek(0)
    return buf


class TestOCR(unittest.TestCase):
    @patch("ocr._get_installed_languages", return_value={"hun", "eng", "osd"})
    @patch("ocr.pytesseract.image_to_string", return_value="  SPAR\nTEJ 2,8% 1L  450 Ft\n ")
    def test_tesseract_extract_text_preprocesses_and_returns_duration(self, mock_ocr, _mock_langs):
        text, duration_ms = ocr.extract_text(_make_jpeg_bytes((3200, 1600)), lang="hun+eng", engine="tesseract")

        self.assertEqual(text, "SPAR\nTEJ 2,8% 1L  450 Ft")
        self.assertIsInstance(duration_ms, int)
        self.assertGreaterEqual(duration_ms, 0)

        passed_img = mock_ocr.call_args.args[0]
        self.assertEqual(passed_img.mode, "L")
        self.assertLessEqual(max(passed_img.size), 2400)
        self.assertEqual(mock_ocr.call_args.kwargs["lang"], "hun+eng")
        self.assertEqual(mock_ocr.call_args.kwargs["config"], "--psm 6")

    @patch("ocr._get_installed_languages", return_value={"hun", "eng"})
    @patch("ocr.pytesseract.image_to_string", return_value="   \n\t  ")
    def test_tesseract_empty_ocr_raises_empty_error(self, _mock_ocr, _mock_langs):
        with self.assertRaises(ocr.EmptyOCRError):
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng", engine="tesseract")

    @patch("ocr._get_installed_languages", return_value={"eng", "osd"})
    @patch("ocr.pytesseract.image_to_string", return_value="SPAR TEJ 450 Ft")
    def test_partial_missing_language_in_hun_plus_eng_raises_missing_language_error(self, mock_ocr, _mock_langs):
        with self.assertRaises(ocr.MissingOCRLanguageError) as ctx:
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng", engine="tesseract")
        self.assertIn("hun", str(ctx.exception))
        self.assertIn("tesseract-ocr-hun", str(ctx.exception))
        mock_ocr.assert_not_called()

    @patch("ocr._get_installed_languages", return_value={"hun", "eng"})
    @patch(
        "ocr.pytesseract.image_to_string",
        side_effect=pytesseract.TesseractError(1, "Error opening data file /usr/share/tessdata/hun.traineddata"),
    )
    def test_missing_hun_tessdata_raises_clear_error(self, _mock_ocr, _mock_langs):
        with self.assertRaises(ocr.MissingOCRLanguageError) as ctx:
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng", engine="tesseract")
        self.assertIn("tesseract-ocr-hun", str(ctx.exception))

    def test_reconstruct_spatial_layout_preserves_columns_and_thousands_spaces(self):
        # Row 1: product on left, "1 499" on right (slight 4px vertical tilt)
        # Row 2: total on left, "13 135 Ft" on right
        boxes = [
            [[500, 102], [580, 102], [580, 126], [500, 126]],  # out-of-order right column
            [[20, 100], [320, 100], [320, 124], [20, 124]],    # left column
            [[20, 160], [160, 160], [160, 184], [20, 184]],    # row 2 left
            [[480, 162], [600, 162], [600, 186], [480, 186]],  # row 2 right
        ]
        texts = ["1 499", "C00 ZEWA 3R", "ÖSSZESEN", "13 135 Ft"]

        layout = ocr.reconstruct_spatial_layout(boxes, texts)
        lines = layout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("C00 ZEWA 3R"))
        self.assertTrue(lines[0].endswith("1 499"))
        # Column gap must be clearly wider than a single space
        self.assertIn("    ", lines[0])
        self.assertTrue(lines[1].startswith("ÖSSZESEN"))
        self.assertTrue(lines[1].endswith("13 135 Ft"))

    def test_reconstruct_spatial_layout_deskews_tilted_receipt(self):
        import math

        # Rotate a 2-column receipt by -3 degrees (right side higher than left by ~36px,
        # which exceeds half the 40px line height and breaks naive y_center clustering).
        angle = math.radians(-3.0)
        cos_a, sin_a = math.cos(angle), math.sin(angle)

        def rot_box(x0, y0, x1, y1):
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            return [[x * cos_a - y * sin_a, x * sin_a + y * cos_a] for x, y in pts]

        boxes = [
            rot_box(40, 100, 340, 124), rot_box(680, 100, 760, 124),
            rot_box(40, 140, 340, 164), rot_box(680, 140, 760, 164),
            rot_box(40, 180, 340, 204), rot_box(680, 180, 760, 204),
        ]
        texts = ["ZEWA 3R", "1 499", "PAPIR 2R4T", "546", "ÖSSZESEN", "2 045 Ft"]

        layout = ocr.reconstruct_spatial_layout(boxes, texts)
        lines = layout.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("ZEWA 3R", lines[0])
        self.assertTrue(lines[0].endswith("1 499"))
        self.assertIn("PAPIR 2R4T", lines[1])
        self.assertTrue(lines[1].endswith("546"))
        self.assertIn("ÖSSZESEN", lines[2])
        self.assertTrue(lines[2].endswith("2 045 Ft"))

    @patch("ocr._get_rapidocr_engine")
    def test_rapidocr_engine_extracts_spatial_layout(self, mock_get_engine):
        fake_engine = lambda _img: SimpleNamespace(
            boxes=[
                [[20, 20], [200, 20], [200, 44], [20, 44]],
                [[450, 22], [530, 22], [530, 46], [450, 46]],
            ],
            txts=["TEJ 2,8% 1L", "450"],
        )
        mock_get_engine.return_value = fake_engine

        text, duration_ms = ocr.extract_text(_make_jpeg_bytes((800, 600)), engine="rapidocr")
        self.assertIn("TEJ 2,8% 1L", text)
        self.assertIn("450", text)
        self.assertIsInstance(duration_ms, int)
        self.assertGreaterEqual(duration_ms, 0)

    @patch("ocr._get_rapidocr_engine")
    def test_rapidocr_empty_detections_raises_empty_error(self, mock_get_engine):
        mock_get_engine.return_value = lambda _img: SimpleNamespace(boxes=None, txts=None)
        with self.assertRaises(ocr.EmptyOCRError):
            ocr.extract_text(_make_jpeg_bytes((400, 400)), engine="rapidocr")

    def test_unknown_ocr_engine_raises_value_error(self):
        with self.assertRaises(ValueError):
            ocr.extract_text(_make_jpeg_bytes((400, 400)), engine="nonexistent")


if __name__ == "__main__":
    unittest.main()
