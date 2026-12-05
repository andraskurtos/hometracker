import io
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("DB_USER", "test_user")
os.environ.setdefault("DB_PASSWORD", "test_pass")
os.environ.setdefault("UPLOAD_DIR", "/tmp/hometracker_test_uploads")

from ocr import EmptyOCRError, MissingOCRLanguageError
from routers import auth, receipts

app = FastAPI()
app.include_router(receipts.router)
app.dependency_overrides[auth.get_current_user_id] = lambda: "user-1"
client = TestClient(app)


class TestReceiptsRouter(unittest.TestCase):
    @patch("routers.receipts.get_public_models", return_value=[
        {"id": "gemini", "label": "Gemini", "model_name": "gemini/gemini-2.5-flash", "supports_multimodal": True, "configured": True, "is_default": True},
        {"id": "deepseek", "label": "DeepSeek", "model_name": "deepseek/deepseek-chat", "supports_multimodal": False, "configured": False, "is_default": False},
    ])
    def test_get_models_route_precedes_household_route(self, _mock_models):
        resp = client.get("/api/receipts/models")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual([m["id"] for m in body["data"]], ["gemini", "deepseek"])
        self.assertEqual([e["id"] for e in body["ocr_engines"]], ["rapidocr", "tesseract"])

    @patch("routers.receipts.get_model_config", return_value={
        "id": "deepseek", "model_name": "deepseek/deepseek-chat",
        "supports_multimodal": False, "configured": True,
    })
    def test_parse_rejects_unknown_ocr_engine(self, _mock_cfg):
        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "false", "ocr_engine": "bogus"},
        )
        self.assertEqual(resp.status_code, 400)

    @patch("routers.receipts.get_model_config", return_value=None)
    def test_parse_rejects_unknown_model(self, _mock_cfg):
        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "unknown", "multimodal": "true"},
        )
        self.assertEqual(resp.status_code, 400)

    @patch("routers.receipts.get_model_config", return_value={
        "id": "deepseek", "model_name": "deepseek/deepseek-chat",
        "supports_multimodal": False, "configured": False,
    })
    def test_parse_rejects_unconfigured_model(self, _mock_cfg):
        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "false"},
        )
        self.assertEqual(resp.status_code, 400)

    @patch("routers.receipts.get_model_config", return_value={
        "id": "deepseek", "model_name": "deepseek/deepseek-chat",
        "supports_multimodal": False, "configured": True,
    })
    def test_parse_rejects_multimodal_on_text_only_model(self, _mock_cfg):
        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "true"},
        )
        self.assertEqual(resp.status_code, 400)

    @patch("routers.receipts.get_model_config", return_value={
        "id": "deepseek", "model_name": "deepseek/deepseek-chat",
        "supports_multimodal": False, "configured": True,
    })
    @patch("routers.receipts.reader.get_receipt_data", side_effect=EmptyOCRError("no text"))
    def test_parse_returns_422_on_empty_ocr(self, _mock_read, _mock_cfg):
        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "false"},
        )
        self.assertEqual(resp.status_code, 422)

    @patch("routers.receipts.get_model_config", return_value={
        "id": "deepseek", "model_name": "deepseek/deepseek-chat",
        "supports_multimodal": False, "configured": True,
    })
    @patch("routers.receipts.reader.get_receipt_data", side_effect=MissingOCRLanguageError("Install tesseract-ocr-hun"))
    def test_parse_surfaces_missing_ocr_lang_error(self, _mock_read, _mock_cfg):
        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "false"},
        )
        self.assertEqual(resp.status_code, 500)
        self.assertIn("tesseract-ocr-hun", resp.json()["detail"])

    @patch("routers.receipts.get_model_config", return_value={
        "id": "deepseek", "model_name": "deepseek/deepseek-chat",
        "supports_multimodal": False, "configured": True,
    })
    @patch("routers.receipts.reader.get_receipt_data", return_value=(
        {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 500, "payment_method": "CARD"},
            "items": [],
        },
        {
            "model": "deepseek/deepseek-chat",
            "multimodal": False,
            "ocr_engine": "rapidocr",
            "ocr_duration_ms": 700,
            "llm_duration_ms": 1400,
            "prompt_tokens": 900,
            "completion_tokens": 250,
            "ocr_raw_text": "SPAR 500",
            "validation_enabled": True,
            "validation_ran": True,
            "validation_accepted": True,
            "validation_duration_ms": 950,
            "validation_prompt_tokens": 1100,
            "validation_completion_tokens": 300,
            "validation_initial_diff": -200.0,
            "validation_final_diff": 0.0,
            "validation_notes": "Applied -200 Ft coupon.",
        },
    ))
    @patch("routers.receipts.psycopg2.connect")
    def test_parse_persists_and_returns_parse_meta(self, mock_connect, mock_read, _mock_cfg):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        # Membership check, store id, receipt id
        mock_cur.fetchone.side_effect = [(1,), ("store-1",), ("rec-1",)]
        mock_connect.return_value = mock_conn

        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "false", "validate": "true", "ocr_engine": "rapidocr"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["parse_meta"]["model"], "deepseek/deepseek-chat")
        self.assertEqual(body["parse_meta"]["ocr_engine"], "rapidocr")
        self.assertEqual(body["parse_meta"]["ocr_raw_text"], "SPAR 500")
        self.assertTrue(body["parse_meta"]["validation_accepted"])
        self.assertTrue(mock_read.call_args.kwargs["validate"])
        self.assertEqual(mock_read.call_args.kwargs["ocr_engine"], "rapidocr")

        insert_calls = [c.args for c in mock_cur.execute.call_args_list if "INSERT INTO receipts" in c.args[0]]
        self.assertEqual(len(insert_calls), 1)
        self.assertIn("parse_model", insert_calls[0][0])
        self.assertIn("ocr_raw_text", insert_calls[0][0])
        self.assertIn("validation_enabled", insert_calls[0][0])
        self.assertIn("validation_notes", insert_calls[0][0])

    @patch("routers.receipts.psycopg2.connect")
    def test_get_household_receipts_formats_parse_meta_and_legacy_null(self, mock_connect):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_cur.fetchone.return_value = {"?column?": 1}
        now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        mock_cur.fetchall.side_effect = [
            [
                {
                    "receipt_id": "r-new",
                    "total_amount": 1000,
                    "payment_method": "CARD",
                    "created_at": now,
                    "payee": "user-1",
                    "store_name": "Lidl",
                    "parse_model": "deepseek/deepseek-chat",
                    "parse_multimodal": False,
                    "ocr_duration_ms": 500,
                    "llm_duration_ms": 1200,
                    "prompt_tokens": 800,
                    "completion_tokens": 200,
                    "ocr_raw_text": "LIDL",
                    "validation_enabled": True,
                    "validation_ran": True,
                    "validation_accepted": True,
                    "validation_duration_ms": 900,
                    "validation_prompt_tokens": 1000,
                    "validation_completion_tokens": 300,
                    "validation_initial_diff": -350,
                    "validation_final_diff": 0,
                    "validation_notes": "Fixed discount.",
                },
                {
                    "receipt_id": "r-old",
                    "total_amount": 500,
                    "payment_method": "CASH",
                    "created_at": now,
                    "payee": "user-1",
                    "store_name": "Aldi",
                    "parse_model": None,
                    "parse_multimodal": None,
                    "ocr_duration_ms": None,
                    "llm_duration_ms": None,
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "ocr_raw_text": None,
                    "validation_enabled": None,
                    "validation_ran": None,
                    "validation_accepted": None,
                    "validation_duration_ms": None,
                    "validation_prompt_tokens": None,
                    "validation_completion_tokens": None,
                    "validation_initial_diff": None,
                    "validation_final_diff": None,
                    "validation_notes": None,
                },
            ],
            [],
        ]
        mock_connect.return_value = mock_conn

        resp = client.get("/api/receipts/hh-1")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data[0]["parse_meta"]["model"], "deepseek/deepseek-chat")
        self.assertFalse(data[0]["parse_meta"]["multimodal"])
        self.assertTrue(data[0]["parse_meta"]["validation_accepted"])
        self.assertEqual(data[0]["parse_meta"]["validation_initial_diff"], -350.0)
        self.assertEqual(data[0]["parse_meta"]["validation_final_diff"], 0.0)
        self.assertEqual(data[0]["parse_meta"]["validation_notes"], "Fixed discount.")
        self.assertIsNone(data[1]["parse_meta"])

    @patch("routers.receipts.psycopg2.connect")
    def test_delete_receipt_casts_uuid_array(self, mock_connect):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_cur.fetchone.side_effect = [
            {"payee": "user-1", "household_id": "hh-1"},
            {"?column?": 1},
        ]
        mock_cur.fetchall.return_value = [{"id": "00000000-0000-0000-0000-000000000001"}]
        mock_connect.return_value = mock_conn

        resp = client.delete("/api/receipts/e2e1aa6c-2030-4415-be6b-0c50633d4f5a")
        self.assertEqual(resp.status_code, 200)

        owner_delete_sqls = [
            c.args[0] for c in mock_cur.execute.call_args_list if "DELETE FROM item_owners" in c.args[0]
        ]
        self.assertEqual(len(owner_delete_sqls), 1)
        self.assertIn("::uuid[]", owner_delete_sqls[0])

    @patch("routers.receipts.psycopg2.connect")
    def test_update_receipt_item_preserves_scanned_receipt_total(self, mock_connect):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        # 1. receipt payee/household, 2. lock check (None), 3. membership, 4. existing receipt_item
        mock_cur.fetchone.side_effect = [
            {"payee": "user-1", "household_id": "hh-1"},
            None,
            {"?column?": 1},
            {"item_id": "item-1", "quantity": 1, "price_paid": 2000},
        ]
        mock_connect.return_value = mock_conn

        resp = client.put(
            "/api/receipts/e2e1aa6c-2030-4415-be6b-0c50633d4f5a/items/00000000-0000-0000-0000-000000000001",
            json={"price_paid": 1200},
        )
        self.assertEqual(resp.status_code, 200)

        receipt_total_updates = [
            c.args[0] for c in mock_cur.execute.call_args_list if "UPDATE receipts SET total" in c.args[0]
        ]
        self.assertEqual(receipt_total_updates, [])


if __name__ == "__main__":
    unittest.main()
