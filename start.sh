#!/usr/bin/env bash
# Start Local Notebook (Mac / Linux). The first run sets everything up; after that it just starts.
set -e
cd "$(dirname "$0")"

PY=python3
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/ and run this again."
  exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10 or newer is required (found: $($PY --version))."
  exit 1
fi

if [ ! -d .venv ]; then
  echo "First run: creating a private Python environment (.venv)..."
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

if [ ! -f .venv/.installed ] || [ requirements.txt -nt .venv/.installed ]; then
  echo "Installing dependencies (a few minutes the first time)..."
  python -m pip install --upgrade pip >/dev/null
  python -m pip install -r requirements.txt
  touch .venv/.installed
fi

# The browser opens by itself; choose your AI model and paste your API key there (gear icon).
exec python run.py
