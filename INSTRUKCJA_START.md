# E-Ink Dashboard dla Raspberry Pi Zero W — Instrukcja w 3 prostych krokach

Nie musisz znać Linuksa ani programowania. Instalacja na Raspberry Pi to dosłownie **jedna komenda do wklejenia**, a potem wszystko działa już całkowicie samo po podłączeniu do prądu.

---

## Krok 1: Przygotuj kartę microSD (na zwykłym komputerze)

1. Pobierz i otwórz darmowy program **Raspberry Pi Imager** (`https://www.raspberrypi.com/software/`).
2. Włóż kartę microSD (16–32 GB) do czytnika w komputerze.
3. W programie wybierz:
   - **Urządzenie:** `Raspberry Pi Zero`
   - **System operacyjny:** `Raspberry Pi OS (other)` → **`Raspberry Pi OS Lite (32-bit)`** *(ważne: musi być 32-bit i Lite!)*
   - **Pamięć:** Twoja karta microSD
4. Kliknij **Dalej** → **Edytuj ustawienia** (Customization) i wpisz:
   - **Nazwa hosta:** `fiszki`
   - **Nazwa użytkownika:** `pi` oraz proste hasło (np. `fiszki123`)
   - **Wi-Fi:** nazwa Twojej domowej sieci Wi-Fi, hasło i kraj `PL`
   - **Strefa czasowa:** `Europe/Warsaw`
   - Zakładka **Usługi (Services):** zaznacz **Włącz SSH** → *Użyj uwierzytelniania hasłem*
5. Kliknij **Zapisz** i **Tak**, aby wgrać system na kartę.

---

## Krok 2: Podłącz Raspberry Pi i wklej JEDNĄ komendę

1. Włóż kartę microSD do Raspberry Pi Zero W.
2. Podłącz kabel **mini-HDMI → HDMI** do monitora E-Ink oraz kabel zasilania do portu **PWR** (5 V / 2,5 A).
3. Poczekaj ok. **2–3 minuty**, aż Raspberry Pi pierwszy raz się uruchomi i połączy z Wi-Fi.
4. Na swoim komputerze otwórz **PowerShell / Wiersz polecenia** (Windows) lub **Terminal** (Mac) i wpisz:
   ```bash
   ssh pi@fiszki.local
   ```
   *(Jeśli zapyta `Are you sure you want to continue connecting?` wpisz `yes`, a potem podaj swoje hasło z Kroku 1.)*
5. Wklej tę **jedną komendę** i naciśnij Enter:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/Kicak09/eink-dashboard/main/install.sh | bash
   ```
   Instalator sam pobierze całą aplikację, ustawi polski zegar, pamięć dla Pi Zero W, autostart oraz pełnoekranowy tryb E-Ink (potrwa to ok. 5–10 minut — nic nie musisz klikać).
6. Gdy zobaczysz napis **GOTOWE**, wpisz:
   ```bash
   sudo reboot
   ```

---

## Krok 3: Gotowe — nic więcej nie musisz robić!

Po ponownym uruchomieniu monitor E-Ink sam uruchomi aplikację i będzie działał automatycznie każdego dnia:
- **08:00 – 09:00** — Ewangelia dnia (`CZYTANIE DNIA`)
- **09:00 – 23:00** — Fiszki z diagnostyki różnicowej (`RÓŻNICOWANIE`, plan 30-dniowy; domyślnie duże litery w 2 slajdach: `1/2 Różnicowanie` i `2/2 Pułapki + Tło organiczne`)
- **23:00 – 00:00** — Psalm dnia (`PSALM DNIA`)
- **00:00 – 08:00** — Spokojny tryb nocny z cytatem (`TRYB NOCNY`)

### Pilot na telefonie (w tym samym Wi-Fi)
Otwórz w przeglądarce w telefonie:
- **`http://fiszki.local:8080/control`**

Na górze masz tylko duże, wygodne kafelki: **Poprzednia / Następna / Trudna / Umiem**, **Start Pomodoro** oraz **Szybka notatka**. W zakładce **Więcej ustawień i podgląd ekranu 10,1"** możesz m.in. przełączyć fiszki między **2 slajdami (duże litery)** a **1 ekranem (kompaktowym)**, zmienić czas z 3 na 5 min lub wyczyścić smugi na ekranie.

### Fizyczny przycisk USB (OTG)
- **1× kliknięcie** — Start / Pauza / Wznowienie Pomodoro
- **2× kliknięcie** — Reset bieżącego bloku
- **3× kliknięcie** — Krok wstecz
- **Przytrzymanie > 2 s** — Powrót do automatycznego harmonogramu
