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

# Optional pinned same-origin Flutter web bundle (pass --build-arg WEB_BUNDLE_SHA256= to skip for worker builds).
ARG WEB_BUNDLE_URL=https://github.com/Divyanshu-kumar14/The-Human-Record/releases/download/web-staging-latest/flutter-web-staging.tar.gz
ARG WEB_BUNDLE_SHA256=62aa8b2e21d2a5fc862d7dec4a18d283cf9e6e78cfeb675da67d5645b2edbdb8
RUN if [ -n "$WEB_BUNDLE_SHA256" ]; then \
        mkdir -p /app/web \
        && curl -fsSL --retry 3 -o /tmp/flutter-web.tar.gz "$WEB_BUNDLE_URL" \
        && printf '%s  /tmp/flutter-web.tar.gz\n' "$WEB_BUNDLE_SHA256" | sha256sum -c - \
        && tar --no-same-owner -C /app/web -xzf /tmp/flutter-web.tar.gz \
        && test -f /app/web/index.html \
        && rm -f /tmp/flutter-web.tar.gz; \
    fi

RUN chown -R appuser:appuser /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:$PATH"

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --workers ${UVICORN_WORKERS:-1}"]
