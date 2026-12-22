#!/usr/bin/env bash
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
unset XAUTHORITY || true

APP_DIR="/opt/eink-dashboard"
RUN_DIR="/run/eink-kiosk"
OUT_PNG="$RUN_DIR/frame.png"
FEH_PID_FILE="$RUN_DIR/feh.pid"

mkdir -p "$RUN_DIR"
chmod 755 "$RUN_DIR"
date +%s > "$RUN_DIR/kiosk-started-at" || true

echo "=== $(date): kiosk.sh start (arch=$(uname -m), user=$(id -un), DISPLAY=$DISPLAY) ==="

# Disable screensaver, DPMS power-saving, and blanking (critical for E-Ink)
xset s off || true
xset -dpms || true
xset s noblank || true
xsetroot -solid white || true

# Activate native EDID mode (never force hardcoded timings on E-Ink panels)
xrandr --auto || true
XR_OUT="$(xrandr --query 2>&1 || true)"
echo "--- xrandr ---"
echo "$XR_OUT"

RES="$(echo "$XR_OUT" | awk '/\*/ {print $1; exit}')"
if [ -z "${RES:-}" ]; then
  RES="$(echo "$XR_OUT" | awk '/current [0-9]+ x [0-9]+/ {for (i=1;i<=NF;i++) if ($i=="current") {print $(i+1)"x"$(i+3); exit}}' | tr -d ',')"
fi
EINK_W="${RES%x*}"
EINK_H="${RES#*x}"
if ! [[ "${EINK_W:-}" =~ ^[0-9]+$ ]] || ! [[ "${EINK_H:-}" =~ ^[0-9]+$ ]]; then
  EINK_W="1920"
  EINK_H="1080"
fi
export EINK_W EINK_H
echo "Detected HDMI resolution: ${EINK_W}x${EINK_H}"

export XDG_RUNTIME_DIR="$RUN_DIR"

# Openbox rule: borderless fullscreen window without decorations
OB_CFG="$RUN_DIR/openbox-rc.xml"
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

OB_PID=""
RENDER_PID=""
FEH_PID=""

cleanup() {
  for p in "${FEH_PID:-}" "${RENDER_PID:-}" "${OB_PID:-}"; do
    if [ -n "$p" ]; then
      kill "$p" 2>/dev/null || true
      wait "$p" 2>/dev/null || true
    fi
  done
  rm -f "$FEH_PID_FILE" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

start_openbox() {
  openbox --config-file "$OB_CFG" &
  OB_PID=$!
  for _ in $(seq 1 25); do
    if command -v xprop >/dev/null 2>&1 && xprop -root _NET_SUPPORTING_WM_CHECK >/dev/null 2>&1; then
      echo "Openbox ready (PID=$OB_PID)."
      return 0
    fi
    sleep 0.2
  done
  echo "WARN: Openbox readiness check timed out (PID=$OB_PID)."
}

wait_for_backend() {
  local url="$1"
  local attempt=0
  while ! curl -fsS --max-time 3 "$url/api/state" >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    if [ $((attempt % 15)) -eq 1 ]; then
      echo "$(date): Waiting for Flask backend ($url/api/state)..."
    fi
    sleep 1
  done
  echo "$(date): Flask backend ready."
}

start_renderer() {
  EINK_W="$EINK_W" EINK_H="$EINK_H" EINK_OUT="$OUT_PNG" EINK_FEH_PID_FILE="$FEH_PID_FILE" \
    /usr/bin/python3 "$APP_DIR/eink_renderer.py" &
  RENDER_PID=$!
  echo "$(date): Started eink_renderer.py (PID=$RENDER_PID, ${EINK_W}x${EINK_H})."
}

start_openbox

URL="http://127.0.0.1:8080"
ARCH="$(uname -m)"

# Use lightweight Pillow + feh renderer on ARMv6 (Pi Zero W) or whenever Chromium is absent
USE_MODE="renderer"
if [ "$ARCH" != "armv6l" ] && [ "${EINK_FORCE_RENDERER:-0}" != "1" ]; then
  if command -v chromium >/dev/null 2>&1; then
    USE_MODE="chromium"
  elif command -v chromium-browser >/dev/null 2>&1; then
    USE_MODE="chromium-browser"
  fi
fi

echo "$(date): Display engine selected: $USE_MODE (${EINK_W}x${EINK_H})"

if [ "$USE_MODE" = "renderer" ]; then
  if ! command -v feh >/dev/null 2>&1; then
    echo "ERROR: Brak zainstalowanego programu feh!" >&2
    exit 1
  fi

  rm -f "$OUT_PNG" "$FEH_PID_FILE" 2>/dev/null || true
  wait_for_backend "$URL"
  start_renderer

  while true; do
    if [ -z "${OB_PID:-}" ] || ! kill -0 "$OB_PID" 2>/dev/null; then
      wait "$OB_PID" 2>/dev/null || true
      echo "$(date): Openbox not running — restarting WM..."
      start_openbox
    fi

    if [ -z "${RENDER_PID:-}" ] || ! kill -0 "$RENDER_PID" 2>/dev/null; then
      wait "$RENDER_PID" 2>/dev/null || true
      echo "$(date): eink_renderer.py not running — restarting..."
      start_renderer
    fi

    if [ ! -s "$OUT_PNG" ]; then
      sleep 1
      continue
    fi

    feh \
      --fullscreen \
      --hide-pointer \
      --no-menus \
      --borderless \
      --auto-zoom \
      --cache-size 0 \
      --image-bg white \
      --reload 2 \
      "$OUT_PNG" &
    FEH_PID=$!
    # Wait briefly so feh registers its SIGUSR1 handler before renderer can signal it
    sleep 0.6
    if kill -0 "$FEH_PID" 2>/dev/null; then
      echo "$FEH_PID" > "$FEH_PID_FILE"
      echo "$(date): Launched feh (PID=$FEH_PID -> $OUT_PNG)"
    fi

    # Supervise renderer and openbox while feh is running
    while kill -0 "$FEH_PID" 2>/dev/null; do
      if [ -z "${RENDER_PID:-}" ] || ! kill -0 "$RENDER_PID" 2>/dev/null; then
        wait "$RENDER_PID" 2>/dev/null || true
        echo "$(date): eink_renderer.py exited — restarting..."
        start_renderer
      fi
      if [ -z "${OB_PID:-}" ] || ! kill -0 "$OB_PID" 2>/dev/null; then
        wait "$OB_PID" 2>/dev/null || true
        echo "$(date): Openbox exited — restarting..."
        start_openbox
      fi
      sleep 3
    done

    wait "$FEH_PID" 2>/dev/null || true
    FEH_PID=""
    rm -f "$FEH_PID_FILE" 2>/dev/null || true
    echo "$(date): feh exited, restarting in 2s..."
    sleep 2
  done
else
  # Chromium fallback for Pi 3/4/5
  while true; do
    if [ -z "${OB_PID:-}" ] || ! kill -0 "$OB_PID" 2>/dev/null; then
      wait "$OB_PID" 2>/dev/null || true
      start_openbox
    fi
    wait_for_backend "$URL"
    mkdir -p "$RUN_DIR/chromium"
    "$USE_MODE" \
      --user-data-dir="$RUN_DIR/chromium" \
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
    echo "$(date): Browser exited, restarting in 2s..."
    sleep 2
  done
fi
