#!/usr/bin/env bash
set -euo pipefail

LOG="/tmp/eink-kiosk.log"
echo "=== $(date): kiosk.sh start (arch=$(uname -m)) ===" > "$LOG"

# Disable screensaver, DPMS power-saving, and blanking (critical for E-Ink)
xset s off || true
xset -dpms || true
xset s noblank || true

# Fix blank white screen in WebKitGTK (surf / epiphany) on Raspberry Pi Zero W / Trixie KMS
export WEBKIT_DISABLE_COMPOSITING_MODE=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1
export LIBGL_ALWAYS_SOFTWARE=1
export GDK_BACKEND=x11

# Ensure borderless fullscreen Openbox rule for any browser (especially surf on Pi Zero W)
mkdir -p "$HOME/.config/openbox"
cat > "$HOME/.config/openbox/rc.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <applications>
    <application class="*">
      <decor>no</decor>
      <maximized>true</maximized>
      <fullscreen>yes</fullscreen>
    </application>
  </applications>
</openbox_config>
EOF

# Lightweight window manager + hide mouse cursor
openbox-session >> "$LOG" 2>&1 &
unclutter -idle 0.5 -root &

# Wait for local Flask backend to become ready
for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8080/api/state >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

URL="http://127.0.0.1:8080"
ARCH="$(uname -m)"

# Pick a browser that ACTUALLY works on this Raspberry Pi!
# CRITICAL: Raspberry Pi Zero W (1st gen) is armv6l (512 MB RAM).
# Modern Chromium on Trixie/Bookworm fails/blank-screens on armv6l even if --version exits 0,
# so on armv6l we ALWAYS skip Chromium and use lightweight WebKit `surf`.
USE_BROWSER=""
if [ "$ARCH" != "armv6l" ] && command -v chromium >/dev/null 2>&1; then
  USE_BROWSER="chromium"
elif [ "$ARCH" != "armv6l" ] && command -v chromium-browser >/dev/null 2>&1; then
  USE_BROWSER="chromium-browser"
elif command -v surf >/dev/null 2>&1; then
  USE_BROWSER="surf"
elif command -v epiphany-browser >/dev/null 2>&1; then
  USE_BROWSER="epiphany"
else
  echo "Nie znaleziono dzialajacej przegladarki!" >> "$LOG"
  exit 1
fi

echo "$(date): Launching kiosk browser: $USE_BROWSER -> $URL" >> "$LOG"

# Self-healing kiosk loop
while true; do
  if [ "$USE_BROWSER" = "surf" ]; then
    # Note: do NOT pass -F (in surf -F disables fullscreen); Openbox handles fullscreen
    surf -B -N "$URL" >> "$LOG" 2>&1 || true
  elif [ "$USE_BROWSER" = "epiphany" ]; then
    epiphany-browser --application-mode "$URL" >> "$LOG" 2>&1 || true
  else
    "$USE_BROWSER" \
      --kiosk \
      --incognito \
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
      "$URL" >> "$LOG" 2>&1 || true
  fi
  echo "$(date): Browser exited, restarting in 2s..." >> "$LOG"
  sleep 2
done
