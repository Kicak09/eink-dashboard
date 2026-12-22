# E-Ink Dashboard (10,1") dla Raspberry Pi Zero W

Gotowy, bezobsługowy system na wiszący monitor E-Ink 10,1" sterowany przez Raspberry Pi Zero W:
- **08:00–09:00** — Ewangelia dnia (`CZYTANIE DNIA`, z cache i trybem offline)
- **09:00–23:00** — Fiszki z diagnostyki różnicowej (`RÓŻNICOWANIE`, plan 30-dniowy, 39 fiszek offline; domyślnie czytelny z dystansu układ **2 slajdów** z możliwością przełączenia na **1 ekran**)
- **23:00–00:00** — Psalm dnia (`PSALM DNIA`)
- **00:00–08:00** — Spokojny tryb nocny (`TRYB NOCNY`)
- **Pomodoro** (4 × 25/5 min) + obsługa fizycznego przycisku USB (OTG)
- **Pilot mobilny `/control`** na telefonie + wirtualny podgląd 10,1"
- **Obudowa 3D VESA 75×75 mm** w `hardware/pi_zero_vesa_case.scad`

## Instalacja 1 komendą na Raspberry Pi OS Lite (32-bit)

```bash
curl -fsSL https://raw.githubusercontent.com/Kicak09/eink-dashboard/main/install.sh | bash
```

Pełna instrukcja krok po kroku (dla osoby początkującej): zobacz [INSTRUKCJA_START.md](INSTRUKCJA_START.md).

## Wersja na iPada (bez Raspberry Pi)

Folder `docs/` to samodzielna aplikacja PWA z tymi samymi fiszkami i planem 30 dni, z układem pod iPada 13" (pion i poziom). Działa offline, a postęp zapisuje na urządzeniu.

- **Adres:** https://kicak09.github.io/eink-dashboard/ (GitHub Pages, gałąź `gh-pages` = zawartość `docs/`).
- **Instalacja na iPadzie:** Safari → Udostępnij → Do ekranu początkowego → uruchom z ikony.
- **Po zmianie fiszek w `data/` lub plików w `docs/`:** uruchom `python3 tools/build_pwa.py`, zatwierdź zmiany i opublikuj je poleceniem `git subtree push --prefix=docs origin gh-pages`. Zainstalowane aplikacje zaktualizują się same.
- Ewangelia i psalm pochodzą z wbudowanego zestawu. Przeglądarka nie może pobrać czytań dnia bez serwera.
