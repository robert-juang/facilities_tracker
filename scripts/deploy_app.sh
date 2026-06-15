#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/deploy_app.sh [options]

Validate the Databricks bundle, build the React frontend, and deploy the
Facility Trust Desk Databricks App from local source.

Options:
  -t, --target TARGET          Bundle target to use. Default: dev
  -p, --profile PROFILE        Databricks CLI profile to use.
  -w, --warehouse-id ID        SQL warehouse ID for TRUST_DESK_WAREHOUSE_ID.
      --catalog CATALOG        Unity Catalog catalog for TRUST_DESK_CATALOG.
      --schema SCHEMA          Unity Catalog schema for TRUST_DESK_SCHEMA.
      --skip-frontend-build    Do not run npm install/build.
      --check-only             Validate and build only; do not deploy.
      --all-resources          Deploy all bundle resources, not just this app.
      --auto-approve           Pass --auto-approve to databricks bundle deploy.
      --run                    Run/open the app after deploy.
  -h, --help                   Show this help.

Examples:
  databricks auth login --host <workspace-url>
  ./deploy.sh
  ./deploy.sh --target dev --warehouse-id abc123
  ./deploy.sh --catalog databricks_virtue_foundation_dataset_dais_2026 --schema virtue_foundation_dataset
  ./deploy.sh --check-only
  scripts/deploy_app.sh
  scripts/deploy_app.sh --target dev --warehouse-id abc123
  scripts/deploy_app.sh --target prod --profile prod --auto-approve
  scripts/deploy_app.sh --check-only
EOF
}

TARGET="dev"
PROFILE=""
WAREHOUSE_ID="${TRUST_DESK_WAREHOUSE_ID:-ad168327fa945362}"
CATALOG="${TRUST_DESK_CATALOG:-databricks_virtue_foundation_dataset_dais_2026}"
SCHEMA="${TRUST_DESK_SCHEMA:-virtue_foundation_dataset}"
SKIP_FRONTEND_BUILD=0
CHECK_ONLY=0
DEPLOY_ALL_RESOURCES=0
AUTO_APPROVE=0
RUN_APP=0
APP_RESOURCE="facility_trust_desk"

while [[ $# -gt 0 ]]; do
  case "$1" in
    -t|--target)
      TARGET="${2:?Missing value for $1}"
      shift 2
      ;;
    -p|--profile)
      PROFILE="${2:?Missing value for $1}"
      shift 2
      ;;
    -w|--warehouse-id)
      WAREHOUSE_ID="${2:?Missing value for $1}"
      shift 2
      ;;
    --catalog)
      CATALOG="${2:?Missing value for $1}"
      shift 2
      ;;
    --schema)
      SCHEMA="${2:?Missing value for $1}"
      shift 2
      ;;
    --skip-frontend-build)
      SKIP_FRONTEND_BUILD=1
      shift
      ;;
    --check-only)
      CHECK_ONLY=1
      shift
      ;;
    --all-resources)
      DEPLOY_ALL_RESOURCES=1
      shift
      ;;
    --auto-approve)
      AUTO_APPROVE=1
      shift
      ;;
    --run)
      RUN_APP=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
FRONTEND_DIR="$REPO_ROOT/app/frontend"
APP_DIR="$REPO_ROOT/app"

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing required command: $1" >&2
    exit 1
  fi
}

require_file() {
  if [[ ! -f "$1" ]]; then
    echo "Missing required file: $1" >&2
    exit 1
  fi
}

run_cmd() {
  echo "+ $*"
  "$@"
}

cleanup_app_artifacts() {
  rm -rf "$APP_DIR/node_modules" "$APP_DIR/frontend/node_modules" "$APP_DIR/frontend/tsconfig.tsbuildinfo"
  rm -f "$APP_DIR/package-lock.json"
}

bundle_args=(-t "$TARGET")
if [[ -n "$PROFILE" ]]; then
  bundle_args+=(-p "$PROFILE")
fi
if [[ -n "$WAREHOUSE_ID" ]]; then
  bundle_args+=(--var "sql_warehouse_id=$WAREHOUSE_ID")
fi
if [[ -n "$CATALOG" ]]; then
  bundle_args+=(--var "catalog=$CATALOG")
fi
if [[ -n "$SCHEMA" ]]; then
  bundle_args+=(--var "schema=$SCHEMA")
fi

deploy_args=("${bundle_args[@]}")
if [[ "$DEPLOY_ALL_RESOURCES" -eq 0 ]]; then
  deploy_args+=(--select "apps.$APP_RESOURCE")
fi
if [[ "$AUTO_APPROVE" -eq 1 ]]; then
  deploy_args+=(--auto-approve)
fi

cd "$REPO_ROOT"

require_command databricks
if [[ "$SKIP_FRONTEND_BUILD" -eq 0 ]]; then
  require_command npm
fi

if [[ "$CHECK_ONLY" -eq 0 && -z "$WAREHOUSE_ID" ]]; then
  echo "Missing SQL warehouse ID. Pass --warehouse-id or set TRUST_DESK_WAREHOUSE_ID before deploying." >&2
  exit 1
fi

if [[ "$SKIP_FRONTEND_BUILD" -eq 0 ]]; then
  echo "Building frontend assets..."
  if [[ -f "$FRONTEND_DIR/package-lock.json" ]]; then
    run_cmd npm --prefix "$FRONTEND_DIR" ci
  else
    run_cmd npm --prefix "$FRONTEND_DIR" install
  fi
  run_cmd npm --prefix "$FRONTEND_DIR" run build
  cleanup_app_artifacts
fi

echo "Checking app source bundle includes backend and built frontend..."
require_file "$APP_DIR/server.py"
require_file "$APP_DIR/requirements.txt"
require_file "$APP_DIR/app.yml"
require_file "$APP_DIR/start.sh"
require_file "$APP_DIR/package.json"
require_file "$FRONTEND_DIR/dist/index.html"

cleanup_app_artifacts
trap cleanup_app_artifacts EXIT

echo "Validating Databricks app folder..."
run_cmd databricks apps validate --path "$APP_DIR" --skip-tests
cleanup_app_artifacts

if [[ -f "$REPO_ROOT/databricks.yml" ]]; then
  echo "Validating bundle target '$TARGET'..."
  run_cmd databricks bundle validate "${bundle_args[@]}"
fi

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  echo "Check-only mode complete. Bundle validated and frontend assets are ready."
  exit 0
fi

echo "Deploying Databricks App resource '$APP_RESOURCE' to target '$TARGET'..."
run_cmd databricks bundle deploy "${deploy_args[@]}"

if [[ "$RUN_APP" -eq 1 ]]; then
  echo "Running/opening app resource '$APP_RESOURCE'..."
  run_cmd databricks bundle run "$APP_RESOURCE" "${bundle_args[@]}"
fi

echo "Deployment complete."
