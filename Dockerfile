# One image for api, worker and beat (different commands in docker-compose.yml).
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# OCR toolchain (OCRmyPDF + Tesseract). Add tesseract-ocr-<lang> packages for more
# languages and set OCR_LANGUAGES accordingly (e.g. "eng+swa").
RUN apt-get update && apt-get install -y --no-install-recommends \
        ocrmypdf tesseract-ocr tesseract-ocr-eng ghostscript \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only torch keeps the image far smaller than the default CUDA build.
ARG INSTALL_LOCAL_MODELS=true
COPY pyproject.toml ./
COPY app ./app
RUN pip install --upgrade pip \
    && if [ "$INSTALL_LOCAL_MODELS" = "true" ]; then \
         pip install torch --index-url https://download.pytorch.org/whl/cpu \
         && pip install ".[local-models]"; \
       else pip install . ; fi

COPY alembic.ini ./
COPY alembic ./alembic
COPY config ./config
COPY scripts ./scripts

RUN useradd --create-home --uid 1000 appuser && mkdir -p /data/storage && chown -R appuser /data /app
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
