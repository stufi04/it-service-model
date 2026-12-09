FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Install dependencies first so this layer is cached when only code changes.
COPY pyproject.toml uv.lock ./
# uv's download cache lives in a build cache mount, not in the image.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

# Download the embedding model at build time, so the API never needs the network
# for it (HF_HUB_OFFLINE). Must match EMBEDDING_MODEL in app/config.py.
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
ARG EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
RUN .venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBEDDING_MODEL}')"
ENV HF_HUB_OFFLINE=1

COPY . .

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

# Apply database migrations (public schema and every tenant schema), then start the API.
CMD ["sh", "-c", "python -m app.migrate && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
