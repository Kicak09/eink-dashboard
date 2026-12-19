# Specyfikacja E-Ink Dashboard (Raspberry Pi Zero W) — Pełna wersja dla Antigravity

Dokument wejściowy do budowy kompletnego systemu w **Antigravity** (używany w parze z plikiem `fiszki.json`). Zawiera wszystkie ustalenia sprzętowe, mechaniczne, programowe, harmonogramowe oraz schemat danych.

## 1. Cel i kontekst projektu
- **Urządzenie:** 10,1-calowy monitor E-Ink (odświeżanie 30 Hz, układ horyzontalny, ok. 250 × 155 mm) montowany z boku białej szafy (wysokość min. 1,20 m), sterowany przez Raspberry Pi Zero W w przystawce 3D z tyłu ekranu.
- **Cel merytoryczny:** „atomowa” nauka diagnostyki różnicowej zaburzeń człowieka dorosłego (DSM-5, ICD-11, ICD-10) pod egzamin testowy z kazusami (30 dni).
- **Kluczowe wymagania kliniczne:** w każdej fiszce widoczne podobieństwa i różnice (`podobne` / `rozne`), osobny blok `tlo_organiczne` (przyczyny somatyczne, endokrynologiczne, neurologiczne, leki/substancje) oraz *red flags* (`pulapki`).

## 2. Sprzęt, wymiary, okablowanie i montaż
- **Monitor E-Ink:** 10,1", 30 Hz, tylna obudowa ok. 250 × 155 mm, VESA 75 × 75 mm (śruby M4).
- **Raspberry Pi Zero W:** 512 MB RAM, Wi-Fi + BT 4.1, 65 × 30 mm, bez wlutowanych pinów GPIO, otwory M2.5 (58 × 23 mm). Porty na długiej krawędzi: mini-HDMI, micro-USB DATA/OTG, micro-USB PWR (5 V, zalecane ≥ 2–2,5 A).
- **Kable (preferowane czarne):** mini-HDMI → HDMI (0,25–1 m za ekranem), zasilanie Pi micro-USB 5 V / 2,5 A (ok. 2 m), zasilanie monitora USB-C (fabryczne), adapter micro-USB OTG → USB-A, karta microSD 16–32 GB (Class 10) + czytnik.
- **Montaż bez śrubek M2.5:** kieszeń / prowadnice snap-fit (lub rzep/taśma piankowa) wewnątrz obudowy; mocowanie do VESA 4 śrubami M4.
- **Prowadzenie kabli po białej szafie:** białe płaskie korytko, oplot spiralny lub białe klipsy co 30–40 cm (bez zwykłej białej taśmy izolacyjnej).

## 3. Przystawka 3D (OpenSCAD — parametry do STL)
- Obrys puszki: `box_w = 96 mm`, `box_h = 96 mm`, `inner_depth = 16 mm`, `wall = 2.0 mm`, `floor_t = 3.6 mm` (poza kratkami wentylacyjnymi i przyciskami).
- Fasolki VESA 75 × 75 mm: `slot_w = 4.6 mm`, `slot_len = 7.5 mm`, opcjonalna zaślepka `thin_knockout = true/false`, pogłębienie na łby śrub `head_d = 8.8 mm`, `head_h = 3.0 mm`.
- Pokrywka suwliwa: `tolerance = 0.25 mm`, stoperek `0.4 mm`, wcięcie na palec.
- Przełącznik kompilacji: `part = "box" | "lid" | "both"`.

## 4. Środowisko, backend i rygor UI pod E-Ink
- **OS & Kiosk:** Raspberry Pi OS Lite + X11 + Chromium w trybie kiosk (`--kiosk --incognito --disable-pinch --overscroll-history-navigation=0`).
- **Backend:** Python (FastAPI lub Flask) jako usługa `systemd`, synchronizacja czasu NTP.
- **Estetyka E-Ink:** tło `#FFFFFF`, tekst/linie `#000000`, cienkie linie 1 px, **zero** cieni, gradientów, animacji, przejść i sekundnika co 1 s (ochrona przed ghostingiem). Okresowe pełne odświeżanie (np. co godzinę lub przy zmianie trybu).
- **Stały pasek górny (Header):** po lewej godzina (`GG:MM`) i data (`DD.MM.RRRR`), po prawej tryb (`CZYTANIE DNIA`, `RÓŻNICOWANIE`, `POMODORO [X/4]`).

## 5. Automatyczny harmonogram dobowy
- **08:00 – 09:00 (`CZYTANIE DNIA`):** wyłącznie Ewangelia dnia (parser RSS/HTML np. `mateusz.pl`, `niezbednik.niedziela.pl`, `breviarium.pl` + lokalny cache/fallback offline), układ poziomy z krótkimi kolumnami/szerokimi akapitami, większą interlinią i sygnaturą. Po 09:00 znika automatycznie.
- **09:00 – 23:00 (`RÓŻNICOWANIE`):** rotacja fiszek z `fiszki.json` (domyślnie co 180 s / 3 min; przełącznik 3/5 min w `/control`).
- **23:00 – 00:00 (`PSALM DNIA`):** psalm dnia w układzie poziomym (refren + zwrotki/wersety, bez przewijania).
- **00:00 – 08:00 (tryb nocny):** spokojny ekran spoczynkowy lub pojedyncze cytaty z `ksiazka_cytaty.json` przy minimalnym odświeżaniu.

## 6. Plan pętli na 30 dni (okno przesuwne)
- **Dni 1–20:** okno dzienne ~10 fiszek (5 nowych + 5 powtórkowych) w pętli co 3 min (pełny obrót ~30 min).
- **Dni 21–25:** 12–15 najtrudniejszych fiszek (pułapki, różnicowanie, tło organiczne).
- **Dni 26–30:** cała baza (losowo lub z pominięciem oznaczonych jako opanowane) do szybkiego skanowania kryteriów i *red flags*.

## 7. Tryb Pomodoro i sterowanie fizyczne (USB / OTG)
- Domyślnie 4 bloki × 25 min pracy + 5 min przerwy (edytowalne w `/control`), pasek 4-segmentowy, licznik minut i nazwa zadania.
- **Przycisk:** 1× start/pauza/wznowienie, 2× reset bloku, 3× krok wstecz, przytrzymanie > 2 s powrót do harmonogramu.

## 8. Panel `/control` i modułowa integracja API
- Ekran `/` pobiera stan wyłącznie z `GET /api/state`.
- Dwa niezależne źródła kart: `fiszki.json` (offline) oraz `trudne_karty.json` (na start `[]`, docelowo karty oznaczone czerwonym przyciskiem „trudne” w zewnętrznej aplikacji).
- Endpointy:
  - `GET /api/state` — aktywny tryb, zegar, bieżąca treść, stan Pomodoro.
  - `POST /api/hard-cards` — zapisuje listę trudnych kart do `trudne_karty.json`.
  - `POST /api/mode` — przełącza `auto`, `daily_pool`, `hard_only`, `mixed`.
- Dodatkowe funkcje `/control`: wymuszenie Pomodoro, następna/poprzednia fiszka, szybka notatka/akordy, powrót do harmonogramu, **wirtualny podgląd/symulator 10,1"** ostrzegający, gdy treść przekracza wysokość ekranu (oraz znacznik rozbieżności ICD-11 / ICD-10 / DSM-5).

## 9. Schemat `fiszki.json`
Każdy obiekt zawiera: `id`, `tytul`, `dzial`, `systemy` (`dsm5`, `icd11`, `icd10`), `czas_skrot`, `uwaga_systemowa`, `roznicowac_z`, `odroznic` (tablica obiektów z `jednostka`, `podobne`, `rozne`), `tlo_organiczne` oraz `pulapki`.
