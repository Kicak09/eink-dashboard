#!/usr/bin/env bash
# Root-privileged system control gateway invoked by Flask via /etc/sudoers.d/eink-ota.
# Allows full remote management from /control without SSH or removing the SD card.
set -euo pipefail

CMD="${1:-}"
APP_DIR="/opt/eink-dashboard"

run_x11() {
  env -u XAUTHORITY DISPLAY=:0 "$@"
}

case "$CMD" in
  start-ota)
    UNIT_NAME="eink-ota-manual-$(date +%s)-$$"
    if ! systemd-run --no-block --collect --unit="$UNIT_NAME" --service-type=oneshot \
        "$APP_DIR/scripts/ota_update.sh"; then
      echo "ERROR: systemd-run failed for start-ota" >&2
      exit 1
    fi
    echo "ok"
    ;;
  start-ota-full)
    UNIT_NAME="eink-ota-manual-$(date +%s)-$$"
    if ! systemd-run --no-block --collect --unit="$UNIT_NAME" --service-type=oneshot \
        "$APP_DIR/scripts/ota_update.sh" --full; then
      echo "ERROR: systemd-run failed for start-ota-full" >&2
      exit 1
    fi
    echo "ok"
    ;;
  restart-kiosk)
    if ! systemd-run --no-block --collect --service-type=oneshot \
        /bin/sh -c 'sleep 1; /usr/bin/systemctl restart --no-block eink-kiosk.service'; then
      echo "WARN: systemd-run failed, falling back to systemctl" >&2
      systemctl restart --no-block eink-kiosk.service
    fi
    echo "ok"
    ;;
  restart-all)
    if ! systemd-run --no-block --collect --service-type=oneshot \
        /bin/sh -c 'sleep 2; /usr/bin/systemctl restart --no-block eink-dashboard.service; sleep 1; /usr/bin/systemctl restart --no-block eink-kiosk.service || true'; then
      echo "WARN: systemd-run failed, falling back to systemctl" >&2
      systemctl restart --no-block eink-dashboard.service
      systemctl restart --no-block eink-kiosk.service || true
    fi
    echo "ok"
    ;;
  reboot)
    if ! systemd-run --no-block --collect --service-type=oneshot \
        /bin/sh -c 'sleep 2; /usr/bin/systemctl reboot'; then
      echo "WARN: systemd-run failed, falling back to background reboot" >&2
      { (sleep 2 && /sbin/reboot) >/dev/null 2>&1 & }
    fi
    echo "ok"
    ;;
  xrandr)
    run_x11 xrandr --query 2>&1 || true
    ;;
  screenshot)
    OUT="/run/eink-kiosk/screen.png"
    mkdir -p /run/eink-kiosk
    if command -v scrot >/dev/null 2>&1; then
      run_x11 scrot -o "$OUT" >&2
      chmod 644 "$OUT"
      echo "$OUT"
    else
      echo "ERROR: scrot not installed" >&2
      exit 1
    fi
    ;;
  logs)
    echo "=== /run/eink-kiosk ==="
    ls -la /run/eink-kiosk 2>&1 || true
    echo ""
    echo "=== eink-kiosk.service ==="
    journalctl -u eink-kiosk.service -n 45 --no-pager 2>&1 || true
    echo ""
    echo "=== eink-dashboard.service ==="
    journalctl -u eink-dashboard.service -n 25 --no-pager 2>&1 || true
    echo ""
    echo "=== eink-watchdog.service ==="
    journalctl -u eink-watchdog.service -n 10 --no-pager 2>&1 || true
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
