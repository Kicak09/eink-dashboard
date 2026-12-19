"""Core state engine for the E-Ink Dashboard.

Manages:
- Daily schedule (08-09 Gospel, 09-23 Flashcards, 23-00 Psalm, 00-08 Night)
- 30-day sliding window plan over fiszki.json + trudne_karty.json
- Pomodoro timer (4 blocks x 25/5 min, editable) and USB button gestures
- Quick notes / chords overlay
- Anti-ghosting full-refresh epoch counter
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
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
}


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
        self.runtime_path = self.data_dir / "runtime_state.json"

        self.liturgy = LiturgyService(self.cache_dir)
        self._lock = threading.RLock()

        self.fiszki: List[Dict[str, Any]] = self._load_json(self.fiszki_path, [])
        self.hard_cards: List[Dict[str, Any]] = self._load_json(self.hard_cards_path, [])
        self.quotes: List[Dict[str, str]] = self._load_json(self.quotes_path, [])

        today_str = self._now().date().isoformat()
        defaults: Dict[str, Any] = {
            "mode": "auto",
            "card_layout": "slides",  # "slides" (2-slide large text) | "single" (1-screen compact)
            "rotation_seconds": 180,
            "plan_start_date": today_str,
            "plan_day_override": None,
            "card_offset": 0,
            "card_anchor_ts": time.time(),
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
        }

        saved = self._load_json(self.runtime_path, {})
        self.state: Dict[str, Any] = self._merge_defaults(defaults, saved)
        self._save_runtime()

    @staticmethod
    def _merge_defaults(defaults: Dict[str, Any], saved: Any) -> Dict[str, Any]:
        if not isinstance(saved, dict):
            return defaults
        out = dict(defaults)
        for k, v in saved.items():
            if k in out and isinstance(out[k], dict) and isinstance(v, dict):
                merged = dict(out[k])
                merged.update(v)
                out[k] = merged
            else:
                out[k] = v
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

    def _save_runtime(self) -> None:
        tmp = self.runtime_path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self.state, fh, ensure_ascii=False, indent=2)
            tmp.replace(self.runtime_path)
        except OSError:
            pass

    def _now(self) -> dt.datetime:
        return dt.datetime.now(TZ)

    # ------------------------------------------------------------------
    # 30-day plan and card pool logic
    # ------------------------------------------------------------------
    def _get_plan_day(self, today: dt.date) -> int:
        override = self.state.get("plan_day_override")
        if isinstance(override, int) and 1 <= override <= 30:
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
                len(c.get("pulapki", [])),
                len(c.get("odroznic", [])),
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
            # Days 1-20: ~10 cards/day (5 new + 5 review from previous day)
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
            # Days 21-25: 12-15 hardest cards
            pool = list(hard_resolved)
            seen = {c.get("id") for c in pool}
            for card in self._hardest_builtin_cards(15):
                if len(pool) >= 15:
                    break
                if card.get("id") not in seen:
                    seen.add(card.get("id"))
                    pool.append(card)
            return {"cards": pool[:15], "phase_label": f"Dzień {plan_day}/30 • 15 najtrudniejszych (pułapki)"}

        # Days 26-30: full base (excluding mastered), deterministic daily shuffle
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
    # Pomodoro timer engine
    # ------------------------------------------------------------------
    def _advance_pomodoro_locked(self) -> None:
        p = self.state["pomodoro"]
        if not p["active"] or p["status"] != "running" or not p["last_tick_ts"]:
            return

        now_ts = time.time()
        elapsed = max(0.0, now_ts - float(p["last_tick_ts"]))
        p["last_tick_ts"] = now_ts
        remaining = float(p["remaining_seconds"]) - elapsed

        while remaining <= 0 and p["status"] == "running":
            if p["phase"] == "work":
                if p["block"] >= p["total_blocks"]:
                    p["remaining_seconds"] = 0
                    p["status"] = "finished"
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
                    p["last_tick_ts"] = time.time()
                    self.state["refresh_epoch"] += 1
                elif p["status"] == "running":
                    p["status"] = "paused"
                    p["last_tick_ts"] = None
                elif p["status"] == "paused":
                    p["status"] = "running"
                    p["last_tick_ts"] = time.time()

            elif action == "start":
                p["active"] = True
                if p["status"] in ("idle", "finished"):
                    p["phase"] = "work"
                    p["block"] = 1
                    p["remaining_seconds"] = p["work_minutes"] * 60
                p["status"] = "running"
                p["last_tick_ts"] = time.time()
                self.state["refresh_epoch"] += 1

            elif action == "pause":
                if p["status"] == "running":
                    p["status"] = "paused"
                    p["last_tick_ts"] = None

            elif action == "reset_block":
                if p["active"]:
                    dur = p["work_minutes"] if p["phase"] == "work" else p["break_minutes"]
                    p["remaining_seconds"] = dur * 60
                    if p["status"] == "finished":
                        p["status"] = "paused"
                    if p["status"] == "running":
                        p["last_tick_ts"] = time.time()

            elif action == "step_back":
                if p["active"]:
                    if p["phase"] == "break":
                        p["phase"] = "work"
                    elif p["block"] > 1:
                        p["block"] -= 1
                        p["phase"] = "work"
                    p["remaining_seconds"] = p["work_minutes"] * 60
                    if p["status"] == "running":
                        p["last_tick_ts"] = time.time()
                else:
                    self.step_card(-1)

            elif action == "stop":
                p["active"] = False
                p["status"] = "idle"
                p["phase"] = "work"
                p["block"] = 1
                p["remaining_seconds"] = p["work_minutes"] * 60
                p["last_tick_ts"] = None
                self.state["refresh_epoch"] += 1

            self._save_runtime()
            return dict(p)

    def handle_button(self, gesture: str) -> Dict[str, Any]:
        """Hardware/keyboard gesture mapping per spec section 7."""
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
            self._save_runtime()
            return mode

    def step_card(self, delta: int) -> None:
        with self._lock:
            self.state["card_offset"] = int(self.state.get("card_offset", 0)) + delta
            self.state["card_anchor_ts"] = time.time()
            self._save_runtime()

    def set_hard_cards(self, cards: List[Any]) -> int:
        with self._lock:
            self.hard_cards = cards
            tmp = self.hard_cards_path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self.hard_cards, fh, ensure_ascii=False, indent=2)
            tmp.replace(self.hard_cards_path)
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
                    self.state["card_layout"] = val
                    self.state["card_anchor_ts"] = time.time()
            if "rotation_seconds" in payload:
                val = int(payload["rotation_seconds"])
                self.state["rotation_seconds"] = max(30, min(1800, val))
                self.state["card_anchor_ts"] = time.time()
            if "plan_start_date" in payload and payload["plan_start_date"]:
                dt.date.fromisoformat(str(payload["plan_start_date"]))
                self.state["plan_start_date"] = str(payload["plan_start_date"])
            if "plan_day_override" in payload:
                v = payload["plan_day_override"]
                if v in (None, "", 0, "auto"):
                    self.state["plan_day_override"] = None
                else:
                    self.state["plan_day_override"] = max(1, min(30, int(v)))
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
    def _scheduled_view_for_hour(self, hour: int) -> str:
        if 8 <= hour < 9:
            return "gospel"
        if 9 <= hour < 23:
            return "flashcards"
        if 23 <= hour < 24:
            return "psalm"
        return "night"

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            self._advance_pomodoro_locked()
            now = self._now()
            today = now.date()
            plan_day = self._get_plan_day(today)
            mode = self.state["mode"]
            p = self.state["pomodoro"]

            # Hourly anti-ghosting full refresh bump
            hour_key = now.strftime("%Y-%m-%d-%H")
            if self.state.get("last_refresh_hour") and self.state["last_refresh_hour"] != hour_key:
                self.state["refresh_epoch"] += 1
            self.state["last_refresh_hour"] = hour_key

            if p["active"]:
                view = "pomodoro"
            elif mode == "auto":
                view = self._scheduled_view_for_hour(now.hour)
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
                "pomodoro": f"POMODORO [{p['block']}/{p['total_blocks']}]",
            }

            content: Dict[str, Any] = {}
            hard_ids = {c.get("id") for c in self._resolve_hard_cards()}
            mastered_ids = set(self.state.get("mastered_ids", []))

            if view == "flashcards":
                pool_info = self._get_active_cards(mode, plan_day, today)
                cards = pool_info["cards"]
                rot = max(30, int(self.state.get("rotation_seconds", 180)))
                anchor = float(self.state.get("card_anchor_ts", time.time()))
                elapsed = max(0.0, time.time() - anchor)
                steps_elapsed = int(elapsed // rot)
                idx = (int(self.state.get("card_offset", 0)) + steps_elapsed) % len(cards) if cards else 0
                card = cards[idx] if cards else None
                has_system_diff = bool(card and str(card.get("uwaga_systemowa", "")).strip())
                layout = self.state.get("card_layout", "slides")
                if layout == "slides":
                    in_card_elapsed = elapsed % rot
                    slide = 1 if in_card_elapsed < (rot / 2.0) else 2
                    total_slides = 2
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
                lit = self.liturgy.get_for_date(today)
                content = lit["gospel"]
            elif view == "psalm":
                lit = self.liturgy.get_for_date(today)
                content = lit["psalm"]
            elif view == "night":
                if self.quotes:
                    q_idx = (today.toordinal() * 24 + now.hour) % len(self.quotes)
                    quote = self.quotes[q_idx]
                else:
                    quote = {"tekst": "Dobranoc.", "autor": ""}
                content = {"quote": quote}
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
