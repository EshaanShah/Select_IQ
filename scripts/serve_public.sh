#!/usr/bin/env bash
# B-15 (#44): run SelectIQ for the public showcase on this laptop.
#
# One process serves the built frontend and the API on http://127.0.0.1:${PORT:-8000}. Point
# an HTTPS tunnel with a fixed hostname at that address (see README, "Public showcase").
# The Groq key stays in .env on this laptop; it never reaches the browser.
#
# The demo settings in scripts/showcase_env.sh win over .env, including a separate showcase
# database under var/showcase. To change one, export it before running, e.g.
#   SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR=40 scripts/serve_public.sh
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

python_bin="backend/.venv/bin/python"
if [[ ! -x "$python_bin" ]]; then
  echo "backend/.venv is missing. Follow the README setup steps first." >&2
  exit 1
fi
if ! grep -qE '^GROQ_API_KEY=.+' .env 2>/dev/null && [[ -z "${GROQ_API_KEY:-}" ]]; then
  echo "Warning: no GROQ_API_KEY in .env; visitors will get the OpenCLIP-only fallback." >&2
fi

source scripts/showcase_env.sh
mkdir -p "$SELECTIQ_DATA_ROOT"
if [[ "$HF_HUB_OFFLINE" == "1" ]] && ! ls "${HF_HOME:-$HOME/.cache/huggingface}"/hub/models--laion--CLIP-ViT-B-32-*/snapshots/*/open_clip_model.safetensors >/dev/null 2>&1; then
  echo "OpenCLIP weights are not cached on this laptop. Run once with internet:" >&2
  echo "  HF_HUB_OFFLINE=0 scripts/serve_public.sh" >&2
  exit 1
fi

# An empty API URL makes the page call the API on its own origin.
VITE_SELECTIQ_API_URL="" VITE_SELECTIQ_MAX_GALLERY_SIZE="$SELECTIQ_MAX_GALLERY_SIZE" \
  npm --prefix frontend run build

export SELECTIQ_FRONTEND_DIST="$repo_root/frontend/dist"

"$python_bin" -m alembic -c backend/alembic.ini upgrade head

# A single worker: rate limits, analysis progress, and Groq pacing are kept in memory.
PYTHONPATH=backend/src exec "$python_bin" -m uvicorn selectiq.api.main:app \
  --host 127.0.0.1 --port "${PORT:-8000}" --workers 1 --proxy-headers
