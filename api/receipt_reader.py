import base64
import io
import json
import re
import time
from PIL import Image, ImageOps
from litellm import completion

from config import get_model_config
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


def _build_prompt(ocr_text: str | None = None) -> str:
    if ocr_text is None:
        intro = "You are an expert data parser and mathematician. I am providing you with an image of a Hungarian grocery receipt."
        return f"{intro}\n{SHARED_EXTRACTION_RULES}"

    intro = (
        "You are an expert data parser and mathematician. I am providing you with OCR-extracted text from a Hungarian grocery receipt. "
        "Note that OCR output may contain minor character recognition typos, spacing issues, or misaligned columns; use context to decipher product names, quantities, and prices accurately."
    )
    return f"{intro}\n{SHARED_EXTRACTION_RULES}\n\n<ocr_text>\n{ocr_text}\n</ocr_text>"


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


class ReceiptReader:
    @staticmethod
    def get_receipt_data(image_file_object, model_config=None, multimodal: bool = True) -> tuple[dict, dict]:
        cfg = model_config if model_config is not None else get_model_config("gemini")
        if cfg is None:
            raise ValueError("No valid model configuration available.")
        if multimodal and not cfg.get("supports_multimodal", False):
            raise ValueError(f"Model '{cfg.get('id')}' does not support multimodal input.")

        ocr_raw_text: str | None = None
        ocr_duration_ms: int | None = None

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
            messages = [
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
        else:
            ocr_raw_text, ocr_duration_ms = ocr.extract_text(image_file_object)
            prompt = _build_prompt(ocr_text=ocr_raw_text)
            messages = [
                {
                    "role": "user",
                    "content": prompt,
                }
            ]

        completion_kwargs = {
            "model": cfg["model_name"],
            "api_key": cfg.get("api_key"),
            "messages": messages,
            "response_format": {"type": "json_object"},
            "temperature": 0.0,
        }
        if cfg.get("api_base"):
            completion_kwargs["api_base"] = cfg["api_base"]

        llm_start = time.perf_counter()
        response = completion(**completion_kwargs)
        llm_duration_ms = int(round((time.perf_counter() - llm_start) * 1000))

        prompt_tokens, completion_tokens = _extract_usage_tokens(response)

        try:
            content = response.choices[0].message.content
            final_data = json.loads(_strip_json_fences(content))
        except (json.JSONDecodeError, AttributeError, IndexError, TypeError) as exc:
            raise Exception(f"Parsing failed: {exc}. Response: {response}") from exc

        parse_meta = {
            "model": cfg["model_name"],
            "multimodal": bool(multimodal),
            "ocr_duration_ms": ocr_duration_ms,
            "llm_duration_ms": llm_duration_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "ocr_raw_text": ocr_raw_text,
        }
        return final_data, parse_meta
