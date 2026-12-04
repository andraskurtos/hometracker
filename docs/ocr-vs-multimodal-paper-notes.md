# Multimodal VLM vs. OCR + Text-LLM Receipt Parsing: Empirical Findings & Architectural Analysis

Date: 2026-12-04  
Project: HomeTracker (`feat/ocr-model-comparison`)

This document captures concrete experimental observations, failure modes, architectural solutions, and controlled benchmark data collected while building and evaluating non-multimodal (OCR + LLM) and multimodal (VLM) Hungarian grocery receipt parsing pipelines—alongside deterministic-oracle second-pass LLM validation—in HomeTracker.

---

## 1. System & Experimental Matrix

HomeTracker supports four independent experimental axes selectable per upload in the UI and logged per receipt in PostgreSQL (`public.receipts`):

| Axis | Options | Purpose in Evaluation |
|---|---|---|
| **Model** | `gemini/gemini-2.5-flash` (vision-capable), `deepseek` (text-only via LiteLLM / OpenAI-compatible API) | Separates model capability from input modality |
| **Modality** | **Multimodal (Vision)** vs. **Non-Multimodal (OCR + Text LLM)** | Directly tests direct image encoding vs. OCR text bottleneck |
| **OCR Engine** *(when non-multimodal)* | **Tesseract 5 (`hun+eng`)** vs. **RapidOCR (`PP-OCRv5` Latin + Deskewed 2D Layout)** | Compares classical OCR against modern neural OCR + spatial reconstruction |
| **Second-Pass LLM Validation** | **Off** vs. **On (conditional fresh-session repair)** | Tests Reflexion-style verify-and-repair using the receipt's deterministic sum oracle (`sum(qty * price_paid) == total_amount`) |

Recorded per-receipt telemetry: `parse_model`, `parse_multimodal`, `ocr_engine`, `ocr_duration_ms`, `llm_duration_ms`, `prompt_tokens`, `completion_tokens`, `ocr_raw_text`, `validation_enabled`, `validation_ran`, `validation_accepted`, `validation_duration_ms`, `validation_prompt_tokens`, `validation_completion_tokens`, `validation_initial_diff`, `validation_final_diff`, and `validation_notes`.

---

## 2. Real-World Case Study: Hungarian SPAR Thermal Receipt

A real phone photograph of a 21-line Hungarian SPAR grocery receipt (true total: **13,135 Ft**) was processed across pipelines in the live dev environment.

### 2.1 Quantitative Summary (Real SPAR Receipt — Complete 2×2 Matrix)

| Pipeline | OCR Time | Pass 1 Time | Pass 2 Time | Total Time | Pass 1 Tokens (in / out) | Pass 2 Tokens (in / out) | Total Tokens | Lines Accounted For | Scanned Total | Items Sum | Pass 1 Diff → Final Diff | Outcome |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Gemini 2.5 Flash (Vision, no val)** | — | 4.3–15.3 s | — | 4.3–15.3 s | 1,992 / 1,532 | — | 3,524 | 21 / 21 | 13,135 Ft | 16,933 Ft | `-3,798 Ft` | Accurate reading; 1 multipack error (`3 × 1,899`) |
| **Gemini 2.5 Flash (Vision + Val)** | — | 20.1 s *(1 retry)* | 11.7 s *(1 retry)* | 31.8 s | 1,992 / 1,517 | 3,057 / 1,958 | 8,524 | 21 / 21 | 13,135 Ft | **13,135 Ft** | **`-3,798 Ft → 0.00 Ft`** | Repaired to exact 0.00 Ft |
| **Gemini 2.5 Flash + RapidOCR (no val)** | 2,851 ms | 7.4 s | — | 10.3 s | 1,704 / 1,509 | — | 3,213 | 21 / 21 *(18 agg. rows)* | 13,135 Ft | 16,933 Ft | `-3,798 Ft` | **Identical `-3,798 Ft` multipack bug** as Vision Pass 1 |
| **Gemini 2.5 Flash + RapidOCR + Val** | **2,432 ms** | **9.1 s** | **6.3 s** | **17.8 s** | **1,704 / 1,505** | **2,699 / 1,909** | **7,817** | **21 / 21** | **13,135 Ft** | **13,135 Ft** | **`-3,798 Ft → 0.00 Ft`** | **Fastest & cheapest exact 0.00 Ft run** (44% faster than Vision+Val, 3.7× faster & 53.5% fewer tokens than DeepSeek) |
| **DeepSeek + RapidOCR (no val)** | 2,709 ms | 62.5 s | — *(not needed)* | 65.2 s | 1,634 / 15,183 | — | 16,817 | 21 / 21 *(19 agg. rows)* | 13,135 Ft | **13,135 Ft** | **`0.00 Ft`** | **Only pipeline to nail `3X52G` (`qty=3 × 633 Ft`) on Pass 1** via internal reasoning tokens |
| **DeepSeek + Tesseract (no val)** | 2,983–5,745 ms | 66.3–69.6 s | — | 69.3–75.3 s | 1,461–1,520 / 15,998–16,515 | — | 17,518–17,976 | 16 / 21 *(5 lost)* | **6,364–8,507 Ft** *(wrong!)* | 6,364–8,507 Ft | `0.00 Ft` *(false zero!)* | Severe OCR loss; total obliterated |
| **Gemini 2.5 Flash + Tesseract (no val)** | ~5.7 s | ~10 s | — | ~15.7 s | — | — | — | Partial | `null` | Partial | Crashed *(pre-fix)* | Refused to hallucinate missing total → exposed `float(None)` bug (fixed) |

**Key empirical findings from isolating Modality vs. Model on the same real photo:**
1. **Isolating perception vs. reasoning errors:** Gemini 2.5 Flash made the **exact same `-3,798.00 Ft` error** (`TWIST TH. JALAPENO 3X52G` → `qty = 3, price_paid = 1,899`) under both **Vision** and **clean RapidOCR text**. Because the error persisted identically after eliminating image perception, this proves it is a **pure LLM instruction-following / arithmetic error**, not a vision or OCR error.
2. **Internal test-time compute vs. external deterministic verification:**
   - **DeepSeek (`openai/deepseek-flash`)** is a reasoning model that spent **15,183 completion tokens (62.5 s)** reasoning internally on Pass 1—which let it catch the multipack arithmetic (`1,899 / 3 = 633 Ft` per unit) and reach **`0.00 Ft` diff without Pass 2**.
   - **Gemini 2.5 Flash + RapidOCR + Validation** achieved the same exact **`13,135 Ft` (`0.00 Ft` diff)** in **`17.8 s` and `7,817` total tokens** (**3.7× faster and 53.5% fewer total tokens than DeepSeek**, and **44% faster / 8.3% fewer total tokens than Gemini Vision + Validation**)—and on receipts without a Pass 1 error, it pays only `~3,200` tokens (`~10 s`) because Pass 2 is skipped!
3. **RapidOCR vs. Tesseract on the real phone photo:** RapidOCR was up to **2.1× faster** (`2,432–2,851 ms` vs. `2,983–5,745 ms`) while raising line recall from **16/21 (with the grand total destroyed)** to **21/21 + exact `13 135 Ft` total + `BANKKARTYA` payment method**, and completely eliminating the `1 499 → 499` Hungarian thousands-space split.

### 2.2 Side-by-Side Raw OCR Output on the Same Real SPAR Photo

#### Tesseract (`hun+eng`, `--psm 6`, `5,745 ms`) — Destroyed Lower Half & Total

```text
C00 ZEWA D.EU.P.FEH/DCARE IRY. 1 499             <- Real price: 1 499 Ft (split into qty=1, price=499)
CO0 SPAR JUIC$¢_LIMON.O,7I ! j 9839,             <- Real price: 839 Ft
E00 DRS GONGYO%EG 2 f ol                         <- Real price: 50 Ft (corrupted to "ol")
CO0 VIFON LAU THAT INSTLEVSO S 044               <- Real price: 449 Ft (corrupted to "044")
C00 YOPOKKL SAJTSZOSSZAL120G A — 1 499           <- Real price: 1 499 Ft (split into qty=1, price=499)
C00 SB DÁR . PARADICSOM 4006 kl ’25%ﬁgi          <- Real price: 259 Ft (corrupted to "'25%figi")
COD CSEMEGEHAGYMA DB M —A                        <- Real price: 349 Ft (price erased completely)
[5 items in lower half completely missing: BARILLA FUSILLI 799, TOAST KENYÉR 369,
 SPAR PESTO 699, HAZAI SZERETEM PAR. 761, TWIST JALAPENO 1899]
OSSZESKÉGÉEÉLÉÉÉEFTNT I’NF‘QRMACIO ""**Mx**x; k  <- Real total line ("ÖSSZESEN 13 135 Ft") obliterated
```

#### RapidOCR (`PP-OCRv5` Latin + LAB CLAHE + Deskewed 2D Layout, `2,709 ms`) — All 21 Items + Total Recovered

```text
  COO ZEWA D.EU.P. FEH/DCARE 3R        1 499
  COO S-BUDGET PAPIR 2R4T              546
  BOO FOKHAGY . VAJAS BAGETT (E)          239
  COO S-BUDGET GYUM. KEVER 450G          749
  BOO CSOK.RUD TEJKR. TOLT (KF)           139
  BOO CSOK.RUD TEJKR. TOLT (KE)           139
  BOO CARTEDOR AFONY . SAJTT140G          399
  BOO CARTEDOR AFONY. SAJTT140G          399
  COO SPAR JUICY LIMON.0.71            839
  EOO DRS GÖNGYOLEG                     50
  COO VIFON LAU THAI INSTLEV8O          449
  COO VIFON LAU THAI INSTLEV8O          449
  COO S-BUDGET HSZ EAERIZS 1KG (osig   605
  COO YOPOKKI SAJTSZOSSZAL120G        1 499
  COO BARILLA FUSILLbe50O Got Islorelynoskd 799
  COO SB DAR. PARADICSOM 400G aslonat obneil  259
 BOO S-BUD. TOAST KENYER 500G tosolo    369
 COO SPAR PESTO BAZS. 190G             699
 COO CSEMEGEHAGYMA DB                  349
 COO SPAR HAZAI SZERETEM PAR.           761
 COO TWIST TH. JALAPENO 3X52G        1 899
SSZESEN:                        13 135 Ft
BANKKARTYA:                       13 135 Ft
```

Even where thermal paper creases introduced minor mid-line artifacts (`BARILLA FUSILLbe50O Got Islorelynoskd 799`, `SB DAR. PARADICSOM 400G aslonat obneil  259`), every single item line, right-aligned price, the grand total (`13 135 Ft`), and the payment method (`BANKKARTYA: 13 135 Ft`) survived intact—giving the text-only LLM everything needed for a 100% accurate parse on Pass 1.

### 2.3 How Second-Pass Validation Fixed Gemini Vision

On Gemini Vision Pass 1, the prompt's multipack rule (*"If the item text implies a multipack like 3x28g, set quantity to the multiplier"*) interacted poorly with `TWIST TH. JALAPENO 3X52G` (printed as a single 1,899 Ft line): Pass 1 emitted `quantity=3, price_paid=1899` (`5,697 Ft` instead of `1,899 Ft`), creating a `-3,798 Ft` discrepancy (`13,135 - 16,933 = -3,798 = -2 × 1,899`).

When Pass 2 received the original receipt image, Pass 1's JSON, and the exact mathematical discrepancy (`-3,798.00 Ft` surplus), it diagnosed the exact error on its own:

> *"The initial parser incorrectly set quantity=3 for the 'TWIST TH. JALAPENO 3X52G' item instead of quantity=1 (the receipt shows it as a single line item priced at 1899 Ft). Correcting this quantity resolves the discrepancy, and the sum of items now matches the scanned total of 13135.00 Ft exactly."*

Because Pass 2 is strictly conditional (`abs(initial_diff) > 0.01`) and guarded against regressions (`abs(final_diff) < abs(initial_diff)` plus strict schema/enum checks), accurate Pass 1 parses incur **zero extra tokens or latency**.

---

## 3. Root-Cause Taxonomy: Why Classical OCR Fails on Thermal Receipts

Our investigation surfaced **five distinct failure modes** that make naive classical OCR (`Tesseract --psm 6`) a poor partner for text-only LLMs on phone-captured receipts:

1. **Global Thresholding vs. Uneven Mobile Illumination:**
   Phone photos of long thermal receipts exhibit brightness gradients (shadows from the phone/hand) and subtle paper curvature. Global `autocontrast` + Tesseract's global Otsu binarization wipes out faint thermal ink in the darker half of the receipt—causing the entire bottom section (including the grand total) to vanish.
2. **Destruction of 2D Spatial Geometry & Hungarian Thousands-Separator Ambiguity:**
   Plain `image_to_string` strips `(x, y)` coordinates and collapses column whitespace to single spaces. On Hungarian receipts where thousands use a space (`1 499`), collapsing `ZEWA 3R            1 499` into `ZEWA 3R 1 499` makes the leading `1` indistinguishable from a quantity column (`qty=1, price=499`), silently dropping `1,000 Ft` per item.
3. **Silent Oracle Destruction ("False-Zero Discrepancy"):**
   Deterministic sum validation depends on reading the printed `ÖSSZESEN` total independently from the line items. When OCR destroys the total line:
   - An assertive LLM (DeepSeek) **synthesizes** `total_amount = sum(extracted_items)` (`6,364 Ft`), producing `diff = 0.00` and silently defeating the validation trigger.
   - A conservative LLM (Gemini) returns `total_amount: null` or `price_paid: null`, requiring defensive normalization so the pipeline records `0` / mismatch rather than crashing (`TypeError: float() argument must be a string or a real number, not 'NoneType'`).
4. **Reasoning-Token Explosion Under Corrupted OCR:**
   On the SPAR receipt, `openai/deepseek-flash` consumed **16,515 completion tokens** and **69.6 s** (~10.8× more output tokens and ~6× slower than Gemini Vision Pass 1) attempting to reason through garbled Tesseract tokens—eliminating the theoretical cost/latency advantage of a smaller text-only pipeline.
5. **Silent Language-Pack Degradation in Tesseract 5.x:**
   When invoked with `lang="hun+eng"` on a host where `eng.traineddata` exists but `hun.traineddata` is missing, Tesseract 5.x logs a warning to stderr, **silently drops `hun`**, runs English-only OCR, and exits with status `0`—corrupting Hungarian diacritics (`áéíóöőúüű`) without raising `TesseractError`. HomeTracker prevents this with an explicit pre-flight `tesseract --list-langs` check (`api/ocr.py`).

---

## 4. Solution: Neural OCR (`RapidOCR PP-OCRv5 Latin`) + Deskewed 2D Spatial Layout

To give the non-multimodal pipeline a fair, modern, open-source architecture while keeping Tesseract available as a classical baseline in the UI, we added a second local OCR backend (`api/ocr.py`, default `rapidocr`):

### 4.1 Model & Runtime Stack
- **Detection:** `ch_PP-OCRv5_mobile_det.onnx` (4.6 MB, DBNet-based neural text detector).
- **Recognition:** `latin_PP-OCRv5_rec_mobile_infer.onnx` (7.6 MB) + `ppocrv5_latin_dict.txt` (1.6 KB) — PaddleOCR v5's **Latin-script European** recognizer covering all Hungarian accented characters (`á, é, í, ó, ö, ő, ú, ü, ű`).
- **Runtime:** `rapidocr==3.10.0` + `onnxruntime==1.32.0` + `opencv-python-headless` on Python 3.14 CPU — **~13 MB of ONNX weights**, zero PyTorch/CUDA bloat, 100% offline after initial fetch from HuggingFace (`ogkalu/ppocr-v5-onnx`).

### 4.2 Illumination-Resilient Preprocessing (LAB CLAHE)
Instead of grayscale + global autocontrast/binarization, RapidOCR receives RGB input after:
1. `ImageOps.exif_transpose` (upright orientation for phone photos), capped at `2400px`.
2. **Local contrast normalization (CLAHE)** applied strictly to the luminance (`L`) channel in CIELAB color space (`clipLimit=2.0, tileGridSize=(8, 8)`). This equalizes shadows across the receipt while preserving faint thermal ink strokes for the neural detector.

### 4.3 Critical Finding: Baseline-Angle Deskewing for 2D Spatial Layout
A key engineering discovery emerged during benchmarking: **naive `y_center` row clustering fails even under a small 2.3° camera tilt**.
- Across a `700 px` receipt width, a `2.3°` tilt shifts the right-hand price column vertically by `700 × tan(2.3°) ≈ 28 px`—more than half of a `42 px` line height.
- Consequently, naive `y`-clustering paired **every single item with the price from the row below it** (0 / 19 prices aligned!).

**Fix (`reconstruct_spatial_layout` in `api/ocr.py`):**
1. Extract the top-edge baseline angle `atan2(y1 - y0, x1 - x0)` from all wide detected quadrilaterals (`width >= 2.2 × height`, `|angle| <= 25°`).
2. Estimate global receipt skew via the **median baseline angle** `theta`.
3. Rotate all polygon vertices by `-theta` into a deskewed coordinate frame before clustering rows (`|Δy| <= 0.55 × row_height`) and padding horizontal column gaps proportional to median character width.
4. Preserve narrow intranumber gaps (`<= 1.6 × char_w`) as single spaces (`1 499`) while widening inter-column gaps (`4–24` spaces) so the text-only LLM visually sees a clean two-column table.

---

## 5. Controlled Head-to-Head OCR Benchmark

To isolate OCR accuracy and spatial alignment reproducibly, we rendered a 22-line Hungarian SPAR receipt matching the real receipt's exact product names, diacritics, and prices under two conditions:
- **Clean:** Flat, uniform lighting, crisp monospace thermal layout (`820×1020`).
- **Degraded Phone Photo:** 48% vertical shadow gradient darkening the lower half, faint thermal ink washout in the lower third, Gaussian sensor noise (`σ=7`), slight defocus blur (`r=0.6`), and `2.3°` camera rotation.

### 5.1 Results Table

| Condition | Engine | Latency (CPU) | Lines Recovered | Prices Exact & Row-Aligned | Total Line (`13 135 Ft`) | Hungarian Diacritics |
|---|---|---:|---:|---:|---|---|
| **Clean** | Tesseract (`hun+eng`, `--psm 6`) | 1,205 ms | 22 / 22 (100%) | 19 / 19 *(flat spacing)* | Read (`13 135 Ft`) | Partial (`AFONY`, `GONGYOLEG`, `KENYER`, `0,7L -> ®,7L`) |
| **Clean** | RapidOCR (`PP-OCRv5` Latin + Deskewed 2D Layout) | 1,865 ms *(cold)* | 22 / 22 (100%) | **19 / 19 (column-aligned)** | Read (`13 135 Ft`) | **100% preserved** (`GYÜM`, `RÚD`, `TÖLT`, `ÁFONY`, `GÖNGYÖLEG`, `SAJTSZÓSSZAL`, `KENYÉR`, `ÖSSZESEN`) |
| **Degraded Photo** | Tesseract (`hun+eng`, `--psm 6`) | 1,012 ms | **13 / 22 (59.1%)** | **10 / 19 (9 missing)** | **LOST** | Degraded (`GYUM`, `RUD`, `AFONY`, `GONGYOLEG`, `INSTLEV8@`) |
| **Degraded Photo** | RapidOCR (naive `y_center` clustering, pre-fix) | 1,658 ms | 22 / 22 (100%) | **0 / 19 (shifted by 1 row!)** | Misaligned onto `TWIST` row | **100% preserved** |
| **Degraded Photo** | **RapidOCR (`PP-OCRv5` Latin + CLAHE + Deskewed 2D Layout)** | **1,835 ms** | **22 / 22 (100%)** | **19 / 19 (100% aligned)** | **Read & aligned (`ÖSSZESEN   13 135 Ft`)** | **100% preserved** |

### 5.2 Actual Reconstructed Output on Degraded Tilted Receipt (RapidOCR + Deskewed 2D Layout)

```text
SPAR Magyarország Kereskedelmi Kft.
1088 Budapest Rákóczi út 19.
ÁFA Megnevezés                        Érték
COO ZEWA D.EU.P.FEH/DCARE 3R                1 499
COO S-BUDGET PAPIR 2R4T                       546
BOO FOKHAGY. VAJAS BAGETT (E)                   239
CO0 S-BUDGET GYÜM.KEVER 450G                  749
BOO CSOK.RÚD TEJKR.TÖLT(KF)                    139
B00 CARTEDOR ÁFONY.SAJTT140G                  399
COO SPAR JUICY LIMON.0,7L                     839
E00 DRS GÖNGYÖLEG                        50
COO VIFON LAU THAI INSTLEV80                  449
COO S-BUDGET HSZ RIZS 1KG                     605
COO YOPOKKI SAJTSZÓSSZAL120G                1 499
COO BARILLA FUSILLI 500G                      799
CO0 SB DAR.PARADICSOM 400G                    259
BOO S-BUD.TOAST KENYÉR 500G                   369
COO SPAR PESTO BAZS.190G                      699
C0O CSEMEGEHAGYMA DB                        349
COO SPAR HAZAI SZERETEM PAR.                   761
CO0 TWIST TH. JALAPENO 3X52G                1 899
ÖSSZESEN                        13 135 Ft
```

---

## 6. Recommended Paper Evaluation Protocol

With both OCR engines and optional validation selectable directly from the upload modal, you can evaluate a small corpus of real Hungarian receipts (e.g., 10–15 receipts across SPAR, Lidl, Aldi, Tesco—varying length, discounts, weighted items, and lighting) across these 6 configurations:

1. **Gemini Vision** (Pass 1)
2. **Gemini Vision + Validation** (Pass 1 + conditional Pass 2)
3. **Tesseract + Gemini** *(isolates classical OCR degradation on the same model)*
4. **RapidOCR (2D Layout) + Gemini** *(isolates neural OCR + spatial layout vs. native vision on the same model)*
5. **Tesseract + DeepSeek** *(classical OCR + text-only LLM)*
6. **RapidOCR (2D Layout) + DeepSeek (+ Validation)** *(modern non-multimodal pipeline vs. Vision)*

Recommended metrics (all queryable directly from PostgreSQL `public.receipts` + `receipt_items`):
- **Exact-Sum Rate (Pass 1 & Post-Validation):** `%` of receipts with `abs(scanned_total - sum(items)) <= 0.01` *and* true scanned total matching ground truth (guarding against the false-zero trap).
- **Item Recall & Price Accuracy:** `%` of ground-truth line items recovered with correct post-discount line total.
- **Validation Recovery Rate:** `%` of Pass 1 mismatches repaired to `0.00` diff on Pass 2 (and `%` rejected by the regression guard).
- **End-to-End Latency & Token Cost:** `ocr_duration_ms`, `llm_duration_ms`, `validation_duration_ms`, `prompt_tokens + validation_prompt_tokens`, `completion_tokens + validation_completion_tokens`.

