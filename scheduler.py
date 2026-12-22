"""Core state engine for the E-Ink Dashboard.

Manages:
- Daily schedule (08-09 Gospel, 09-23 Flashcards, 23-00 Psalm, 00-08 Night)
- 30-day sliding window plan over fiszki.json + trudne_karty.json
- Pomodoro timer (4 blocks x 25/5 min, editable) and USB button gestures
- Quick notes / chords overlay
- Anti-ghosting full-refresh epoch counter

Hardened for Raspberry Pi Zero W (no RTC / NTP jumps, sudden power loss):
- Uses time.monotonic() in memory for Pomodoro elapsed time and card rotation
- Uses fsync + os.replace for atomic JSON writes
- Validates loaded JSON structures and types defensively
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import random
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from liturgy import LiturgyService

TZ = ZoneInfo("Europe/Warsaw")

VALID_MODES = {
    "auto",
    "daily_pool",
    "hard_only",
    "mixed",
    "gospel",
    "psalm",
    "night",
    "note",
    "guest",
    "priorities",
}

VALID_POMO_STATUSES = {"idle", "running", "paused", "finished"}
VALID_POMO_PHASES = {"work", "break"}


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _atomic_write_json(path: Path, data: Any) -> None:
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class DashboardEngine:
    """Thread-safe controller for all dashboard state and persistence."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.data_dir = base_dir / "data"
        self.cache_dir = base_dir / "cache"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.fiszki_path = self.data_dir / "fiszki.json"
        self.hard_cards_path = self.data_dir / "trudne_karty.json"
        self.quotes_path = self.data_dir / "ksiazka_cytaty.json"
        self.custom_fiszki_path = self.data_dir / "fiszki_wlasne.json"
        self.notes_lib_path = self.data_dir / "notatki.json"
        self.runtime_path = self.data_dir / "runtime_state.json"

        self.liturgy = LiturgyService(self.cache_dir)
        self._lock = threading.RLock()

        self.base_fiszki: List[Dict[str, Any]] = [
            c for c in self._load_json_list(self.fiszki_path) if isinstance(c, dict)
        ]
        self.custom_fiszki: List[Dict[str, Any]] = [
            c for c in self._load_json_list(self.custom_fiszki_path) if isinstance(c, dict)
        ]
        self.fiszki: List[Dict[str, Any]] = self.base_fiszki + self.custom_fiszki
        self.notes_lib: List[Dict[str, str]] = [
            n for n in self._load_json_list(self.notes_lib_path) if isinstance(n, dict)
        ]
        self.hard_cards: List[Any] = self._load_json_list(self.hard_cards_path)
        self.quotes: List[Dict[str, str]] = [
            q for q in self._load_json_list(self.quotes_path) if isinstance(q, dict)
        ]

        today_str = self._now().date().isoformat()
        defaults: Dict[str, Any] = {
            "mode": "auto",
            "card_layout": "slides",  # "slides" (2-slide large text) | "single" (1-screen compact)
            "rotation_seconds": 180,
            "plan_start_date": today_str,
            "plan_day_override": None,
            "card_offset": 0,
            "mastered_ids": [],
            "note": {
                "title": "Szybka notatka / Akordy",
                "body": "",
            },
            "pomodoro": {
                "active": False,
                "status": "idle",  # idle | running | paused | finished
                "phase": "work",   # work | break
                "block": 1,
                "total_blocks": 4,
                "work_minutes": 25,
                "break_minutes": 5,
                "task_name": "Powtórka diagnostyki różnicowej",
                "remaining_seconds": 25 * 60,
                "last_tick_ts": None,
            },
            "refresh_epoch": 1,
            "last_view_key": "",
            "last_refresh_hour": "",
            "schedule": {
                "gospel_start": 8,
                "gospel_end": 9,
                "psalm_start": 23,
                "psalm_end": 24,
                "night_start": 0,
                "night_end": 8,
            },
            "rest_days": [],
            "enabled_categories": [],
            "slide_durations": [0, 0, 0],
            "hide_legend": False,
            "auto_flash_every": 0,
            "font_scale": 1.0,
            "orientation": "landscape",
            "night_invert": False,
            "countdown_enabled": False,
            "countdown_label": "Egzamin",
            "countdown_date": "",
            "priorities": [
                {"text": "", "done": False},
                {"text": "", "done": False},
                {"text": "", "done": False},
            ],
            "priorities_rotate_min": 0,
            "quote_offset": 0,
        }

        saved = self._load_json(self.runtime_path, {})
        self.state: Dict[str, Any] = self._merge_defaults(defaults, saved)

        # Monotonic anchors kept strictly in memory (immune to NTP clock jumps on Pi Zero W)
        now_mono = time.monotonic()
        self._card_anchor_mono: float = now_mono
        self._slide_offset: int = 0
        self._slide_anchor_mono: float = now_mono
        self._pause_until_mono: float = 0.0
        self._guest_until_mono: float = 0.0
        self._guest_until_midnight: bool = False
        self._guest_start_date: str = ""
        self._last_gesture_key: str = ""
        self._last_gesture_source: str = ""
        self._last_gesture_mono: float = 0.0
        self._pomo_last_tick_mono: Optional[float] = (
            now_mono if (self.state["pomodoro"]["active"] and self.state["pomodoro"]["status"] == "running") else None
        )
        # Never persist epoch/monotonic tick timestamps to disk
        self.state["pomodoro"]["last_tick_ts"] = None
        self._save_runtime()

    @staticmethod
    def _merge_defaults(defaults: Dict[str, Any], saved: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "mode": defaults["mode"],
            "card_layout": defaults["card_layout"],
            "rotation_seconds": defaults["rotation_seconds"],
            "plan_start_date": defaults["plan_start_date"],
            "plan_day_override": defaults["plan_day_override"],
            "card_offset": defaults["card_offset"],
            "mastered_ids": list(defaults["mastered_ids"]),
            "note": dict(defaults["note"]),
            "pomodoro": dict(defaults["pomodoro"]),
            "refresh_epoch": defaults["refresh_epoch"],
            "last_view_key": defaults["last_view_key"],
            "last_refresh_hour": defaults["last_refresh_hour"],
        }
        if not isinstance(saved, dict):
            return out

        mode = saved.get("mode")
        if isinstance(mode, str) and mode in VALID_MODES:
            out["mode"] = mode

        layout = saved.get("card_layout")
        if isinstance(layout, str) and layout in ("slides", "single"):
            out["card_layout"] = layout

        rot = saved.get("rotation_seconds")
        if _is_int(rot) or (isinstance(rot, float) and not isinstance(rot, bool)):
            out["rotation_seconds"] = max(30, min(1800, int(rot)))

        psd = saved.get("plan_start_date")
        if isinstance(psd, str):
            try:
                dt.date.fromisoformat(psd)
                out["plan_start_date"] = psd
            except ValueError:
                pass

        pdo = saved.get("plan_day_override")
        if pdo is None:
            out["plan_day_override"] = None
        elif _is_int(pdo) and 1 <= pdo <= 30:
            out["plan_day_override"] = pdo

        co = saved.get("card_offset")
        if _is_int(co):
            out["card_offset"] = co

        mids = saved.get("mastered_ids")
        if isinstance(mids, list):
            out["mastered_ids"] = [str(x) for x in mids if isinstance(x, (str, int)) and str(x).strip()]

        saved_note = saved.get("note")
        if isinstance(saved_note, dict):
            if isinstance(saved_note.get("title"), str):
                out["note"]["title"] = saved_note["title"][:80]
            if isinstance(saved_note.get("body"), str):
                out["note"]["body"] = saved_note["body"][:3000]

        saved_pomo = saved.get("pomodoro")
        if isinstance(saved_pomo, dict):
            p = out["pomodoro"]
            if isinstance(saved_pomo.get("active"), bool):
                p["active"] = saved_pomo["active"]
            if isinstance(saved_pomo.get("status"), str) and saved_pomo["status"] in VALID_POMO_STATUSES:
                p["status"] = saved_pomo["status"]
            if isinstance(saved_pomo.get("phase"), str) and saved_pomo["phase"] in VALID_POMO_PHASES:
                p["phase"] = saved_pomo["phase"]
            if _is_int(saved_pomo.get("total_blocks")):
                p["total_blocks"] = max(1, min(8, saved_pomo["total_blocks"]))
            if _is_int(saved_pomo.get("block")):
                p["block"] = max(1, min(p["total_blocks"], saved_pomo["block"]))
            if _is_int(saved_pomo.get("work_minutes")):
                p["work_minutes"] = max(5, min(90, saved_pomo["work_minutes"]))
            if _is_int(saved_pomo.get("break_minutes")):
                p["break_minutes"] = max(1, min(30, saved_pomo["break_minutes"]))
            if isinstance(saved_pomo.get("task_name"), str) and saved_pomo["task_name"].strip():
                p["task_name"] = saved_pomo["task_name"].strip()[:80]
            rem = saved_pomo.get("remaining_seconds")
            if _is_int(rem) or (isinstance(rem, float) and not isinstance(rem, bool)):
                p["remaining_seconds"] = max(0, int(rem))
            p["last_tick_ts"] = None

        re_val = saved.get("refresh_epoch")
        if _is_int(re_val) and re_val >= 1:
            out["refresh_epoch"] = re_val

        if isinstance(saved.get("last_view_key"), str):
            out["last_view_key"] = saved["last_view_key"]
        if isinstance(saved.get("last_refresh_hour"), str):
            out["last_refresh_hour"] = saved["last_refresh_hour"]

        if isinstance(saved.get("schedule"), dict):
            sc = dict(defaults["schedule"])
            for k in sc:
                if _is_int(saved["schedule"].get(k)):
                    sc[k] = max(0, min(24, int(saved["schedule"][k])))
            out["schedule"] = sc
        else:
            out["schedule"] = dict(defaults["schedule"])

        if isinstance(saved.get("rest_days"), list):
            out["rest_days"] = sorted({int(x) for x in saved["rest_days"] if _is_int(x) and 0 <= x <= 6})
        else:
            out["rest_days"] = []

        if isinstance(saved.get("enabled_categories"), list):
            out["enabled_categories"] = [str(x).strip() for x in saved["enabled_categories"] if str(x).strip()]
        else:
            out["enabled_categories"] = []

        if isinstance(saved.get("slide_durations"), list) and len(saved["slide_durations"]) == 3:
            out["slide_durations"] = [max(0, min(600, int(x))) if _is_int(x) else 0 for x in saved["slide_durations"]]
        else:
            out["slide_durations"] = [0, 0, 0]

        out["hide_legend"] = bool(saved.get("hide_legend", False))
        out["auto_flash_every"] = max(0, min(100, int(saved["auto_flash_every"]))) if _is_int(saved.get("auto_flash_every")) else 0

        fs = saved.get("font_scale", 1.0)
        if isinstance(fs, (int, float)) and not isinstance(fs, bool):
            out["font_scale"] = max(0.85, min(1.15, float(fs)))
        else:
            out["font_scale"] = 1.0

        ori = saved.get("orientation", "landscape")
        out["orientation"] = ori if ori in ("landscape", "portrait") else "landscape"
        out["night_invert"] = bool(saved.get("night_invert", False))
        out["countdown_enabled"] = bool(saved.get("countdown_enabled", False))
        out["countdown_label"] = str(saved.get("countdown_label") or "Egzamin").strip()[:32]
        out["countdown_date"] = str(saved.get("countdown_date") or "").strip()[:10]

        if isinstance(saved.get("priorities"), list):
            pr = []
            for item in saved["priorities"][:3]:
                if isinstance(item, dict):
                    pr.append({"text": str(item.get("text") or "").strip()[:120], "done": bool(item.get("done", False))})
            while len(pr) < 3:
                pr.append({"text": "", "done": False})
            out["priorities"] = pr
        else:
            out["priorities"] = list(defaults["priorities"])

        out["priorities_rotate_min"] = max(0, min(15, int(saved["priorities_rotate_min"]))) if _is_int(saved.get("priorities_rotate_min")) else 0
        out["quote_offset"] = int(saved.get("quote_offset", 0)) if _is_int(saved.get("quote_offset")) else 0

        return out

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        try:
            with path.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, json.JSONDecodeError):
            return default

    @classmethod
    def _load_json_list(cls, path: Path) -> List[Any]:
        loaded = cls._load_json(path, [])
        return loaded if isinstance(loaded, list) else []

    def _save_runtime(self) -> None:
        try:
            _atomic_write_json(self.runtime_path, self.state)
        except OSError:
            pass

    def _now(self) -> dt.datetime:
        return dt.datetime.now(TZ)

    # ------------------------------------------------------------------
    # 30-day plan and card pool logic
    # ------------------------------------------------------------------
    def _get_plan_day(self, today: dt.date) -> int:
        override = self.state.get("plan_day_override")
        if _is_int(override) and 1 <= override <= 30:
            return override
        try:
            start = dt.date.fromisoformat(str(self.state.get("plan_start_date", today.isoformat())))
        except ValueError:
            start = today
        delta = (today - start).days
        if delta < 0:
            return 1
        return (delta % 30) + 1

    def _hardest_builtin_cards(self, limit: int = 15) -> List[Dict[str, Any]]:
        scored = sorted(
            self.fiszki,
            key=lambda c: (
                1 if "kazus" in str(c.get("dzial", "")).lower() else 0,
                len(c.get("pulapki", [])) if isinstance(c.get("pulapki"), list) else 0,
                len(c.get("odroznic", [])) if isinstance(c.get("odroznic"), list) else 0,
                1 if c.get("uwaga_systemowa") else 0,
            ),
            reverse=True,
        )
        return scored[:limit]

    def _resolve_hard_cards(self) -> List[Dict[str, Any]]:
        by_id = {c.get("id"): c for c in self.fiszki if c.get("id")}
        resolved: List[Dict[str, Any]] = []
        seen = set()
        for item in self.hard_cards:
            card: Optional[Dict[str, Any]] = None
            if isinstance(item, str):
                card = by_id.get(item)
            elif isinstance(item, dict):
                if item.get("tytul") and item.get("odroznic") is not None:
                    card = item
                elif item.get("id") and item["id"] in by_id:
                    card = by_id[item["id"]]
            if card:
                cid = card.get("id") or card.get("tytul")
                if cid not in seen:
                    seen.add(cid)
                    resolved.append(card)
        return resolved

    def _build_daily_pool(self, plan_day: int, today: dt.date) -> Dict[str, Any]:
        all_cards = self.fiszki
        n = len(all_cards)
        if n == 0:
            return {"cards": [], "phase_label": "Brak fiszek"}

        mastered = set(self.state.get("mastered_ids", []))
        hard_resolved = self._resolve_hard_cards()

        if plan_day <= 20:
            new_start = ((plan_day - 1) * 5) % n
            prev_start = ((plan_day - 2) * 5) % n if plan_day > 1 else (new_start + 5) % n
            pool: List[Dict[str, Any]] = []
            seen_ids = set()
            for idx_base in (new_start, prev_start):
                for offset in range(5):
                    card = all_cards[(idx_base + offset) % n]
                    cid = card.get("id")
                    if cid not in seen_ids:
                        seen_ids.add(cid)
                        pool.append(card)
            return {"cards": pool, "phase_label": f"Dzień {plan_day}/30 • Okno 10 fiszek (5 nowych + 5 powtórka)"}

        if plan_day <= 25:
            pool = list(hard_resolved)
            seen = {c.get("id") for c in pool}
            for card in self._hardest_builtin_cards(15):
                if len(pool) >= 15:
                    break
                if card.get("id") not in seen:
                    seen.add(card.get("id"))
                    pool.append(card)
            return {"cards": pool[:15], "phase_label": f"Dzień {plan_day}/30 • 15 najtrudniejszych (pułapki)"}

        pool = [c for c in all_cards if c.get("id") not in mastered]
        if not pool:
            pool = list(all_cards)
        seed = int(hashlib.sha256(f"{today.isoformat()}-{plan_day}".encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        rng.shuffle(pool)
        return {"cards": pool, "phase_label": f"Dzień {plan_day}/30 • Pełna baza ({len(pool)} kart)"}

    def _get_active_cards(self, mode: str, plan_day: int, today: dt.date) -> Dict[str, Any]:
        hard_resolved = self._resolve_hard_cards()

        if mode == "hard_only":
            if hard_resolved:
                return {"cards": hard_resolved, "phase_label": f"Tryb: Tylko trudne ({len(hard_resolved)})"}
            fallback = self._hardest_builtin_cards(12)
            return {"cards": fallback, "phase_label": "Tryb: Trudne (brak własnych — top 12 z bazy)"}

        if mode == "mixed":
            daily = self._build_daily_pool(plan_day, today)["cards"]
            pool: List[Dict[str, Any]] = []
            seen = set()
            for card in hard_resolved + daily:
                cid = card.get("id")
                if cid not in seen:
                    seen.add(cid)
                    pool.append(card)
            return {"cards": pool, "phase_label": f"Tryb: Mieszany ({len(hard_resolved)} trudnych + pula dzienna)"}

        return self._build_daily_pool(plan_day, today)

    # ------------------------------------------------------------------
    # Pomodoro timer engine (monotonic clock — immune to NTP jumps)
    # ------------------------------------------------------------------
    def _advance_pomodoro_locked(self) -> None:
        p = self.state["pomodoro"]
        if not p["active"] or p["status"] != "running":
            return

        now_mono = time.monotonic()
        if self._pomo_last_tick_mono is None:
            self._pomo_last_tick_mono = now_mono
            return

        elapsed = max(0.0, now_mono - self._pomo_last_tick_mono)
        self._pomo_last_tick_mono = now_mono
        remaining = float(p["remaining_seconds"]) - elapsed

        while remaining <= 0 and p["status"] == "running":
            if p["phase"] == "work":
                if p["block"] >= p["total_blocks"]:
                    p["remaining_seconds"] = 0
                    p["status"] = "finished"
                    self._pomo_last_tick_mono = None
                    break
                p["phase"] = "break"
                remaining += int(p["break_minutes"]) * 60
            else:
                p["block"] += 1
                p["phase"] = "work"
                remaining += int(p["work_minutes"]) * 60

        if p["status"] == "running":
            p["remaining_seconds"] = max(0, int(remaining))

    def pomodoro_action(self, action: str, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            self._advance_pomodoro_locked()
            p = self.state["pomodoro"]

            if config:
                if "total_blocks" in config:
                    p["total_blocks"] = max(1, min(8, int(config["total_blocks"])))
                if "work_minutes" in config:
                    p["work_minutes"] = max(5, min(90, int(config["work_minutes"])))
                if "break_minutes" in config:
                    p["break_minutes"] = max(1, min(30, int(config["break_minutes"])))
                if "task_name" in config:
                    p["task_name"] = str(config["task_name"]).strip()[:80] or "Sesja nauki"
                if not p["active"] or p["status"] == "idle":
                    p["remaining_seconds"] = p["work_minutes"] * 60

            if action == "toggle":
                if not p["active"] or p["status"] in ("idle", "finished"):
                    p["active"] = True
                    p["status"] = "running"
                    p["phase"] = "work"
                    p["block"] = 1
                    p["remaining_seconds"] = p["work_minutes"] * 60
                    self._pomo_last_tick_mono = time.monotonic()
                    self.state["refresh_epoch"] += 1
                elif p["status"] == "running":
                    p["status"] = "paused"
                    self._pomo_last_tick_mono = None
                elif p["status"] == "paused":
                    p["status"] = "running"
                    self._pomo_last_tick_mono = time.monotonic()

            elif action == "start":
                p["active"] = True
                if p["status"] in ("idle", "finished"):
                    p["phase"] = "work"
                    p["block"] = 1
                    p["remaining_seconds"] = p["work_minutes"] * 60
                p["status"] = "running"
                self._pomo_last_tick_mono = time.monotonic()
                self.state["refresh_epoch"] += 1

            elif action == "pause":
                if p["status"] == "running":
                    p["status"] = "paused"
                    self._pomo_last_tick_mono = None

            elif action == "reset_block":
                if p["active"]:
                    dur = p["work_minutes"] if p["phase"] == "work" else p["break_minutes"]
                    p["remaining_seconds"] = dur * 60
                    if p["status"] == "finished":
                        p["status"] = "paused"
                    if p["status"] == "running":
                        self._pomo_last_tick_mono = time.monotonic()

            elif action == "step_back":
                if p["active"]:
                    if p["phase"] == "break":
                        p["phase"] = "work"
                    elif p["block"] > 1:
                        p["block"] -= 1
                        p["phase"] = "work"
                    p["remaining_seconds"] = p["work_minutes"] * 60
                    if p["status"] == "running":
                        self._pomo_last_tick_mono = time.monotonic()
                else:
                    self.step_card(-1)

            elif action == "stop":
                p["active"] = False
                p["status"] = "idle"
                p["phase"] = "work"
                p["block"] = 1
                p["remaining_seconds"] = p["work_minutes"] * 60
                self._pomo_last_tick_mono = None
                self.state["refresh_epoch"] += 1

            p["last_tick_ts"] = None
            self._save_runtime()
            return dict(p)

    def handle_button(self, gesture: str, source: str = "usb") -> Dict[str, Any]:
        """Hardware/keyboard gesture mapping per spec section 7 (debounces duplicate USB+browser triggers)."""
        now_mono = time.monotonic()
        with self._lock:
            if (
                gesture == self._last_gesture_key
                and source != self._last_gesture_source
                and (now_mono - self._last_gesture_mono) < 1.0
            ):
                return {"deduplicated": gesture, "source": source}
            self._last_gesture_key = gesture
            self._last_gesture_source = source
            self._last_gesture_mono = now_mono
        if gesture == "click1":
            return self.pomodoro_action("toggle")
        if gesture == "click2":
            return self.pomodoro_action("reset_block")
        if gesture == "click3":
            return self.pomodoro_action("step_back")
        if gesture == "long_press":
            self.pomodoro_action("stop")
            self.set_mode("auto")
            return {"returned_to": "auto"}
        return {"ignored": gesture}

    def set_pause(self, minutes: int) -> bool:
        with self._lock:
            if minutes <= 0:
                self._pause_until_mono = 0.0
                return False
            self._pause_until_mono = time.monotonic() + (min(240, minutes) * 60.0)
            return True

    def is_paused(self) -> bool:
        return self._pause_until_mono > time.monotonic()

    def set_guest_mode(self, minutes: int, enabled: bool = True) -> Dict[str, Any]:
        with self._lock:
            if not enabled:
                self._guest_until_mono = 0.0
                self._guest_until_midnight = False
                if self.state.get("mode") == "guest":
                    self.state["mode"] = "auto"
                self.state["refresh_epoch"] += 1
                self._save_runtime()
                return {"active": False}
            self.state["mode"] = "guest"
            self.state["refresh_epoch"] += 1
            if minutes <= 0:
                self._guest_until_midnight = True
                self._guest_start_date = self._now().date().isoformat()
                self._guest_until_mono = 0.0
            else:
                self._guest_until_midnight = False
                self._guest_until_mono = time.monotonic() + (min(720, minutes) * 60.0)
            self._save_runtime()
            return {"active": True, "minutes": minutes}

    def next_quote(self, delta: int = 1) -> None:
        with self._lock:
            self.state["quote_offset"] = int(self.state.get("quote_offset", 0)) + delta
            self._save_runtime()

    def get_categories(self) -> List[str]:
        seen = []
        for c in self.fiszki:
            dz = str(c.get("dzial") or "").strip()
            if dz and dz not in seen:
                seen.append(dz)
        return seen

    def add_custom_card(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            tytul = str(payload.get("tytul") or "").strip()
            if not tytul:
                raise ValueError("Tytuł fiszki jest wymagany.")
            dzial = str(payload.get("dzial") or "Własne").strip() or "Własne"
            slug = hashlib.sha1(f"{tytul}-{time.time()}".encode("utf-8")).hexdigest()[:8]
            card = {
                "id": f"wlasna-{slug}",
                "tytul": tytul.upper(),
                "dzial": dzial,
                "czas_skrot": str(payload.get("czas_skrot") or "—").strip(),
                "systemy": {"icd11": str(payload.get("icd11") or "Własna").strip(), "icd10": "", "dsm5": ""},
                "obraz": str(payload.get("obraz") or "").strip(),
                "objawy_osiowe": [x.strip() for x in str(payload.get("objawy_osiowe") or "").split(";") if x.strip()][:4],
                "odroznic": [
                    {"jednostka": part.split("=", 1)[0].strip(), "rozne": part.split("=", 1)[1].strip()}
                    for part in str(payload.get("odroznic") or "").split("\n")
                    if "=" in part and part.split("=", 1)[0].strip()
                ],
                "organika": str(payload.get("organika") or "—").strip(),
                "pulapki": [x.strip() for x in str(payload.get("pulapki") or "").split("\n") if x.strip()][:4],
                "roznica_systemowa": "",
                "legenda_s1": {"skroty": {}, "pojecia": {}},
                "legenda_s2": {"skroty": {}, "pojecia": {}},
                "legenda_s3": {"skroty": {}, "pojecia": {}},
                "is_custom": True,
            }
            self.custom_fiszki.append(card)
            self.fiszki = self.base_fiszki + self.custom_fiszki
            _atomic_write_json(self.custom_fiszki_path, self.custom_fiszki)
            return card

    def delete_custom_card(self, card_id: str) -> bool:
        with self._lock:
            before = len(self.custom_fiszki)
            self.custom_fiszki = [c for c in self.custom_fiszki if c.get("id") != card_id]
            if len(self.custom_fiszki) == before:
                return False
            self.fiszki = self.base_fiszki + self.custom_fiszki
            _atomic_write_json(self.custom_fiszki_path, self.custom_fiszki)
            return True

    def save_note_template(self, title: str, body: str) -> List[Dict[str, str]]:
        with self._lock:
            t = (title or "").strip()[:80] or "Notatka"
            b = (body or "").strip()[:2400]
            note_id = hashlib.sha1(t.encode("utf-8")).hexdigest()[:8]
            self.notes_lib = [n for n in self.notes_lib if n.get("id") != note_id]
            self.notes_lib.insert(0, {"id": note_id, "title": t, "body": b})
            self.notes_lib = self.notes_lib[:20]
            _atomic_write_json(self.notes_lib_path, self.notes_lib)
            return list(self.notes_lib)

    def delete_note_template(self, note_id: str) -> List[Dict[str, str]]:
        with self._lock:
            self.notes_lib = [n for n in self.notes_lib if n.get("id") != note_id]
            _atomic_write_json(self.notes_lib_path, self.notes_lib)
            return list(self.notes_lib)

    def set_priorities(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self._lock:
            pr = []
            for item in (items or [])[:3]:
                if isinstance(item, dict):
                    pr.append({"text": str(item.get("text") or "").strip()[:120], "done": bool(item.get("done", False))})
            while len(pr) < 3:
                pr.append({"text": "", "done": False})
            self.state["priorities"] = pr
            self._save_runtime()
            return pr

    def _get_countdown_info(self, today: dt.date) -> Optional[Dict[str, Any]]:
        if not self.state.get("countdown_enabled"):
            return None
        d_str = str(self.state.get("countdown_date") or "").strip()
        if not d_str:
            return None
        try:
            target = dt.date.fromisoformat(d_str)
        except ValueError:
            return None
        return {
            "label": str(self.state.get("countdown_label") or "Egzamin").strip()[:32],
            "date": d_str,
            "days": (target - today).days,
        }

    # ------------------------------------------------------------------
    # Mode, cards, notes, settings
    # ------------------------------------------------------------------
    def set_mode(self, mode: str) -> str:
        if mode not in VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode}")
        with self._lock:
            if self.state["mode"] != mode:
                self.state["mode"] = mode
                self.state["refresh_epoch"] += 1
            if mode == "auto":
                self.state["pomodoro"]["active"] = False
                self.state["pomodoro"]["status"] = "idle"
                self.state["pomodoro"]["last_tick_ts"] = None
                self._pomo_last_tick_mono = None
            self._save_runtime()
            return mode

    def _restart_current_card_locked(self) -> None:
        """Restart timing from slide 1 of the card now on screen (call before changing the interval)."""
        now_mono = time.monotonic()
        if not self.is_paused():
            rot = max(30, int(self.state.get("rotation_seconds", 180)))
            steps_elapsed = int(max(0.0, now_mono - self._card_anchor_mono) // rot)
            self.state["card_offset"] = int(self.state.get("card_offset", 0)) + steps_elapsed
        self._card_anchor_mono = now_mono
        self._slide_offset = 0
        self._slide_anchor_mono = now_mono

    def step_card(self, delta: int) -> None:
        with self._lock:
            rot = max(30, int(self.state.get("rotation_seconds", 180)))
            now_mono = time.monotonic()
            steps_elapsed = int(max(0.0, now_mono - self._card_anchor_mono) // rot)
            self.state["card_offset"] = int(self.state.get("card_offset", 0)) + steps_elapsed + delta
            self._card_anchor_mono = now_mono
            self._slide_offset = 0
            self._slide_anchor_mono = now_mono
            self._save_runtime()

    def step_slide(self, delta: int = 1) -> int:
        with self._lock:
            rot = max(30, int(self.state.get("rotation_seconds", 180)))
            now_mono = time.monotonic()
            in_card_elapsed = max(0.0, now_mono - self._slide_anchor_mono)
            auto_slide = int(in_card_elapsed // (rot / 3.0)) % 3
            self._slide_offset = (auto_slide + self._slide_offset + delta) % 3
            self._slide_anchor_mono = now_mono
            return self._slide_offset + 1

    def set_hard_cards(self, cards: List[Any]) -> int:
        if not isinstance(cards, list):
            raise ValueError("cards must be a list")
        with self._lock:
            self.hard_cards = cards
            _atomic_write_json(self.hard_cards_path, self.hard_cards)
            self.state["refresh_epoch"] += 1
            self._save_runtime()
            return len(self._resolve_hard_cards())

    def toggle_hard_card_id(self, card_id: str) -> bool:
        with self._lock:
            resolved_ids = [c.get("id") for c in self._resolve_hard_cards()]
            if card_id in resolved_ids:
                new_list = [
                    item for item in self.hard_cards
                    if not (item == card_id or (isinstance(item, dict) and item.get("id") == card_id))
                ]
                self.set_hard_cards(new_list)
                return False
            by_id = {c.get("id"): c for c in self.fiszki}
            if card_id in by_id:
                new_list = list(self.hard_cards) + [by_id[card_id]]
                self.set_hard_cards(new_list)
                return True
            return False

    def toggle_mastered(self, card_id: str) -> bool:
        with self._lock:
            mastered = set(self.state.get("mastered_ids", []))
            if card_id in mastered:
                mastered.remove(card_id)
                is_now = False
            else:
                mastered.add(card_id)
                is_now = True
            self.state["mastered_ids"] = sorted(mastered)
            self._save_runtime()
            return is_now

    def update_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if "card_layout" in payload:
                val = str(payload["card_layout"]).strip()
                if val in ("slides", "single"):
                    self._restart_current_card_locked()
                    self.state["card_layout"] = val
            if "rotation_seconds" in payload:
                val = int(payload["rotation_seconds"])
                self._restart_current_card_locked()
                self.state["rotation_seconds"] = max(30, min(1800, val))
            if "plan_start_date" in payload and payload["plan_start_date"]:
                dt.date.fromisoformat(str(payload["plan_start_date"]))
                self.state["plan_start_date"] = str(payload["plan_start_date"])
            if "plan_day_override" in payload:
                v = payload["plan_day_override"]
                if v in (None, "", 0, "auto"):
                    self.state["plan_day_override"] = None
                else:
                    self.state["plan_day_override"] = max(1, min(30, int(v)))
            if "schedule" in payload and isinstance(payload["schedule"], dict):
                sc = dict(self.state.get("schedule") or {})
                for k in ("gospel_start", "gospel_end", "psalm_start", "psalm_end", "night_start", "night_end"):
                    if k in payload["schedule"]:
                        sc[k] = max(0, min(24, int(payload["schedule"][k])))
                self.state["schedule"] = sc
            if "rest_days" in payload and isinstance(payload["rest_days"], list):
                self.state["rest_days"] = sorted({int(x) for x in payload["rest_days"] if 0 <= int(x) <= 6})
            if "enabled_categories" in payload and isinstance(payload["enabled_categories"], list):
                self.state["enabled_categories"] = [str(x).strip() for x in payload["enabled_categories"] if str(x).strip()]
            if "slide_durations" in payload and isinstance(payload["slide_durations"], list) and len(payload["slide_durations"]) == 3:
                self.state["slide_durations"] = [max(0, min(600, int(x))) for x in payload["slide_durations"]]
            if "hide_legend" in payload:
                self.state["hide_legend"] = bool(payload["hide_legend"])
            if "auto_flash_every" in payload:
                self.state["auto_flash_every"] = max(0, min(100, int(payload["auto_flash_every"])))
            if "font_scale" in payload:
                self.state["font_scale"] = max(0.85, min(1.15, float(payload["font_scale"])))
            if "orientation" in payload and payload["orientation"] in ("landscape", "portrait"):
                self.state["orientation"] = payload["orientation"]
            if "night_invert" in payload:
                self.state["night_invert"] = bool(payload["night_invert"])
            if "countdown_enabled" in payload:
                self.state["countdown_enabled"] = bool(payload["countdown_enabled"])
            if "countdown_label" in payload:
                self.state["countdown_label"] = str(payload["countdown_label"]).strip()[:32]
            if "countdown_date" in payload:
                self.state["countdown_date"] = str(payload["countdown_date"]).strip()[:10]
            if "priorities_rotate_min" in payload:
                self.state["priorities_rotate_min"] = max(0, min(15, int(payload["priorities_rotate_min"])))
            self._save_runtime()
            return {
                "card_layout": self.state["card_layout"],
                "rotation_seconds": self.state["rotation_seconds"],
                "plan_start_date": self.state["plan_start_date"],
                "plan_day_override": self.state["plan_day_override"],
            }

    def set_note(self, title: str, body: str, show_now: bool = True) -> None:
        with self._lock:
            self.state["note"] = {
                "title": (title or "Notatka / Akordy").strip()[:80],
                "body": (body or "").strip()[:3000],
            }
            if show_now:
                self.state["pomodoro"]["active"] = False
                self._pomo_last_tick_mono = None
                self.state["mode"] = "note"
                self.state["refresh_epoch"] += 1
            self._save_runtime()

    def trigger_full_refresh(self) -> int:
        with self._lock:
            self.state["refresh_epoch"] += 1
            self._save_runtime()
            return int(self.state["refresh_epoch"])

    # ------------------------------------------------------------------
    # Unified GET /api/state response
    # ------------------------------------------------------------------
    def _in_hour_window(self, h: int, start: int, end: int) -> bool:
        if start == end:
            return False
        if start < end:
            return start <= h < end
        return h >= start or h < end

    def _scheduled_view_for_hour(self, hour: int, now: Optional[dt.datetime] = None) -> str:
        sc = self.state.get("schedule") if isinstance(self.state.get("schedule"), dict) else {}
        ns, ne = int(sc.get("night_start", 0)), int(sc.get("night_end", 8))
        gs, ge = int(sc.get("gospel_start", 8)), int(sc.get("gospel_end", 9))
        ps, pe = int(sc.get("psalm_start", 23)), int(sc.get("psalm_end", 24))
        if self._in_hour_window(hour, ns, ne):
            return "night"
        if self._in_hour_window(hour, gs, ge):
            return "gospel"
        if self._in_hour_window(hour, ps, pe):
            return "psalm"
        if now is not None:
            rest_days = self.state.get("rest_days") or []
            if now.weekday() in rest_days:
                return ("gospel", "night", "psalm")[(hour // 2) % 3]
            pr_min = int(self.state.get("priorities_rotate_min", 0) or 0)
            if pr_min > 0 and now.minute < pr_min:
                if any(str(p.get("text") or "").strip() for p in (self.state.get("priorities") or [])):
                    return "priorities"
        return "flashcards"

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            self._advance_pomodoro_locked()
            now = self._now()
            today = now.date()
            plan_day = self._get_plan_day(today)
            now_mono = time.monotonic()
            if self.state["mode"] == "guest":
                if self._guest_until_midnight and self._guest_start_date and today.isoformat() != self._guest_start_date:
                    self._guest_until_midnight = False
                    self.state["mode"] = "auto"
                elif self._guest_until_mono > 0 and now_mono >= self._guest_until_mono:
                    self._guest_until_mono = 0.0
                    self.state["mode"] = "auto"
            mode = self.state["mode"]
            p = self.state["pomodoro"]

            hour_key = now.strftime("%Y-%m-%d-%H")
            if self.state.get("last_refresh_hour") and self.state["last_refresh_hour"] != hour_key:
                self.state["refresh_epoch"] += 1
            self.state["last_refresh_hour"] = hour_key

            if p["active"]:
                view = "pomodoro"
            elif mode == "auto":
                view = self._scheduled_view_for_hour(now.hour, now)
            elif mode in ("daily_pool", "hard_only", "mixed"):
                view = "flashcards"
            else:
                view = mode  # gospel | psalm | night | note

            if self.state.get("last_view_key") and self.state["last_view_key"] != view:
                self.state["refresh_epoch"] += 1
            self.state["last_view_key"] = view

            header_mode_map = {
                "gospel": "CZYTANIE DNIA",
                "flashcards": "RÓŻNICOWANIE",
                "psalm": "PSALM DNIA",
                "night": "TRYB NOCNY",
                "note": "NOTATKA",
                "guest": "TRYB DYSKRETNY",
                "priorities": "3 PRIORYTETY",
                "pomodoro": f"POMODORO [{p['block']}/{p['total_blocks']}]",
            }

            content: Dict[str, Any] = {}
            hard_ids = {c.get("id") for c in self._resolve_hard_cards()}
            mastered_ids = set(self.state.get("mastered_ids", []))

            if view == "flashcards":
                pool_info = self._get_active_cards(mode, plan_day, today)
                cards = pool_info["cards"]
                enabled_cats = self.state.get("enabled_categories") or []
                if enabled_cats:
                    filtered = [c for c in cards if str(c.get("dzial") or "").strip() in enabled_cats]
                    if filtered:
                        cards = filtered
                rot = max(30, int(self.state.get("rotation_seconds", 180)))
                if self.is_paused():
                    steps_elapsed = 0
                else:
                    elapsed = max(0.0, now_mono - self._card_anchor_mono)
                    steps_elapsed = int(elapsed // rot)
                idx = (int(self.state.get("card_offset", 0)) + steps_elapsed) % len(cards) if cards else 0
                card = cards[idx] if cards else None
                has_system_diff = bool(card and str(card.get("uwaga_systemowa", "") or card.get("roznica_systemowa", "")).strip())
                layout = self.state.get("card_layout", "slides")
                if layout == "slides":
                    if self.is_paused():
                        slide = (self._slide_offset % 3) + 1
                    else:
                        durs = self.state.get("slide_durations") or [0, 0, 0]
                        if all(isinstance(x, int) and x > 0 for x in durs):
                            total_cycle = sum(durs)
                            pos = max(0.0, now_mono - self._slide_anchor_mono) % total_cycle
                            if pos < durs[0]:
                                auto_slide = 0
                            elif pos < durs[0] + durs[1]:
                                auto_slide = 1
                            else:
                                auto_slide = 2
                        else:
                            in_slide_elapsed = max(0.0, now_mono - self._slide_anchor_mono)
                            auto_slide = int(in_slide_elapsed // (rot / 3.0)) % 3
                        slide = ((auto_slide + self._slide_offset) % 3) + 1
                    total_slides = 3
                else:
                    slide = 1
                    total_slides = 1
                content = {
                    "card": card,
                    "index": idx + 1 if cards else 0,
                    "total": len(cards),
                    "slide": slide,
                    "total_slides": total_slides,
                    "card_layout": layout,
                    "phase_label": pool_info["phase_label"],
                    "is_hard": bool(card and card.get("id") in hard_ids),
                    "is_mastered": bool(card and card.get("id") in mastered_ids),
                    "has_system_diff": has_system_diff,
                }
            elif view == "gospel":
                lit = self.liturgy.get_for_date(today, non_blocking=True)
                content = lit["gospel"]
            elif view == "psalm":
                lit = self.liturgy.get_for_date(today, non_blocking=True)
                content = lit["psalm"]
            elif view in ("night", "guest"):
                if self.quotes:
                    q_idx = (today.toordinal() + (now.hour // 4) + int(self.state.get("quote_offset", 0))) % len(self.quotes)
                    quote = self.quotes[q_idx]
                else:
                    quote = {"tekst": "W pokoju się położę i zaraz zasnę.", "autor": "Psalm 4, 9"}
                content = {"quote": quote}
            elif view == "priorities":
                content = {"items": list(self.state.get("priorities") or [])}
            elif view == "note":
                content = dict(self.state.get("note", {}))
            elif view == "pomodoro":
                rem_sec = int(p["remaining_seconds"])
                rem_min = (rem_sec + 59) // 60 if rem_sec > 0 else 0
                content = {
                    "block": p["block"],
                    "total_blocks": p["total_blocks"],
                    "phase": p["phase"],
                    "status": p["status"],
                    "task_name": p["task_name"],
                    "remaining_minutes": rem_min,
                    "work_minutes": p["work_minutes"],
                    "break_minutes": p["break_minutes"],
                }

            return {
                "clock": {
                    "time": now.strftime("%H:%M"),
                    "date": now.strftime("%d.%m.%Y"),
                    "weekday": ["Pn", "Wt", "Śr", "Cz", "Pt", "Sb", "Nd"][now.weekday()],
                },
                "view": view,
                "mode": mode,
                "card_layout": self.state.get("card_layout", "slides"),
                "header_label": header_mode_map.get(view, "E-INK"),
                "plan_day": plan_day,
                "plan_start_date": self.state["plan_start_date"],
                "plan_day_override": self.state["plan_day_override"],
                "rotation_seconds": self.state["rotation_seconds"],
                "paused": self.is_paused(),
                "hide_legend": bool(self.state.get("hide_legend", False)),
                "auto_flash_every": int(self.state.get("auto_flash_every", 0) or 0),
                "font_scale": float(self.state.get("font_scale", 1.0) or 1.0),
                "orientation": self.state.get("orientation", "landscape"),
                "night_invert": bool(self.state.get("night_invert", False)),
                "schedule": dict(self.state.get("schedule") or {}),
                "rest_days": list(self.state.get("rest_days") or []),
                "enabled_categories": list(self.state.get("enabled_categories") or []),
                "all_categories": self.get_categories(),
                "slide_durations": list(self.state.get("slide_durations") or [0, 0, 0]),
                "countdown": self._get_countdown_info(today),
                "countdown_settings": {
                    "enabled": bool(self.state.get("countdown_enabled", False)),
                    "label": str(self.state.get("countdown_label") or "Egzamin"),
                    "date": str(self.state.get("countdown_date") or ""),
                },
                "priorities": list(self.state.get("priorities") or []),
                "priorities_rotate_min": int(self.state.get("priorities_rotate_min", 0) or 0),
                "notes_lib": list(self.notes_lib),
                "custom_cards_count": len(self.custom_fiszki),
                "refresh_epoch": self.state["refresh_epoch"],
                "hard_count": len(hard_ids),
                "mastered_count": len(mastered_ids),
                "total_cards": len(self.fiszki),
                "pomodoro": {
                    "active": p["active"],
                    "status": p["status"],
                    "phase": p["phase"],
                    "block": p["block"],
                    "total_blocks": p["total_blocks"],
                    "work_minutes": p["work_minutes"],
                    "break_minutes": p["break_minutes"],
                    "task_name": p["task_name"],
                    "remaining_minutes": (int(p["remaining_seconds"]) + 59) // 60 if int(p["remaining_seconds"]) > 0 else 0,
                },
                "note": dict(self.state.get("note", {})),
                "content": content,
            }

    def list_cards_summary(self) -> List[Dict[str, Any]]:
        with self._lock:
            hard_ids = {c.get("id") for c in self._resolve_hard_cards()}
            mastered_ids = set(self.state.get("mastered_ids", []))
            return [
                {
                    "id": c.get("id"),
                    "tytul": c.get("tytul"),
                    "dzial": c.get("dzial"),
                    "is_hard": c.get("id") in hard_ids,
                    "is_mastered": c.get("id") in mastered_ids,
                    "has_system_diff": bool(str(c.get("uwaga_systemowa", "")).strip()),
                }
                for c in self.fiszki
            ]
