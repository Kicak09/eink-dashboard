#!/usr/bin/env bash
# Runs once during Raspberry Pi OS first boot (from firstrun.sh or cloud-init).
# Copies the offline app bundle from the SD boot partition to /opt/eink-dashboard
# and registers a one-shot systemd service that runs install.sh once Wi-Fi is up,
# writes a log back to the SD boot partition, and reboots into the E-Ink Kiosk.
set -euo pipefail

if [ -d /boot/firmware/eink-dashboard ]; then
  BOOT_DIR="/boot/firmware"
elif [ -d /boot/eink-dashboard ]; then
  BOOT_DIR="/boot"
else
  exit 0
fi

APP_DIR="/opt/eink-dashboard"
mkdir -p "$APP_DIR"
cp -r "$BOOT_DIR/eink-dashboard"/* "$APP_DIR/"
chmod +x "$APP_DIR/install.sh" "$APP_DIR/scripts/kiosk.sh" || true

cat > /usr/local/sbin/eink-run-firstboot.sh <<EOF
#!/usr/bin/env bash
set -euo pipefail
LOG_FILE="$BOOT_DIR/eink-install.log"
exec > >(tee -a "\$LOG_FILE") 2>&1

echo "=== E-Ink Dashboard: start automatycznej instalacji (\$(date)) ==="

# Wait up to 120 seconds for Wi-Fi / Internet to come online
for i in \$(seq 1 60); do
  if getent hosts deb.debian.org >/dev/null 2>&1; then
    echo "Połączenie z internetem gotowe (próba \$i)."
    break
  fi
  sleep 2
done

bash "$APP_DIR/install.sh"

# Disable one-shot service so it never runs again
systemctl disable eink-firstboot.service || true
rm -f /etc/systemd/system/eink-firstboot.service
systemctl daemon-reload || true

echo "=== Instalacja zakończona! Restartuję do ekranu E-Ink... ==="
sleep 3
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
ExecStart=/usr/local/sbin/eink-run-firstboot.sh
TimeoutStartSec=1800

[Install]
WantedBy=multi-user.target
EOF

# Enable manually via symlink (works even in early firstrun environment)
mkdir -p /etc/systemd/system/multi-user.target.wants
ln -sf /etc/systemd/system/eink-firstboot.service \
  /etc/systemd/system/multi-user.target.wants/eink-firstboot.service

# If we are running from cloud-init (normal boot, not kernel-command-line.target),
# trigger the service immediately in background so no extra manual reboot is needed.
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload 2>/dev/null || true
  if ! systemctl is-active --quiet kernel-command-line.target 2>/dev/null; then
    systemctl start --no-block eink-firstboot.service 2>/dev/null || true
  fi
fi
