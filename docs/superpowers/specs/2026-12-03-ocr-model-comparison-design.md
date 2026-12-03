# Non-Multimodal (OCR + LLM) Receipt Parsing & Model Comparison Design

Date: 2026-12-03

## 1. Intent & Why

HomeTracker currently parses grocery receipts through a single multimodal path (Gemini vision via LiteLLM). The goal of this change is to add a non-multimodal parsing pipeline (local OCR followed by a text-only LLM) alongside the existing multimodal flow, add DeepSeek model configuration, and record per-run telemetry so the user can compare approaches directly inside the app for an academic assignment paper.

Specifically, the design supports three comparable experimental setups on the same receipt images:
1. **Gemini (Multimodal / Vision)** — baseline vision-language parsing (remains the default).
2. **Gemini (Non-Multimodal / OCR + LLM)** — isolates the effect of OCR vs. direct image input while holding the model constant.
3. **DeepSeek (Non-Multimodal / OCR + LLM)** — compares a text-only model against Gemini on the exact same OCR pipeline.

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Configure DeepSeek alongside Gemini in `.env` (model identifier, API base URL, API key) and expose available models to the frontend dynamically.
- Allow selecting the model (dropdown) and toggling **Multimodal** (checkbox, enabled by default for multimodal models; unchecked and disabled for text-only models) when uploading a receipt.
- Run local Tesseract OCR (`hun+eng`) on the receipt image when Multimodal is disabled, then pass the extracted text to the chosen LLM for deciphering, unit conversion, discount math, aggregation, and pantry categorization.
- Persist parse metadata and telemetry on each receipt in PostgreSQL (`parse_model`, `parse_multimodal`, `ocr_duration_ms`, `llm_duration_ms`, `prompt_tokens`, `completion_tokens`, `ocr_raw_text`).
- Display a compact model/mode badge on receipt cards and a collapsible parse-details panel (timings, token counts, raw OCR text) in the expanded receipt view.
- Maintain full English and Hungarian i18n coverage (`en.json`, `hu.json`) and the existing "Premium Kiosk" dark UI aesthetic.

### Non-Goals
- Automated batch benchmark runner, ground-truth accuracy scoring, or CSV export UI (raw data can be read directly from the UI or queried from Postgres).
- Supporting user-supplied API keys or arbitrary free-text model names from the frontend (models are strictly server-configured via `.env`).
- Refactoring the `items` catalog upsert (`ON CONFLICT (receipt_name)`) schema. *(Caveat for experiments: if the exact same receipt is uploaded twice to the same database and both runs produce the exact same `receipt_name`, the second receipt links to the first run's catalog `name`/`size`/`size_type` while still storing its own `quantity`, `price_paid`, and `receipts` metadata.)*
- Neural OCR (RapidOCR/EasyOCR) or external cloud OCR APIs in this iteration.

### Anti-Goals
- **Degrading the default workflow:** Uploading a receipt with Gemini multimodal must remain the default with no extra clicks required.
- **Silent mode fallback:** Never silently fall back between multimodal and OCR modes, or silently drop Hungarian OCR language support—experimental telemetry must faithfully reflect what ran, or fail with a clear error.
- **Bloating the container or breaking Python 3.14:** Do not introduce heavy ML frameworks (PyTorch/CUDA) into `api/Dockerfile` (`python:3.14-slim`) or dependencies without Python 3.14 support.
- **Breaking startup without DeepSeek:** The app must still boot and run normally with Gemini if DeepSeek env vars are unset or placeholder values.

## 3. Constraints

- **Backend stack:** FastAPI + PostgreSQL (`psycopg2`) + LiteLLM (`litellm==1.83.7`) on Python 3.14 (`python:3.14-slim` in `api/Dockerfile`, `.venv` locally via `dev.sh`).
- **Dependency hygiene:** `api/requirements.in` is the hand-maintained dependency list; `api/requirements.txt` is compiled from it.
- **Host & Docker OCR availability:** `/usr/bin/tesseract` is installed locally with `eng`/`afr`/`osd`, missing `tesseract-ocr-hun`; Docker `python:3.14-slim` currently installs only `libpq5` and needs `tesseract-ocr` + `tesseract-ocr-hun`.
- **Receipt language:** Hungarian grocery receipts containing diacritics (`áéíóöőúüű`), unit-price lines, and negative discount lines.
- **Database workflow:** `api/schema.sql` is the single source of truth (`api/init_db.py --reset` rebuilds from scratch; non-reset applies statements idempotently). New columns on `receipts` must be nullable so existing receipts remain valid.
- **Frontend stack:** React 19, Vite, TypeScript (strict), Tailwind CSS 4, TanStack Query, `lucide-react`, i18next (`en.json` + `hu.json`, no hardcoded UI strings).

## 4. Approaches Considered

### Approach 1: Local Tesseract (`pytesseract` + `tesseract-ocr-hun`) + LiteLLM *(Selected)*
Run Tesseract locally with light Pillow preprocessing (EXIF transpose, grayscale, autocontrast) and `hun+eng` tessdata, then pass the extracted text into the existing LiteLLM completion pipeline.
- **Tradeoffs:** Free, offline, fast (~0.5–1.5s), small Docker footprint (~30 MB), zero Python 3.14 wheel risk, and provides the classic "traditional OCR + text LLM vs. multimodal VLM" contrast ideal for a paper. Lower raw accuracy than neural OCR on heavily crumpled, tilted, or low-contrast thermal receipts.
- **Why selected:** Chosen by the user. Fits the slim Python 3.14 Docker setup and already-installed local Tesseract binary while keeping OCR isolated behind a dedicated module (`api/ocr.py`) for easy future swapping.

### Approach 2: Local Neural OCR (`RapidOCR` / ONNX with Latin model) + LiteLLM
Run a local deep-learning OCR model via ONNXRuntime configured with a Latin recognition model for Hungarian diacritics, then feed extracted text to LiteLLM.
- **Tradeoffs:** Stronger on skewed, shadowed, or multi-column receipt photos while remaining free and local, but adds ~200 MB+ to Docker images, slower CPU inference (~2–5s), model weight management, and Python 3.14 wheel risk.

### Approach 3: External Cloud OCR API + LiteLLM
Call a third-party OCR API (e.g., Google Cloud Vision or Mistral OCR) with its own API key, then pass extracted text to Gemini or DeepSeek via LiteLLM.
- **Tradeoffs:** Best raw OCR accuracy on messy Hungarian receipts with zero system packages in Docker, but introduces a third paid/rate-limited API dependency and blurs the "local OCR + LLM vs. multimodal VLM" comparison.

## 5. Decided Design

Items marked **[Designer's call]** are sensible defaults filled in for review; everything else reflects explicit user decisions.

### 5.1 Environment Configuration & Model Registry
- Preserve existing Gemini env vars:
  - `LLM_MODEL` (default `gemini/gemini-2.5-flash`)
  - `GEMINI_API_KEY`
  - `GEMINI_API_BASE` (optional, empty by default) **[Designer's call]**
- Add DeepSeek env vars:
  - `DEEPSEEK_MODEL` (default `deepseek/deepseek-chat`)
  - `DEEPSEEK_API_BASE` (default `https://api.deepseek.com`)
  - `DEEPSEEK_API_KEY`
- Add optional OCR language env var:
  - `OCR_LANG` (default `hun+eng`) **[Designer's call]**
- Update `.env.example`, `api/.env.example`, `docker-compose.yml` (pass new env vars into `api` service), and `setup.sh` (preserve DeepSeek env vars if present when regenerating `.env`).
- Define a server-side model registry in `api/config.py` with two entries (`gemini` and `deepseek`):
  - `gemini`: `supports_multimodal=True`, `configured=bool(MODEL_NAME and GEMINI_API_KEY and GEMINI_API_KEY != "change_me")`
  - `deepseek`: `supports_multimodal=False`, `configured=bool(DEEPSEEK_MODEL and DEEPSEEK_API_KEY and DEEPSEEK_API_KEY != "change_me")` **[Designer's call]**

### 5.2 Backend API Endpoints
- **New `GET /api/receipts/models`** (authenticated via `get_current_user_id`): **[Designer's call]**
  - Returns the list of models from the registry:
    ```json
    {
      "status": "success",
      "data": [
        {
          "id": "gemini",
          "label": "Gemini",
          "model_name": "gemini/gemini-2.5-flash",
          "supports_multimodal": true,
          "configured": true,
          "is_default": true
        },
        {
          "id": "deepseek",
          "label": "DeepSeek",
          "model_name": "deepseek/deepseek-chat",
          "supports_multimodal": false,
          "configured": false,
          "is_default": false
        }
      ]
    }
    ```
  - Must be registered before `GET /api/receipts/{household_id}` in `api/routers/receipts.py` so FastAPI does not match `"models"` as a `household_id`.
- **Updated `POST /api/receipts/parse`:**
  - Keep `household_id: str` (query param) and `file: UploadFile = File(...)`.
  - Add optional multipart form fields with backward-compatible defaults:
    - `model_id: str = Form("gemini")` **[Designer's call]**
    - `multimodal: bool = Form(True)` **[Designer's call]**
  - Validation (return HTTP 400 with clear `detail`):
    - Unknown `model_id`.
    - Selected model is not configured (missing API key/model).
    - `multimodal=True` requested for a model with `supports_multimodal=False`.
  - Persist parse metadata columns on `INSERT INTO receipts`.
  - Include `parse_meta` alongside `data` in the success response.
- **Updated `GET /api/receipts/{household_id}`:**
  - Select the new columns from `receipts` and return a `parse_meta` object on each receipt (or `null` when `parse_model` is `NULL` for legacy receipts):
    ```json
    "parse_meta": {
      "model": "deepseek/deepseek-chat",
      "multimodal": false,
      "ocr_duration_ms": 842,
      "llm_duration_ms": 2310,
      "prompt_tokens": 1150,
      "completion_tokens": 420,
      "ocr_raw_text": "..."
    }
    ```

### 5.3 OCR Module (`api/ocr.py`)
- Single entry point `extract_text(image_file_object, lang=OCR_LANG) -> tuple[str, int]` returning `(raw_text, ocr_duration_ms)`.
- Image preprocessing via Pillow: **[Designer's call]**
  - Open image, apply `ImageOps.exif_transpose` so rotated mobile photos are upright.
  - Convert to grayscale (`"L"`), apply light `ImageOps.autocontrast`, cap max dimension at `2400px` only if larger (avoid aggressive downscaling that blurs receipt text).
- Run `pytesseract.image_to_string(img, lang=lang, config="--psm 6")`.
- If Tesseract fails because a language pack (e.g., `hun`) is missing, raise a clear runtime error naming the missing language / package (`tesseract-ocr-hun`) rather than silently falling back to English-only. **[Designer's call]**
- If extracted text is empty/whitespace-only, raise an error that maps to HTTP 422 so the LLM is not called on empty text. **[Designer's call]**

### 5.4 Receipt Parsing Pipeline (`api/receipt_reader.py`)
- Refactor `ReceiptReader.get_receipt_data(...)` to accept `model_config` (from registry), `multimodal: bool`, and `categories`.
- Keep all extraction, unit conversion, multipack, aggregation, discount math, food classification, pantry category list, and JSON schema rules identical between multimodal and OCR paths so experiments remain apples-to-apples.
- Prompt difference:
  - **Multimodal (`multimodal=True`):** Resize image (`thumbnail((1600, 1600))`, EXIF-transposed), JPEG base64 encode, send existing image prompt + `image_url` content block.
  - **Non-Multimodal (`multimodal=False`):** Call `ocr.extract_text(...)` first, then send a text-only user message using the same rules plus a short note that the input is OCR-extracted receipt text (which may contain minor OCR typos or spacing artifacts) followed by the raw OCR text delimited clearly.
- Call `litellm.completion(...)` passing `model`, `api_key`, optional `api_base` (only if set), `response_format={"type": "json_object"}`, and `temperature=0.0`.
- Measure `llm_duration_ms` with `time.perf_counter()` and extract `prompt_tokens` / `completion_tokens` defensively from `response.usage` (defaulting to `None` if unavailable).
- Return both `parsed_data` and `parse_meta` dictionary.

### 5.5 Database Schema (`api/schema.sql`)
Add nullable columns to `public.receipts`:
```sql
parse_model character varying(255),
parse_multimodal boolean,
ocr_duration_ms integer,
llm_duration_ms integer,
prompt_tokens integer,
completion_tokens integer,
ocr_raw_text text
```
*(Note: `api/init_db.py --reset` applies `schema.sql` cleanly on fresh/dev DBs; for an existing DB that is not reset, an idempotent `ALTER TABLE public.receipts ADD COLUMN IF NOT EXISTS ...` block at the bottom of `schema.sql` or manual `ALTER TABLE` can add the columns without losing data. **[Designer's call]**: include the columns directly in `CREATE TABLE public.receipts` AND keep a short `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` migration note/statement so `python init_db.py` without `--reset` also upgrades an existing dev DB automatically!)*

### 5.6 Frontend UI & i18n
- **Upload Modal (`ReceiptSplitter.tsx` + `useReceiptSplitterLogic.ts` + `useReceipts.ts` + `receiptService.ts`):**
  - Fetch available models via `useQuery` (`GET /api/receipts/models`).
  - Add a model `<select>` dropdown (defaulting to the server's default configured model, Gemini; unconfigured models rendered as disabled options with a `(not configured)` suffix). **[Designer's call]**
  - Add the **Multimodal** checkbox using the existing [Checkbox.tsx](file:///home/andrish/Work/personal/receipt/frontend/hometracker/src/components/ui/Checkbox.tsx) component (extended with `disabled?: boolean`).
    - When switching to a model with `supports_multimodal === false` (DeepSeek), automatically set `multimodal = false` and disable the checkbox.
    - When switching to a model with `supports_multimodal === true` (Gemini), default `multimodal = true` and enable the checkbox.
  - Display a short 1-line helper caption under the checkbox describing the active pipeline (vision vs. Tesseract OCR + LLM).
  - Send `model_id` and `multimodal` in the `FormData` to `POST /api/receipts/parse`.
  - Reset modal selections to default on close/success.
- **Receipt List Card (`ReceiptSplitter.tsx`):**
  - When `receipt.parseMeta` is present, show a compact [Badge.tsx](file:///home/andrish/Work/personal/receipt/frontend/hometracker/src/components/ui/Badge.tsx) displaying short model name (text after `/` if present) and mode (`Vision` / `OCR`).
- **Expanded Receipt View (`ReceiptSplitter.tsx`):**
  - When `receipt.parseMeta` is present, show a collapsible **"Parse Details"** section (collapsed by default) containing:
    - Model, Mode (`Multimodal` / `OCR + LLM`)
    - Timing: OCR ms (when present), LLM ms, Total ms
    - Tokens: Prompt / Completion (when present)
    - Raw OCR Text inside a scrollable monospace `<pre>` block (when `ocrRawText` is present) with a Copy button. **[Designer's call]**
- **i18n (`en.json` and `hu.json`):**
  - Add translations for model selector label, multimodal checkbox label, mode helper captions, badge mode labels, parse details labels, and unconfigured-model hint.

## 6. Left to the Builder

- Exact Tailwind styling, spacing, and `lucide-react` icon choices consistent with the existing "Premium Kiosk" dark aesthetic.
- Defensive JSON extraction in `receipt_reader.py` (e.g., stripping accidental markdown code fences if a text-only model wraps JSON despite `response_format`).
- Exact unit/integration test structure, mocking strategy for LiteLLM and `pytesseract`, and verifying TypeScript/Vite build.
- Updating `api/Dockerfile` (`tesseract-ocr` + `tesseract-ocr-hun`), adding `pytesseract` to `api/requirements.in`, and regenerating `api/requirements.txt` for Python 3.14.
- Documenting the one-time host requirement (`tesseract-ocr-hun`) for local `./dev.sh` development.

