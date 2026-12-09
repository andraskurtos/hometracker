import base64
import io
import json
import math
import re
import time
from PIL import Image, ImageOps
import litellm
from litellm import completion

from config import DEFAULT_OCR_ENGINE, get_model_config, logger
import ocr

SHARED_EXTRACTION_RULES = """Your task is to accurately extract the purchase data, perform necessary unit conversions, and return it STRICTLY as a JSON object.

Follow these strict extraction and math rules:

1. **Store Name:** Extract the name of the store.
2. **Receipt Metadata:** Extract the total amount. For payment method, strictly use "CARD" or "CASH". If unknown, use null.
3. **Item Parsing & Standardization:** Read every single item carefully.
   *   `receipt_name`: The exact text printed on the receipt (remove tax codes like C00, B00).
   *   `name`: Your best guess at the actual product name in plain language Hungarian (e.g., "Alma", "Tej").
   *   `size_type`: STRICTLY use one of these four exact strings: "none", "volume", "weight", "pcs".
   *   `size`: MUST be standardized to Liters or Kilograms!
       *   If weight (g, dkg, kg): Convert to Kilograms (kg) as a decimal (e.g., "500g" -> 0.5, "15dkg" -> 0.15, "2kg" -> 2.0).
       *   If volume (ml, cl, dl, L): Convert to Liters (L) as a decimal (e.g., "330ml" -> 0.33, "5dl" -> 0.5, "1.5L" -> 1.5).
       *   Use null if no size is indicated.
   *   `quantity` & Multipacks:
       *   If the item text implies a multipack (e.g., "3x28g" or "6x1.5L"), set `quantity` to the multiplier (e.g., for "3x28g", quantity is 3).
       *   For multipacks, the `size` must be the standardized size of ONE unit (e.g., for "3x28g", size is 0.028).
       *   If it is not a multipack, use the stated quantity (default to 1).

4. **Item Aggregation (CRITICAL STEP):**
   *   If the exact same item (`name` and `size`) is listed multiple times on the receipt (e.g., two separate entries for the same type of milk), you MUST concatenate them into a single entry in the JSON.
   *   Sum their `quantity` values together.

5. **Handling Discounts & Final Price Math (`price_paid`):**
   *   `price_paid` MUST represent the final, post-discount price paid for ONE single unit of the item.
   *   Receipts often contain negative prices (e.g., Clubcard promotions, coupons) immediately following the target item or at the bottom of the receipt.
   *   **Formula:** (Total Combined Item Cost - Total Associated Discounts) / Total Combined Quantity = `price_paid`.
   *   *Example:* You buy 2 identical items for 1000 Ft total. The receipt shows a -200 Ft discount line below them. The total actual cost is 800 Ft. The final `price_paid` for the JSON is 400.
   *   Items sold by weight can also have an informative per unit price noted on the receipt. (e.g. 0,286 KG * 1199 Ft/KG ...... 343) In this case, ignore the per unit price, and use the immediately following regular number as price (343 in case of example)

Output EXACTLY this JSON structure:
{
  "store": {
    "name": "string"
  },
  "receipt": {
    "total_amount": number,
    "payment_method": "string"
  },
  "items": [
    {
      "receipt_name": "string",
      "name": "string",
      "size": number,
      "size_type": "string",
      "quantity": number,
      "price_paid": number
    }
  ]
}"""

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)
MISMATCH_EPSILON = 0.01
VALID_PAYMENT_METHODS = {None, "CARD", "CASH"}
VALID_SIZE_TYPES = {"none", "volume", "weight", "pcs"}
MAX_COMPLETION_ATTEMPTS = 4
RETRY_BASE_DELAY_SECONDS = 1.5
_TRANSIENT_LLM_ERRORS = (
    litellm.ServiceUnavailableError,
    litellm.RateLimitError,
    litellm.APIConnectionError,
    litellm.Timeout,
    litellm.InternalServerError,
)


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, _TRANSIENT_LLM_ERRORS):
        return True
    status_code = getattr(exc, "status_code", None)
    return status_code in (429, 500, 502, 503, 504)


def _call_completion_with_retry(
    stage: str,
    completion_kwargs: dict,
    messages: list[dict],
    max_attempts: int = MAX_COMPLETION_ATTEMPTS,
    base_delay_s: float = RETRY_BASE_DELAY_SECONDS,
):
    model = completion_kwargs.get("model")
    for attempt in range(1, max_attempts + 1):
        logger.info(f"[{stage}] Calling {model} (attempt {attempt}/{max_attempts})")
        try:
            return completion(**completion_kwargs, messages=messages)
        except Exception as exc:
            is_retryable = _is_transient_error(exc)
            if not is_retryable or attempt >= max_attempts:
                logger.warning(
                    f"[{stage}] Failed on attempt {attempt}/{max_attempts} "
                    f"({type(exc).__name__}): {exc}"
                )
                raise
            delay = base_delay_s * (2 ** (attempt - 1))
            logger.warning(
                f"[{stage}] Transient error on attempt {attempt}/{max_attempts} "
                f"({type(exc).__name__}: {exc}) — retrying in {delay:.1f}s..."
            )
            time.sleep(delay)


def _is_finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _coerce_finite_float(value: object, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _normalize_receipt_payload(data: dict) -> dict:
    """Ensure Pass 1 JSON has DB-safe defaults when degraded OCR causes null fields."""
    if not isinstance(data, dict):
        raise ValueError("Model returned a non-object JSON payload.")

    store = data.get("store") if isinstance(data.get("store"), dict) else {}
    store_name = store.get("name")
    clean_store_name = str(store_name).strip() if store_name else "Unknown Store"

    receipt = data.get("receipt") if isinstance(data.get("receipt"), dict) else {}
    total_amount = _coerce_finite_float(receipt.get("total_amount"), 0.0)
    raw_payment = receipt.get("payment_method")
    payment_method = raw_payment if raw_payment in VALID_PAYMENT_METHODS else None

    raw_items = data.get("items") if isinstance(data.get("items"), list) else []
    clean_items = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        receipt_name = raw_item.get("receipt_name") or raw_item.get("name") or "Unknown item"
        name = raw_item.get("name") or receipt_name
        raw_size_type = raw_item.get("size_type")
        size_type = raw_size_type if raw_size_type in VALID_SIZE_TYPES else "none"
        raw_size = raw_item.get("size")
        size = _coerce_finite_float(raw_size, 0.0) if raw_size is not None else None
        if raw_size is not None and not _is_finite_number(size):
            size = None
        raw_qty = raw_item.get("quantity")
        quantity = _coerce_finite_float(raw_qty, 1.0) if raw_qty is not None else 1
        if quantity == int(quantity):
            quantity = int(quantity)
        price_paid = _coerce_finite_float(raw_item.get("price_paid"), 0.0)
        clean_items.append({
            "receipt_name": str(receipt_name),
            "name": str(name),
            "size": size,
            "size_type": size_type,
            "quantity": quantity,
            "price_paid": price_paid,
        })

    return {
        "store": {"name": clean_store_name},
        "receipt": {
            "total_amount": total_amount,
            "payment_method": payment_method,
        },
        "items": clean_items,
    }


def compute_sum_diff(parsed_data: dict) -> float:
    """Return rounded (scanned_total - sum(quantity * price_paid))."""
    receipt = parsed_data.get("receipt") or {}
    scanned_total = _coerce_finite_float(receipt.get("total_amount"), 0.0)
    items_sum = sum(
        _coerce_finite_float(item.get("quantity"), 0.0) * _coerce_finite_float(item.get("price_paid"), 0.0)
        for item in (parsed_data.get("items") or [])
        if isinstance(item, dict)
    )
    return round(scanned_total - items_sum, 2)


def _is_valid_receipt_payload(candidate: object) -> bool:
    if not isinstance(candidate, dict):
        return False
    store = candidate.get("store")
    receipt = candidate.get("receipt")
    items = candidate.get("items")
    if not isinstance(store, dict) or not isinstance(store.get("name"), str) or not store["name"].strip():
        return False
    if not isinstance(receipt, dict):
        return False
    if not _is_finite_number(receipt.get("total_amount")):
        return False
    if "payment_method" not in receipt or receipt["payment_method"] not in VALID_PAYMENT_METHODS:
        return False
    if not isinstance(items, list):
        return False
    for item in items:
        if not isinstance(item, dict):
            return False
        if not isinstance(item.get("receipt_name"), str) or not isinstance(item.get("name"), str):
            return False
        if item.get("size_type") not in VALID_SIZE_TYPES:
            return False
        if item.get("size") is not None and not _is_finite_number(item["size"]):
            return False
        if not _is_finite_number(item.get("quantity")) or not _is_finite_number(item.get("price_paid")):
            return False
    return True


def _build_prompt(ocr_text: str | None = None) -> str:
    if ocr_text is None:
        intro = "You are an expert data parser and mathematician. I am providing you with an image of a Hungarian grocery receipt."
        return f"{intro}\n{SHARED_EXTRACTION_RULES}"

    intro = (
        "You are an expert data parser and mathematician. I am providing you with OCR-extracted text from a Hungarian grocery receipt. "
        "Horizontal spacing preserves the 2D receipt columns (product names on the left, line prices on the right). "
        "Be careful with Hungarian thousands separators: a right-aligned price like '1 499' or '13 135' is ONE number (1499 or 13135), NOT quantity 1 at price 499. "
        "Note that OCR output may still contain minor character recognition typos; use context to decipher product names, quantities, and prices accurately."
    )
    return f"{intro}\n{SHARED_EXTRACTION_RULES}\n\n<ocr_text>\n{ocr_text}\n</ocr_text>"


def _build_validation_prompt(
    initial_data: dict,
    initial_diff: float,
    ocr_text: str | None = None,
) -> str:
    scanned_total = float(initial_data["receipt"]["total_amount"])
    items_sum = round(scanned_total - initial_diff, 2)
    direction = (
        f"missing {abs(initial_diff):.2f} (items sum is LOWER than scanned total)"
        if initial_diff > 0
        else f"in surplus by {abs(initial_diff):.2f} (items sum is HIGHER than scanned total)"
    )

    source_desc = (
        "the original image of the Hungarian grocery receipt"
        if ocr_text is None
        else "the OCR-extracted text of the Hungarian grocery receipt below"
    )
    initial_json = json.dumps(initial_data, ensure_ascii=False, indent=2)

    body = f"""You are an independent receipt auditor and mathematician.
Another parser extracted the JSON below from {source_desc}, but the automatic summation check FAILED:
- Scanned receipt total (`receipt.total_amount`): {scanned_total:.2f}
- Sum of extracted items (`sum(quantity * price_paid)`): {items_sum:.2f}
- Discrepancy (`total_amount - items_sum`): {initial_diff:+.2f} — the extracted items are {direction}.

Your task:
1. Carefully re-verify EVERY line against {source_desc} to find the actual cause of the discrepancy. Common causes include:
   - Missed negative discount / coupon / Clubcard lines (either below an item or at the bottom of the receipt)
   - Using the informative per-kg / per-unit price instead of the final line price on weighted items
   - Misread digits, wrong quantity or multipack math (`quantity * price_paid` must equal the final post-discount line total)
   - Missed or duplicated items, bottle deposits (DRS / betétdíj), or shopping bags
2. **CRITICAL ANTI-CHEATING RULE:** Do NOT fabricate prices, invent discounts, or blindly overwrite `receipt.total_amount` just to force the sum to match. Only change `receipt.total_amount` if {source_desc} genuinely shows a different final total. Every correction must be grounded in the receipt.
3. Return STRICTLY a JSON object with the exact same schema (`store.name`, `receipt.total_amount`, `receipt.payment_method` in `"CARD"|"CASH"|null`, `items[]` with `receipt_name`, `name`, `size` in kg/L or null, `size_type` in `"none"|"volume"|"weight"|"pcs"`, `quantity`, `price_paid` as post-discount unit price), PLUS a top-level `"validation_notes"` string briefly explaining what error you found and fixed (or why the discrepancy remains).

Initial JSON from Pass 1:
<initial_json>
{initial_json}
</initial_json>"""

    if ocr_text is not None:
        return f"{body}\n\n<ocr_text>\n{ocr_text}\n</ocr_text>"
    return body


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    match = _FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _extract_usage_tokens(response) -> tuple[int | None, int | None]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None, None
    if isinstance(usage, dict):
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
    else:
        prompt_tokens = getattr(usage, "prompt_tokens", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
    return (
        int(prompt_tokens) if prompt_tokens is not None else None,
        int(completion_tokens) if completion_tokens is not None else None,
    )


def _build_messages(prompt: str, base64_image: str | None) -> list[dict]:
    if base64_image is not None:
        return [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{base64_image}"
                        },
                    },
                ],
            }
        ]
    return [{"role": "user", "content": prompt}]


class ReceiptReader:
    @staticmethod
    def get_receipt_data(
        image_file_object,
        model_config=None,
        multimodal: bool = True,
        validate: bool = False,
        ocr_engine: str = DEFAULT_OCR_ENGINE,
    ) -> tuple[dict, dict]:
        cfg = model_config if model_config is not None else get_model_config("gemini")
        if cfg is None:
            raise ValueError("No valid model configuration available.")
        if multimodal and not cfg.get("supports_multimodal", False):
            raise ValueError(f"Model '{cfg.get('id')}' does not support multimodal input.")

        ocr_raw_text: str | None = None
        ocr_duration_ms: int | None = None
        used_ocr_engine: str | None = None
        base64_image: str | None = None

        if multimodal:
            if hasattr(image_file_object, "seek"):
                image_file_object.seek(0)
            receipt_image = Image.open(image_file_object)
            receipt_image = ImageOps.exif_transpose(receipt_image)
            if receipt_image.mode != "RGB":
                receipt_image = receipt_image.convert("RGB")
            receipt_image.thumbnail((1600, 1600))

            buffered = io.BytesIO()
            receipt_image.save(buffered, format="JPEG")
            base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")

            prompt = _build_prompt(ocr_text=None)
            messages = _build_messages(prompt, base64_image)
        else:
            used_ocr_engine = (ocr_engine or DEFAULT_OCR_ENGINE).strip().lower()
            ocr_raw_text, ocr_duration_ms = ocr.extract_text(image_file_object, engine=used_ocr_engine)
            logger.info(f"[ocr:{used_ocr_engine}] Extracted {len(ocr_raw_text)} chars in {ocr_duration_ms}ms")
            prompt = _build_prompt(ocr_text=ocr_raw_text)
            messages = _build_messages(prompt, None)

        base_completion_kwargs = {
            "model": cfg["model_name"],
            "api_key": cfg.get("api_key"),
            "response_format": {"type": "json_object"},
            "temperature": 0.0,
        }
        if cfg.get("api_base"):
            base_completion_kwargs["api_base"] = cfg["api_base"]

        llm_start = time.perf_counter()
        response = _call_completion_with_retry("pass-1", base_completion_kwargs, messages)
        llm_duration_ms = int(round((time.perf_counter() - llm_start) * 1000))

        prompt_tokens, completion_tokens = _extract_usage_tokens(response)

        try:
            content = response.choices[0].message.content
            final_data = _normalize_receipt_payload(json.loads(_strip_json_fences(content)))
        except (json.JSONDecodeError, AttributeError, IndexError, TypeError, ValueError) as exc:
            raise Exception(f"Parsing failed: {exc}. Response: {response}") from exc

        initial_diff = compute_sum_diff(final_data)
        logger.info(
            f"[pass-1] Done in {llm_duration_ms}ms "
            f"(tokens={prompt_tokens}/{completion_tokens}, diff={initial_diff:+.2f})"
        )
        final_diff = initial_diff
        validation_ran = False
        validation_accepted: bool | None = None
        validation_duration_ms: int | None = None
        validation_prompt_tokens: int | None = None
        validation_completion_tokens: int | None = None
        validation_notes: str | None = None

        if validate and abs(initial_diff) > MISMATCH_EPSILON:
            validation_ran = True
            logger.info(
                f"[pass-2] Mismatch detected (diff={initial_diff:+.2f}); starting validation pass"
            )
            val_prompt = _build_validation_prompt(
                initial_data=final_data,
                initial_diff=initial_diff,
                ocr_text=ocr_raw_text,
            )
            val_messages = _build_messages(val_prompt, base64_image)

            val_start = time.perf_counter()
            try:
                val_response = _call_completion_with_retry("pass-2", base_completion_kwargs, val_messages)
                validation_duration_ms = int(round((time.perf_counter() - val_start) * 1000))
                validation_prompt_tokens, validation_completion_tokens = _extract_usage_tokens(val_response)

                val_content = val_response.choices[0].message.content
                candidate = json.loads(_strip_json_fences(val_content))
                raw_notes = candidate.pop("validation_notes", None) if isinstance(candidate, dict) else None
                validation_notes = (str(raw_notes).strip() or None) if raw_notes is not None else None

                if not _is_valid_receipt_payload(candidate):
                    validation_accepted = False
                    if not validation_notes:
                        validation_notes = "Validation pass returned an incomplete JSON structure; kept Pass 1."
                    logger.warning(f"[pass-2] Rejected invalid payload in {validation_duration_ms}ms; kept Pass 1")
                else:
                    candidate_diff = compute_sum_diff(candidate)
                    if abs(candidate_diff) < abs(initial_diff):
                        final_data = candidate
                        final_diff = candidate_diff
                        validation_accepted = True
                        logger.info(
                            f"[pass-2] Accepted repair in {validation_duration_ms}ms "
                            f"(diff {initial_diff:+.2f} -> {final_diff:+.2f}): {validation_notes}"
                        )
                    else:
                        validation_accepted = False
                        logger.info(
                            f"[pass-2] Rejected non-improving result in {validation_duration_ms}ms "
                            f"(candidate_diff={candidate_diff:+.2f} vs initial_diff={initial_diff:+.2f}): {validation_notes}"
                        )
            except Exception as exc:
                validation_duration_ms = int(round((time.perf_counter() - val_start) * 1000))
                validation_accepted = False
                validation_notes = f"Validation pass failed ({exc}); kept Pass 1."
                logger.warning(f"[pass-2] Aborted after {validation_duration_ms}ms; kept Pass 1")
        elif validate:
            logger.info("[pass-2] Skipped (Pass 1 sum matches scanned total)")

        parse_meta = {
            "model": cfg["model_name"],
            "multimodal": bool(multimodal),
            "ocr_engine": used_ocr_engine,
            "ocr_duration_ms": ocr_duration_ms,
            "llm_duration_ms": llm_duration_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "ocr_raw_text": ocr_raw_text,
            "validation_enabled": bool(validate),
            "validation_ran": validation_ran,
            "validation_accepted": validation_accepted,
            "validation_duration_ms": validation_duration_ms,
            "validation_prompt_tokens": validation_prompt_tokens,
            "validation_completion_tokens": validation_completion_tokens,
            "validation_initial_diff": initial_diff,
            "validation_final_diff": final_diff,
            "validation_notes": validation_notes,
        }
        return final_data, parse_meta
