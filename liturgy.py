"""Liturgy fetcher for daily Gospel (Ewangelia dnia) and Psalm (Psalm dnia).

Uses only Python standard library so it installs with zero compilation on
Raspberry Pi Zero W (ARMv6). Caches results daily under cache/ and falls back
to offline Polish readings when no internet connection is available without
permanently caching offline fallbacks or blocking HTTP requests.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

USER_AGENT = "Mozilla/5.0 (X11; Linux armv6l) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
FETCH_TIMEOUT = 8
FALLBACK_RETRY_COOLDOWN_SEC = 600.0  # Retry real fetch every 10 min after offline fallback

OFFLINE_GOSPELS: List[Dict[str, str]] = [
    {
        "sigla": "J 14, 23–29",
        "tytul": "Ewangelia dnia",
        "tekst": (
            "Jezus powiedział do swoich uczniów: «Jeśli Mnie kto miłuje, będzie zachowywał moją naukę, "
            "a Ojciec mój umiłuje go i przyjdziemy do niego, i mieszkanie u niego uczynimy. "
            "Kto nie miłuje Mnie, ten nie zachowuje słów moich. A nauka, którą słyszycie, nie jest moja, "
            "ale Tego, który Mnie posłał, Ojca.\n\n"
            "To wam powiedziałem, przebywając wśród was. A Paraklet, Duch Święty, którego Ojciec pośle "
            "w moim imieniu, On was wszystkiego nauczy i przypomni wam wszystko, co Ja wam powiedziałem.\n\n"
            "Pokój zostawiam wam, pokój mój daję wam. Nie tak jak daje świat, Ja wam daję. "
            "Niech się nie trwoży serce wasze ani się nie lęka. Słyszeliście, że wam powiedziałem: "
            "Odchodzę i przyjdę znów do was»."
        ),
        "zrodlo": "offline-fallback",
    },
    {
        "sigla": "Mt 11, 28–30",
        "tytul": "Ewangelia dnia",
        "tekst": (
            "W owym czasie Jezus przemówił tymi słowami:\n\n"
            "«Przyjdźcie do Mnie wszyscy, którzy utrudzeni i obciążeni jesteście, a Ja was pokrzepię. "
            "Weźcie na siebie moje jarzmo i uczcie się ode Mnie, bo jestem cichy i pokornego serca, "
            "a znajdziecie ukojenie dla dusz waszych. Albowiem słodkie jest moje jarzmo, a moje brzemię lekkie»."
        ),
        "zrodlo": "offline-fallback",
    },
    {
        "sigla": "Łk 10, 38–42",
        "tytul": "Ewangelia dnia",
        "tekst": (
            "W dalszej ich podróży przyszedł do jednej wsi. Tam pewna niewiasta, imieniem Marta, "
            "przyjęła Go w swoim domu. Miała ona siostrę, imieniem Maria, która usiadłszy u nóg Pana, "
            "słuchała Jego słowa. Marta zaś uwijała się około rozmaitych posług.\n\n"
            "Przystąpiła więc do Niego i rzekła: «Panie, czy Ci to obojętne, że moja siostra zostawiła "
            "mnie samą przy usługiwaniu? Powiedz jej, żeby mi pomogła». A Pan jej odpowiedział: "
            "«Marto, Marto, troszczysz się i niepokoisz o wiele, a potrzeba tylko mało albo jednego. "
            "Maria obrała najlepszą cząstkę, której nie będzie pozbawiona»."
        ),
        "zrodlo": "offline-fallback",
    },
]

OFFLINE_PSALMS: List[Dict[str, Any]] = [
    {
        "sigla": "Ps 23 (22), 1–6",
        "refren": "Pan jest pasterzem moim, niczego mi nie braknie.",
        "zwrotki": [
            "Pan jest moim pasterzem, niczego mi nie braknie,\npozwala mi leżeć na zielonych pastwiskach.\nProwadzi mnie nad wody, gdzie mogę odpocząć,\norzeźwia moją duszę.",
            "Wiedzie mnie po właściwych ścieżkach\nprzez wzgląd na swoją chwałę.\nChociażbym przechodził przez ciemną dolinę,\nzła się nie ulęknę, bo Ty jesteś ze mną.",
            "Twój kij i Twoja laska\nsą tym, co mnie pociesza.\nStół dla mnie zastawiasz\nna oczach mych wrogów.",
            "Namaszczasz mi głowę olejkiem,\nkielich mój pełny po brzegi.\nDobroć i łaska pójdą w ślad za mną\nprzez wszystkie dni życia.",
        ],
        "zrodlo": "offline-fallback",
    },
    {
        "sigla": "Ps 121 (120), 1–8",
        "refren": "Pomoc moja przychodzi od Pana, który stworzył niebo i ziemię.",
        "zwrotki": [
            "Wznoszę swe oczy ku górom:\nskądże nadejdzie mi pomoc?\nPomoc mi przyjdzie od Pana,\nco stworzył niebo i ziemię.",
            "On nie pozwoli zachwiać się twej nodze\nani nie zdrzemnie się Ten, który cię strzeże.\nOto nie zdrzemnie się ani nie zaśnie\nTen, który czuwa nad Izraelem.",
            "Pan cię strzeże, Pan twoim cieniem\nprzy twym boku prawym.\nZa dnia nie porazi cię słońce\nni księżyc wśród nocy.",
            "Pan cię uchroni od zła wszelkiego:\nczuwa nad twoim życiem.\nPan będzie strzegł twego wyjścia i przyjścia\nteraz i po wszystkie czasy.",
        ],
        "zrodlo": "offline-fallback",
    },
    {
        "sigla": "Ps 91 (90), 1–4. 11–12",
        "refren": "Kto się w opiekę odda Najwyższemu, ten w cieniu Wszechmocnego odpocznie.",
        "zwrotki": [
            "Kto się w opiekę odda Najwyższemu\ni w cieniu Wszechmocnego zamieszka,\nmówi do Pana: «Tyś ucieczką moją i twierdzą,\nBoże mój, któremu ufam».",
            "Okryje cię swymi piórami\ni schronisz się pod Jego skrzydła:\nJego wierność to puklerz i tarcza.",
            "Swoim aniołom dał rozkaz o tobie,\naby cię strzegli na wszystkich twych drogach.\nNa rękach będą cię nosili,\nabyś nie uraził swej stopy o kamień.",
        ],
        "zrodlo": "offline-fallback",
    },
]


def _clean_html(raw: str) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.I)
    text = re.sub(r"</div\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def _fetch_url(url: str) -> Optional[str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                return raw.decode(charset, errors="replace")
            except LookupError:
                return raw.decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def _parse_niedziela(date_obj: dt.date) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Any]]]:
    url = f"https://niezbednik.niedziela.pl/liturgia/{date_obj.strftime('%Y-%m-%d')}"
    page = _fetch_url(url)
    if not page:
        return None, None

    gospel: Optional[Dict[str, str]] = None
    psalm: Optional[Dict[str, Any]] = None

    gospel_match = re.search(
        r"(Ewangelia[^<]{0,80}</h\d>.*?)(?=<h[234]|</article|</section|Rozważanie|Komentarz|$)",
        page,
        flags=re.S | re.I,
    )
    if gospel_match:
        block = _clean_html(gospel_match.group(1))
        lines = [ln for ln in block.splitlines() if ln.strip()]
        if len(lines) >= 3:
            sigla_match = re.search(r"\b([A-ZŁŚŻŹĆŃ]{1,3}\s*\d+,\s*[\d\-–.,\s]+)", "\n".join(lines[:3]))
            sigla = sigla_match.group(1).strip() if sigla_match else lines[0][:40]
            body = "\n\n".join(lines[1:])
            if len(body) > 120:
                gospel = {
                    "sigla": sigla,
                    "tytul": "Ewangelia dnia",
                    "tekst": body[:2400],
                    "zrodlo": "niezbednik.niedziela.pl",
                }

    psalm_match = re.search(
        r"(Psalm\s+responsoryjny[^<]{0,80}</h\d>.*?)(?=<h[234]|Drugie\s+czytanie|Śpiew\s+przed\s+Ewangelią|Aklamacja|$)",
        page,
        flags=re.S | re.I,
    )
    if psalm_match:
        block = _clean_html(psalm_match.group(1))
        paras = [p.strip() for p in block.split("\n\n") if p.strip()]
        if len(paras) >= 2:
            sigla_m = re.search(r"(Ps\s*\d+[^\n]{0,40})", paras[0])
            sigla = sigla_m.group(1).strip() if sigla_m else "Psalm responsoryjny"
            refren = ""
            zwrotki: List[str] = []
            for p in paras[1:]:
                if not refren and ("Refren" in p or len(p) < 130):
                    refren = re.sub(r"^Refren\s*:\s*", "", p, flags=re.I).strip()
                else:
                    zwrotki.append(p)
            if refren and zwrotki:
                psalm = {
                    "sigla": sigla,
                    "refren": refren,
                    "zwrotki": zwrotki[:5],
                    "zrodlo": "niezbednik.niedziela.pl",
                }

    return gospel, psalm


def _parse_mateusz_rss() -> Optional[Dict[str, str]]:
    page = _fetch_url("https://mateusz.pl/czytania/rss.xml")
    if not page:
        return None
    item_m = re.search(r"<item>(.*?)</item>", page, flags=re.S | re.I)
    if not item_m:
        return None
    item = item_m.group(1)
    desc_m = re.search(r"<description>(.*?)</description>", item, flags=re.S | re.I)
    if not desc_m:
        return None
    desc = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", desc_m.group(1)))
    clean = _clean_html(desc)
    ew_m = re.search(r"(Ewangelia[^\n]*\n.*)", clean, flags=re.S | re.I)
    if not ew_m:
        return None
    text = ew_m.group(1).strip()
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 3:
        return None
    sigla_m = re.search(r"\b([A-ZŁŚŻŹĆŃ]{1,3}\s*\d+,\s*[\d\-–.,\s]+)", "\n".join(lines[:3]))
    sigla = sigla_m.group(1).strip() if sigla_m else "Ewangelia dnia"
    return {
        "sigla": sigla,
        "tytul": "Ewangelia dnia",
        "tekst": "\n\n".join(lines[1:])[:2400],
        "zrodlo": "mateusz.pl",
    }


def _atomic_write_json(path: Path, data: Any) -> None:
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class LiturgyService:
    """Daily cached Gospel and Psalm provider with non-blocking refresh."""

    def __init__(self, cache_dir: Path, retry_cooldown_sec: float = FALLBACK_RETRY_COOLDOWN_SEC) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._retry_cooldown_sec = max(1.0, float(retry_cooldown_sec))
        self._lock = threading.Lock()
        self._mem_cache: Dict[str, Dict[str, Any]] = {}
        self._last_fallback_mono: Dict[str, float] = {}
        self._fetching_dates: set[str] = set()

    def _cache_path(self, date_obj: dt.date) -> Path:
        return self.cache_dir / f"liturgia_{date_obj.isoformat()}.json"

    def _fallback_for_date(self, date_obj: dt.date) -> Dict[str, Any]:
        idx = date_obj.toordinal()
        return {
            "date": date_obj.isoformat(),
            "gospel": dict(OFFLINE_GOSPELS[idx % len(OFFLINE_GOSPELS)]),
            "psalm": dict(OFFLINE_PSALMS[idx % len(OFFLINE_PSALMS)]),
            "is_fallback": True,
        }

    @staticmethod
    def _is_cached_fallback(data: Any) -> bool:
        if not isinstance(data, dict):
            return True
        if data.get("is_fallback"):
            return True
        gospel = data.get("gospel")
        psalm = data.get("psalm")
        if not isinstance(gospel, dict) or not isinstance(psalm, dict):
            return True
        if gospel.get("zrodlo") == "offline-fallback":
            return True
        return False

    def _fetch_and_store(self, date_obj: dt.date) -> Dict[str, Any]:
        date_key = date_obj.isoformat()
        path = self._cache_path(date_obj)
        fallback = self._fallback_for_date(date_obj)
        try:
            gospel, psalm = _parse_niedziela(date_obj)
            if not gospel:
                gospel = _parse_mateusz_rss()

            gospel_final = gospel or fallback["gospel"]
            psalm_final = psalm or fallback["psalm"]
            is_fallback = gospel_final.get("zrodlo") == "offline-fallback"

            result = {
                "date": date_key,
                "gospel": gospel_final,
                "psalm": psalm_final,
                "is_fallback": is_fallback,
            }

            if is_fallback:
                with self._lock:
                    self._last_fallback_mono[date_key] = time.monotonic()
                return result

            with self._lock:
                self._mem_cache[date_key] = result
                self._last_fallback_mono.pop(date_key, None)

            try:
                _atomic_write_json(path, result)
            except OSError:
                pass

            try:
                for item in self.cache_dir.glob("liturgia_*.json"):
                    if item.name != path.name:
                        age_days = (dt.datetime.now().timestamp() - item.stat().st_mtime) / 86400
                        if age_days > 7:
                            item.unlink(missing_ok=True)
            except OSError:
                pass

            return result
        finally:
            with self._lock:
                self._fetching_dates.discard(date_key)

    def _load_valid_disk_cache(self, date_obj: dt.date) -> Optional[Dict[str, Any]]:
        path = self._cache_path(date_obj)
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if not self._is_cached_fallback(loaded):
                return loaded
        except (OSError, json.JSONDecodeError):
            pass
        return None

    def get_for_date(
        self,
        date_obj: dt.date,
        force_refresh: bool = False,
        non_blocking: bool = False,
    ) -> Dict[str, Any]:
        date_key = date_obj.isoformat()

        if not force_refresh:
            with self._lock:
                cached_mem = self._mem_cache.get(date_key)
            if cached_mem is not None and not self._is_cached_fallback(cached_mem):
                return cached_mem

            cached_disk = self._load_valid_disk_cache(date_obj)
            if cached_disk is not None:
                with self._lock:
                    self._mem_cache[date_key] = cached_disk
                return cached_disk

        with self._lock:
            now_mono = time.monotonic()
            last_fail = self._last_fallback_mono.get(date_key)
            if not force_refresh and last_fail is not None and (now_mono - last_fail) < self._retry_cooldown_sec:
                return self._fallback_for_date(date_obj)

            if non_blocking:
                if date_key not in self._fetching_dates:
                    self._fetching_dates.add(date_key)
                    threading.Thread(
                        target=self._fetch_and_store,
                        args=(date_obj,),
                        name=f"liturgy-fetch-{date_key}",
                        daemon=True,
                    ).start()
                return self._fallback_for_date(date_obj)

            self._fetching_dates.add(date_key)

        return self._fetch_and_store(date_obj)
