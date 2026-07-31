#!/usr/bin/env sh
set -eu
uv run pytest
uv run ruff check src tests
python -m compileall -q src tests
node --check src/praxis/static/mobile.js
node --check src/praxis/static/admin.js
node --check src/praxis/static/sw.js
