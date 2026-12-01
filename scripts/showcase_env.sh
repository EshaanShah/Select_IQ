# B-15 (#44): settings shared by scripts/serve_public.sh and scripts/clear_showcase.sh.
# Sourced, not run. These win over .env; export a value before running to change it.
#
# The showcase keeps its own database and photo folder, so the post-event cleanup can never
# touch the culls you made in your own browser during development (var/selectiq.sqlite3).
export SELECTIQ_DATA_ROOT="${SELECTIQ_DATA_ROOT:-$repo_root/var/showcase}"
export SELECTIQ_DATABASE_URL="${SELECTIQ_DATABASE_URL:-sqlite:///$repo_root/var/showcase/selectiq.sqlite3}"
export SELECTIQ_VISITOR_COOKIE_SECURE="${SELECTIQ_VISITOR_COOKIE_SECURE:-true}"  # served over HTTPS
export SELECTIQ_MAX_GALLERY_SIZE="${SELECTIQ_MAX_GALLERY_SIZE:-30}"  # one Groq request per cull
export SELECTIQ_VISITOR_PROJECTS_PER_HOUR="${SELECTIQ_VISITOR_PROJECTS_PER_HOUR:-5}"
export SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR="${SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR:-20}"
# Load the cached OpenCLIP weights without asking Hugging Face first, so weak venue Wi-Fi can't
# stall analysis. The first run on a new laptop needs internet: run with HF_HUB_OFFLINE=0 once.
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
