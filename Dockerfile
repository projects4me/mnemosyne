# Test image: the repo's checks (lint, format, types, tests with the coverage gate).
# Serve image (`serve`): the service itself, for the local stack and the deployed image (.github/workflows/cd-ovh.yml).
FROM python:3.11-slim AS test

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /code

# git: the repository poller drives it (tests use real temporary repositories)
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first, so code changes reuse the cached layer
COPY pyproject.toml ./
COPY app/__init__.py app/__init__.py
RUN pip install -e ".[dev]"

COPY . .

CMD ["sh", "scripts/check.sh"]


# Serve image: same base and git as the test image, no dev extras. Migrates, then serves on port 8000.
FROM python:3.11-slim AS serve

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MNEMOSYNE_HOST=0.0.0.0

WORKDIR /code

# git: the repository poller drives it
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY app/__init__.py app/__init__.py
RUN pip install -e .

COPY . .

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec python -m app"]
