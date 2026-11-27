#!/usr/bin/env bash
set -euo pipefail

# QuantPulse V1 Safe One-Click Launcher (POSIX, ARCH-001, AGENT-002, AGENT-005)
# Strictly uses local ./.venv and pre-built frontend/dist/ on loopback 127.0.0.1:8000.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${REPO_ROOT}"

VENV_PYTHON="${REPO_ROOT}/.venv/bin/python"
if [[ ! -x "${VENV_PYTHON}" ]]; then
  echo "[ERROR] Local virtual environment not found at ${VENV_PYTHON}." >&2
  exit 1
fi

if [[ ! -f "${REPO_ROOT}/frontend/dist/index.html" ]]; then
  echo "[ERROR] Built frontend bundle not found at ${REPO_ROOT}/frontend/dist/index.html." >&2
  exit 1
fi

# Hard lock V1 execution mode to Paper Trading only (AGENT-005, PRD-001)
export EXECUTION_MODE="PAPER_ONLY"

echo "============================================================================"
echo " QuantPulse V1 -- PAPER MODE ONLY (127.0.0.1:8000)"
echo " Using local Python: ${VENV_PYTHON}"
echo "============================================================================"

exec "${VENV_PYTHON}" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1
