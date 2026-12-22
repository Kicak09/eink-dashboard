@echo off
if not exist "%~dp0scripts\przygotuj_karte_sd.ps1" (
    echo BLAD: Najpierw ROZPAKUJ caly plik ZIP na dysk, zanim klikniesz ten plik!
    echo.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\przygotuj_karte_sd.ps1"
echo.
pause
