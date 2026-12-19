#!/usr/bin/env bash
# Runs once via systemd.run=/boot/firmware/eink-firstboot-hook.sh on next boot.
# Works on Bullseye, Bookworm, and Trixie — even if the Pi was booted before!
set -euo pipefail

if [ -d /boot/firmware/eink-dashboard ]; then
  BOOT_DIR="/boot/firmware"
elif [ -d /boot/eink-dashboard ]; then
  BOOT_DIR="/boot"
else
  exit 0
fi

mount -o remount,rw "$BOOT_DIR" 2>/dev/null || true

# Clean up cmdline.txt immediately so this hook never loops
if [ -f "$BOOT_DIR/cmdline.txt" ]; then
  sed -i 's| systemd\.run=[^ ]*||g; s| systemd\.run_success_action=[^ ]*||g; s| systemd\.unit=kernel-command-line\.target||g' "$BOOT_DIR/cmdline.txt"
fi

# Remove Bluetooth pairing wizard trigger if present
rm -f "$BOOT_DIR/btautopair"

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

# Repair any interrupted dpkg state just in case power was cut earlier
dpkg --configure -a || true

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

# Enable manually via symlink (works in early kernel-command-line.target)
mkdir -p /etc/systemd/system/multi-user.target.wants
ln -sf /etc/systemd/system/eink-firstboot.service \
  /etc/systemd/system/multi-user.target.wants/eink-firstboot.service

sync
