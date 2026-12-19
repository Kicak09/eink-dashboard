# ==============================================================================
# Automatyczny skrypt Windows: przygotowuje kartę SD (bootfs) po Raspberry Pi
# Imager tak, aby Raspberry Pi samo wszystko zainstalowało bez użycia SSH
# i bez kreatora Bluetooth (działa także na już raz uruchomionej karcie!).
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
    $manual = Read-Host "Wpisz ręcznie literę dysku bootfs (np. D) i naciśnij Enter (puste = wyjście)"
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
Write-Host "[1/4] Kopiuję aplikację i 39 fiszek na kartę SD ($BootRoot\eink-dashboard)..."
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

Write-Host "[2/4] Usuwam ekran parowania Bluetooth (btautopair) i kopiuję skrypt startowy..."
$BtFile = Join-Path $BootRoot "btautopair"
if (Test-Path $BtFile) {
    Remove-Item -Force $BtFile
    Write-Host "  -> Usunięto btautopair (koniec z komunikatem o myszce Bluetooth!)." -ForegroundColor Green
}

$HookSrc = Join-Path $BundleDir "scripts\eink-firstboot-hook.sh"
$HookDst = Join-Path $BootRoot "eink-firstboot-hook.sh"
Copy-Item -Force $HookSrc $HookDst

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

Write-Host "[3/4] Wymuszam sygnał HDMI dla monitora E-Ink w config.txt..."
$ConfigPath = Join-Path $BootRoot "config.txt"
$cfg = [System.IO.File]::ReadAllText($ConfigPath, $Utf8NoBom)
if ($cfg -notmatch "(?m)^hdmi_force_hotplug=1") {
    $cfg = $cfg.TrimEnd() + "`n`n# E-Ink monitor HDMI hotplug`nhdmi_force_hotplug=1`n"
    $cfg = $cfg -replace "`r`n", "`n"
    [System.IO.File]::WriteAllText($ConfigPath, $cfg, $Utf8NoBom)
}

Write-Host "[4/4] Podpinam jednorazową autoinstalację w cmdline.txt..."
$CmdlinePath = Join-Path $BootRoot "cmdline.txt"
$cmd = ([System.IO.File]::ReadAllText($CmdlinePath, $Utf8NoBom)).Trim()
if ($cmd -notmatch "eink-firstboot-hook\.sh") {
    $cmd = "$cmd systemd.run=/boot/firmware/eink-firstboot-hook.sh systemd.run_success_action=reboot systemd.unit=kernel-command-line.target"
    [System.IO.File]::WriteAllText($CmdlinePath, "$cmd`n", $Utf8NoBom)
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  GOTOWE! MOŻESZ BEZPIECZNIE WYSUNĄĆ KARTĘ SD!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  1. Najpierw WŁĄCZ monitor E-Ink."
Write-Host "  2. Włóż kartę SD do Raspberry Pi Zero W i podłącz zasilacz (PWR)."
Write-Host "  3. Poczekaj ok. 10-15 minut (Pi samo zainstaluje wszystko i samo się zrestartuje)."
Write-Host "  4. Ekran E-Ink sam pokaże fiszki, a pilot na telefonie zadziała pod:"
Write-Host "        http://fiszki.local:8080/control" -ForegroundColor Yellow
Write-Host ""
Read-Host "Naciśnij Enter, aby zamknąć"
