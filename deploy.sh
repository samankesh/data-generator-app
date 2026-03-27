#!/bin/bash
# ──────────────────────────────────────────────────────────────────────────────
# Data Generator App — Deploy Script
#
# Usage:
#   ./deploy.sh                 # deploy using .env defaults
#   ./deploy.sh --build         # rebuild the frontend before deploying
#   ./deploy.sh --target prod   # deploy to prod target (default: dev)
#   ./deploy.sh --build --target prod
#
# Prerequisites:
#   - Databricks CLI v0.229+  (brew install databricks/tap/databricks)
#   - Node.js 18+             (only if using --build)
#   - envsubst                (brew install gettext && brew link gettext)
#   - .env file filled in     (cp .env.example .env && edit .env)
# ──────────────────────────────────────────────────────────────────────────────
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# ── Parse arguments ───────────────────────────────────────────────────────────
BUILD=false
TARGET="dev"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --build)   BUILD=true;  shift ;;
    --target)  TARGET="$2"; shift 2 ;;
    *)         echo "Unknown flag: $1"; exit 1 ;;
  esac
done

# ── Load .env ─────────────────────────────────────────────────────────────────
if [ ! -f "$SCRIPT_DIR/.env" ]; then
  echo "ERROR: .env not found."
  echo "       Copy .env.example to .env and fill in your values:"
  echo "       cp .env.example .env"
  exit 1
fi

set -o allexport
source "$SCRIPT_DIR/.env"
set +o allexport

# ── Validate required variables ───────────────────────────────────────────────
if [ -z "$DATABRICKS_HOST" ] || [ -z "$DATABRICKS_PROFILE" ]; then
  echo "ERROR: DATABRICKS_HOST and DATABRICKS_PROFILE must be set in .env"
  exit 1
fi
if [ -z "$DATABRICKS_PAT" ] || [ "$DATABRICKS_PAT" = "dapi..." ]; then
  echo "ERROR: DATABRICKS_PAT must be set in .env (create one in workspace → User Settings → Developer → Access Tokens)"
  exit 1
fi

APP_NAME="${APP_NAME:-data-generator}"
LAKEBASE_PORT="${LAKEBASE_PORT:-5432}"
LAKEBASE_DATABASE="${LAKEBASE_DATABASE:-datagen_app}"

echo "==> Deploy target  : $TARGET"
echo "    Workspace      : $DATABRICKS_HOST"
echo "    Profile        : $DATABRICKS_PROFILE"
echo "    App name       : $APP_NAME"
echo "    Lakebase       : ${LAKEBASE_HOST:-'(not configured — memory-only mode)'}"
echo ""

# ── Generate app.yaml from template ──────────────────────────────────────────
if ! command -v envsubst &>/dev/null; then
  echo "ERROR: envsubst not found. Install with: brew install gettext && brew link gettext"
  exit 1
fi

envsubst < "$SCRIPT_DIR/app.yaml.template" > "$SCRIPT_DIR/app.yaml"
echo "==> Generated app.yaml"

# ── Build frontend (optional) ─────────────────────────────────────────────────
if [ "$BUILD" = "true" ]; then
  echo "==> Building frontend..."
  cd "$SCRIPT_DIR/ui"
  npm install --silent
  npm run build
  cd "$SCRIPT_DIR"
  echo "==> Frontend built → ui/dist/"
elif [ ! -d "$SCRIPT_DIR/ui/dist" ]; then
  echo "WARNING: ui/dist/ not found. Run with --build to compile the frontend."
  echo "         Deploying without a built UI will show a blank page."
fi

# ── Deploy bundle ─────────────────────────────────────────────────────────────
# DATABRICKS_HOST and DATABRICKS_CONFIG_PROFILE are read by the CLI from env;
# no need to hardcode workspace details in databricks.yml.
echo "==> Deploying bundle..."
DATABRICKS_HOST="$DATABRICKS_HOST" \
DATABRICKS_CONFIG_PROFILE="$DATABRICKS_PROFILE" \
  databricks bundle deploy -t "$TARGET" \
    --profile "$DATABRICKS_PROFILE" \
    --var="app_name=$APP_NAME"

# ── Start the app ─────────────────────────────────────────────────────────────
echo "==> Starting app..."
DATABRICKS_HOST="$DATABRICKS_HOST" \
DATABRICKS_CONFIG_PROFILE="$DATABRICKS_PROFILE" \
  databricks bundle run data-generator -t "$TARGET" \
    --profile "$DATABRICKS_PROFILE" \
    --var="app_name=$APP_NAME"

# ── Print app URL ─────────────────────────────────────────────────────────────
APP_URL=$(databricks apps get "$APP_NAME" -p "$DATABRICKS_PROFILE" --output json 2>/dev/null \
  | python3 -c "import json,sys; print(json.load(sys.stdin).get('url',''))" 2>/dev/null)

echo ""
echo "==> Done!"
[ -n "$APP_URL" ] && echo "    App URL: $APP_URL"
echo ""
echo "    View logs : databricks apps logs $APP_NAME -p $DATABRICKS_PROFILE"
echo "    App status: databricks apps get   $APP_NAME -p $DATABRICKS_PROFILE"
