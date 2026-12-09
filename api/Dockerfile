FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# libpq for psycopg2; tesseract + hun pack for classic OCR; libgl1/libglib2.0-0/libgomp1 for OpenCV + ONNXRuntime (RapidOCR).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 tesseract-ocr tesseract-ocr-hun libgl1 libglib2.0-0 libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Pre-fetch RapidOCR PP-OCRv5 Latin ONNX weights from HuggingFace so runtime OCR is 100% offline.
RUN mkdir -p /app/models/rapidocr \
    && curl -fsSL -o /app/models/rapidocr/ch_PP-OCRv5_mobile_det.onnx https://huggingface.co/ogkalu/ppocr-v5-onnx/resolve/main/ch_PP-OCRv5_mobile_det.onnx \
    && curl -fsSL -o /app/models/rapidocr/latin_PP-OCRv5_rec_mobile_infer.onnx https://huggingface.co/ogkalu/ppocr-v5-onnx/resolve/main/latin_PP-OCRv5_rec_mobile_infer.onnx \
    && curl -fsSL -o /app/models/rapidocr/ppocrv5_latin_dict.txt https://huggingface.co/ogkalu/ppocr-v5-onnx/resolve/main/ppocrv5_latin_dict.txt

COPY . .

EXPOSE 8000

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
