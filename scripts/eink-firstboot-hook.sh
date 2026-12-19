#!/usr/bin/env bash
# Runs once via systemd.run=/boot/firmware/eink-firstboot-hook.sh on next boot.
# Deterministic SD-first installer: never lets stale .git overwrite fresh SD files.
set -euo pipefail

if [ -d /boot/firmware/eink-dashboard ]; then
  BOOT_DIR="/boot/firmware"
elif [ -d /boot/eink-dashboard ]; then
  BOOT_DIR="/boot"
else
  exit 0
fi

mount -o remount,rw "$BOOT_DIR" 2>/dev/null || true

# Clean up cmdline.txt immediately so this early hook never loops
if [ -f "$BOOT_DIR/cmdline.txt" ]; then
  sed -i 's| systemd\.run=[^ ]*||g; s| systemd\.run_success_action=[^ ]*||g; s| systemd\.unit=kernel-command-line\.target||g' "$BOOT_DIR/cmdline.txt"
fi

# Remove Bluetooth pairing wizard trigger if present
rm -f "$BOOT_DIR/btautopair"

APP_DIR="/opt/eink-dashboard"

# Preserve user data across SD reinstall, remove stale .git so old commit cannot linger
DATA_BACKUP="$(mktemp -d)"
if [ -d "$APP_DIR/data" ]; then
  cp -a "$APP_DIR/data/." "$DATA_BACKUP/" || true
fi
rm -rf "$APP_DIR/.git"
mkdir -p "$APP_DIR"
cp -r "$BOOT_DIR/eink-dashboard"/* "$APP_DIR/"
for f in trudne_karty.json runtime_state.json auto_update_on_boot; do
  if [ -f "$DATA_BACKUP/$f" ]; then
    cp -a "$DATA_BACKUP/$f" "$APP_DIR/data/$f"
  fi
done
rm -rf "$DATA_BACKUP"

chmod +x "$APP_DIR/install.sh" "$APP_DIR/scripts/"*.sh || true

cat > /usr/local/sbin/eink-run-firstboot.sh <<EOF
#!/usr/bin/env bash
set -euo pipefail
export HOME="/root"
export EINK_FROM_SD="1"
LOG_FILE="$BOOT_DIR/eink-install.log"
exec >>"\$LOG_FILE" 2>&1

trap 'echo "!!! BLAD INSTALACJI w linii \$LINENO (kod \$?) — \$(date)"; sync' ERR

echo "=== E-Ink Dashboard v\$(cat "$APP_DIR/VERSION" 2>/dev/null || echo ?): start instalacji (\$(date)) ==="

# Repair any interrupted dpkg state from earlier power-off
dpkg --configure -a || true

# Wait up to 90s for real HTTPS connectivity (not just cached DNS)
for i in \$(seq 1 30); do
  if curl -fsI --max-time 4 https://deb.debian.org >/dev/null 2>&1 || curl -fsI --max-time 4 https://github.com >/dev/null 2>&1; then
    echo "Polaczenie z internetem gotowe (proba \$i)."
    break
  fi
  sleep 3
done

bash "$APP_DIR/install.sh"

# Disable one-shot service ONLY after install.sh succeeded
systemctl disable eink-firstboot.service || true
rm -f /etc/systemd/system/eink-firstboot.service
systemctl daemon-reload || true

echo "=== Instalacja zakonczona pomyslnie! Restartuje do ekranu E-Ink... ==="
sync
sleep 2
systemctl reboot
EOF
chmod +x /usr/local/sbin/eink-run-firstboot.sh

cat > /etc/systemd/system/eink-firstboot.service <<'EOF'
[Unit]
Description=E-Ink Dashboard One-Shot Auto-Installer
After=network-online.target
Wants=network-online.target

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

sync
