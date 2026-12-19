#!/usr/bin/env bash
# ==============================================================================
# E-Ink Dashboard — Automatyczny instalator 1-komendowy dla Raspberry Pi Zero W
# Przeznaczony dla świeżego Raspberry Pi OS Lite (32-bit).
#
# Użycie (jedna komenda na Raspberry Pi):
#   curl -fsSL https://raw.githubusercontent.com/Kicak09/eink-dashboard/main/install.sh | bash
# ==============================================================================
set -euo pipefail

REPO_URL="${EINK_REPO_URL:-https://github.com/Kicak09/eink-dashboard.git}"
APP_DIR="/opt/eink-dashboard"

# If run via curl | bash as non-root, re-run with sudo using a temp file
if [ "$(id -u)" -ne 0 ]; then
  echo "Uruchamiam instalator z uprawnieniami administratora (sudo)..."
  if [ -f "${BASH_SOURCE[0]:-}" ]; then
    exec sudo -E bash "${BASH_SOURCE[0]}" "$@"
  else
    TMP_SCRIPT="$(mktemp)"
    curl -fsSL "https://raw.githubusercontent.com/Kicak09/eink-dashboard/main/install.sh" -o "$TMP_SCRIPT"
    exec sudo -E bash "$TMP_SCRIPT" "$@"
  fi
fi

TARGET_USER="${SUDO_USER:-pi}"
if ! id "$TARGET_USER" >/dev/null 2>&1; then
  TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 {print $1; exit}' /etc/passwd)"
fi
TARGET_HOME="$(eval echo "~$TARGET_USER")"

echo ""
echo "============================================================"
echo "  INSTALACJA E-INK DASHBOARD (Raspberry Pi Zero W)"
echo "  Użytkownik: $TARGET_USER | Docelowo: $APP_DIR"
echo "============================================================"
echo ""

echo "[1/7] Ustawianie polskiej strefy czasowej i synchronizacji zegara (NTP)..."
timedatectl set-timezone Europe/Warsaw || true
timedatectl set-ntp true || true

echo "[2/7] Zwiększanie pamięci wymiany (swap 1 GB — ważne dla Pi Zero W 512 MB)..."
if [ -f /etc/dphys-swapfile ]; then
  sed -i 's/^CONF_SWAPSIZE=.*/CONF_SWAPSIZE=1024/' /etc/dphys-swapfile || true
  systemctl restart dphys-swapfile || true
fi

echo "[3/7] Instalacja wymaganych pakietów systemowych (może potrwać kilka minut)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends \
  git \
  curl \
  python3 \
  python3-flask \
  python3-evdev \
  avahi-daemon \
  xserver-xorg \
  xserver-xorg-legacy \
  x11-xserver-utils \
  xinit \
  openbox \
  unclutter \
  surf \
  fonts-dejavu \
  fonts-liberation

# Chromium only works reliably on ARMv7+ (Pi Zero 2 W / Pi 3 / 4 / 5); on Pi Zero W (armv6l) we use surf
if [ "$(uname -m)" != "armv6l" ]; then
  if apt-cache show chromium >/dev/null 2>&1; then
    apt-get install -y --no-install-recommends chromium || true
  elif apt-cache show chromium-browser >/dev/null 2>&1; then
    apt-get install -y --no-install-recommends chromium-browser || true
  fi
fi

echo "[4/7] Pobieranie / kopiowanie aplikacji do $APP_DIR..."
git config --global --add safe.directory "$APP_DIR" || true
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/app.py" ] && [ "$SCRIPT_DIR" != "$APP_DIR" ]; then
  mkdir -p "$APP_DIR"
  cp -r "$SCRIPT_DIR"/* "$APP_DIR/"
elif [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" fetch origin main || true
  git -C "$APP_DIR" reset --hard origin/main || true
else
  rm -rf "$APP_DIR"
  git clone --depth 1 "$REPO_URL" "$APP_DIR"
fi

mkdir -p "$APP_DIR/cache" "$APP_DIR/data"
[ -f "$APP_DIR/data/trudne_karty.json" ] || echo "[]" > "$APP_DIR/data/trudne_karty.json"
chmod +x "$APP_DIR/scripts/"*.sh "$APP_DIR/install.sh"
chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR"

# Allow reading USB OTG buttons and DRM/HDMI without root
usermod -aG input,video,tty,render "$TARGET_USER" 2>/dev/null || usermod -aG input,video,tty "$TARGET_USER" || true

# Allow 1-click OTA update & kiosk restart from /control without SSH or password
cat > /etc/sudoers.d/eink-ota <<EOF
$TARGET_USER ALL=(root) NOPASSWD: $APP_DIR/scripts/ota_update.sh, /usr/bin/systemctl restart eink-kiosk.service, /bin/systemctl restart eink-kiosk.service
EOF
chmod 0440 /etc/sudoers.d/eink-ota

echo "[5/7] Tworzenie usługi systemd (autostart serwera przy włączeniu prądu)..."
cat > /etc/systemd/system/eink-dashboard.service <<EOF
[Unit]
Description=E-Ink Dashboard Backend (Flask)
After=network-online.target time-sync.target
Wants=network-online.target

[Service]
Type=simple
User=$TARGET_USER
WorkingDirectory=$APP_DIR
ExecStart=/usr/bin/python3 $APP_DIR/app.py
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1
Environment=EINK_HOST=0.0.0.0
Environment=EINK_PORT=8080

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable eink-dashboard.service
systemctl restart eink-dashboard.service

echo "[6/7] Konfiguracja niezawodnej usługi ekranu HDMI (eink-kiosk.service)..."
# Wyłącz ciężki pulpit (oszczędza ~200 MB RAM na Pi Zero W) i zwolnij tty1
systemctl set-default multi-user.target || true
systemctl disable lightdm 2>/dev/null || true
systemctl disable getty@tty1.service 2>/dev/null || true

# Pozwól Xorg startować z usługi systemd na vt1
mkdir -p /etc/X11
cat > /etc/X11/Xwrapper.config <<'EOF'
allowed_users=anybody
needs_root_rights=yes
EOF

cat > /etc/systemd/system/eink-kiosk.service <<EOF
[Unit]
Description=E-Ink Dashboard X11 Kiosk
After=eink-dashboard.service systemd-user-sessions.service
Wants=eink-dashboard.service
Conflicts=getty@tty1.service

[Service]
Type=simple
User=$TARGET_USER
PAMName=login
TTYPath=/dev/tty1
StandardInput=tty
StandardOutput=append:/tmp/eink-startx.log
StandardError=append:/tmp/eink-startx.log
Environment=HOME=$TARGET_HOME
Environment=USER=$TARGET_USER
ExecStart=/usr/bin/xinit $APP_DIR/scripts/kiosk.sh -- :0 vt1 -keeptty -nocursor
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable eink-kiosk.service

echo "[7/7] Weryfikacja działania serwera..."
sleep 2
if curl -fsS http://127.0.0.1:8080/api/state >/dev/null 2>&1; then
  SERVER_OK="TAK (działa poprawnie!)"
else
  SERVER_OK="Startuje w tle (sprawdź: sudo systemctl status eink-dashboard)"
fi

HOST_NAME="$(hostname)"
IP_ADDR="$(hostname -I | awk '{print $1}')"

echo ""
echo "============================================================"
echo "  GOTOWE! INSTALACJA ZAKOŃCZONA POMYŚLNIE"
echo "============================================================"
echo "  Status serwera:    $SERVER_OK"
echo "  Pilot na telefon:  http://${HOST_NAME}.local:8080/control"
if [ -n "${IP_ADDR:-}" ]; then
echo "  Lub po adresie IP: http://${IP_ADDR}:8080/control"
fi
echo ""
echo "  Uruchom teraz ponownie Raspberry Pi poleceniem:"
echo "      sudo reboot"
echo "  Po restarcie ekran E-Ink uruchomi się sam!"
echo "============================================================"
echo ""
