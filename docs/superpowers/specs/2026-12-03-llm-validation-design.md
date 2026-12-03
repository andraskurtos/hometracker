# Optional Second-Pass LLM Validation Design

Date: 2026-12-03

## Intent & Why
Receipt parsing has a free deterministic oracle: `sum(quantity * price_paid) == total_amount`. Adding an opt-in second-pass LLM repair triggered only on sum mismatches lets HomeTracker self-correct parsing errors (missed discounts, weighted-item prices, multipack math) with zero overhead on accurate parses, and lets the user compare single-pass vs. verify-and-repair recovery rates across Vision and OCR+LLM pipelines for their assignment paper.

## Approach
**Conditional, single-retry fresh-session repair using the same model and modality (Selected).**
- *Why others don't fit:* Multi-turn chat anchors on the first pass's mistakes; unbounded retries multiply latency/cost; cross-model repair (e.g., Gemini vision fixing DeepSeek OCR) would confound Vision vs. OCR paper comparisons.

## Design
1. **Upload Modal:** Optional **"LLM Validation"** checkbox (`validate: bool`, unchecked by default **[Designer's call]**), sent as multipart `Form` field `validate` to `POST /api/receipts/parse`.
2. **Backend Verify-and-Repair (`api/receipt_reader.py`):**
   - Compute `initial_diff = round(scanned_total - sum(qty * price_paid), 2)` after Pass 1.
   - If `validate=True` and `abs(initial_diff) > 0.01`, run one fresh `litellm.completion` using the same model config and same source (already-encoded base64 image in multimodal mode, or `<ocr_text>` in OCR mode — no duplicate OCR), passing Pass 1 JSON and exact math discrepancy, instructing the model to re-verify against the receipt source (not blindly change `total_amount` or fabricate prices) and include a brief `validation_notes` string.
   - Regression guard: accept Pass 2 only if `abs(final_diff) < abs(initial_diff)`; if equal/worse or if Pass 2 fails JSON/schema parsing, keep Pass 1 cleanly.
3. **Database & API (`api/schema.sql`, `api/routers/receipts.py`):**
   - Add 9 nullable columns to `public.receipts` (with idempotent `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`): `validation_enabled`, `validation_ran`, `validation_accepted`, `validation_duration_ms`, `validation_prompt_tokens`, `validation_completion_tokens`, `validation_initial_diff`, `validation_final_diff`, `validation_notes`.
   - Persist and expose them inside `parse_meta` on `/parse` and `GET /api/receipts/{household_id}`.
4. **Frontend UI (`ReceiptSplitter.tsx`, EN/HU i18n):**
   - Add checkbox + helper caption in upload modal.
   - Display validation status, before → after diff, validation time/tokens, and `validation_notes` inside **Parse Details**, and include validation duration in `Total Time`.
