# E-Ink Dashboard v2.3 - Windows SD card (bootfs) auto-installer helper
# Pure 7-bit ASCII so Windows PowerShell 5.1 never fails on UTF-8 BOM/encoding.
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BundleDir = Split-Path -Parent $ScriptDir
$VersionFile = Join-Path $BundleDir "VERSION"
$BundleVersion = if (Test-Path $VersionFile) { (Get-Content $VersionFile -Raw).Trim() } else { "unknown" }

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  E-INK DASHBOARD v$BundleVersion" -ForegroundColor Cyan
Write-Host "  PRZYGOTOWANIE KARTY SD (ZERO SSH + OTA + KMS HDMI)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

if (-not (Test-Path (Join-Path $BundleDir "app.py"))) {
    Write-Host "BLAD: Nie znaleziono pliku app.py. Rozpakuj caly plik ZIP przed uruchomieniem!" -ForegroundColor Red
    exit 1
}

# Auto-detect Raspberry Pi bootfs partition (contains config.txt and cmdline.txt)
$Candidates = @()
foreach ($drive in [System.IO.DriveInfo]::GetDrives()) {
    if ($drive.IsReady -and ($drive.DriveType -eq "Removable" -or $drive.DriveType -eq "Fixed")) {
        $root = $drive.RootDirectory.FullName
        if ($root -ne "C:\") {
            if ((Test-Path (Join-Path $root "config.txt")) -and (Test-Path (Join-Path $root "cmdline.txt"))) {
                $Candidates += $drive
            }
        }
    }
}

if ($Candidates.Count -eq 0) {
    Write-Host "Nie wykryto automatycznie karty SD (bootfs)!" -ForegroundColor Yellow
    Write-Host "Wskazowka: Po wgraniu systemu Raspberry Pi Imager automatycznie wysuwa karte - wyjmij ja i wloz ponownie." -ForegroundColor Yellow
    $manual = Read-Host "Wpisz litere dysku bootfs (np. D) i nacisnij Enter"
    if ([string]::IsNullOrWhiteSpace($manual)) { exit 1 }
    $letter = $manual.Trim().TrimEnd(':','\') + ":\"
    if (-not (Test-Path (Join-Path $letter "config.txt")) -or -not (Test-Path (Join-Path $letter "cmdline.txt"))) {
        Write-Host "BLAD: Na dysku $letter brakuje pliku config.txt lub cmdline.txt." -ForegroundColor Red
        exit 1
    }
    $BootRoot = $letter
} elseif ($Candidates.Count -eq 1) {
    $Selected = $Candidates[0]
    $BootRoot = $Selected.RootDirectory.FullName
    Write-Host "Znaleziono karte SD Raspberry Pi: $BootRoot ($($Selected.VolumeLabel))" -ForegroundColor Green
    $confirm = Read-Host "Wgrac E-Ink Dashboard v$BundleVersion na dysk $BootRoot? [T/n]"
    if ($confirm -match '^[nN]') {
        Write-Host "Anulowano."
        exit 0
    }
} else {
    Write-Host "Wykryto kilka partycji bootfs:" -ForegroundColor Yellow
    for ($i = 0; $i -lt $Candidates.Count; $i++) {
        $c = $Candidates[$i]
        Write-Host ("  [{0}] {1} ({2})" -f ($i + 1), $c.RootDirectory.FullName, $c.VolumeLabel)
    }
    $choice = Read-Host "Wybierz numer partycji (1-$($Candidates.Count))"
    $idx = 0
    if (-not [int]::TryParse($choice, [ref]$idx) -or $idx -lt 1 -or $idx -gt $Candidates.Count) {
        Write-Host "BLAD: Nieprawidlowy wybor." -ForegroundColor Red
        exit 1
    }
    $BootRoot = $Candidates[$idx - 1].RootDirectory.FullName
}

# Note: Bookworm/Trixie mounts bootfs at /boot/firmware; Bullseye used /boot
if (Test-Path (Join-Path $BootRoot "issue.txt")) {
    $issueTxt = Get-Content (Join-Path $BootRoot "issue.txt") -Raw -ErrorAction SilentlyContinue
    if ($issueTxt -match '202[0-2]-|bullseye') {
        Write-Host "UWAGA: Wykryto starszy obraz systemu (prawdopodobnie Bullseye). Skrypt wymaga Raspberry Pi OS Bookworm lub Trixie (/boot/firmware)!" -ForegroundColor Yellow
    }
}

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Convert-FileToLf {
    param([string]$FilePath)
    if (Test-Path $FilePath) {
        $txt = [System.IO.File]::ReadAllText($FilePath, $Utf8NoBom)
        $txt = $txt -replace "`r`n", "`n"
        $txt = $txt -replace "`r", "`n"
        [System.IO.File]::WriteAllText($FilePath, $txt, $Utf8NoBom)
    }
}

Write-Host ""
Write-Host "[1/4] Kopiuje aplikacje v$BundleVersion i fiszki na karte SD ($BootRoot\eink-dashboard)..."
$TargetApp = Join-Path $BootRoot "eink-dashboard"
if (Test-Path $TargetApp) { Remove-Item -Recurse -Force $TargetApp }
New-Item -ItemType Directory -Path $TargetApp | Out-Null

$ItemsToCopy = @("VERSION", "app.py", "eink_renderer.py", "liturgy.py", "scheduler.py", "usb_button.py", "install.sh", "requirements.txt", "data", "templates", "static", "scripts", "hardware")
foreach ($item in $ItemsToCopy) {
    $src = Join-Path $BundleDir $item
    if (Test-Path $src) {
        Copy-Item -Recurse -Force $src (Join-Path $TargetApp $item)
    }
}

# Enforce Unix LF line endings on all copied shell scripts (prevents bash\r failure on Pi)
Convert-FileToLf (Join-Path $TargetApp "install.sh")
Get-ChildItem -Path (Join-Path $TargetApp "scripts") -Filter "*.sh" -ErrorAction SilentlyContinue | ForEach-Object {
    Convert-FileToLf $_.FullName
}

Write-Host "[2/4] Czyszcze stare logi / btautopair i kopiuje skrypt startowy..."
foreach ($stale in @("btautopair", "eink-install.log", "eink-hook.log")) {
    $p = Join-Path $BootRoot $stale
    if (Test-Path $p) { Remove-Item -Force $p }
}

$HookSrc = Join-Path $BundleDir "scripts\eink-firstboot-hook.sh"
$HookDst = Join-Path $BootRoot "eink-firstboot-hook.sh"
Copy-Item -Force $HookSrc $HookDst
Convert-FileToLf $HookDst

Write-Host "[3/4] Wymuszam sygnal HDMI dla monitora E-Ink (config.txt [all] + KMS cmdline.txt)..."
$ConfigPath = Join-Path $BootRoot "config.txt"
$cfg = [System.IO.File]::ReadAllText($ConfigPath, $Utf8NoBom)
if ($cfg -notmatch "(?m)^hdmi_force_hotplug=1\s*$") {
    $cfg = $cfg.TrimEnd() + "`n`n[all]`n# E-Ink monitor HDMI hotplug`nhdmi_force_hotplug=1`n"
    $cfg = $cfg -replace "`r`n", "`n"
    [System.IO.File]::WriteAllText($ConfigPath, $cfg, $Utf8NoBom)
}

Write-Host "[4/4] Podpinam czysta autoinstalacje w cmdline.txt (video=HDMI-A-1:D + hook)..."
$CmdlinePath = Join-Path $BootRoot "cmdline.txt"
$cmd = [System.IO.File]::ReadAllText($CmdlinePath, $Utf8NoBom)
# Collapse any accidental newlines/CRLF into a single kernel command line
$cmd = ($cmd -replace '[\r\n]+', ' ') -replace '\s+', ' '
$cmd = $cmd.Trim()

# If Raspberry Pi Imager left firstrun.sh on bootfs, eink-firstboot-hook.sh will invoke it automatically.
if (Test-Path (Join-Path $BootRoot "firstrun.sh")) {
    Write-Host "Wykryto firstrun.sh z Raspberry Pi Imager - zostanie uruchomiony automatycznie przed instalacja." -ForegroundColor Cyan
}

# Remove prior systemd.run / firstboot entries cleanly (including at start of line)
$cmd = $cmd -replace '(?:^|\s+)systemd\.run=\S+', ''
$cmd = $cmd -replace '(?:^|\s+)systemd\.run_success_action=\S+', ''

$cmd = $cmd -replace '(?:^|\s+)systemd\.run_failure_action=\S+', ''
$cmd = $cmd -replace '(?:^|\s+)systemd\.unit=kernel-command-line\.target', ''
$cmd = ($cmd -replace '\s+', ' ').Trim()

if ($cmd -notmatch 'video=HDMI-A-1:') {
    $cmd = "$cmd video=HDMI-A-1:D"
}
$cmd = "$cmd systemd.run=/boot/firmware/eink-firstboot-hook.sh systemd.run_success_action=reboot systemd.run_failure_action=reboot systemd.unit=kernel-command-line.target"
[System.IO.File]::WriteAllText($CmdlinePath, "$cmd`n", $Utf8NoBom)

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  GOTOWE! WGRANO WERSJE v$BundleVersion!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  1. Bezpiecznie wysun karte SD i wloz ja do Raspberry Pi Zero W."
Write-Host "  2. Najpierw WLACZ monitor E-Ink, potem podlacz zasilacz (PWR)."
Write-Host "  3. Poczekaj ok. 3-4 minuty (Pi samo sie skonfiguruje i zrestartuje)."
Write-Host "  4. Pilot w przegladarce (uzyj nazwy hosta z Imager lub IP Pi z routera):"
Write-Host "        http://raspberrypi.local:8080/control" -ForegroundColor Yellow
Write-Host ""
