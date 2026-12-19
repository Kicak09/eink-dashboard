#!/usr/bin/env bash
set -euo pipefail

# Disable screensaver, DPMS power-saving, and blanking (critical for E-Ink)
xset s off || true
xset -dpms || true
xset s noblank || true

# Lightweight window manager + hide mouse cursor
openbox-session &
unclutter -idle 0.5 -root &

# Wait for local Flask backend to become ready
for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8080/api/state >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

# Pick whichever Chromium binary is installed (Bookworm/Trixie vs Bullseye)
if command -v chromium >/dev/null 2>&1; then
  BROWSER="chromium"
elif command -v chromium-browser >/dev/null 2>&1; then
  BROWSER="chromium-browser"
else
  echo "Nie znaleziono przeglądarki Chromium!" >&2
  exit 1
fi

# Self-healing kiosk loop
while true; do
  "$BROWSER" \
    --kiosk \
    --incognito \
    --disable-pinch \
    --overscroll-history-navigation=0 \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --disable-dev-shm-usage \
    --no-first-run \
    --disable-translate \
    --disable-features=TranslateUI \
    --check-for-update-interval=31536000 \
    --window-position=0,0 \
    http://127.0.0.1:8080 || true
  sleep 2
done
