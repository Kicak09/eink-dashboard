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
xsetroot -solid white || true

# Detect actual HDMI resolution from xrandr (defaults to 1920x1080)
echo "--- xrandr ---"
XR_OUT="$(xrandr --query 2>&1 || true)"
echo "$XR_OUT"
RES="$(echo "$XR_OUT" | grep -oE '[0-9]+x[0-9]+\*' | head -n1 | tr -d '*' || true)"
if [ -z "$RES" ]; then
  RES="$(echo "$XR_OUT" | grep -oE 'current [0-9]+ x [0-9]+' | head -n1 | sed 's/current //; s/ x /x/' || true)"
fi
EINK_W="${RES%x*}"
EINK_H="${RES#*x}"
[ -n "$EINK_W" ] && [ "$EINK_W" -gt 300 ] 2>/dev/null || EINK_W=1920
[ -n "$EINK_H" ] && [ "$EINK_H" -gt 200 ] 2>/dev/null || EINK_H=1080
echo "Detected resolution: ${EINK_W}x${EINK_H}"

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

# On Raspberry Pi Zero W (armv6l, 512MB RAM) — OR whenever feh + PIL are installed:
# Use our ultra-lightweight native Pillow + feh renderer (~18MB RAM, zero browser crashes!)
if [ "$ARCH" = "armv6l" ] && command -v feh >/dev/null 2>&1 && python3 -c "import PIL" >/dev/null 2>&1; then
  echo "$(date): Starting native Pillow + feh E-Ink renderer (${EINK_W}x${EINK_H})..."
  OUT_PNG="/run/eink-kiosk/eink_display.png"
  EINK_WIDTH="$EINK_W" EINK_HEIGHT="$EINK_H" EINK_OUT_PNG="$OUT_PNG" \
    python3 /opt/eink-dashboard/scripts/eink_renderer.py >> "$LOG" 2>&1 &
  RENDER_PID=$!

  # Wait up to 15s for first PNG frame
  for _ in $(seq 1 30); do
    [ -s "$OUT_PNG" ] && break
    sleep 0.5
  done

  echo "$(date): Launching feh fullscreen on $OUT_PNG"
  while true; do
    feh --fullscreen --hide-pointer --no-menus --borderless --auto-zoom --reload 2 "$OUT_PNG" >> "$LOG" 2>&1 || true
    echo "$(date): feh exited, restarting in 2s..."
    sleep 2
  done
fi

# Fallback for Pi Zero 2 W / Pi 3 / 4 / 5 (ARMv7/ARM64): Openbox + Chromium
OB_CFG="/run/eink-kiosk/openbox-rc.xml"
cat > "$OB_CFG" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <focus><focusNew>yes</focusNew></focus>
  <applications>
    <application class="*">
      <decor>no</decor>
      <maximized>true</maximized>
      <fullscreen>yes</fullscreen>
    </application>
  </applications>
</openbox_config>
EOF

openbox --config-file "$OB_CFG" &
sleep 1

USE_BROWSER="chromium"
command -v chromium >/dev/null 2>&1 || USE_BROWSER="chromium-browser"
echo "$(date): Launching browser: $USE_BROWSER -> $URL"
while true; do
  "$USE_BROWSER" --kiosk --incognito --no-sandbox --disable-pinch \
    --overscroll-history-navigation=0 --noerrdialogs --disable-infobars \
    --disable-session-crashed-bubble --disable-gpu --disable-dev-shm-usage \
    --no-first-run "$URL" || true
  sleep 2
done
