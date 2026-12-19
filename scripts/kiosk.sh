#!/usr/bin/env bash
set -euo pipefail

mkdir -p /run/eink-kiosk
chmod 755 /run/eink-kiosk
LOG="/run/eink-kiosk/kiosk.log"
exec > >(tee "$LOG") 2>&1

echo "=== $(date): kiosk.sh start (arch=$(uname -m), user=$(id -un)) ==="

# Disable screensaver, DPMS power-saving, and blanking (critical for E-Ink)
xset s off || true
xset -dpms || true
xset s noblank || true

# Log detected HDMI resolution for /api/debug
echo "--- xrandr ---"
xrandr --query 2>&1 || true

# Mandatory WebKitGTK 2.48 / ARMv6 Pi Zero W environment (prevents white screen & SIGILL)
export XDG_RUNTIME_DIR="/run/eink-kiosk"
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1
export WEBKIT_DISABLE_COMPOSITING_MODE=1
export LIBGL_ALWAYS_SOFTWARE=1
export JSC_useJIT=0
export GDK_BACKEND=x11
export NO_AT_BRIDGE=1

# Ensure borderless fullscreen Openbox rule with focus for USB HID keyboard
OB_CFG="/run/eink-kiosk/openbox-rc.xml"
cat > "$OB_CFG" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <focus>
    <focusNew>yes</focusNew>
  </focus>
  <applications>
    <application class="*">
      <decor>no</decor>
      <maximized>true</maximized>
      <fullscreen>yes</fullscreen>
    </application>
  </applications>
</openbox_config>
EOF

# Start clean openbox (not openbox-session) and wait until WM is actually ready
openbox --config-file "$OB_CFG" &
for _ in $(seq 1 25); do
  if command -v xprop >/dev/null 2>&1 && xprop -root _NET_SUPPORTING_WM_CHECK >/dev/null 2>&1; then
    echo "Openbox ready."
    break
  fi
  sleep 0.2
done

# Wait for local Flask backend to become ready
URL="http://127.0.0.1:8080"
for _ in $(seq 1 60); do
  if curl -fsS "$URL/api/state" >/dev/null 2>&1; then
    echo "Flask backend ready."
    break
  fi
  sleep 1
done

ARCH="$(uname -m)"
USE_BROWSER=""
if [ "$ARCH" != "armv6l" ] && command -v chromium >/dev/null 2>&1; then
  USE_BROWSER="chromium"
elif [ "$ARCH" != "armv6l" ] && command -v chromium-browser >/dev/null 2>&1; then
  USE_BROWSER="chromium-browser"
elif command -v surf >/dev/null 2>&1; then
  USE_BROWSER="surf"
else
  echo "ERROR: Brak zainstalowanej przegladarki (surf/chromium)!"
  exit 1
fi

echo "$(date): Launching kiosk browser: $USE_BROWSER -> $URL"

# Self-healing kiosk loop
while true; do
  if [ "$USE_BROWSER" = "surf" ]; then
    # In suckless surf 2.1: lowercase = disable, UPPERCASE = enable:
    # -b (no scrollbars), -n (no inspector), -d (no disk cache), -g (no geolocation), -F (ENABLE fullscreen)
    if command -v dbus-run-session >/dev/null 2>&1; then
      dbus-run-session -- surf -b -n -d -g -F "$URL" || true
    else
      surf -b -n -d -g -F "$URL" || true
    fi
  else
    "$USE_BROWSER" \
      --kiosk \
      --incognito \
      --no-sandbox \
      --disable-pinch \
      --overscroll-history-navigation=0 \
      --noerrdialogs \
      --disable-infobars \
      --disable-session-crashed-bubble \
      --disable-gpu \
      --disable-dev-shm-usage \
      --no-first-run \
      --disable-translate \
      --disable-features=TranslateUI \
      --check-for-update-interval=31536000 \
      --window-position=0,0 \
      "$URL" || true
  fi
  echo "$(date): Browser exited, restarting in 2s..."
  sleep 2
done
