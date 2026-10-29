import io
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("DB_USER", "test_user")
os.environ.setdefault("DB_PASSWORD", "test_pass")
os.environ.setdefault("UPLOAD_DIR", "/tmp/hometracker_test_uploads")

from receipt_reader import ReceiptReader

SAMPLE_JSON = {
    "store": {"name": "Lidl"},
    "receipt": {"total_amount": 450, "payment_method": "CARD"},
    "items": [
        {
            "receipt_name": "TEJ 2,8% 1L",
            "name": "Tej",
            "size": 1.0,
            "size_type": "volume",
            "quantity": 1,
            "price_paid": 450,
        }
    ],
}


def _fake_image(mode="RGB") -> io.BytesIO:
    buf = io.BytesIO()
    fmt = "PNG" if mode == "RGBA" else "JPEG"
    color = (255, 255, 255, 255) if mode == "RGBA" else (255, 255, 255)
    Image.new(mode, (800, 1200), color=color).save(buf, format=fmt)
    buf.seek(0)
    return buf


def _fake_response(content: str, prompt_tokens=100, completion_tokens=50, include_usage=True):
    usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens) if include_usage else None
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=usage,
    )


class TestReceiptReader(unittest.TestCase):
    @patch("receipt_reader.completion")
    def test_multimodal_path_sends_image_and_records_telemetry(self, mock_completion):
        mock_completion.return_value = _fake_response(json.dumps(SAMPLE_JSON), 320, 110)
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image("RGBA"), model_config=cfg, multimodal=True)

        self.assertEqual(data["store"]["name"], "Lidl")
        self.assertEqual(meta["model"], "gemini/gemini-2.5-flash")
        self.assertTrue(meta["multimodal"])
        self.assertIsNone(meta["ocr_duration_ms"])
        self.assertIsNone(meta["ocr_raw_text"])
        self.assertIsInstance(meta["llm_duration_ms"], int)
        self.assertEqual(meta["prompt_tokens"], 320)
        self.assertEqual(meta["completion_tokens"], 110)

        call_kwargs = mock_completion.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini/gemini-2.5-flash")
        self.assertEqual(call_kwargs["api_key"], "gem-key")
        self.assertNotIn("api_base", call_kwargs)
        content_parts = call_kwargs["messages"][0]["content"]
        self.assertTrue(any(p.get("type") == "image_url" for p in content_parts))

    @patch("receipt_reader.ocr.extract_text", return_value=("LIDL\nTEJ 2,8% 1L 450", 612))
    @patch("receipt_reader.completion")
    def test_ocr_path_sends_text_only_and_api_base(self, mock_completion, mock_ocr):
        mock_completion.return_value = _fake_response("```json\n" + json.dumps(SAMPLE_JSON) + "\n```", 210, 95)
        cfg = {
            "id": "deepseek",
            "model_name": "deepseek/deepseek-chat",
            "api_key": "ds-key",
            "api_base": "https://api.deepseek.com",
            "supports_multimodal": False,
        }

        data, meta = ReceiptReader.get_receipt_data(
            _fake_image(),
            model_config=cfg,
            multimodal=False,
        )

        mock_ocr.assert_called_once()
        self.assertEqual(data["store"]["name"], "Lidl")
        self.assertFalse(meta["multimodal"])
        self.assertEqual(meta["ocr_duration_ms"], 612)
        self.assertEqual(meta["ocr_raw_text"], "LIDL\nTEJ 2,8% 1L 450")
        self.assertEqual(meta["prompt_tokens"], 210)
        self.assertEqual(meta["completion_tokens"], 95)

        call_kwargs = mock_completion.call_args.kwargs
        self.assertEqual(call_kwargs["api_base"], "https://api.deepseek.com")
        msg_content = call_kwargs["messages"][0]["content"]
        self.assertIsInstance(msg_content, str)
        self.assertIn("LIDL\nTEJ 2,8% 1L 450", msg_content)
        self.assertIn("<ocr_text>", msg_content)

    @patch("receipt_reader.completion")
    def test_missing_usage_defaults_tokens_to_none(self, mock_completion):
        mock_completion.return_value = _fake_response(json.dumps(SAMPLE_JSON), include_usage=False)
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        _data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True)
        self.assertIsNone(meta["prompt_tokens"])
        self.assertIsNone(meta["completion_tokens"])

    def test_multimodal_true_rejected_for_text_only_model(self):
        cfg = {
            "id": "deepseek",
            "model_name": "deepseek/deepseek-chat",
            "api_key": "ds-key",
            "api_base": "https://api.deepseek.com",
            "supports_multimodal": False,
        }
        with self.assertRaises(ValueError):
            ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True)


if __name__ == "__main__":
    unittest.main()
