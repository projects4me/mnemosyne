# Test image: the repo's checks (lint, format, types, tests with the coverage gate).
# Deployment images are a later issue.
FROM python:3.11-slim AS test

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /code

# Dependencies first, so code changes reuse the cached layer
COPY pyproject.toml ./
COPY app/__init__.py app/__init__.py
RUN pip install -e ".[dev]"

COPY . .

CMD ["sh", "scripts/check.sh"]
