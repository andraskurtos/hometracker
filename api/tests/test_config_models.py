import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Ensure config imports cleanly even without a real .env
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("DB_USER", "test_user")
os.environ.setdefault("DB_PASSWORD", "test_pass")
os.environ.setdefault("UPLOAD_DIR", "/tmp/hometracker_test_uploads")

import config


class TestModelRegistry(unittest.TestCase):
    def test_defaults_and_placeholder_keys_mark_unconfigured(self):
        reg = config.build_model_registry({
            "LLM_MODEL": "gemini/gemini-2.5-flash",
            "GEMINI_API_KEY": "real-gemini-key",
            "DEEPSEEK_API_KEY": "change_me",
        })
        self.assertEqual(reg["gemini"]["model_name"], "gemini/gemini-2.5-flash")
        self.assertTrue(reg["gemini"]["supports_multimodal"])
        self.assertTrue(reg["gemini"]["configured"])
        self.assertTrue(reg["gemini"]["is_default"])
        self.assertIsNone(reg["gemini"]["api_base"])

        self.assertEqual(reg["deepseek"]["model_name"], "deepseek/deepseek-chat")
        self.assertEqual(reg["deepseek"]["api_base"], "https://api.deepseek.com")
        self.assertFalse(reg["deepseek"]["supports_multimodal"])
        self.assertFalse(reg["deepseek"]["configured"])
        self.assertFalse(reg["deepseek"]["is_default"])

    def test_deepseek_configured_with_custom_url_and_model(self):
        reg = config.build_model_registry({
            "DEEPSEEK_MODEL": "openai/deepseek-v3",
            "DEEPSEEK_API_BASE": "https://proxy.example.com/v1",
            "DEEPSEEK_API_KEY": "sk-test-123",
            "GEMINI_API_BASE": "  ",
        })
        self.assertTrue(reg["deepseek"]["configured"])
        self.assertEqual(reg["deepseek"]["model_name"], "openai/deepseek-v3")
        self.assertEqual(reg["deepseek"]["api_base"], "https://proxy.example.com/v1")
        self.assertIsNone(reg["gemini"]["api_base"])

    def test_get_public_models_strips_secrets(self):
        public = config.get_public_models()
        ids = [m["id"] for m in public]
        self.assertEqual(ids, ["gemini", "deepseek"])
        for entry in public:
            self.assertNotIn("api_key", entry)
            self.assertNotIn("api_base", entry)
            for key in ("id", "label", "model_name", "supports_multimodal", "configured", "is_default"):
                self.assertIn(key, entry)

    def test_ocr_lang_default(self):
        self.assertEqual(config.OCR_LANG, os.environ.get("OCR_LANG", "hun+eng"))

    def test_ocr_engines_registry(self):
        engines = config.get_public_ocr_engines()
        self.assertEqual([e["id"] for e in engines], ["rapidocr", "tesseract"])
        self.assertTrue(config.is_valid_ocr_engine("rapidocr"))
        self.assertTrue(config.is_valid_ocr_engine("tesseract"))
        self.assertFalse(config.is_valid_ocr_engine("unknown_ocr"))


if __name__ == "__main__":
    unittest.main()
