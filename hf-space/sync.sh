#!/usr/bin/env bash
# Sync the current git HEAD to the Hugging Face Docker Space cleanly.
#
# Uses a staged `git archive` snapshot together with `hf upload --delete "*"`
# so files deleted from git (such as orphaned AGENTS.md / backend/AGENTS.md)
# are also stripped from the Space, while preserving the Space's .gitattributes
# LFS rules and prepending hf-space/README.header.md to README.md.
#
# Usage:
#   ./hf-space/sync.sh [--dry-run] [--allow-non-main] [SPACE_ID]

set -euo pipefail

DRY_RUN=false
ALLOW_NON_MAIN=false
SPACE_ID=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --allow-non-main)
      ALLOW_NON_MAIN=true
      shift
      ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    -*)
      echo "Error: unknown option: $1" >&2
      exit 2
      ;;
    *)
      if [[ -n "$SPACE_ID" ]]; then
        echo "Error: unexpected extra argument: $1" >&2
        exit 2
      fi
      SPACE_ID="$1"
      shift
      ;;
  esac
done

SPACE_ID="${SPACE_ID:-iamaber/medical-guideline-rag}"

REPO_ROOT="$(git rev-parse --show-toplevel)"
CURRENT_BRANCH="$(git -C "$REPO_ROOT" rev-parse --abbrev-ref HEAD)"
COMMIT_SHA="$(git -C "$REPO_ROOT" rev-parse --short HEAD)"

if [[ "$DRY_RUN" != "true" && "$ALLOW_NON_MAIN" != "true" && "$CURRENT_BRANCH" != "main" ]]; then
  echo "Error: refusing to deploy non-main branch '$CURRENT_BRANCH' (pass --allow-non-main to override)." >&2
  exit 1
fi

STAGING_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGING_DIR"' EXIT

# Export a clean snapshot of tracked files at HEAD (excludes .git, .env, caches,
# and any files removed from the repository).
git -C "$REPO_ROOT" archive HEAD | tar -x -C "$STAGING_DIR"

HEADER_FILE="$STAGING_DIR/hf-space/README.header.md"
README_FILE="$STAGING_DIR/README.md"

if [[ ! -f "$HEADER_FILE" ]]; then
  echo "Error: missing hf-space/README.header.md in HEAD" >&2
  exit 1
fi

# Prepend the Hugging Face Space YAML front matter to README.md.
{
  cat "$HEADER_FILE"
  printf '\n'
  cat "$README_FILE"
} > "$STAGING_DIR/README.md.tmp"
mv "$STAGING_DIR/README.md.tmp" "$STAGING_DIR/README.md"

# Remove explicitly orphaned agent docs if they ever reappear in a snapshot.
rm -f "$STAGING_DIR/AGENTS.md" "$STAGING_DIR/backend/AGENTS.md"

if [[ "$DRY_RUN" == "true" ]]; then
  STAGED_COUNT="$(find "$STAGING_DIR" -type f | wc -l | tr -d ' ')"
  echo "Dry run complete for Space: $SPACE_ID"
  echo "Source: branch=$CURRENT_BRANCH commit=$COMMIT_SHA staged_files=$STAGED_COUNT"
  if [[ "$CURRENT_BRANCH" != "main" ]]; then
    echo "Note: live uploads from '$CURRENT_BRANCH' require --allow-non-main."
  fi
  echo "First 6 lines of staged README.md:"
  head -n 6 "$STAGING_DIR/README.md"
  echo "Checking for orphaned AGENTS.md files:"
  if [[ -e "$STAGING_DIR/AGENTS.md" || -e "$STAGING_DIR/backend/AGENTS.md" ]]; then
    echo "ERROR: orphaned AGENTS.md found in staging dir" >&2
    exit 1
  fi
  echo "OK (none found; remote sync runs locally in dry-run without contacting HF Hub)"
  exit 0
fi

# Preserve the Space's .gitattributes (Git LFS tracking rules) when pruning
# remote files with --delete "*". Fail closed if it cannot be fetched.
if ! hf download "$SPACE_ID" .gitattributes --repo-type space --local-dir "$STAGING_DIR" >/dev/null; then
  echo "Error: failed to fetch .gitattributes from Space $SPACE_ID; aborting to preserve LFS rules." >&2
  exit 1
fi

hf upload "$SPACE_ID" "$STAGING_DIR" . \
  --repo-type space \
  --delete "*" \
  --commit-message "sync: update Space from GitHub ${COMMIT_SHA}"
