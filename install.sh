#!/usr/bin/env bash
# ==============================================================================
# E-Ink Dashboard v2.3 — Utwardzony instalator dla Raspberry Pi Zero W (ARMv6)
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

# Resolve TARGET_USER consistently (prefer existing $APP_DIR non-root owner on sync/reinstall)
TARGET_USER=""
if [ "$SYNC_ONLY" -eq 1 ] || [ -d "$APP_DIR" ]; then
  OWNER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || true)"
  if [ -n "$OWNER" ] && [ "$OWNER" != "root" ] && id "$OWNER" >/dev/null 2>&1; then
    TARGET_USER="$OWNER"
  fi
fi
if [ -z "$TARGET_USER" ] && [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != "root" ] && id "${SUDO_USER}" >/dev/null 2>&1; then
  TARGET_USER="${SUDO_USER}"
fi
if [ -z "$TARGET_USER" ]; then
  TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 {print $1; exit}' /etc/passwd || true)"
fi
if [ -z "$TARGET_USER" ] || ! id "$TARGET_USER" >/dev/null 2>&1; then
  TARGET_USER="pi"
fi
TARGET_HOME="$(eval echo "~$TARGET_USER")"

echo ""
echo "============================================================"
echo "  INSTALACJA E-INK DASHBOARD v2.3 (arch=$(uname -m))"
echo "  Użytkownik: $TARGET_USER | Docelowo: $APP_DIR | SYNC=$SYNC_ONLY"
echo "============================================================"
echo ""

echo "[1/7] Strefa czasowa Europe/Warsaw i NTP..."
timedatectl set-timezone Europe/Warsaw 2>/dev/null || true
timedatectl set-ntp true 2>/dev/null || true

echo "[2/7] Pamięć wymiany (swap dyskowy >= 1 GB, kompatybilny z Trixie rpi-swap/zram)..."
DISK_SWAP_MB="$({ swapon --show=TYPE,SIZE --bytes --noheadings 2>/dev/null || true; } | awk '$1=="file" || $1=="partition" {s+=$2} END {print int(s/1048576)}')"
DISK_SWAP_MB="${DISK_SWAP_MB:-0}"
if [ "$DISK_SWAP_MB" -lt 768 ]; then
  if [ -f /etc/dphys-swapfile ]; then
    sed -i 's/^#\?CONF_SWAPSIZE=.*/CONF_SWAPSIZE=1024/' /etc/dphys-swapfile || true
    # Skip restarting dphys-swapfile during live --sync-system to avoid dropping swap under RAM pressure
    if [ "$SYNC_ONLY" -eq 0 ]; then
      dphys-swapfile setup 2>/dev/null || true
      systemctl restart dphys-swapfile 2>/dev/null || true
    fi
  else
    # Trixie / rpi-swap (zram): add disk swapfile at lower priority (pri=10 < zram pri=100)
    if [ ! -f /var/swap-eink ]; then
      echo "Tworzę /var/swap-eink (1024 MB) obok zram..."
      dd if=/dev/zero of=/var/swap-eink bs=1M count=1024 status=none
      chmod 600 /var/swap-eink
      mkswap /var/swap-eink >/dev/null
    else
      chmod 600 /var/swap-eink
    fi
    swapon -p 10 /var/swap-eink 2>/dev/null || true
    if ! grep -q '^/var/swap-eink[[:space:]]' /etc/fstab 2>/dev/null; then
      echo "/var/swap-eink none swap sw,pri=10 0 0" >> /etc/fstab
    fi
  fi
else
  echo "Swap dyskowy OK (${DISK_SWAP_MB} MB)."
fi

echo "[3/7] Weryfikacja i instalacja brakujących pakietów systemowych..."
export DEBIAN_FRONTEND=noninteractive
PKGS=(
  git curl dbus
  python3 python3-flask python3-evdev python3-pil
  avahi-daemon
  xserver-xorg x11-xserver-utils x11-utils xinit openbox
  feh scrot
  fonts-dejavu-core fonts-dejavu fonts-liberation
)

MISSING_PKGS=()
for pkg in "${PKGS[@]}"; do
  if ! dpkg-query -W -f='${Status}\n' "$pkg" 2>/dev/null | grep -q "install ok installed"; then
    MISSING_PKGS+=("$pkg")
  fi
done

NEED_CHROMIUM=0
if [ "$(uname -m)" != "armv6l" ] && ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
  NEED_CHROMIUM=1
fi

if [ "${#MISSING_PKGS[@]}" -eq 0 ] && [ "$NEED_CHROMIUM" -eq 0 ]; then
  echo "Wszystkie wymagane pakiety są już zainstalowane — pomijam apt-get."
else
  echo "Brakujące pakiety: ${MISSING_PKGS[*]:-(chromium)}"
  if curl -fsI --max-time 6 http://deb.debian.org >/dev/null 2>&1 || \
     curl -fsI --max-time 6 https://deb.debian.org >/dev/null 2>&1 || \
     curl -fsI --max-time 6 http://raspbian.raspberrypi.com >/dev/null 2>&1; then
    dpkg --configure -a || true
    apt-get install -f -y -o Acquire::Languages=none || true
    apt-get update -qq -o Acquire::Languages=none
    if [ "${#MISSING_PKGS[@]}" -gt 0 ]; then
      apt-get install -y --no-install-recommends -o Acquire::Languages=none "${MISSING_PKGS[@]}"
    fi
    if [ "$NEED_CHROMIUM" -eq 1 ]; then
      if apt-cache show chromium >/dev/null 2>&1; then
        apt-get install -y --no-install-recommends -o Acquire::Languages=none chromium || true
      elif apt-cache show chromium-browser >/dev/null 2>&1; then
        apt-get install -y --no-install-recommends -o Acquire::Languages=none chromium-browser || true
      fi
    fi
  else
    echo "Brak dostępu do repozytoriów apt — sprawdzam lokalnie zainstalowane pakiety..."
  fi
fi

# Twarda weryfikacja kluczowych binarek i modułów Pythona
for bin in python3 xinit openbox feh scrot; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "BŁĄD KRYTYCZNY: brak wymaganego programu '$bin'!" >&2
    exit 1
  fi
done
python3 -c "import flask, evdev, PIL" 2>/dev/null || {
  echo "BŁĄD KRYTYCZNY: brak modułów Pythona (flask/evdev/PIL)!" >&2
  exit 1
}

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
    TMP_CLONE="/opt/.eink-dashboard.init.$$"
    rm -rf "$TMP_CLONE"
    git clone --depth 1 "$REPO_URL" "$TMP_CLONE"
    chmod 755 "$TMP_CLONE"
    rm -rf "$APP_DIR"
    mv "$TMP_CLONE" "$APP_DIR"
  fi
fi

mkdir -p "$APP_DIR/cache" "$APP_DIR/data"
[ -f "$APP_DIR/data/trudne_karty.json" ] || echo "[]" > "$APP_DIR/data/trudne_karty.json"
chmod 755 "$APP_DIR"
chmod +x "$APP_DIR/scripts/"*.sh "$APP_DIR/install.sh"
chown -R "$TARGET_USER:$TARGET_USER" "$APP_DIR"
git config --global --add safe.directory "$APP_DIR" 2>/dev/null || true
su -s /bin/bash "$TARGET_USER" -c "git config --global --add safe.directory '$APP_DIR'" 2>/dev/null || true

usermod -aG input,video,tty,render "$TARGET_USER" 2>/dev/null || usermod -aG input,video,tty "$TARGET_USER" || true

# Atomowy zapis reguły sudoers (mktemp -> visudo -cf -> mv)
TMP_SUDOERS="$(mktemp /tmp/eink-ota.sudoers.XXXXXX)"
cat > "$TMP_SUDOERS" <<EOF
$TARGET_USER ALL=(root) NOPASSWD: $APP_DIR/scripts/ota_update.sh, $APP_DIR/scripts/sys_ctl.sh
EOF
chmod 0440 "$TMP_SUDOERS"
visudo -cf "$TMP_SUDOERS" >/dev/null
mv -f "$TMP_SUDOERS" /etc/sudoers.d/eink-ota

echo "[5/7] Konfiguracja usług backendu, boot-OTA i watchdogów..."
cat > /etc/systemd/system/eink-dashboard.service <<EOF
[Unit]
Description=E-Ink Dashboard Backend (Flask)
After=local-fs.target network.target
StartLimitIntervalSec=0

[Service]
Type=simple
User=$TARGET_USER
WorkingDirectory=$APP_DIR
ExecStart=/usr/bin/python3 $APP_DIR/app.py
Restart=always
RestartSec=3
TimeoutStopSec=10
OOMScoreAdjust=-500
Environment=PYTHONUNBUFFERED=1
Environment=EINK_HOST=0.0.0.0
Environment=EINK_PORT=8080

[Install]
WantedBy=multi-user.target
EOF

# Opcjonalna auto-aktualizacja przy starcie (nie koliduje z eink-firstboot.service)
cat > /etc/systemd/system/eink-ota-boot.service <<EOF
[Unit]
Description=E-Ink Dashboard Boot OTA Check
After=network-online.target
Wants=network-online.target
ConditionPathExists=$APP_DIR/data/auto_update_on_boot
ConditionPathExists=!/etc/systemd/system/eink-firstboot.service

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

# HTTP Healthcheck Watchdog dla zawieszonego Flaska (co 60s, restart po 3 kolejnych porażkach)
cat > /usr/local/sbin/eink-watchdog.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
FAIL_FILE="/run/eink-watchdog.fail"
if curl -fsS --max-time 5 http://127.0.0.1:8080/api/state >/dev/null 2>&1; then
  rm -f "$FAIL_FILE"
  exit 0
fi
COUNT=0
if [ -f "$FAIL_FILE" ]; then
  COUNT="$(cat "$FAIL_FILE" 2>/dev/null || echo 0)"
fi
COUNT=$((COUNT + 1))
echo "$COUNT" > "$FAIL_FILE"
echo "eink-watchdog: /api/state failed (${COUNT}/3)"
if [ "$COUNT" -ge 3 ]; then
  rm -f "$FAIL_FILE"
  echo "eink-watchdog: restarting eink-dashboard.service"
  systemctl restart eink-dashboard.service || true
fi
EOF
chmod 755 /usr/local/sbin/eink-watchdog.sh

cat > /etc/systemd/system/eink-watchdog.service <<'EOF'
[Unit]
Description=E-Ink Dashboard HTTP Healthcheck Watchdog

[Service]
Type=oneshot
User=root
ExecStart=/usr/local/sbin/eink-watchdog.sh
EOF

cat > /etc/systemd/system/eink-watchdog.timer <<'EOF'
[Unit]
Description=Run E-Ink Dashboard HTTP Watchdog every 60s

[Timer]
OnBootSec=90s
OnUnitActiveSec=60s
AccuracySec=5s
Unit=eink-watchdog.service

[Install]
WantedBy=timers.target
EOF

# Sprzętowy watchdog BCM2835 na wypadek zawieszenia kernela / OOM
mkdir -p /etc/systemd/system.conf.d
cat > /etc/systemd/system.conf.d/99-eink-watchdog.conf <<'EOF'
[Manager]
RuntimeWatchdogSec=30s
EOF

echo "[6/7] Konfiguracja KMS/X11, HDMI hotplug i usługi ekranu (eink-kiosk.service)..."
# Modyfikuj wyłącznie aktywny cmdline.txt (Bookworm/Trixie: /boot/firmware/cmdline.txt)
if [ -f /boot/firmware/cmdline.txt ]; then
  CMDLINE="/boot/firmware/cmdline.txt"
elif [ -f /boot/cmdline.txt ]; then
  CMDLINE="/boot/cmdline.txt"
else
  CMDLINE=""
fi
if [ -n "$CMDLINE" ]; then
  sed -i 's/video=HDMI-A-1:1920x1080M@60D/video=HDMI-A-1:D/g' "$CMDLINE" || true
  if ! grep -q "video=HDMI-A-1:" "$CMDLINE"; then
    sed -i '1s/[[:space:]]*$/ video=HDMI-A-1:D/' "$CMDLINE" || true
  fi
fi

# Wyłączenie Glamor (priorytet 99 nadpisuje konfiguracje dystrybucyjne) i wygaszacza Xorg
mkdir -p /etc/X11/xorg.conf.d
rm -f /etc/X11/xorg.conf.d/10-eink-kms.conf
cat > /etc/X11/xorg.conf.d/99-eink-kms.conf <<'EOF'
Section "Device"
  Identifier "VC4"
  Driver "modesetting"
  Option "AccelMethod" "none"
EndSection

Section "ServerFlags"
  Option "BlankTime" "0"
  Option "StandbyTime" "0"
  Option "SuspendTime" "0"
  Option "OffTime" "0"
EndSection
EOF

# Debounced reguła udev dla podłączenia monitora HDMI po starcie Pi (nigdy nie zapętla startu Xorg)
cat > /usr/local/sbin/eink-hdmi-hotplug.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
STAMP_START="/run/eink-kiosk/kiosk-started-at"
STAMP_HOTPLUG="/run/eink-kiosk/last-hotplug-at"
NOW="$(date +%s)"
if [ -f "$STAMP_START" ]; then
  STARTED="$(cat "$STAMP_START" 2>/dev/null || echo 0)"
  if [ $((NOW - STARTED)) -lt 25 ]; then
    exit 0
  fi
fi
if [ -f "$STAMP_HOTPLUG" ]; then
  PREV="$(cat "$STAMP_HOTPLUG" 2>/dev/null || echo 0)"
  if [ $((NOW - PREV)) -lt 20 ]; then
    exit 0
  fi
fi
mkdir -p /run/eink-kiosk
echo "$NOW" > "$STAMP_HOTPLUG"
systemctl restart --no-block eink-kiosk.service || true
EOF
chmod 755 /usr/local/sbin/eink-hdmi-hotplug.sh

cat > /etc/udev/rules.d/99-eink-hdmi.rules <<'EOF'
SUBSYSTEM=="drm", ACTION=="change", ENV{HOTPLUG}=="1", RUN+="/usr/local/sbin/eink-hdmi-hotplug.sh"
EOF
udevadm control --reload-rules 2>/dev/null || true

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
RuntimeDirectoryPreserve=yes
Environment=HOME=/root
Environment=DISPLAY=:0
Environment=XDG_RUNTIME_DIR=/run/eink-kiosk
TimeoutStopSec=10
ExecStartPre=-/usr/bin/chvt 1
ExecStartPre=-/bin/rm -f /root/.Xauthority /run/eink-kiosk/Xauthority
ExecStartPre=/bin/sh -c 'for i in \$(seq 1 30); do ls /dev/dri/card* >/dev/null 2>&1 && exit 0; sleep 0.5; done; echo "ERROR: /dev/dri/card* not found after 15s" >&2; exit 1'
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
systemctl enable eink-watchdog.timer
if [ "${EINK_FROM_SD:-0}" = "1" ]; then
  echo "Tryb first-boot z SD: usługi włączone — uruchomienie nastąpi po restarcie Pi."
elif [ "$SYNC_ONLY" -eq 0 ]; then
  systemctl start --no-block eink-watchdog.timer || true
  systemctl restart --no-block eink-dashboard.service || true
else
  systemctl start --no-block eink-watchdog.timer || true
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
IP_ADDR="$({ hostname -I 2>/dev/null || true; } | awk '{print $1}')"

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
