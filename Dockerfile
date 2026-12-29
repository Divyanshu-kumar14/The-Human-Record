# Debian 13 (trixie) ships curl >= 8.4 (required by backend/ingestion/feed.py).
FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app

# Install locked Python dependencies first for layer caching.
COPY backend/pyproject.toml backend/uv.lock ./backend/
RUN uv sync --project backend --locked --no-dev

# Copy only runtime backend and contract files (never .env, .venv, tests, or specs).
COPY contracts/generate_reader.py contracts/reader.openapi.json ./contracts/
COPY backend/*.py ./backend/
COPY backend/extraction ./backend/extraction
COPY backend/ingestion ./backend/ingestion
COPY backend/matching ./backend/matching
COPY backend/migrations ./backend/migrations
COPY backend/operations ./backend/operations
COPY backend/publication ./backend/publication
COPY backend/review ./backend/review
COPY backend/evaluation ./backend/evaluation

RUN chown -R appuser:appuser /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:$PATH"

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --workers ${UVICORN_WORKERS:-1}"]
