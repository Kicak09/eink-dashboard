#!/usr/bin/env bash
# Runs once via systemd.run=/boot/firmware/eink-firstboot-hook.sh on next boot.
# Deterministic SD-first installer: never bricks cmdline.txt and preserves Imager firstrun.sh.
set -euo pipefail

if [ -d /boot/firmware/eink-dashboard ]; then
  BOOT_DIR="/boot/firmware"
elif [ -d /boot/eink-dashboard ]; then
  BOOT_DIR="/boot"
else
  exit 0
fi

clean_cmdline() {
  mount -o remount,rw "$BOOT_DIR" 2>/dev/null || true
  if [ -f "$BOOT_DIR/cmdline.txt" ]; then
    local cleaned
    cleaned="$(sed -E 's/(^|[[:space:]])systemd\.(run|run_success_action|run_failure_action|unit)=[^[:space:]]*//g' "$BOOT_DIR/cmdline.txt" \
      | tr -d '\r' \
      | tr '\n' ' ' \
      | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//' 2>/dev/null || true)"
    if [ -n "$cleaned" ]; then
      printf '%s\n' "$cleaned" > "$BOOT_DIR/cmdline.txt" 2>/dev/null || true
    fi
    sync || true
  fi
}

# Guarantee cmdline.txt is ALWAYS cleaned even on unexpected errors (prevents kernel-command-line.target brick)
trap 'clean_cmdline' EXIT

mount -o remount,rw "$BOOT_DIR" 2>/dev/null || true

# Clean cmdline.txt immediately before doing anything else
clean_cmdline

# Log hook progress directly to bootfs so it is visible on Windows if anything goes wrong
HOOK_LOG="$BOOT_DIR/eink-hook.log"
if ( : > "$HOOK_LOG" ) 2>/dev/null; then
  exec >>"$HOOK_LOG" 2>&1
fi
echo "=== eink-firstboot-hook.sh start (BOOT_DIR=$BOOT_DIR) ==="

# Run Raspberry Pi Imager OS Customisation firstrun.sh if present so Wi-Fi/user/SSH get created
if [ -f "$BOOT_DIR/firstrun.sh" ]; then
  echo "Uruchamiam firstrun.sh z Raspberry Pi Imager..."
  bash "$BOOT_DIR/firstrun.sh" || true
  rm -f "$BOOT_DIR/firstrun.sh" 2>/dev/null || true
fi

# Remove Bluetooth pairing wizard trigger if present
rm -f "$BOOT_DIR/btautopair" || true

APP_DIR="/opt/eink-dashboard"
BACKUP_ROOT="/var/backups/eink-data"
mkdir -p "$BACKUP_ROOT"

# Preserve user data across SD reinstall on persistent storage
DATA_BACKUP="$(mktemp -d "$BACKUP_ROOT/sd-reinstall.XXXXXX")"
if [ -d "$APP_DIR/data" ]; then
  cp -a "$APP_DIR/data/." "$DATA_BACKUP/" || true
fi

# Clean stale app files (and old .git) before copying fresh SD bundle
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/data" "$APP_DIR/cache"
cp -r "$BOOT_DIR/eink-dashboard"/* "$APP_DIR/"
mkdir -p "$APP_DIR/data" "$APP_DIR/cache"

for f in trudne_karty.json runtime_state.json auto_update_on_boot; do
  if [ -f "$DATA_BACKUP/$f" ]; then
    cp -a "$DATA_BACKUP/$f" "$APP_DIR/data/$f"
  fi
done

# Normalize permissions copied from FAT32 (avoid 0755 on .py/.json/.html)
find "$APP_DIR" -type d -exec chmod 755 {} + || true
find "$APP_DIR" -type f -exec chmod 644 {} + || true
chmod 755 "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh || true

cat > /usr/local/sbin/eink-run-firstboot.sh <<EOF
#!/usr/bin/env bash
set -euo pipefail
export HOME="/root"
export EINK_FROM_SD="1"
BOOT_DIR="$BOOT_DIR"
APP_DIR="$APP_DIR"

mount -o remount,rw "\$BOOT_DIR" 2>/dev/null || true
LOG_FILE="\$BOOT_DIR/eink-install.log"
if ! ( : >>"\$LOG_FILE" ) 2>/dev/null; then
  LOG_FILE="/var/log/eink-install.log"
fi
exec >>"\$LOG_FILE" 2>&1

trap 'echo "!!! BLAD INSTALACJI w linii \$LINENO (kod \$?) — \$(date)"; sync' ERR

echo "=== E-Ink Dashboard v\$(cat "\$APP_DIR/VERSION" 2>/dev/null || echo ?): start instalacji (\$(date)) ==="

# Repair any interrupted local dpkg state (offline-safe)
dpkg --configure -a || true

# Trigger NTP early (Pi Zero W has no RTC — HTTPS TLS fails until clock syncs)
timedatectl set-ntp true 2>/dev/null || true
systemctl restart systemd-timesyncd 2>/dev/null || true

# Wait up to 90s for connectivity (test HTTP first so pre-NTP clock skew does not stall loop)
NET_OK=0
for i in \$(seq 1 30); do
  if curl -fsI --max-time 4 http://deb.debian.org >/dev/null 2>&1 || \
     curl -fsI --max-time 4 http://connectivitycheck.gstatic.com/generate_204 >/dev/null 2>&1 || \
     curl -fsI --max-time 4 https://github.com >/dev/null 2>&1; then
    echo "Polaczenie z internetem gotowe (proba \$i)."
    NET_OK=1
    break
  fi
  sleep 3
done

if [ "\$NET_OK" -eq 1 ]; then
  apt-get install -f -y -o Acquire::Languages=none || true
fi

bash "\$APP_DIR/install.sh"

# Disable one-shot service ONLY after install.sh succeeded
systemctl disable eink-firstboot.service || true
rm -f /etc/systemd/system/eink-firstboot.service
systemctl daemon-reload || true

echo "=== Instalacja zakonczona pomyslnie! Restartuje do ekranu E-Ink... ==="
sync
sleep 2
systemctl reboot
EOF
chmod 755 /usr/local/sbin/eink-run-firstboot.sh

cat > /etc/systemd/system/eink-firstboot.service <<'EOF'
[Unit]
Description=E-Ink Dashboard One-Shot Auto-Installer
After=network-online.target
Wants=network-online.target
Before=eink-dashboard.service eink-kiosk.service

[Service]
Type=oneshot
User=root
Environment=HOME=/root
Environment=EINK_FROM_SD=1
ExecStart=/usr/local/sbin/eink-run-firstboot.sh
TimeoutStartSec=1800

[Install]
WantedBy=multi-user.target
EOF

mkdir -p /etc/systemd/system/multi-user.target.wants
ln -sf /etc/systemd/system/eink-firstboot.service \
  /etc/systemd/system/multi-user.target.wants/eink-firstboot.service

echo "=== eink-firstboot-hook.sh OK — rebooting into eink-firstboot.service ==="
sync
