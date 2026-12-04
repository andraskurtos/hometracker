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

    @patch("receipt_reader.completion")
    def test_validation_disabled_skips_second_pass_even_on_mismatch(self, mock_completion):
        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        mock_completion.return_value = _fake_response(json.dumps(mismatched), 200, 80)
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        _data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=False)

        self.assertEqual(mock_completion.call_count, 1)
        self.assertFalse(meta["validation_enabled"])
        self.assertFalse(meta["validation_ran"])
        self.assertIsNone(meta["validation_accepted"])
        self.assertEqual(meta["validation_initial_diff"], -400.0)
        self.assertEqual(meta["validation_final_diff"], -400.0)

    @patch("receipt_reader.completion")
    def test_validation_enabled_skips_second_pass_when_exact_match(self, mock_completion):
        mock_completion.return_value = _fake_response(json.dumps(SAMPLE_JSON), 200, 80)
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        _data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=True)

        self.assertEqual(mock_completion.call_count, 1)
        self.assertTrue(meta["validation_enabled"])
        self.assertFalse(meta["validation_ran"])
        self.assertIsNone(meta["validation_accepted"])
        self.assertIsNone(meta["validation_duration_ms"])
        self.assertEqual(meta["validation_initial_diff"], 0.0)
        self.assertEqual(meta["validation_final_diff"], 0.0)

    @patch("receipt_reader.completion")
    def test_validation_repairs_mismatch_in_multimodal_mode(self, mock_completion):
        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        repaired = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1000}
            ],
            "validation_notes": "Applied missed -400 Ft Clubcard discount to Tej.",
        }
        mock_completion.side_effect = [
            _fake_response(json.dumps(mismatched), 200, 80),
            _fake_response(json.dumps(repaired), 310, 120),
        ]
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=True)

        self.assertEqual(mock_completion.call_count, 2)
        self.assertEqual(data["items"][0]["price_paid"], 1000)
        self.assertNotIn("validation_notes", data)
        self.assertTrue(meta["validation_enabled"])
        self.assertTrue(meta["validation_ran"])
        self.assertTrue(meta["validation_accepted"])
        self.assertEqual(meta["validation_initial_diff"], -400.0)
        self.assertEqual(meta["validation_final_diff"], 0.0)
        self.assertEqual(meta["validation_prompt_tokens"], 310)
        self.assertEqual(meta["validation_completion_tokens"], 120)
        self.assertIsInstance(meta["validation_duration_ms"], int)
        self.assertIn("Clubcard", meta["validation_notes"])

        # Second call sends fresh single-message session with image_url and discrepancy details
        second_messages = mock_completion.call_args_list[1].kwargs["messages"]
        self.assertEqual(len(second_messages), 1)
        self.assertTrue(any(p.get("type") == "image_url" for p in second_messages[0]["content"]))

    @patch("receipt_reader.ocr.extract_text", return_value=("SPAR\nTEJ 1400\nOSSZESEN 1000", 500))
    @patch("receipt_reader.completion")
    def test_validation_rejects_regression_and_reuses_ocr_text(self, mock_completion, mock_ocr):
        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        worse = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1900}
            ],
            "validation_notes": "Could not reconcile.",
        }
        mock_completion.side_effect = [
            _fake_response(json.dumps(mismatched), 150, 70),
            _fake_response(json.dumps(worse), 220, 90),
        ]
        cfg = {
            "id": "deepseek",
            "model_name": "deepseek/deepseek-chat",
            "api_key": "ds-key",
            "api_base": "https://api.deepseek.com",
            "supports_multimodal": False,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=False, validate=True)

        # OCR must run only once (reused for validation)
        self.assertEqual(mock_ocr.call_count, 1)
        self.assertEqual(mock_completion.call_count, 2)
        self.assertEqual(data["items"][0]["price_paid"], 1400)
        self.assertTrue(meta["validation_ran"])
        self.assertFalse(meta["validation_accepted"])
        self.assertEqual(meta["validation_initial_diff"], -400.0)
        self.assertEqual(meta["validation_final_diff"], -400.0)

    @patch("receipt_reader.completion")
    def test_validation_falls_back_gracefully_if_second_pass_fails(self, mock_completion):
        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        mock_completion.side_effect = [
            _fake_response(json.dumps(mismatched), 200, 80),
            _fake_response("not valid json {{{"),
        ]
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=True)

        self.assertEqual(data["items"][0]["price_paid"], 1400)
        self.assertTrue(meta["validation_ran"])
        self.assertFalse(meta["validation_accepted"])
        self.assertEqual(meta["validation_final_diff"], -400.0)
        self.assertIsNotNone(meta["validation_notes"])

    @patch("receipt_reader.completion")
    def test_validation_rejects_invalid_enum_or_string_numbers_in_second_pass(self, mock_completion):
        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        bad_candidates = [
            # Stringified number that would crash multiplication in routers/receipts.py
            {
                "store": {"name": "Spar"},
                "receipt": {"total_amount": 1000, "payment_method": "CARD"},
                "items": [
                    {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": "1000"}
                ],
            },
            # Missing payment_method key
            {
                "store": {"name": "Spar"},
                "receipt": {"total_amount": 1000},
                "items": [
                    {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1000}
                ],
            },
            # Invalid Postgres size_enum value
            {
                "store": {"name": "Spar"},
                "receipt": {"total_amount": 1000, "payment_method": "CARD"},
                "items": [
                    {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "liters", "quantity": 1, "price_paid": 1000}
                ],
            },
        ]
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        for candidate in bad_candidates:
            mock_completion.side_effect = [
                _fake_response(json.dumps(mismatched), 200, 80),
                _fake_response(json.dumps(candidate), 250, 90),
            ]
            data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=True)
            self.assertEqual(data["items"][0]["price_paid"], 1400)
            self.assertTrue(meta["validation_ran"])
            self.assertFalse(meta["validation_accepted"])
            self.assertEqual(meta["validation_final_diff"], -400.0)

    @patch("receipt_reader.time.sleep")
    @patch("receipt_reader.completion")
    def test_validation_retries_transient_503_and_succeeds(self, mock_completion, mock_sleep):
        import litellm

        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        repaired = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1000}
            ],
            "validation_notes": "Fixed after retry.",
        }
        err_503 = litellm.ServiceUnavailableError(
            message="503 UNAVAILABLE",
            model="gemini/gemini-2.5-flash",
            llm_provider="gemini",
        )
        mock_completion.side_effect = [
            _fake_response(json.dumps(mismatched), 200, 80),
            err_503,
            err_503,
            _fake_response(json.dumps(repaired), 280, 100),
        ]
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=True)

        self.assertEqual(mock_completion.call_count, 4)
        self.assertEqual(mock_sleep.call_count, 2)
        self.assertEqual(data["items"][0]["price_paid"], 1000)
        self.assertTrue(meta["validation_accepted"])
        self.assertEqual(meta["validation_final_diff"], 0.0)

    @patch("receipt_reader.time.sleep")
    @patch("receipt_reader.completion")
    def test_validation_does_not_retry_non_transient_error(self, mock_completion, mock_sleep):
        mismatched = {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 1000, "payment_method": "CARD"},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 1400}
            ],
        }
        mock_completion.side_effect = [
            _fake_response(json.dumps(mismatched), 200, 80),
            ValueError("Invalid argument"),
        ]
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=True, validate=True)

        self.assertEqual(mock_completion.call_count, 2)
        mock_sleep.assert_not_called()
        self.assertEqual(data["items"][0]["price_paid"], 1400)
        self.assertFalse(meta["validation_accepted"])

    @patch("receipt_reader.ocr.extract_text", return_value=("SPAR\nTEJ 450\nCSEMEGEHAGYMA M-A\nOSSZES???", 400))
    @patch("receipt_reader.completion")
    def test_null_total_and_null_item_price_do_not_crash_float(self, mock_completion, _mock_ocr):
        partial_json = {
            "store": {"name": "SPAR"},
            "receipt": {"total_amount": None, "payment_method": None},
            "items": [
                {"receipt_name": "TEJ", "name": "Tej", "size": 1.0, "size_type": "volume", "quantity": 1, "price_paid": 450},
                {"receipt_name": "CSEMEGEHAGYMA", "name": "Csemegehagyma", "size": None, "size_type": None, "quantity": None, "price_paid": None},
            ],
        }
        mock_completion.return_value = _fake_response(json.dumps(partial_json), 200, 90)
        cfg = {
            "id": "gemini",
            "model_name": "gemini/gemini-2.5-flash",
            "api_key": "gem-key",
            "api_base": None,
            "supports_multimodal": True,
        }

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), model_config=cfg, multimodal=False, validate=False)

        self.assertEqual(data["receipt"]["total_amount"], 0.0)
        self.assertEqual(data["items"][1]["quantity"], 1)
        self.assertEqual(data["items"][1]["price_paid"], 0.0)
        self.assertEqual(data["items"][1]["size_type"], "none")
        self.assertEqual(meta["validation_initial_diff"], -450.0)
        self.assertEqual(meta["validation_final_diff"], -450.0)


if __name__ == "__main__":
    unittest.main()
