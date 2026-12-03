# Optional Second-Pass LLM Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add an optional, checkbox-controlled second-pass LLM verification and repair step triggered when parsed items do not sum to the scanned receipt total, persisting and displaying before/after validation telemetry.

**Architecture:** `api/receipt_reader.py` adds `compute_sum_diff` and a conditional fresh-session repair pass reusing the existing base64 image or OCR text, guarded by strict error reduction (`abs(new_diff) < abs(initial_diff)`). `api/schema.sql` and `api/routers/receipts.py` persist and return the 9 nullable `validation_*` fields inside `parse_meta`. The React upload modal adds an opt-in "LLM Validation" checkbox and `ParseDetailsPanel` displays validation status, diff improvement, timing/tokens, and notes in EN/HU.

**Tech Stack:** FastAPI, PostgreSQL (`psycopg2`), LiteLLM, Python 3.14 (`unittest`), React 19, TypeScript, Tailwind CSS 4, i18next.

**Spec:** `docs/superpowers/specs/2026-12-03-llm-validation-design.md`

## Global Constraints
- Default `validate` is `False` (opt-in); single-pass uploads remain unchanged.
- Never re-run OCR during validation; reuse `ocr_raw_text` or `base64_image` from Pass 1.
- Never accept a repair that makes `abs(diff)` worse or equal, and never fail an otherwise valid Pass 1 upload if Pass 2 throws or returns malformed JSON.
- All new DB columns on `public.receipts` must be nullable with idempotent `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`.
- Full EN/HU i18n coverage; zero new ESLint errors; `tsc -b && vite build` must pass.

## Review Focus
- **Pass 2 failure/malformed JSON resilience:** Must degrade gracefully to Pass 1 (`validation_ran=True, validation_accepted=False`) rather than failing the receipt upload.
- **No duplicate OCR call:** OCR mode validation must reuse Pass 1 `ocr_raw_text` (`ocr.extract_text` called exactly once).
- **Regression guard:** Pass 2 returning equal or worse `abs(diff)` must be rejected and Pass 1 data preserved.
- **`validation_notes` stripped from `parsed_data`:** Must live in `parse_meta["validation_notes"]` without polluting `parsed_data`.
- **Null-safe frontend handling:** Legacy receipts or older `parse_meta` rows with `validation_enabled: null` must render cleanly without crashing.

---

### Task 1: Verify-and-Repair Pipeline (`api/receipt_reader.py`)
**Files:** Modify `api/receipt_reader.py`, `api/tests/test_receipt_reader.py`
**Interfaces:**
- Produces: `compute_sum_diff(parsed_data: dict) -> float`, updated `ReceiptReader.get_receipt_data(image_file_object, model_config=None, multimodal=True, validate=False) -> tuple[dict, dict]` with `validation_*` fields in `parse_meta`.
- [ ] Step 1: Add 5 failing unit tests covering `validate=False`, `validate=True` exact match skip, multimodal repair accepted, OCR repair rejected on regression (and `ocr.extract_text` called once), and Pass 2 malformed JSON graceful fallback.
- [ ] Step 2: Run `.venv/bin/python -m unittest api/tests/test_receipt_reader.py -v` -> FAIL.
- [ ] Step 3: Implement `compute_sum_diff`, `_build_validation_prompt`, and conditional repair pass in `api/receipt_reader.py`.
- [ ] Step 4: Run `.venv/bin/python -m unittest api/tests/test_receipt_reader.py -v` -> PASS.
- [ ] Step 5: Commit.

### Task 2: Schema & Receipt Router (`api/schema.sql`, `api/routers/receipts.py`)
**Files:** Modify `api/schema.sql`, `api/routers/receipts.py`, `api/tests/test_receipts_router.py`
**Interfaces:**
- Produces: 9 nullable `validation_*` columns on `public.receipts`, `validate: bool = Form(False)` on `POST /api/receipts/parse`, persisted and returned inside `parse_meta` on `/parse` and `GET /api/receipts/{household_id}`.
- [ ] Step 1: Update `api/schema.sql` (`CREATE TABLE` + idempotent `ALTER TABLE`).
- [ ] Step 2: Add failing router tests for `validate=true` forwarding/persistence and `GET /{household_id}` returning `validation_*` in `parse_meta`.
- [ ] Step 3: Run `.venv/bin/python -m unittest api/tests/test_receipts_router.py -v` -> FAIL.
- [ ] Step 4: Update `api/routers/receipts.py`.
- [ ] Step 5: Run `.venv/bin/python -m unittest discover -s api/tests -v` -> PASS.
- [ ] Step 6: Commit.

### Task 3: Frontend Checkbox, Parse Details UI & EN/HU i18n
**Files:** Modify `frontend/hometracker/src/services/receiptService.ts`, `frontend/hometracker/src/features/receipts/hooks/useReceipts.ts`, `frontend/hometracker/src/features/receipts/hooks/useReceiptSplitterLogic.ts`, `frontend/hometracker/src/features/receipts/components/ReceiptSplitter.tsx`, `frontend/hometracker/src/locales/en.json`, `frontend/hometracker/src/locales/hu.json`
- [ ] Step 1: Add `validate` to `UploadReceiptInput` / `uploadReceipt`, map `validation_*` fields in `UIParseMeta` (including `validationDurationMs` in `totalDurationMs`), wire `isValidationEnabled` (default `false`) in `useReceiptSplitterLogic.ts`, render checkbox + hint in upload modal and validation telemetry/notes in `ParseDetailsPanel`, and add EN/HU translations.
- [ ] Step 2: Run `npm --prefix frontend/hometracker run build` and targeted `eslint` -> PASS.
- [ ] Step 3: Sync local dev DB non-destructively (`cd api && ../.venv/bin/python init_db.py`), commit, and run final fresh review.
