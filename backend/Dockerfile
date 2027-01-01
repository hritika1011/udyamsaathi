FROM python:3.12-slim

# ffmpeg: voice notes (Phase 3). Labels (Phase 6) use PyMuPDF with the Noto fonts
# bundled in app/content/fonts, so no other system packages are needed.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY db ./db
COPY scripts ./scripts
# The list of official sources is checked at startup (the downloads are not needed).
COPY knowledge/sources.yaml ./knowledge/sources.yaml

# Run as a normal user, not root.
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

ENV PYTHONUNBUFFERED=1 \
    KNOWLEDGE_LOCAL_FILE="" \
    DRY_RUN_MEDIA_DIR=/tmp/dryrun_media
# Render sets $PORT; default to 8000 locally. --proxy-headers: Render is a proxy.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
