#!/bin/sh
# Every check CI runs, in order; the first failure ends the run with its exit code.
set -e
ruff check .
ruff format --check .
mypy
pytest
