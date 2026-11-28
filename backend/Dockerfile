FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir .
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini .
CMD ["sh","-c","alembic upgrade head && exec uvicorn app.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
