#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ ! -x "$REPO_DIR/.venv/bin/radar" ]; then
  echo "Installing research-radar environment with uv..."
  (cd "$REPO_DIR" && uv sync)
fi

exec "$REPO_DIR/.venv/bin/radar" setup "$@"
