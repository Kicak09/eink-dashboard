#!/usr/bin/env bash
# Over-The-Air (OTA) updater for E-Ink Dashboard.
# Pulls latest code from GitHub main branch while preserving user's hard cards
# and runtime settings, then restarts kiosk and backend services.
set -euo pipefail

APP_DIR="/opt/eink-dashboard"
LOG_FILE="/tmp/eink-ota.log"
exec > >(tee "$LOG_FILE") 2>&1

echo "=== OTA Update started: $(date) ==="

TARGET_USER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || echo pi)"
git config --global --add safe.directory "$APP_DIR" || true

# Preserve user's trudne_karty.json across git reset
HARD_BACKUP=""
if [ -f "$APP_DIR/data/trudne_karty.json" ]; then
  HARD_BACKUP="$(mktemp)"
  cp "$APP_DIR/data/trudne_karty.json" "$HARD_BACKUP"
fi

if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" fetch origin main
  git -C "$APP_DIR" reset --hard origin/main
else
  echo "Not a git repo; re-cloning..."
  TMP_CLONE="$(mktemp -d)"
  git clone --depth 1 https://github.com/Kicak09/eink-dashboard.git "$TMP_CLONE"
  cp -r "$TMP_CLONE"/* "$APP_DIR/"
  cp -r "$TMP_CLONE/.git" "$APP_DIR/.git"
  rm -rf "$TMP_CLONE"
fi

if [ -n "$HARD_BACKUP" ] && [ -f "$HARD_BACKUP" ]; then
  cp "$HARD_BACKUP" "$APP_DIR/data/trudne_karty.json"
  rm -f "$HARD_BACKUP"
fi

chmod +x "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh || true
chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR"

echo "=== OTA Update complete: $(git -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || echo ok) ==="

# Restart kiosk and backend asynchronously so HTTP response completes cleanly
(sleep 1 && systemctl restart eink-kiosk.service 2>/dev/null || true; systemctl restart eink-dashboard.service) >/dev/null 2>&1 &
