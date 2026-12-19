# ==============================================================================
# Automatyczny skrypt Windows: przygotowuje kartę SD (bootfs) po Raspberry Pi
# Imager tak, aby Raspberry Pi samo wszystko zainstalowało bez użycia SSH.
# ==============================================================================
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  E-INK DASHBOARD — PRZYGOTOWANIE KARTY SD (ZERO SSH)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BundleDir = Split-Path -Parent $ScriptDir
if (-not (Test-Path (Join-Path $BundleDir "app.py"))) {
    Write-Host "BŁĄD: Nie znaleziono plików aplikacji (app.py). Upewnij się, że rozpakowałeś cały plik ZIP!" -ForegroundColor Red
    Read-Host "Naciśnij Enter, aby zamknąć"
    exit 1
}

# Find Raspberry Pi bootfs partition automatically (contains config.txt and cmdline.txt)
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
    Write-Host "Nie wykryłem automatycznie karty SD z wgranym Raspberry Pi OS!" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Sprawdź, czy:"
    Write-Host "  1. Wgrałeś już Raspberry Pi OS w Raspberry Pi Imager."
    Write-Host "  2. Jeśli po wgraniu karta zniknęła z Windowsa — wyjmij ją na 2 sekundy i włóż z powrotem."
    Write-Host "     (Jeśli Windows zapyta o formatowanie — kliknij ANULUJ!)"
    Write-Host ""
    $manual = Read-Host "Albo wpisz ręcznie literę dysku bootfs (np. D) i naciśnij Enter (puste = wyjście)"
    if ([string]::IsNullOrWhiteSpace($manual)) { exit 1 }
    $letter = $manual.Trim().TrimEnd(':','\') + ":\"
    if (-not (Test-Path (Join-Path $letter "config.txt"))) {
        Write-Host "BŁĄD: Na dysku $letter nie ma pliku config.txt (to nie jest partycja bootfs)." -ForegroundColor Red
        Read-Host "Naciśnij Enter, aby zamknąć"
        exit 1
    }
    $BootRoot = $letter
} else {
    $Selected = $Candidates[0]
    $BootRoot = $Selected.RootDirectory.FullName
    Write-Host "Znaleziono kartę SD Raspberry Pi: $BootRoot ($($Selected.VolumeLabel))" -ForegroundColor Green
    $confirm = Read-Host "Czy wgrać autoinstalator E-Ink Dashboard na dysk $BootRoot? [T/n]"
    if ($confirm -match '^[nN]') {
        Write-Host "Anulowano."
        exit 0
    }
}

Write-Host ""
Write-Host "[1/3] Kopiuję aplikację i 39 fiszek na kartę SD ($BootRoot\eink-dashboard)..."
$TargetApp = Join-Path $BootRoot "eink-dashboard"
if (Test-Path $TargetApp) { Remove-Item -Recurse -Force $TargetApp }
New-Item -ItemType Directory -Path $TargetApp | Out-Null

$ItemsToCopy = @("app.py", "liturgy.py", "scheduler.py", "usb_button.py", "install.sh", "requirements.txt", "data", "templates", "static", "scripts", "hardware")
foreach ($item in $ItemsToCopy) {
    $src = Join-Path $BundleDir $item
    if (Test-Path $src) {
        Copy-Item -Recurse -Force $src (Join-Path $TargetApp $item)
    }
}

Write-Host "[2/3] Kopiuję skrypt pierwszego uruchomienia..."
$HookSrc = Join-Path $BundleDir "scripts\eink-firstboot-hook.sh"
$HookDst = Join-Path $BootRoot "eink-firstboot-hook.sh"
Copy-Item -Force $HookSrc $HookDst

Write-Host "[3/3] Podpinam autoinstalację do pierwszego startu Raspberry Pi..."
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$FirstrunPath = Join-Path $BootRoot "firstrun.sh"
$UserDataPath = Join-Path $BootRoot "user-data"
$CmdlinePath  = Join-Path $BootRoot "cmdline.txt"

$HookCall = 'bash /boot/firmware/eink-firstboot-hook.sh 2>/dev/null || bash /boot/eink-firstboot-hook.sh 2>/dev/null || true'

if (Test-Path $UserDataPath) {
    # Raspberry Pi OS Trixie / cloud-init
    $content = [System.IO.File]::ReadAllText($UserDataPath, $Utf8NoBom)
    if ($content -notmatch "eink-firstboot-hook\.sh") {
        if ($content -match "(?m)^runcmd:\s*$") {
            $content = $content -replace "(?m)^runcmd:\s*$", "runcmd:`n  - $HookCall"
        } else {
            $content = $content.TrimEnd() + "`n`nruncmd:`n  - $HookCall`n"
        }
        $content = $content -replace "`r`n", "`n"
        [System.IO.File]::WriteAllText($UserDataPath, $content, $Utf8NoBom)
    }
    Write-Host "  -> Podpięto pod cloud-init (user-data)." -ForegroundColor Green
} elseif (Test-Path $FirstrunPath) {
    # Raspberry Pi OS Bookworm / Bullseye with Imager customization
    $content = [System.IO.File]::ReadAllText($FirstrunPath, $Utf8NoBom)
    if ($content -notmatch "eink-firstboot-hook\.sh") {
        if ($content -match "(?m)^rm -f /boot") {
            $content = $content -replace "(?m)^(rm -f /boot)", "$HookCall`n`$1"
        } elseif ($content -match "(?m)^exit 0") {
            $content = $content -replace "(?m)^(exit 0)", "$HookCall`n`$1"
        } else {
            $content = $content.TrimEnd() + "`n$HookCall`n"
        }
        $content = $content -replace "`r`n", "`n"
        [System.IO.File]::WriteAllText($FirstrunPath, $content, $Utf8NoBom)
    }
    Write-Host "  -> Podpięto pod firstrun.sh (bez ruszania Twojego Wi-Fi i hasła!)." -ForegroundColor Green
} else {
    # Fallback: create firstrun.sh and hook cmdline.txt
    $newFirstrun = "#!/bin/bash`nset +e`n$HookCall`nrm -f /boot/firstrun.sh /boot/firmware/firstrun.sh`nexit 0`n"
    [System.IO.File]::WriteAllText($FirstrunPath, $newFirstrun, $Utf8NoBom)
    $cmd = ([System.IO.File]::ReadAllText($CmdlinePath, $Utf8NoBom)).Trim()
    if ($cmd -notmatch "firstrun\.sh") {
        $cmd = "$cmd systemd.run=/boot/firstrun.sh systemd.run_success_action=reboot systemd.unit=kernel-command-line.target"
        [System.IO.File]::WriteAllText($CmdlinePath, "$cmd`n", $Utf8NoBom)
    }
    Write-Host "  -> Utworzono firstrun.sh i podpięto do cmdline.txt." -ForegroundColor Green
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  GOTOWE! MOŻESZ WYJĄĆ KARTĘ SD!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  1. Bezpiecznie wysuń kartę SD i włóż ją do Raspberry Pi Zero W."
Write-Host "  2. Podłącz monitor E-Ink (mini-HDMI) oraz zasilacz (PWR)."
Write-Host "  3. Poczekaj ok. 10-15 minut (Pi samo zainstaluje wszystko i 2x się zrestartuje)."
Write-Host "  4. Ekran E-Ink sam pokaże fiszki, a pilot na telefonie zadziała pod:"
Write-Host "        http://fiszki.local:8080/control" -ForegroundColor Yellow
Write-Host ""
Read-Host "Naciśnij Enter, aby zamknąć"
