#!/usr/bin/env bash
# ==============================================================================
# E-Ink Dashboard v2.0 — Utwardzony instalator dla Raspberry Pi Zero W (ARMv6)
# i wszystkich pozostałych modeli Raspberry Pi (OS Lite oraz Desktop, Bookworm/Trixie).
#
# Tryby:
#   sudo bash install.sh               -> pełna instalacja
#   sudo bash install.sh --sync-system -> odświeżenie pakietów i usług (wywoływane z OTA)
# ==============================================================================
set -euo pipefail

REPO_URL="${EINK_REPO_URL:-https://github.com/Kicak09/eink-dashboard.git}"
APP_DIR="/opt/eink-dashboard"
SYNC_ONLY=0
if [ "${1:-}" = "--sync-system" ]; then
  SYNC_ONLY=1
fi

export HOME="/root"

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
if ! id "$TARGET_USER" >/dev/null 2>&1 || [ "$TARGET_USER" = "root" ]; then
  TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 {print $1; exit}' /etc/passwd)"
fi
TARGET_HOME="$(eval echo "~$TARGET_USER")"

echo ""
echo "============================================================"
echo "  INSTALACJA E-INK DASHBOARD v2.0 (arch=$(uname -m))"
echo "  Użytkownik: $TARGET_USER | Docelowo: $APP_DIR"
echo "============================================================"
echo ""

echo "[1/7] Strefa czasowa Europe/Warsaw i NTP..."
timedatectl set-timezone Europe/Warsaw 2>/dev/null || true
timedatectl set-ntp true 2>/dev/null || true

echo "[2/7] Pamięć wymiany (swap 1 GB dla Pi Zero W 512 MB)..."
if [ -f /etc/dphys-swapfile ]; then
  sed -i 's/^CONF_SWAPSIZE=.*/CONF_SWAPSIZE=1024/' /etc/dphys-swapfile || true
  systemctl restart dphys-swapfile 2>/dev/null || true
fi

echo "[3/7] Instalacja wymaganych pakietów systemowych..."
export DEBIAN_FRONTEND=noninteractive
PKGS=(
  git curl dbus
  python3 python3-flask python3-evdev
  avahi-daemon
  xserver-xorg x11-xserver-utils x11-utils xinit openbox
  surf scrot
  fonts-dejavu fonts-liberation
)
if curl -fsI --max-time 6 https://deb.debian.org >/dev/null 2>&1 || curl -fsI --max-time 6 https://raspbian.raspberrypi.com >/dev/null 2>&1; then
  apt-get update -qq || true
  apt-get install -y --no-install-recommends "${PKGS[@]}"
  if [ "$(uname -m)" != "armv6l" ]; then
    if apt-cache show chromium >/dev/null 2>&1; then
      apt-get install -y --no-install-recommends chromium || true
    elif apt-cache show chromium-browser >/dev/null 2>&1; then
      apt-get install -y --no-install-recommends chromium-browser || true
    fi
  fi
else
  echo "Brak dostępu do repozytoriów apt — sprawdzam lokalnie zainstalowane pakiety..."
fi

# Twarda weryfikacja kluczowych binarek (nigdy nie ukrywaj brakującego X11/surf!)
for bin in python3 xinit openbox surf; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "BŁĄD KRYTYCZNY: brak wymaganego programu '$bin'!" >&2
    exit 1
  fi
done

echo "[4/7] Synchronizacja plików aplikacji i uprawnień OTA..."
if [ "$SYNC_ONLY" -eq 0 ]; then
  SCRIPT_DIR=""
  if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  fi

  if [ "${EINK_FROM_SD:-0}" = "1" ]; then
    echo "Tryb instalacji z karty SD — używam świeżych plików z $APP_DIR."
  elif [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/app.py" ] && [ "$SCRIPT_DIR" != "$APP_DIR" ]; then
    mkdir -p "$APP_DIR"
    cp -r "$SCRIPT_DIR"/* "$APP_DIR/"
  elif [ -d "$APP_DIR/.git" ]; then
    if git -c safe.directory="$APP_DIR" -C "$APP_DIR" fetch origin main; then
      git -c safe.directory="$APP_DIR" -C "$APP_DIR" reset --hard origin/main
    else
      echo "Pominięto git pull (brak sieci) — zachowuję lokalne pliki."
    fi
  else
    rm -rf "$APP_DIR"
    git clone --depth 1 "$REPO_URL" "$APP_DIR"
  fi
fi

mkdir -p "$APP_DIR/cache" "$APP_DIR/data"
[ -f "$APP_DIR/data/trudne_karty.json" ] || echo "[]" > "$APP_DIR/data/trudne_karty.json"
chmod +x "$APP_DIR/scripts/"*.sh "$APP_DIR/install.sh"
chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR"
git config --global --add safe.directory "$APP_DIR" 2>/dev/null || true
su -s /bin/bash "$TARGET_USER" -c "git config --global --add safe.directory '$APP_DIR'" 2>/dev/null || true

usermod -aG input,video,tty,render "$TARGET_USER" 2>/dev/null || usermod -aG input,video,tty "$TARGET_USER" || true

# Bezpieczna bramka sudoers dla 1-klik aktualizacji OTA, restartu ekranu, rebootu i podglądu HDMI
cat > /etc/sudoers.d/eink-ota <<EOF
$TARGET_USER ALL=(root) NOPASSWD: $APP_DIR/scripts/ota_update.sh, $APP_DIR/scripts/ota_update.sh *, $APP_DIR/scripts/sys_ctl.sh *
EOF
chmod 0440 /etc/sudoers.d/eink-ota
visudo -cf /etc/sudoers.d/eink-ota >/dev/null

echo "[5/7] Konfiguracja usługi backendu (eink-dashboard.service) i boot-OTA..."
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

# Opcjonalna auto-aktualizacja przy starcie (działa tylko gdy włączona w /control)
cat > /etc/systemd/system/eink-ota-boot.service <<EOF
[Unit]
Description=E-Ink Dashboard Boot OTA Check
After=network-online.target
Wants=network-online.target
ConditionPathExists=$APP_DIR/data/auto_update_on_boot

[Service]
Type=oneshot
User=root
ExecStart=$APP_DIR/scripts/ota_update.sh --boot
EOF

cat > /etc/systemd/system/eink-ota-boot.timer <<EOF
[Unit]
Description=Run E-Ink Boot OTA Check 45s after boot

[Timer]
OnBootSec=45s
Unit=eink-ota-boot.service

[Install]
WantedBy=timers.target
EOF

echo "[6/7] Konfiguracja KMS/X11 i niezawodnej usługi ekranu (eink-kiosk.service)..."
# Wymuszenie sygnału HDMI pod kernel KMS (vc4-kms-v3d w Trixie/Bookworm)
for CMDLINE in /boot/firmware/cmdline.txt /boot/cmdline.txt; do
  if [ -f "$CMDLINE" ] && ! grep -q "video=HDMI-A-1:" "$CMDLINE"; then
    sed -i 's|$| video=HDMI-A-1:D|' "$CMDLINE" || true
  fi
done

# Konfiguracja Xorg pod Raspberry Pi Zero W (vc4 to platform DRM, nie PCI — wymaga OutputClass + PrimaryGPU)
mkdir -p /etc/X11/xorg.conf.d
cat > /etc/X11/xorg.conf.d/10-eink-kms.conf <<'EOF'
Section "OutputClass"
  Identifier "vc4"
  MatchDriver "vc4"
  Driver "modesetting"
  Option "PrimaryGPU" "true"
  Option "AccelMethod" "none"
EndSection

Section "ServerFlags"
  Option "BlankTime" "0"
  Option "StandbyTime" "0"
  Option "SuspendTime" "0"
  Option "OffTime" "0"
EndSection
EOF

# Sprzątanie po starych instalacjach (getty autologin / .bash_profile) i maskowanie tty1/lightdm
rm -f /etc/systemd/system/getty@tty1.service.d/autologin.conf
if [ -f "$TARGET_HOME/.bash_profile" ] && grep -q "eink-dashboard/scripts/kiosk.sh" "$TARGET_HOME/.bash_profile"; then
  sed -i '/eink-dashboard\/scripts\/kiosk\.sh/,+2d; /Auto-start E-Ink Kiosk/d' "$TARGET_HOME/.bash_profile" || true
fi

systemctl set-default multi-user.target || true
systemctl disable --now lightdm 2>/dev/null || true
systemctl mask lightdm 2>/dev/null || true
systemctl disable --now getty@tty1.service 2>/dev/null || true
systemctl mask getty@tty1.service 2>/dev/null || true
systemctl mask autologin@tty1.service 2>/dev/null || true

cat > /etc/systemd/system/eink-kiosk.service <<EOF
[Unit]
Description=E-Ink Dashboard X11 Kiosk
After=eink-dashboard.service systemd-user-sessions.service plymouth-quit.service
Wants=eink-dashboard.service
Conflicts=getty@tty1.service
StartLimitIntervalSec=0

[Service]
Type=simple
User=root
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=yes
StandardInput=tty
StandardOutput=journal
StandardError=journal
RuntimeDirectory=eink-kiosk
RuntimeDirectoryMode=0755
Environment=HOME=/root
Environment=XDG_RUNTIME_DIR=/run/eink-kiosk
ExecStartPre=-/usr/bin/chvt 1
ExecStartPre=/bin/sh -c 'for i in \$(seq 1 30); do [ -e /dev/dri/card0 ] && exit 0; sleep 0.5; done'
ExecStart=/usr/bin/xinit $APP_DIR/scripts/kiosk.sh -- :0 vt1 -keeptty -nocursor
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable eink-dashboard.service
systemctl enable eink-kiosk.service
systemctl enable eink-ota-boot.timer
if [ "$SYNC_ONLY" -eq 0 ]; then
  systemctl restart eink-dashboard.service
fi

echo "[7/7] Weryfikacja końcowa..."
sleep 2
VER="$(cat "$APP_DIR/VERSION" 2>/dev/null || echo unknown)"
DASH_EN="$(systemctl is-enabled eink-dashboard.service 2>/dev/null || echo err)"
KIOSK_EN="$(systemctl is-enabled eink-kiosk.service 2>/dev/null || echo err)"
if curl -fsS http://127.0.0.1:8080/api/state >/dev/null 2>&1; then
  SERVER_OK="TAK (działa poprawnie!)"
else
  SERVER_OK="Startuje w tle"
fi

HOST_NAME="$(hostname)"
IP_ADDR="$(hostname -I | awk '{print $1}')"

echo ""
echo "============================================================"
echo "  GOTOWE! INSTALACJA ZAKOŃCZONA POMYŚLNIE (v$VER)"
echo "============================================================"
echo "  Status serwera:    $SERVER_OK"
echo "  Usługi systemd:    dashboard=$DASH_EN | kiosk=$KIOSK_EN"
echo "  Pilot na telefon:  http://${HOST_NAME}.local:8080/control"
if [ -n "${IP_ADDR:-}" ]; then
echo "  Lub po adresie IP: http://${IP_ADDR}:8080/control"
fi
echo "============================================================"
echo ""
