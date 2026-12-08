#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync --frozen --group dev
uv run --frozen playwright install chromium
uv run --frozen pytest -q
uv run --frozen python -m evals.benchmark
