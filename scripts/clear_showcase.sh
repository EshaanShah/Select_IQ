#!/usr/bin/env bash
# B-15 (#44): after the showcase, delete every visitor's culls from the showcase database.
# Stop scripts/serve_public.sh first. Without --yes it only counts them.
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
source scripts/showcase_env.sh
PYTHONPATH=backend/src exec backend/.venv/bin/python scripts/clear_visitor_projects.py "$@"
