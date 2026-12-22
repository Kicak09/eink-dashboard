#!/usr/bin/env bash
# Bulletproof Over-The-Air (OTA) updater for E-Ink Dashboard.
# Modes:
#   ota_update.sh          -> Pull latest main; auto-runs install.sh --sync-system if infra changed
#   ota_update.sh --full   -> Pull latest main and always run install.sh --sync-system
#   ota_update.sh --boot   -> Quiet boot check: only updates if remote HEAD differs from local
set -euo pipefail

APP_DIR="/opt/eink-dashboard"
REPO_URL="${EINK_REPO_URL:-https://github.com/Kicak09/eink-dashboard.git}"
LOCK_FILE="/run/eink-ota.lock"
STATUS_FILE="/run/eink-ota.status.json"
LOG_FILE="/tmp/eink-ota.log"
BACKUP_ROOT="/var/backups/eink-data"
MODE="${1:-normal}"

export HOME="/root"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "OTA update already running."
  exit 0
fi

json_escape() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g; s/\r//g' | tr '\n' ' '
}

write_status() {
  local st="$1"
  local step="$2"
  local err="${3:-}"
  local ver sha tmp_st
  ver="$(cat "$APP_DIR/VERSION" 2>/dev/null || echo unknown)"
  sha="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || cat "$APP_DIR/.installed_sha" 2>/dev/null || echo none)"
  tmp_st="${STATUS_FILE}.tmp.$$"
  cat > "$tmp_st" <<EOF
{"state":"$(json_escape "$st")","step":"$(json_escape "$step")","version":"$(json_escape "$ver")","commit":"$(json_escape "$sha")","error":"$(json_escape "$err")","updated_at":"$(date -Iseconds)"}
EOF
  chmod 644 "$tmp_st" || true
  mv -f "$tmp_st" "$STATUS_FILE"
}

exec >"$LOG_FILE" 2>&1
chmod 644 "$LOG_FILE" || true

trap 'write_status "error" "failed" "Błąd w linii $LINENO (kod $?) — sprawdź log OTA"' ERR

echo "=== OTA Update ($MODE) started: $(date) ==="
write_status "running" "Sprawdzam połączenie z GitHubem..."

# Self-heal stale git lock left by sudden power loss (only when no git process runs)
if [ -f "$APP_DIR/.git/index.lock" ] && ! pgrep -x git >/dev/null 2>&1; then
  echo "Usuwam osierocony $APP_DIR/.git/index.lock po zaniku zasilania."
  rm -f "$APP_DIR/.git/index.lock"
fi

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

# Resolve non-root TARGET_USER consistently with install.sh
TARGET_USER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || true)"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ] || ! id "$TARGET_USER" >/dev/null 2>&1; then
  TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 {print $1; exit}' /etc/passwd || true)"
fi
if [ -z "$TARGET_USER" ] || ! id "$TARGET_USER" >/dev/null 2>&1; then
  TARGET_USER="pi"
fi

# Boot mode: skip if already up to date (works both with .git and .installed_sha from SD)
if [ "$MODE" = "--boot" ]; then
  LOCAL_SHA="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse HEAD 2>/dev/null || cat "$APP_DIR/.installed_sha" 2>/dev/null || true)"
  REMOTE_SHA="$(git -c safe.directory="$APP_DIR" ls-remote "$REPO_URL" refs/heads/main 2>/dev/null | awk '{print $1}' || true)"
  if [ -n "$LOCAL_SHA" ] && [ -n "$REMOTE_SHA" ] && [ "$LOCAL_SHA" = "$REMOTE_SHA" ]; then
    echo "Już aktualna wersja ($LOCAL_SHA). Pomijam."
    write_status "ok" "Aplikacja jest aktualna"
    exit 0
  fi
fi

# Persistent backup on disk (never /tmp tmpfs!)
mkdir -p "$BACKUP_ROOT"
DATA_BACKUP="$(mktemp -d "$BACKUP_ROOT/backup.XXXXXX")"
if [ -d "$APP_DIR/data" ]; then
  cp -a "$APP_DIR/data/." "$DATA_BACKUP/" || true
fi

BEFORE_SHA="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
OLD_STAGE=""
write_status "running" "Pobieram najnowszą wersję z GitHuba..."

if [ -d "$APP_DIR/.git" ]; then
  git -c safe.directory="$APP_DIR" -C "$APP_DIR" fetch origin main
  git -c safe.directory="$APP_DIR" -C "$APP_DIR" reset --hard origin/main
else
  # Clone on same filesystem (/opt) for atomic swap & 0755 permissions
  TMP_CLONE="/opt/.eink-dashboard.new.$$"
  OLD_STAGE="/opt/.eink-dashboard.old.$$"
  rm -rf "$TMP_CLONE" "$OLD_STAGE"
  git clone --depth 1 "$REPO_URL" "$TMP_CLONE"
  chmod 755 "$TMP_CLONE"
  if [ -d "$APP_DIR" ]; then
    mv "$APP_DIR" "$OLD_STAGE"
  fi
  mv "$TMP_CLONE" "$APP_DIR"
fi

# Restore user's personal state files
mkdir -p "$APP_DIR/data" "$APP_DIR/cache"
for f in trudne_karty.json runtime_state.json auto_update_on_boot; do
  if [ -f "$DATA_BACKUP/$f" ]; then
    cp -a "$DATA_BACKUP/$f" "$APP_DIR/data/$f"
  fi
done

chmod 755 "$APP_DIR" || true
chmod +x "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh || true
chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR"

AFTER_SHA="$(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
if [ -n "$AFTER_SHA" ]; then
  echo "$AFTER_SHA" > "$APP_DIR/.installed_sha"
  chown "$TARGET_USER:$TARGET_USER" "$APP_DIR/.installed_sha" || true
fi

# Pre-restart syntax validation with automatic rollback
rollback_code() {
  echo "!!! Walidacja nie powiodła się — uruchamiam automatyczny rollback..."
  if [ -n "$BEFORE_SHA" ] && [ -d "$APP_DIR/.git" ]; then
    git -c safe.directory="$APP_DIR" -C "$APP_DIR" reset --hard "$BEFORE_SHA" || true
  elif [ -n "$OLD_STAGE" ] && [ -d "$OLD_STAGE" ]; then
    rm -rf "$APP_DIR"
    mv "$OLD_STAGE" "$APP_DIR"
    OLD_STAGE=""
  fi
  mkdir -p "$APP_DIR/data"
  for f in trudne_karty.json runtime_state.json auto_update_on_boot; do
    if [ -f "$DATA_BACKUP/$f" ]; then
      cp -a "$DATA_BACKUP/$f" "$APP_DIR/data/$f" || true
    fi
  done
  chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR" || true
}

write_status "running" "Weryfikuję składnię kodu przed restartem..."
if ! python3 -m py_compile "$APP_DIR"/*.py || ! bash -n "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh; then
  rollback_code
  write_status "error" "Błąd składni w nowej wersji — przywrócono poprzednią" "py_compile/bash -n failed; rolled back"
  exit 1
fi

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

# Clean old staged dir & keep only the 3 newest backups on disk
if [ -n "$OLD_STAGE" ] && [ -d "$OLD_STAGE" ]; then
  rm -rf "$OLD_STAGE"
fi
ls -1dt "$BACKUP_ROOT"/backup.* 2>/dev/null | tail -n +4 | xargs -r rm -rf || true

write_status "ok" "Zaktualizowano! Restartuję serwer i ekran..."
echo "=== OTA Update complete ($AFTER_SHA) ==="

# Close flock fd so detached restart service does not inherit lock
exec 9>&-

# Restart eink-dashboard FIRST, verify /api/state (with rollback if broken), then restart kiosk
RESTART_CMD="sleep 2; systemctl restart eink-dashboard.service; ok=0; for i in \$(seq 1 45); do if curl -fsS --max-time 2 http://127.0.0.1:8080/api/state >/dev/null 2>&1; then ok=1; break; fi; sleep 1; done; if [ \"\$ok\" -eq 0 ] && [ -n \"$BEFORE_SHA\" ] && [ -d \"$APP_DIR/.git\" ]; then git -c safe.directory=\"$APP_DIR\" -C \"$APP_DIR\" reset --hard \"$BEFORE_SHA\" || true; chown -R \"$TARGET_USER:$TARGET_USER\" \"$APP_DIR\" || true; systemctl restart eink-dashboard.service || true; fi; sleep 1; systemctl restart --no-block eink-kiosk.service || true"

if ! systemd-run --no-block --collect --service-type=oneshot /bin/sh -c "$RESTART_CMD"; then
  echo "WARN: systemd-run failed, falling back to no-block systemctl"
  systemctl restart --no-block eink-dashboard.service || true
  systemctl restart --no-block eink-kiosk.service || true
fi
