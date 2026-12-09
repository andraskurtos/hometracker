from collections.abc import Mapping
import os
import logging
from dotenv import load_dotenv

# psycopg2 cannot bind a uuid.UUID object out of the box, and path parameters
# declared as UUID hand one straight to the query. Register only the adapter:
# uuid columns keep decoding as strings, so existing string comparisons and
# JSON responses are unchanged.
import uuid as _uuid
from psycopg2.extensions import AsIs, register_adapter

register_adapter(_uuid.UUID, lambda value: AsIs("'%s'::uuid" % value))

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%min:%S"
)
logger = logging.getLogger("receipt_api")

load_dotenv()

DB_CONFIG = {
    "dbname": os.environ["DB_NAME"],
    "user": os.environ["DB_USER"],
    "password": os.environ["DB_PASSWORD"],
    "host": os.environ.get("DB_HOST", "127.0.0.1"),
    "port": os.environ.get("DB_PORT", "5432"),
}

SECRET_KEY = os.environ.get("JWT_KEY")
ALGORITHM="HS256"
ACCESS_TOKEN_EXPIRE_MINUTES=60*24*7
MODEL_NAME = os.environ.get("LLM_MODEL")
OCR_LANG = (os.environ.get("OCR_LANG") or "hun+eng").strip() or "hun+eng"
DEFAULT_OCR_ENGINE = (os.environ.get("OCR_ENGINE") or "rapidocr").strip().lower() or "rapidocr"

OCR_ENGINES = (
    {
        "id": "rapidocr",
        "label": "RapidOCR (Neural + Layout)",
        "is_default": DEFAULT_OCR_ENGINE == "rapidocr",
    },
    {
        "id": "tesseract",
        "label": "Tesseract (Classic)",
        "is_default": DEFAULT_OCR_ENGINE == "tesseract",
    },
)


def is_valid_ocr_engine(engine_id: str) -> bool:
    return any(engine["id"] == engine_id for engine in OCR_ENGINES)


def get_public_ocr_engines() -> list[dict]:
    return [dict(engine) for engine in OCR_ENGINES]

DEFAULT_GEMINI_MODEL = "gemini/gemini-2.5-flash"
DEFAULT_DEEPSEEK_MODEL = "deepseek/deepseek-chat"
DEFAULT_DEEPSEEK_API_BASE = "https://api.deepseek.com"
_PUBLIC_MODEL_FIELDS = ("id", "label", "model_name", "supports_multimodal", "configured", "is_default")


def _clean_env(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    if value is None:
        return default
    cleaned = value.strip()
    return cleaned if cleaned else default


def _optional_url(env: Mapping[str, str], key: str, default: str | None = None) -> str | None:
    value = env.get(key)
    if value is None:
        return default
    cleaned = value.strip()
    return cleaned if cleaned else None


def _is_configured_key(value: str | None) -> bool:
    if not value:
        return False
    cleaned = value.strip()
    return bool(cleaned) and cleaned.lower() != "change_me"


def build_model_registry(env: Mapping[str, str] | None = None) -> dict[str, dict]:
    source = os.environ if env is None else env

    gemini_model = _clean_env(source, "LLM_MODEL", DEFAULT_GEMINI_MODEL)
    gemini_key = _clean_env(source, "GEMINI_API_KEY", "")
    gemini_base = _optional_url(source, "GEMINI_API_BASE", None)

    deepseek_model = _clean_env(source, "DEEPSEEK_MODEL", DEFAULT_DEEPSEEK_MODEL)
    deepseek_key = _clean_env(source, "DEEPSEEK_API_KEY", "")
    deepseek_base = _optional_url(source, "DEEPSEEK_API_BASE", DEFAULT_DEEPSEEK_API_BASE)

    return {
        "gemini": {
            "id": "gemini",
            "label": "Gemini",
            "model_name": gemini_model,
            "api_key": gemini_key or None,
            "api_base": gemini_base,
            "supports_multimodal": True,
            "configured": bool(gemini_model) and _is_configured_key(gemini_key),
            "is_default": True,
        },
        "deepseek": {
            "id": "deepseek",
            "label": "DeepSeek",
            "model_name": deepseek_model,
            "api_key": deepseek_key or None,
            "api_base": deepseek_base,
            "supports_multimodal": False,
            "configured": bool(deepseek_model) and _is_configured_key(deepseek_key),
            "is_default": False,
        },
    }


MODEL_REGISTRY = build_model_registry()


def get_model_config(model_id: str) -> dict | None:
    return MODEL_REGISTRY.get(model_id)


def get_public_models() -> list[dict]:
    return [
        {field: entry[field] for field in _PUBLIC_MODEL_FIELDS}
        for entry in MODEL_REGISTRY.values()
    ]

UPLOAD_DIR = os.environ.get("UPLOAD_DIR")
os.makedirs(UPLOAD_DIR, exist_ok=True)

# --- Web Push (VAPID) ---
# Generate once with: python -c "from py_vapid import Vapid; v=Vapid(); v.generate_keys(); print(v.private_pem(), v.public_pem())"
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY")
VAPID_PUBLIC_KEY  = os.environ.get("VAPID_PUBLIC_KEY")
VAPID_SUBJECT     = os.environ.get("VAPID_SUBJECT", "mailto:admin@hometracker.local")

