#!/usr/bin/env bash
# Bulletproof Over-The-Air (OTA) updater for E-Ink Dashboard.
# Modes:
#   ota_update.sh          -> Pull latest main; auto-runs install.sh --sync-system if infra changed
#   ota_update.sh --full   -> Pull latest main and always run install.sh --sync-system
#   ota_update.sh --boot   -> Quiet boot check: only updates if remote HEAD differs from local
set -euo pipefail

APP_DIR="/opt/eink-dashboard"
REPO_URL="https://github.com/Kicak09/eink-dashboard.git"
LOCK_FILE="/run/eink-ota.lock"
STATUS_FILE="/run/eink-ota.status.json"
LOG_FILE="/tmp/eink-ota.log"
MODE="${1:-normal}"

export HOME="/root"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "OTA update already running."
  exit 0
fi

write_status() {
  local st="$1"
  local step="$2"
  local err="${3:-}"
  local ver
  ver="$(cat "$APP_DIR/VERSION" 2>/dev/null || echo unknown)"
  local sha
  sha="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || echo none)"
  cat > "$STATUS_FILE" <<EOF
{"state":"$st","step":"$step","version":"$ver","commit":"$sha","error":"$err","updated_at":"$(date -Iseconds)"}
EOF
  chmod 644 "$STATUS_FILE" || true
}

exec >"$LOG_FILE" 2>&1
chmod 644 "$LOG_FILE" || true

trap 'write_status "error" "failed" "Błąd w linii $LINENO (kod $?) — sprawdź log OTA"' ERR

echo "=== OTA Update ($MODE) started: $(date) ==="
write_status "running" "Sprawdzam połączenie z GitHubem..."

# Verify network first (critical for --boot mode when offline)
if ! curl -fsI --max-time 8 https://github.com >/dev/null 2>&1; then
  echo "Brak połączenia z GitHubem."
  if [ "$MODE" = "--boot" ]; then
    write_status "idle" "Offline przy starcie — pominięto"
    exit 0
  fi
  write_status "error" "Brak internetu" "Nie można połączyć się z github.com"
  exit 1
fi

TARGET_USER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || echo pi)"
if ! id "$TARGET_USER" >/dev/null 2>&1 || [ "$TARGET_USER" = "root" ]; then
  TARGET_USER="pi"
fi

# Boot mode: skip if already up to date
if [ "$MODE" = "--boot" ] && [ -d "$APP_DIR/.git" ]; then
  LOCAL_SHA="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
  REMOTE_SHA="$(git -c safe.directory="$APP_DIR" ls-remote "$REPO_URL" refs/heads/main 2>/dev/null | awk '{print $1}' || true)"
  if [ -n "$LOCAL_SHA" ] && [ "$LOCAL_SHA" = "$REMOTE_SHA" ]; then
    echo "Już aktualna wersja ($LOCAL_SHA). Pomijam."
    write_status "ok" "Aplikacja jest aktualna"
    exit 0
  fi
fi

# Backup entire user data directory before updating code
DATA_BACKUP="$(mktemp -d)"
if [ -d "$APP_DIR/data" ]; then
  cp -a "$APP_DIR/data/." "$DATA_BACKUP/" || true
fi

BEFORE_SHA="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
write_status "running" "Pobieram najnowszą wersję z GitHuba..."

if [ -d "$APP_DIR/.git" ]; then
  git -c safe.directory="$APP_DIR" -C "$APP_DIR" fetch origin main
  git -c safe.directory="$APP_DIR" -C "$APP_DIR" reset --hard origin/main
else
  TMP_CLONE="$(mktemp -d)"
  git clone --depth 1 "$REPO_URL" "$TMP_CLONE"
  rm -rf "$APP_DIR"
  mv "$TMP_CLONE" "$APP_DIR"
fi

# Restore user's personal state files (preserve trudne_karty, runtime_state, auto_update flag)
mkdir -p "$APP_DIR/data" "$APP_DIR/cache"
for f in trudne_karty.json runtime_state.json auto_update_on_boot; do
  if [ -f "$DATA_BACKUP/$f" ]; then
    cp -a "$DATA_BACKUP/$f" "$APP_DIR/data/$f"
  fi
done
rm -rf "$DATA_BACKUP"

chmod +x "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh || true
chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR"

AFTER_SHA="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
NEED_SYNC=0
if [ "$MODE" = "--full" ] || [ -z "$BEFORE_SHA" ]; then
  NEED_SYNC=1
elif [ "$BEFORE_SHA" != "$AFTER_SHA" ]; then
  if git -c safe.directory="$APP_DIR" -C "$APP_DIR" diff --name-only "$BEFORE_SHA" "$AFTER_SHA" | grep -qE '^(install\.sh|scripts/)' ; then
    NEED_SYNC=1
  fi
fi

if [ "$NEED_SYNC" -eq 1 ]; then
  echo "Wykryto zmiany systemowe — uruchamiam install.sh --sync-system..."
  write_status "running" "Aktualizuję usługi systemowe..."
  bash "$APP_DIR/install.sh" --sync-system
fi

write_status "ok" "Zaktualizowano! Restartuję ekran i serwer..."
echo "=== OTA Update complete ($AFTER_SHA) ==="

# Restart outside Flask's cgroup so HTTP response returns cleanly first
systemd-run --no-block --on-active=2s /bin/sh -c 'systemctl restart eink-kiosk.service || true; systemctl restart eink-dashboard.service' >/dev/null 2>&1 || \
  (sleep 2 && systemctl restart eink-kiosk.service || true; systemctl restart eink-dashboard.service) >/dev/null 2>&1 &
