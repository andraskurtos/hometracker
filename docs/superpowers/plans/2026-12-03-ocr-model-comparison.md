# Non-Multimodal (OCR + LLM) Receipt Parsing & Model Comparison Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a non-multimodal (local Tesseract OCR + text LLM) receipt parsing path alongside Gemini vision, configure DeepSeek via `.env`, expose model/mode controls in the upload modal, and persist/display per-receipt parse telemetry for academic paper comparisons.

**Architecture:** `api/config.py` exposes a server-side model registry (`gemini`, `deepseek`) loaded from `.env`. `api/ocr.py` isolates Pillow preprocessing and `pytesseract` (`hun+eng`) text extraction. `api/receipt_reader.py` runs either direct base64 vision or `ocr.extract_text` followed by a text-only LiteLLM completion with identical extraction/category rules, returning `(parsed_data, parse_meta)`. `api/routers/receipts.py` adds `GET /api/receipts/models`, validates `model_id`/`multimodal` on `POST /api/receipts/parse`, persists telemetry columns on `public.receipts`, and returns `parse_meta` in `GET /api/receipts/{household_id}` for `ReceiptSplitter.tsx` to display.

**Tech Stack:** FastAPI, PostgreSQL (`psycopg2`), LiteLLM (`1.83.7`), Pillow, `pytesseract` + Tesseract (`tesseract-ocr-hun`), Python `3.14` (`unittest` + `fastapi.testclient.TestClient`), React 19, TypeScript, TanStack Query, Tailwind CSS 4, `lucide-react`, i18next (`en.json`, `hu.json`).

**Spec:** `docs/superpowers/specs/2026-12-03-ocr-model-comparison-design.md`

## Global Constraints

- Runtime is Python 3.14 (`python:3.14-slim` in `api/Dockerfile`, `.venv` locally via `dev.sh`); do not introduce PyTorch/CUDA or packages lacking Python 3.14 support.
- `api/requirements.in` is hand-maintained; regenerate `api/requirements.txt` with `uv pip compile api/requirements.in --python-version 3.14 -o api/requirements.txt`.
- Never silently fall back between multimodal and OCR modes, and never silently fall back from `hun+eng` to English-only OCR.
- Default upload flow remains Gemini + `multimodal=true`; app must still boot and work with Gemini when DeepSeek env vars are omitted or `"change_me"`.
- New columns on `public.receipts` in `api/schema.sql` must be nullable; do not alter `items` upsert (`ON CONFLICT (receipt_name)`) behavior.
- Frontend uses strict TypeScript, existing "Premium Kiosk" dark glassmorphism styling, and full English + Hungarian i18n (`en.json` and `hu.json`, zero hardcoded UI strings).
- Existing uncommitted changes exist in the working tree (`README.md`, `api/routers/pantry.py`, etc.) — always stage only files owned by each task (`git add <specific paths>`), never `git add -A` or `git add .`.

## Review Focus

- **Missing Hungarian tessdata (`hun`) at runtime:** If `tesseract-ocr-hun` is not installed on the host, Tesseract fails; `api/ocr.py` must raise `MissingOCRLanguageError` naming `tesseract-ocr-hun` instead of silently dropping Hungarian or leaking an opaque error (tested in Task 2).
- **Blank/unreadable receipt image producing empty OCR text:** `api/ocr.py` must raise `EmptyOCRError`, and `POST /api/receipts/parse` must return HTTP 422 without calling LiteLLM (tested in Tasks 2 and 4).
- **Markdown-fenced JSON from text-only LLMs (e.g., DeepSeek):** `ReceiptReader` must strip optional ```` ```json ... ``` ```` fences before `json.loads` (tested in Task 3).
- **Missing or partial `response.usage` from LiteLLM / custom proxies:** `prompt_tokens` and `completion_tokens` must default to `None` without failing the parse (tested in Task 3).
- **FastAPI route precedence & legacy `NULL` receipts:** `GET /api/receipts/models` must not be captured by `GET /api/receipts/{household_id}`, and existing receipts with `parse_model IS NULL` must return `parse_meta: null` cleanly (runtime-tested in Task 4; null-safe frontend typing verified by `tsc -b` in Tasks 5–6).

---

## File Map

| File | Action | Responsibility |
|---|---|---|
| `api/config.py` | Modify | DeepSeek/Gemini/OCR env config + `MODEL_REGISTRY`, `get_public_models()`, `get_model_config()` |
| `.env.example`, `api/.env.example`, `docker-compose.yml`, `setup.sh` | Modify | Document, forward, and preserve new DeepSeek/Gemini/OCR env vars |
| `api/ocr.py` | Create | Pillow EXIF/grayscale/autocontrast preprocessing + `pytesseract` (`hun+eng`) extraction & error types |
| `api/Dockerfile`, `api/requirements.in`, `api/requirements.txt` | Modify | Add `tesseract-ocr`, `tesseract-ocr-hun`, and `pytesseract` |
| `api/receipt_reader.py` | Modify | Multimodal vs OCR+LLM dispatch, custom `api_base`/`api_key`, fence stripping, timing & token telemetry |
| `api/schema.sql` | Modify | 7 nullable parse telemetry columns on `public.receipts` + idempotent `ALTER TABLE` block |
| `api/routers/receipts.py` | Modify | `GET /api/receipts/models`, `model_id`/`multimodal` form fields & validation on `/parse`, persist & return `parse_meta` |
| `api/tests/test_config_models.py` | Create | Unit tests for model registry and env parsing |
| `api/tests/test_ocr.py` | Create | Unit tests for OCR preprocessing, timing, empty text, missing tessdata |
| `api/tests/test_receipt_reader.py` | Create | Unit tests for multimodal vs OCR+LLM pipeline, fence stripping, usage handling |
| `api/tests/test_receipts_router.py` | Create | FastAPI `TestClient` tests for `/models`, `/parse` validation/persistence, `/{household_id}` `parse_meta` |
| `frontend/hometracker/src/components/ui/Checkbox.tsx` | Modify | Add optional `disabled?: boolean` prop |
| `frontend/hometracker/src/features/shared/hooks/queryKeys.ts` | Modify | Add `receipts.models()` query key |
| `frontend/hometracker/src/services/receiptService.ts` | Modify | Add `ReceiptModel`, `UIParseMeta`, `formatShortModelName`, `fetchModels()`, update `uploadReceipt()` & `fetchReceipts()` |
| `frontend/hometracker/src/features/receipts/hooks/useReceipts.ts` | Modify | Add `useReceiptModels()`, update `useUploadReceipt()` to pass `modelId` & `multimodal` |
| `frontend/hometracker/src/locales/en.json`, `hu.json` | Modify | EN/HU strings for model dropdown, multimodal toggle, captions, card badge, parse details |
| `frontend/hometracker/src/features/receipts/hooks/useReceiptSplitterLogic.ts` | Modify | Manage `selectedModelId`, `isMultimodal`, model selection auto-toggle, reset on modal close |
| `frontend/hometracker/src/features/receipts/components/ReceiptSplitter.tsx` | Modify | Upload modal model dropdown + multimodal checkbox, receipt card badge, collapsible Parse Details panel with copy button |

---

### Task 1: Environment Configuration & Model Registry

**Files:**
- Modify: `api/config.py:25-46`
- Modify: `.env.example`, `api/.env.example`, `docker-compose.yml:25-41`, `setup.sh:148-275`
- Test: `api/tests/test_config_models.py`

**Interfaces:**
- Consumes: Environment variables `LLM_MODEL`, `GEMINI_API_KEY`, `GEMINI_API_BASE`, `DEEPSEEK_MODEL`, `DEEPSEEK_API_KEY`, `DEEPSEEK_API_BASE`, `OCR_LANG`
- Produces (in `api/config.py`):
  - `OCR_LANG: str` (default `"hun+eng"`)
  - `build_model_registry(env: Mapping[str, str] | None = None) -> dict[str, dict]`
  - `MODEL_REGISTRY: dict[str, dict]` (module-level registry built from `os.environ`; each entry has keys: `id`, `label`, `model_name`, `api_key`, `api_base`, `supports_multimodal`, `configured`, `is_default`)
  - `get_model_config(model_id: str) -> dict | None`
  - `get_public_models() -> list[dict]` (returns entries with `id`, `label`, `model_name`, `supports_multimodal`, `configured`, `is_default` — strictly excluding `api_key` and `api_base`)

- [ ] **Step 1: Write the failing unit tests in `api/tests/test_config_models.py`**

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m unittest api/tests/test_config_models.py -v`
Expected: FAIL with `AttributeError: module 'config' has no attribute 'build_model_registry'`

- [ ] **Step 3: Implement model registry & OCR config in `api/config.py`**

Add `OCR_LANG = (os.environ.get("OCR_LANG") or "hun+eng").strip() or "hun+eng"`, helper `_clean_env(env, key, default="")` (strips whitespace, returns `None` for empty `api_base`), `_is_configured_key(value)` (false for empty or `"change_me"`), `build_model_registry(env=None)`, `MODEL_REGISTRY = build_model_registry()`, `get_model_config(model_id: str) -> dict | None`, and `get_public_models() -> list[dict]`. Keep `MODEL_NAME` intact for backward compatibility.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m unittest api/tests/test_config_models.py -v`
Expected: PASS (4 tests OK)

- [ ] **Step 5: Update env templates, `docker-compose.yml`, and `setup.sh`**

- `.env.example` & `api/.env.example`: document optional `GEMINI_API_BASE=`, `DEEPSEEK_MODEL=deepseek/deepseek-chat`, `DEEPSEEK_API_BASE=https://api.deepseek.com`, `DEEPSEEK_API_KEY=change_me`, and `OCR_LANG=hun+eng`.
- `docker-compose.yml`: forward `GEMINI_API_BASE`, `DEEPSEEK_MODEL`, `DEEPSEEK_API_BASE`, `DEEPSEEK_API_KEY`, and `OCR_LANG` into `services.api.environment`.
- `setup.sh`: read existing `GEMINI_API_BASE`, `DEEPSEEK_MODEL` (default `deepseek/deepseek-chat`), `DEEPSEEK_API_BASE` (default `https://api.deepseek.com`), `DEEPSEEK_API_KEY`, and `OCR_LANG` (default `hun+eng`) via `env_get` and write them into the generated `.env` so re-running `./setup.sh` never clobbers DeepSeek settings.

Verify `setup.sh` syntax:
Run: `bash -n setup.sh`
Expected: exit code 0 with no output

- [ ] **Step 6: Commit**

```bash
git add api/config.py api/tests/test_config_models.py .env.example api/.env.example docker-compose.yml setup.sh
git commit -m "feat: add DeepSeek config and server-side model registry"
```

---

### Task 2: Local Tesseract OCR Module & Dependencies

**Files:**
- Create: `api/ocr.py`
- Modify: `api/Dockerfile:8-15`, `api/requirements.in`, `api/requirements.txt`
- Test: `api/tests/test_ocr.py`

**Interfaces:**
- Consumes: `OCR_LANG` from `api/config.py`
- Produces (in `api/ocr.py`):
  - `class OCRError(Exception)`
  - `class EmptyOCRError(OCRError)`
  - `class MissingOCRLanguageError(OCRError)`
  - `extract_text(image_file_object, lang: str = OCR_LANG) -> tuple[str, int]` (returns `(raw_text, ocr_duration_ms)`)

- [ ] **Step 1: Add `pytesseract` dependency and Docker system packages**

- Append `pytesseract==0.3.13` to `api/requirements.in`.
- Regenerate `api/requirements.txt`:
  Run: `uv pip compile api/requirements.in --python-version 3.14 -o api/requirements.txt`
  Expected: `api/requirements.txt` updated with `pytesseract==0.3.13`
- Install `pytesseract==0.3.13` into `.venv` so tests can import it:
  Run: `uv pip install --python .venv/bin/python pytesseract==0.3.13`
  Expected: exit code 0
- Update `api/Dockerfile` `apt-get install` line to install `libpq5 tesseract-ocr tesseract-ocr-hun`.

- [ ] **Step 2: Write the failing unit tests in `api/tests/test_ocr.py`**

```python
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
    @patch("ocr.pytesseract.image_to_string", return_value="  SPAR\nTEJ 2,8% 1L  450 Ft\n ")
    def test_extract_text_preprocesses_and_returns_duration(self, mock_ocr):
        text, duration_ms = ocr.extract_text(_make_jpeg_bytes((3200, 1600)), lang="hun+eng")

        self.assertEqual(text, "SPAR\nTEJ 2,8% 1L  450 Ft")
        self.assertIsInstance(duration_ms, int)
        self.assertGreaterEqual(duration_ms, 0)

        passed_img = mock_ocr.call_args.args[0]
        self.assertEqual(passed_img.mode, "L")
        self.assertLessEqual(max(passed_img.size), 2400)
        self.assertEqual(mock_ocr.call_args.kwargs["lang"], "hun+eng")
        self.assertEqual(mock_ocr.call_args.kwargs["config"], "--psm 6")

    @patch("ocr.pytesseract.image_to_string", return_value="   \n\t  ")
    def test_empty_ocr_raises_empty_error(self, _mock_ocr):
        with self.assertRaises(ocr.EmptyOCRError):
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng")

    @patch(
        "ocr.pytesseract.image_to_string",
        side_effect=pytesseract.TesseractError(1, "Error opening data file /usr/share/tessdata/hun.traineddata"),
    )
    def test_missing_hun_tessdata_raises_clear_error(self, _mock_ocr):
        with self.assertRaises(ocr.MissingOCRLanguageError) as ctx:
            ocr.extract_text(_make_jpeg_bytes((400, 600)), lang="hun+eng")
        self.assertIn("tesseract-ocr-hun", str(ctx.exception))
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/python -m unittest api/tests/test_ocr.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ocr'`

- [ ] **Step 4: Implement `api/ocr.py`**

Implement `OCRError`, `EmptyOCRError`, `MissingOCRLanguageError`, and `extract_text(image_file_object, lang: str = OCR_LANG) -> tuple[str, int]`:
- Rewind `image_file_object` if seekable (`seek(0)`), open with `Image.open`, apply `ImageOps.exif_transpose(img)`, convert to `"L"`, apply `ImageOps.autocontrast(img)`, and call `img.thumbnail((2400, 2400))` only when `max(img.size) > 2400`.
- Time `pytesseract.image_to_string(img, lang=lang, config="--psm 6")` using `time.perf_counter()` -> `int(round((end - start) * 1000))`.
- Catch `pytesseract.TesseractError`: if `"traineddata"` or `"failed loading language"` appears in the message (case-insensitive), raise `MissingOCRLanguageError` explicitly naming the requested `lang` and `tesseract-ocr-hun`; otherwise wrap in `OCRError`.
- Catch `pytesseract.TesseractNotFoundError` and wrap in `OCRError`.
- Strip result; if empty, raise `EmptyOCRError("OCR extracted no readable text from the image.")`.

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/python -m unittest api/tests/test_ocr.py -v`
Expected: PASS (3 tests OK)

- [ ] **Step 6: Commit**

```bash
git add api/ocr.py api/tests/test_ocr.py api/Dockerfile api/requirements.in api/requirements.txt
git commit -m "feat: add local Tesseract OCR module and dependencies"
```

---

### Task 3: Multimodal & OCR+LLM Parsing Pipeline (`api/receipt_reader.py`)

**Files:**
- Modify: `api/receipt_reader.py:1-154`
- Test: `api/tests/test_receipt_reader.py`

**Interfaces:**
- Consumes:
  - `get_model_config` from `api/config.py`
  - `extract_text` from `api/ocr.py`
- Produces (in `api/receipt_reader.py`):
  - `ReceiptReader.get_receipt_data(image_file_object, categories=None, model_config=None, multimodal=True) -> tuple[dict, dict]`
    - Returns `(parsed_data, parse_meta)`.
    - `parse_meta` exact keys: `model: str`, `multimodal: bool`, `ocr_duration_ms: int | None`, `llm_duration_ms: int`, `prompt_tokens: int | None`, `completion_tokens: int | None`, `ocr_raw_text: str | None`.
    - Raises `ValueError` if `multimodal=True` and `not model_config["supports_multimodal"]`.

- [ ] **Step 1: Write the failing unit tests in `api/tests/test_receipt_reader.py`**

```python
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
            "is_food_item": True,
            "category": "tej",
        }
    ],
}


def _fake_image() -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", (800, 1200), color=(255, 255, 255)).save(buf, format="JPEG")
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

        data, meta = ReceiptReader.get_receipt_data(_fake_image(), categories=[], model_config=cfg, multimodal=True)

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
            categories=[{"name": "tej", "unit_type": "volume"}],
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
        self.assertIn("- tej (volume)", msg_content)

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

        _data, meta = ReceiptReader.get_receipt_data(_fake_image(), categories=[], model_config=cfg, multimodal=True)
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
            ReceiptReader.get_receipt_data(_fake_image(), categories=[], model_config=cfg, multimodal=True)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m unittest api/tests/test_receipt_reader.py -v`
Expected: FAIL with `TypeError: ReceiptReader.get_receipt_data() got an unexpected keyword argument 'model_config'`

- [ ] **Step 3: Refactor `api/receipt_reader.py`**

- Extract shared prompt body (`SHARED_EXTRACTION_RULES`) so both multimodal and OCR paths use the exact same rules 1–6 and JSON schema.
- Add `_build_prompt(categories, ocr_text: str | None) -> str`:
  - When `ocr_text is None`: existing image intro + shared rules.
  - When `ocr_text` is provided: OCR intro noting minor OCR typos/spacing artifacts + shared rules + `\n\n<ocr_text>\n{ocr_text}\n</ocr_text>`.
- Add `_strip_json_fences(text: str) -> str` to strip leading/trailing ` ```json ` / ` ``` ` fences if present.
- Update `ReceiptReader.get_receipt_data(image_file_object, categories=None, model_config=None, multimodal=True) -> tuple[dict, dict]`:
  - Default `model_config` to `get_model_config("gemini")` when omitted.
  - Raise `ValueError` if `multimodal and not model_config["supports_multimodal"]`.
  - In multimodal branch: EXIF-transpose with `ImageOps.exif_transpose`, `thumbnail((1600, 1600))`, convert to RGB before JPEG save (handles PNG RGBA uploads cleanly), base64 encode, send multimodal `messages`.
  - In OCR branch: call `ocr.extract_text(image_file_object)` -> `(ocr_raw_text, ocr_duration_ms)`, send text-only `messages` (`content` as plain string).
  - Build `completion_kwargs` with `model`, `api_key`, `messages`, `response_format={"type": "json_object"}`, `temperature=0.0`, and include `api_base` only when `model_config.get("api_base")` is truthy.
  - Measure `llm_duration_ms` with `time.perf_counter()`, extract `prompt_tokens` / `completion_tokens` via `getattr(response, "usage", None)` (supporting both attribute and dict access).
  - Return `(final_data, parse_meta)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m unittest api/tests/test_receipt_reader.py -v`
Expected: PASS (4 tests OK)

- [ ] **Step 5: Commit**

```bash
git add api/receipt_reader.py api/tests/test_receipt_reader.py
git commit -m "feat: support multimodal and OCR+LLM pipelines with parse telemetry"
```

---

### Task 4: Database Schema & Receipt Router Endpoints

**Files:**
- Modify: `api/schema.sql:176-185` (and append idempotent `ALTER TABLE` statements before dump-complete footer)
- Modify: `api/routers/receipts.py:1-294`
- Test: `api/tests/test_receipts_router.py`

**Interfaces:**
- Consumes:
  - `get_public_models`, `get_model_config` from `api/config.py`
  - `ReceiptReader.get_receipt_data` from `api/receipt_reader.py`
  - `EmptyOCRError`, `MissingOCRLanguageError`, `OCRError` from `api/ocr.py`
- Produces:
  - `public.receipts` nullable columns: `parse_model`, `parse_multimodal`, `ocr_duration_ms`, `llm_duration_ms`, `prompt_tokens`, `completion_tokens`, `ocr_raw_text`
  - `GET /api/receipts/models` -> `{"status": "success", "data": [...]}`
  - `POST /api/receipts/parse?household_id=...` with multipart `file`, `model_id: str = Form("gemini")`, `multimodal: bool = Form(True)` -> `{"status": "success", "message": ..., "data": ..., "parse_meta": {...}}`
  - `GET /api/receipts/{household_id}` -> each receipt includes `"parse_meta": {...} | None`

- [ ] **Step 1: Update `api/schema.sql`**

Add the 7 nullable columns to `CREATE TABLE public.receipts`:
```sql
    parse_model character varying(255),
    parse_multimodal boolean,
    ocr_duration_ms integer,
    llm_duration_ms integer,
    prompt_tokens integer,
    completion_tokens integer,
    ocr_raw_text text
```
Also add an idempotent `ALTER TABLE public.receipts ADD COLUMN IF NOT EXISTS ...;` block (one statement ending in `;\n` so `init_db.py`'s `split(";\n")` executes it cleanly when syncing an existing dev database without `--reset`).

- [ ] **Step 2: Write the failing endpoint tests in `api/tests/test_receipts_router.py`**

```python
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

from ocr import EmptyOCRError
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
    @patch("routers.receipts.load_pantry_categories", return_value=[])
    @patch("routers.receipts.reader.get_receipt_data", side_effect=EmptyOCRError("no text"))
    def test_parse_returns_422_on_empty_ocr(self, _mock_read, _mock_cats, _mock_cfg):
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
    @patch("routers.receipts.load_pantry_categories", return_value=[])
    @patch("routers.receipts.reader.get_receipt_data", return_value=(
        {
            "store": {"name": "Spar"},
            "receipt": {"total_amount": 500, "payment_method": "CARD"},
            "items": [],
        },
        {
            "model": "deepseek/deepseek-chat",
            "multimodal": False,
            "ocr_duration_ms": 700,
            "llm_duration_ms": 1400,
            "prompt_tokens": 900,
            "completion_tokens": 250,
            "ocr_raw_text": "SPAR 500",
        },
    ))
    @patch("routers.receipts.psycopg2.connect")
    def test_parse_persists_and_returns_parse_meta(self, mock_connect, _mock_read, _mock_cats, _mock_cfg):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        # Membership check, store id, receipt id
        mock_cur.fetchone.side_effect = [(1,), ("store-1",), ("rec-1",)]
        mock_connect.return_value = mock_conn

        resp = client.post(
            "/api/receipts/parse?household_id=hh-1",
            files={"file": ("r.jpg", io.BytesIO(b"fake"), "image/jpeg")},
            data={"model_id": "deepseek", "multimodal": "false"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["parse_meta"]["model"], "deepseek/deepseek-chat")
        self.assertEqual(body["parse_meta"]["ocr_raw_text"], "SPAR 500")

        insert_calls = [c.args for c in mock_cur.execute.call_args_list if "INSERT INTO receipts" in c.args[0]]
        self.assertEqual(len(insert_calls), 1)
        self.assertIn("parse_model", insert_calls[0][0])
        self.assertIn("ocr_raw_text", insert_calls[0][0])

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
        self.assertIsNone(data[1]["parse_meta"])
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/python -m unittest api/tests/test_receipts_router.py -v`
Expected: FAIL (no `/api/receipts/models` endpoint, `parse_receipt` missing `model_id`/`multimodal`)

- [ ] **Step 4: Update `api/routers/receipts.py`**

- Import `Form` from `fastapi`, `get_public_models, get_model_config` from `config`, and `EmptyOCRError, MissingOCRLanguageError` from `ocr`.
- Register `@router.get("/models")` **before** `@router.get("/{household_id}")`, guarded by `Depends(get_current_user_id)`, returning `{"status": "success", "data": get_public_models()}`.
- Update `@router.post("/parse")` signature to add `model_id: str = Form("gemini")` and `multimodal: bool = Form(True)`:
  - Validate `model_config = get_model_config(model_id)` -> 400 if `None`, 400 if not `configured`, 400 if `multimodal and not model_config["supports_multimodal"]`.
  - Call `parsed_data, parse_meta = reader.get_receipt_data(file.file, load_pantry_categories(), model_config=model_config, multimodal=multimodal)`.
  - Catch `HTTPException` (re-raise without wrapping as 500), `EmptyOCRError` (raise HTTP 422), `MissingOCRLanguageError` (raise HTTP 500 with clear message).
  - Persist `parse_model`, `parse_multimodal`, `ocr_duration_ms`, `llm_duration_ms`, `prompt_tokens`, `completion_tokens`, `ocr_raw_text` in `INSERT INTO receipts`.
  - Include `"parse_meta": parse_meta` in the returned JSON.
- Update `GET /{household_id}` query to select the 7 new `r.parse_*` / `r.ocr_*` / `r.llm_*` / `r.*_tokens` columns and attach `"parse_meta"` dict (or `None` if `receipt["parse_model"] is None`) to each returned receipt.

- [ ] **Step 5: Run all backend tests to verify they pass**

Run: `.venv/bin/python -m unittest discover -s api/tests -v`
Expected: PASS (all 18 tests across `test_config_models.py`, `test_ocr.py`, `test_receipt_reader.py`, `test_receipts_router.py`)

- [ ] **Step 6: Commit**

```bash
git add api/schema.sql api/routers/receipts.py api/tests/test_receipts_router.py
git commit -m "feat: add receipt models endpoint and persist parse telemetry"
```

---

### Task 5: Frontend Service, Query Hooks, Checkbox & i18n

**Files:**
- Modify: `frontend/hometracker/src/components/ui/Checkbox.tsx:1-27`
- Modify: `frontend/hometracker/src/features/shared/hooks/queryKeys.ts:1-15`
- Modify: `frontend/hometracker/src/services/receiptService.ts:1-260`
- Modify: `frontend/hometracker/src/features/receipts/hooks/useReceipts.ts:1-85`
- Modify: `frontend/hometracker/src/locales/en.json`
- Modify: `frontend/hometracker/src/locales/hu.json`

**Interfaces:**
- Consumes: Backend `GET /api/receipts/models`, `POST /api/receipts/parse`, `GET /api/receipts/{household_id}`
- Produces:
  - `Checkbox` prop: `disabled?: boolean` (prevents `onChange` and dims styling when true)
  - `queryKeys.receipts.models()`
  - Types in `receiptService.ts`:
    - `ReceiptModel`: `{ id: string; label: string; model_name: string; supports_multimodal: boolean; configured: boolean; is_default: boolean }`
    - `BackendParseMeta`: `{ model: string; multimodal: boolean; ocr_duration_ms: number | null; llm_duration_ms: number | null; prompt_tokens: number | null; completion_tokens: number | null; ocr_raw_text: string | null }`
    - `UIParseMeta`: `{ model: string; shortModel: string; multimodal: boolean; ocrDurationMs: number | null; llmDurationMs: number | null; totalDurationMs: number | null; promptTokens: number | null; completionTokens: number | null; ocrRawText: string | null }`
    - `UIReceipt.parseMeta: UIParseMeta | null`
    - `UploadReceiptInput`: `{ file: File; modelId: string; multimodal: boolean }`
  - Functions:
    - `formatShortModelName(model: string): string` (returns substring after last `/`, or `model` if none)
    - `receiptService.fetchModels(): Promise<ReceiptModel[]>`
    - `receiptService.uploadReceipt(householdId: string, file: File, options?: { modelId?: string; multimodal?: boolean })`
  - Hooks in `useReceipts.ts`:
    - `useReceiptModels()`
    - `useUploadReceipt(householdId)` accepting `File | UploadReceiptInput` (backward-compatible until Task 6 switches caller to `UploadReceiptInput`)
  - i18n keys under `groceries.upload.*` (`modelLabel`, `multimodalLabel`, `visionHint`, `ocrHint`, `notConfigured`) and `groceries.parseMeta.*` (`visionBadge`, `ocrBadge`, `detailsTitle`, `model`, `mode`, `modeMultimodal`, `modeOcr`, `ocrTime`, `llmTime`, `totalTime`, `tokens`, `rawOcrText`, `copy`, `copied`).

- [ ] **Step 1: Update `Checkbox.tsx`, `queryKeys.ts`, `receiptService.ts`, `useReceipts.ts`, and locale files**

- `Checkbox.tsx`: add optional `disabled?: boolean` prop; when `disabled` is true, ignore clicks, apply `opacity-50 cursor-not-allowed`, and suppress hover border change.
- `queryKeys.ts`: add `models: () => [...queryKeys.receipts.all, 'models'] as const` under `receipts`.
- `receiptService.ts`:
  - Export `ReceiptModel`, `BackendParseMeta`, `UIParseMeta`, `UploadReceiptInput`, and `formatShortModelName`.
  - Add optional `parse_meta?: BackendParseMeta | null` to `BackendReceipt` and `parseMeta: UIParseMeta | null` to `UIReceipt`.
  - Map `receipt.parse_meta` in `fetchReceipts` (`totalDurationMs` = `(ocr ?? 0) + llm` when `llm !== null`, else `null`; `null` if `parse_meta` is null/undefined).
  - Add `fetchModels()` calling `GET ${API_BASE_URL}/models`.
  - Update `uploadReceipt(householdId, file, options?)` to append `model_id` and `multimodal` (`String(options.multimodal)`) to `FormData` when provided.
- `useReceipts.ts`:
  - Export `useReceiptModels()` using `queryKeys.receipts.models()` and `receiptService.fetchModels`.
  - Update `useUploadReceipt` mutationFn to accept `File | UploadReceiptInput` and pass `{ modelId, multimodal }` to `receiptService.uploadReceipt`.
- `en.json` & `hu.json`: add matching translation keys under `groceries.upload` and `groceries.parseMeta` in both English and natural Hungarian (matching existing formal `"Ön"` / concise UI style in `hu.json`).

- [ ] **Step 2: Verify TypeScript compilation, Vite build, and ESLint**

Run: `npm --prefix frontend/hometracker run build && npm --prefix frontend/hometracker run lint`
Expected: `tsc -b`, `vite build`, and `eslint .` all exit 0 with zero errors

- [ ] **Step 3: Commit**

```bash
git add frontend/hometracker/src/components/ui/Checkbox.tsx frontend/hometracker/src/features/shared/hooks/queryKeys.ts frontend/hometracker/src/services/receiptService.ts frontend/hometracker/src/features/receipts/hooks/useReceipts.ts frontend/hometracker/src/locales/en.json frontend/hometracker/src/locales/hu.json
git commit -m "feat: add frontend receipt model service, hooks, and EN/HU i18n"
```

---

### Task 6: Frontend Upload Controls & Parse Telemetry UI

**Files:**
- Modify: `frontend/hometracker/src/features/receipts/hooks/useReceiptSplitterLogic.ts:1-138`
- Modify: `frontend/hometracker/src/features/receipts/components/ReceiptSplitter.tsx:1-643`

**Interfaces:**
- Consumes: `useReceiptModels`, `useUploadReceipt`, `ReceiptModel`, `UIParseMeta`, `Checkbox` (`disabled`), `Badge`, and `groceries.upload.*` / `groceries.parseMeta.*` i18n keys from Task 5.
- Produces:
  - Upload modal with model `<select>` dropdown + **Multimodal** checkbox + active-mode caption.
  - Receipt card header badge showing `shortModel · Vision` or `shortModel · OCR` when `parseMeta` is present.
  - Collapsible **Parse Details** panel inside expanded receipt view showing model, mode, OCR/LLM/total durations, prompt/completion tokens, and raw OCR text `<pre>` block with a Copy button.

- [ ] **Step 1: Update `useReceiptSplitterLogic.ts`**

- Fetch `const { data: availableModels = [] } = useReceiptModels();`.
- Manage `selectedModelId` (default `"gemini"`, synced to the default configured model from `availableModels` when loaded) and `isMultimodal` (default `true`).
- Add `handleModelChange(modelId: string)`:
  - Updates `selectedModelId`.
  - Looks up the selected model in `availableModels`: if `!model.supports_multimodal`, forces `isMultimodal = false`; if `model.supports_multimodal`, defaults `isMultimodal = true`.
- Expose `selectedModel`, `selectedModelId`, `isMultimodal`, `setIsMultimodal`, `availableModels`, `handleModelChange`.
- Update `handleUpload` to call `uploadMutation.mutateAsync({ file: selectedFile, modelId: selectedModelId, multimodal: isMultimodal })`, and surface `err instanceof Error ? err.message : t('groceries.errors.uploadFailed')` on error (also fixes the missing `groceries.upload.error` key bug).
- Reset `selectedModelId` and `isMultimodal` back to the default model's state when `closeUploadModal` or upload succeeds.

- [ ] **Step 2: Update `ReceiptSplitter.tsx`**

- **Upload Modal:** Below the file dropzone, render a sleek dark settings container (`bg-neutral-950/60 border border-neutral-800 rounded-2xl p-4 text-left flex flex-col gap-3`) containing:
  - Model `<select>` labeled with `t('groceries.upload.modelLabel')`, rendering each `ReceiptModel` option (`disabled={!m.configured}`, showing `${m.label} (${m.model_name})` and appending `t('groceries.upload.notConfigured')` when `!m.configured`).
  - **Multimodal** row using `<Checkbox checked={isMultimodal} disabled={!selectedModel?.supports_multimodal || isUploading} onChange={() => setIsMultimodal(prev => !prev)} />` + label `t('groceries.upload.multimodalLabel')`.
  - Subtle caption showing `t('groceries.upload.visionHint')` when `isMultimodal` is true and `t('groceries.upload.ocrHint')` when false.
- **Receipt Card Header:** When `receipt.parseMeta` is non-null, render a compact `<Badge>` next to the date with variant `emerald` (vision) or `purple` (OCR) showing `{receipt.parseMeta.shortModel} · {t(receipt.parseMeta.multimodal ? 'groceries.parseMeta.visionBadge' : 'groceries.parseMeta.ocrBadge')}`.
- **Expanded Receipt View:** Add a small `ParseDetailsPanel` sub-component (collapsed by default via local `useState(false)`), rendered only when `receipt.parseMeta` is non-null:
  - Clickable header toggle with `ChevronDown` and `t('groceries.parseMeta.detailsTitle')`.
  - When expanded: compact metadata grid (Model, Mode, OCR time if non-null, LLM time, Total time, Prompt/Completion tokens if non-null) and—when `parseMeta.ocrRawText` is present—a scrollable monospace `<pre>` block (`max-h-60 overflow-auto whitespace-pre-wrap`) with a one-click Copy button (`navigator.clipboard.writeText`) that briefly switches to `t('groceries.parseMeta.copied')`.

- [ ] **Step 3: Verify TypeScript build, ESLint, and full backend test suite**

Run: `npm --prefix frontend/hometracker run build && npm --prefix frontend/hometracker run lint && .venv/bin/python -m unittest discover -s api/tests -v`
Expected: Frontend build + lint exit 0, and all backend unit/router tests PASS

- [ ] **Step 4: Commit**

```bash
git add frontend/hometracker/src/features/receipts/hooks/useReceiptSplitterLogic.ts frontend/hometracker/src/features/receipts/components/ReceiptSplitter.tsx
git commit -m "feat: add upload model/multimodal controls and receipt parse details UI"
```

---

## Post-Implementation Local Verification Checklist

After all tasks complete, verify end-to-end on the host (requires `tesseract-ocr-hun` installed on host via `sudo apt install tesseract-ocr-hun` for local `./dev.sh` runs, or testing inside `docker compose up --build`):
1. Run `python api/init_db.py` (or `./dev.sh --reset`) so the 7 new nullable columns exist on `public.receipts`.
2. Verify `GET /api/receipts/models` returns both Gemini and DeepSeek with expected `configured` flags.
3. Upload a Hungarian receipt image with **Gemini + Multimodal ON** -> verify `Vision` badge and Parse Details (no OCR time, no raw OCR text).
4. Upload the same image with **Gemini + Multimodal OFF** -> verify `OCR` badge, Tesseract OCR timing, and raw Hungarian OCR text with intact accents.
5. Upload with **DeepSeek** (checkbox automatically unchecked & disabled) -> verify `OCR` badge, DeepSeek model name, timings, tokens, and raw OCR text.
