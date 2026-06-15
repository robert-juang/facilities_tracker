#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

if [[ ! -f frontend/dist/index.html ]]; then
  if [[ -f frontend/package-lock.json ]]; then
    npm --prefix frontend ci
  else
    npm --prefix frontend install
  fi
  npm --prefix frontend run build
fi

python -m uvicorn server:app --host 0.0.0.0 --port "${PORT:-8000}"
