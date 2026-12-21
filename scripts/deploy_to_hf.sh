#!/usr/bin/env bash
# scripts/deploy_to_hf.sh
# Automates the Hugging Face Spaces deployment using a clean orphan branch to bypass file size limits.

set -e

# Configuration
SOURCE_BRANCH=$(git branch --show-current)
SOURCE_SHA=$(git rev-parse --short=8 HEAD)
TEMP_BRANCH="deploy-hf"
REMOTE_NAME="hf"

echo "=== Hugging Face Spaces Auto-Deployer ==="
echo "Current branch: $SOURCE_BRANCH ($SOURCE_SHA)"

# Check if hf remote exists
if ! git remote | grep -q "^$REMOTE_NAME$"; then
  echo "Error: Git remote '$REMOTE_NAME' not found."
  echo "Please add it first using:"
  echo "  git remote add hf https://huggingface.co/spaces/<username>/<space_name>"
  exit 1
fi

# Ensure workspace doesn't have uncommitted changes
if ! git diff-index --quiet HEAD --; then
  echo "Warning: You have uncommitted changes. Please stash or commit them before deploying."
  read -p "Do you want to proceed anyway? (y/N) " -n 1 -r
  echo
  if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    exit 1
  fi
fi

# Ensure we clean up if anything fails
cleanup() {
  echo "Cleaning up temp branch and files..."
  git checkout -f "$SOURCE_BRANCH" 2>/dev/null || true
  git branch -D "$TEMP_BRANCH" 2>/dev/null || true
  echo "Cleanup complete."
}
trap cleanup ERR EXIT

echo "1. Creating clean orphan branch '$TEMP_BRANCH'..."
git checkout --orphan "$TEMP_BRANCH"

echo "2. Clearing staging area..."
git rm -rf . > /dev/null

echo "3. Restoring required backend directories/files from $SOURCE_BRANCH..."
git checkout "$SOURCE_BRANCH" -- python/
git checkout "$SOURCE_BRANCH" -- migration/
git checkout "$SOURCE_BRANCH" -- scripts/
git checkout "$SOURCE_BRANCH" -- Makefile
git checkout "$SOURCE_BRANCH" -- Dockerfile.server
git checkout "$SOURCE_BRANCH" -- AGENTS.md
git checkout "$SOURCE_BRANCH" -- GEMINI.md
git checkout "$SOURCE_BRANCH" -- .agents/rules/

echo "3.5 Removing binary artifacts to comply with HF limits..."
git rm -rf --cached python/.twin/ 2>/dev/null || true
rm -rf python/.twin/


echo "4. Copying Dockerfile.server to root Dockerfile..."
cp Dockerfile.server Dockerfile

echo "4.5 Enabling MCP and Agents in Dockerfile for Hugging Face..."
echo "" >> Dockerfile
echo "ENV START_MCP=true" >> Dockerfile
echo "ENV MCP_DISABLED_MODULES=notebooklm,google_drive,design,infra,feature" >> Dockerfile
echo "ENV START_AGENTS=true" >> Dockerfile
echo "ENV AGENTS_SERVICE_URL=http://127.0.0.1:8052" >> Dockerfile
if [ -z "$SOURCE_SHA" ]; then
  echo "❌ Error: Unable to determine SOURCE_SHA for ARCHON_BUILD_SHA."
  exit 1
fi
echo "ENV ARCHON_BUILD_SHA=$SOURCE_SHA" >> Dockerfile

echo "5. Generating metadata README.md..."
cat << 'EOF' > README.md
---
title: Myrmidon
emoji: 🐳
colorFrom: blue
colorTo: pink
sdk: docker
app_port: 8181
pinned: false
---
# Myrmidon Backend
EOF

echo "5.5 Pre-flight verifying build context for Dockerfile..."
for required_path in python migration scripts Makefile Dockerfile AGENTS.md GEMINI.md .agents/rules; do
  if [ ! -e "$required_path" ]; then
    echo "❌ Pre-flight Error: Required build context '$required_path' is missing from deployment branch!"
    exit 1
  fi
done
echo "✅ Pre-flight verification passed."

echo "6. Adding files to index and committing..."
git add python/ migration/ scripts/ Makefile Dockerfile README.md AGENTS.md GEMINI.md .agents/rules/
git commit -m "chore(deploy): build monolithic server for Hugging Face"

echo "7. Pushing to Hugging Face Spaces (main branch)..."
git push hf "$TEMP_BRANCH:main" --force

echo "🎉 Deployment successfully pushed to Hugging Face Spaces!"
