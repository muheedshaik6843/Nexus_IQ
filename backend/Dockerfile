FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    libgl1-mesa-glx \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY pyproject.toml .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e .
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini .
CMD ["sh","-c","alembic upgrade head && exec uvicorn app.api:app --host 0.0.0.0 --port ${PORT:-8000}"]

