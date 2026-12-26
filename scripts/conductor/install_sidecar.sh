#!/usr/bin/env bash
# Symlink repo-tracked conductor scripts into ~/.gemini/config/sidecars/hinds-conductor/
# so future Mac Mini updates are just `git pull` (no copy-pasting).
# Secrets stay local in ~/.gemini/config/sidecars/hinds-conductor/.env.openrouter (chmod 600).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SIDECAR_DIR="${HINDS_SIDECAR_DIR:-$HOME/.gemini/config/sidecars/hinds-conductor}"
mkdir -p "$SIDECAR_DIR"

# Symlink all sidecar Python scripts directly from this repo checkout
for f in conductor_watcher.py openrouter_reviewer.py pre_review_gate.py; do
  chmod +x "$SCRIPT_DIR/$f"
  ln -sfn "$SCRIPT_DIR/$f" "$SIDECAR_DIR/$f"
done

# Create local-only env template once (never overwrites existing credentials)
ENV_FILE="$SIDECAR_DIR/.env.openrouter"
if [[ ! -f "$ENV_FILE" ]]; then
  cat > "$ENV_FILE" <<'EOF'
# Local-only secrets & tuning for hinds-conductor (never committed to git)
export OPENROUTER_API_KEY="REPLACE_WITH_YOUR_OPENROUTER_KEY"
export HINDS_OPENROUTER_MODEL="anthropic/claude-sonnet-4.6"
export HINDS_STAGE5_MODE="auto"
export HINDS_CLAUDE_MIN_QUOTA_PCT="20"
export HINDS_MAX_CONCURRENT="2"
export HINDS_POLL_SECONDS="30"
export HINDS_PRE_REVIEW_GATE="1"
# Optional free Mac Studio LAN local LLM fallback (uncomment once Ollama is running):
# export HINDS_LOCAL_LLM_URL="http://mac-studio.local:11434/v1/chat/completions"
# export HINDS_LOCAL_LLM_MODEL="qwen2.5-coder:32b"
EOF
  echo "Created template $ENV_FILE (edit it to add your OpenRouter key)."
fi
chmod 600 "$ENV_FILE"

cat > "$SIDECAR_DIR/run_watcher.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ -f "$DIR/.env.openrouter" ]]; then
  # shellcheck disable=SC1091
  source "$DIR/.env.openrouter"
fi
exec /usr/bin/env python3 "$DIR/conductor_watcher.py" --backend sidecar "$@"
EOF
chmod +x "$SIDECAR_DIR/run_watcher.sh"

cat > "$SIDECAR_DIR/sidecar.json" <<'EOF'
{
  "display_name": "Hinds Pipeline Conductor",
  "description": "Zero-token GitHub poller (v2: parallel worktrees + 3-tier Stage 5 fallback + pre-review gate) that wakes Antigravity only when a Hinds Dashboard SDLC trigger fires.",
  "command": "python3",
  "args": ["conductor_watcher.py", "--backend", "sidecar"],
  "restart_policy": "always",
  "env": {
    "HINDS_REPO": "shakahinds/hinds-finance-dashboard",
    "HINDS_OWNER": "shakahinds",
    "HINDS_PROJECT_TITLE": "Hinds Dashboard SDLC",
    "HINDS_PROJECT_NUMBER": "1",
    "HINDS_POLL_SECONDS": "30",
    "HINDS_MAX_CONCURRENT": "2",
    "HINDS_STAGE5_MODE": "auto",
    "HINDS_PRE_REVIEW_GATE": "1"
  },
  "arguments": [
    {
      "key": "bot_repo_dir",
      "description": "Bot clone directory (e.g. ~/bot-repos/hinds-finance-dashboard — NEVER the live ~/hinds-finance-dashboard)",
      "workspace_arg": {}
    }
  ],
  "agent_permissions": {
    "workspace_uris": ["${bot_repo_dir}"],
    "access_grants": [
      "command(git)",
      "command(gh api)",
      "command(gh issue)",
      "command(gh pr view)",
      "command(gh pr list)",
      "command(gh pr checks)",
      "command(gh pr create)",
      "command(gh pr edit)",
      "command(gh pr ready)",
      "command(gh pr review)",
      "command(gh project)",
      "command(agy)"
    ]
  }
}
EOF

python3 -m py_compile \
  "$SIDECAR_DIR/conductor_watcher.py" \
  "$SIDECAR_DIR/openrouter_reviewer.py" \
  "$SIDECAR_DIR/pre_review_gate.py"

echo "Installed hinds-conductor symlinks in $SIDECAR_DIR:"
ls -la "$SIDECAR_DIR"
echo ""
echo "Running dry-run verification..."
"$SIDECAR_DIR/run_watcher.sh" --dry-run --once
