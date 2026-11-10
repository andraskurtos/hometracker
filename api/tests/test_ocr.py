import io
import os
import sys
import unittest
from pathlib import Path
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
    def test_extract_text_preprocesses_and_returns_duration(self, mock_ocr, _mock_langs):
        text, duration_ms = ocr.extract_text(_make_jpeg_bytes((3200, 1600)), lang="hun+eng")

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
    def test_empty_ocr_raises_empty_error(self, _mock_ocr, _mock_langs):
        with self.assertRaises(ocr.EmptyOCRError):
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng")

    @patch("ocr._get_installed_languages", return_value={"eng", "osd"})
    @patch("ocr.pytesseract.image_to_string", return_value="SPAR TEJ 450 Ft")
    def test_partial_missing_language_in_hun_plus_eng_raises_missing_language_error(self, mock_ocr, _mock_langs):
        with self.assertRaises(ocr.MissingOCRLanguageError) as ctx:
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng")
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
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng")
        self.assertIn("tesseract-ocr-hun", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
