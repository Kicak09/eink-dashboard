#!/usr/bin/env bash
# Root-privileged system control gateway invoked by Flask via /etc/sudoers.d/eink-ota.
# Allows full remote management from /control without SSH or removing the SD card.
set -euo pipefail

CMD="${1:-}"

case "$CMD" in
  restart-kiosk)
    systemd-run --no-block --on-active=1s /usr/bin/systemctl restart eink-kiosk.service >/dev/null 2>&1 || \
      systemctl restart --no-block eink-kiosk.service
    echo "ok"
    ;;
  restart-all)
    systemd-run --no-block --on-active=2s /bin/sh -c 'systemctl restart eink-kiosk.service || true; systemctl restart eink-dashboard.service' >/dev/null 2>&1 || true
    echo "ok"
    ;;
  reboot)
    systemd-run --no-block --on-active=2s /usr/bin/systemctl reboot >/dev/null 2>&1 || \
      (sleep 2 && /sbin/reboot) >/dev/null 2>&1 &
    echo "ok"
    ;;
  xrandr)
    DISPLAY=:0 xrandr --current 2>&1 || true
    ;;
  screenshot)
    OUT="/run/eink-kiosk/screen.png"
    mkdir -p /run/eink-kiosk
    if command -v scrot >/dev/null 2>&1; then
      DISPLAY=:0 scrot -o "$OUT" 2>&1
      chmod 644 "$OUT"
      echo "$OUT"
    else
      echo "ERROR: scrot not installed" >&2
      exit 1
    fi
    ;;
  logs)
    echo "=== eink-kiosk.service ==="
    journalctl -u eink-kiosk.service -n 35 --no-pager 2>&1 || true
    echo ""
    echo "=== eink-dashboard.service ==="
    journalctl -u eink-dashboard.service -n 20 --no-pager 2>&1 || true
    echo ""
    echo "=== /var/log/Xorg.0.log (tail) ==="
    if [ -f /var/log/Xorg.0.log ]; then
      tail -n 30 /var/log/Xorg.0.log
    elif [ -f /root/.local/share/xorg/Xorg.0.log ]; then
      tail -n 30 /root/.local/share/xorg/Xorg.0.log
    else
      echo "(brak Xorg.0.log)"
    fi
    ;;
  *)
    echo "Unknown command: $CMD" >&2
    exit 2
    ;;
esac
