"""Lightweight Swiss-Editorial Pillow renderer for Raspberry Pi Zero W (armv6l).

Full-display adaptive typography edition (v2.5):
- Polls GET http://127.0.0.1:8080/api/state
- Renders high-contrast 8-bit grayscale ("L") PNGs scaled to native HDMI resolution
- Dynamically fits font sizes on every view (Flashcards 3-slide ICD-11, Gospel,
  Psalm, Night Scripture, Pomodoro, Note) so the 10.1" display is utilized fully
- Atomic PID-scoped writes with strictly increasing mtime + synchronized anti-ghosting
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("eink.renderer")

STATE_URL = os.environ.get("EINK_STATE_URL", "http://127.0.0.1:8080/api/state")
OUT_PATH = Path(os.environ.get("EINK_OUT", "/run/eink-kiosk/frame.png"))
FEH_PID_FILE = Path(os.environ.get("EINK_FEH_PID_FILE", "/run/eink-kiosk/feh.pid"))
POLL_INTERVAL = max(1.0, float(os.environ.get("EINK_POLL_INTERVAL", "2.0")))
FLASH_HOLD_SEC = 0.60

WIDTH = max(640, min(3840, int(os.environ.get("EINK_W", "1920") or "1920")))
HEIGHT = max(480, min(2160, int(os.environ.get("EINK_H", "1080") or "1080")))

WHITE = 255
BLACK = 0
GRAY_LINE = 110

FONT_PATHS = {
    "sans": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ],
    "sans_bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ],
    "serif": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    ],
    "serif_bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf",
    ],
    "serif_italic": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
    ],
    "mono": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    ],
}

_FONT_CACHE: Dict[Tuple[str, int], Any] = {}
_WARNED_MISSING_TTF = False


def safe_text(val: Any, fallback: str = "") -> str:
    if val is None:
        return fallback
    txt = " ".join(str(val).replace("\r", " ").replace("\n", " ").split())
    return txt if txt else fallback


def get_font(style: str, size: int) -> Any:
    global _WARNED_MISSING_TTF
    sz = max(10, int(round(size)))
    key = (style, sz)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    candidates = FONT_PATHS.get(style, FONT_PATHS["sans"]) + FONT_PATHS["sans"]
    for path in candidates:
        if os.path.exists(path):
            try:
                fnt = ImageFont.truetype(path, sz)
                _FONT_CACHE[key] = fnt
                return fnt
            except OSError:
                continue

    if not _WARNED_MISSING_TTF:
        logger.error("No TrueType fonts found! Falling back to Pillow default font.")
        _WARNED_MISSING_TTF = True

    try:
        fnt = ImageFont.load_default(size=sz)
    except TypeError:
        fnt = ImageFont.load_default()
    _FONT_CACHE[key] = fnt
    return fnt


def text_w(draw: ImageDraw.ImageDraw, text: Any, font: Any) -> float:
    s = safe_text(text)
    if not s:
        return 0.0
    try:
        return float(draw.textlength(s, font=font))
    except Exception:
        bbox = draw.textbbox((0, 0), s, font=font)
        return float(max(0, bbox[2] - bbox[0]))


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: Any,
    font: Any,
    max_w: float,
    max_lines: Optional[int] = None,
    preserve_blank_lines: bool = True,
) -> List[str]:
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    max_w = max(40.0, float(max_w))
    out: List[str] = []

    for para in raw.split("\n"):
        words = para.split()
        if not words:
            if preserve_blank_lines and out and out[-1] != "":
                out.append("")
            continue
        cur = ""
        for word in words:
            candidate = f"{cur} {word}".strip() if cur else word
            if text_w(draw, candidate, font) <= max_w:
                cur = candidate
                continue
            if cur:
                out.append(cur)
                cur = ""
            if text_w(draw, word, font) <= max_w:
                cur = word
            else:
                chunk = ""
                for ch in word:
                    if chunk and text_w(draw, chunk + ch, font) > max_w:
                        out.append(chunk)
                        chunk = ch
                    else:
                        chunk += ch
                cur = chunk
        if cur:
            out.append(cur)

    while out and out[-1] == "":
        out.pop()

    if max_lines is not None and len(out) > max_lines:
        out = out[:max_lines]
        last = out[-1].rstrip(" .,;:")
        ell = "…"
        while last and text_w(draw, last + ell, font) > max_w:
            last = last[:-1]
        out[-1] = (last + ell) if last else ell

    return out


def line_height(font: Any, factor: float = 1.32) -> int:
    try:
        ascent, descent = font.getmetrics()
        return max(14, int(round((ascent + descent) * factor)))
    except Exception:
        return 24


def truncate_line(draw: ImageDraw.ImageDraw, text: Any, font: Any, max_w: float) -> str:
    s = safe_text(text)
    if text_w(draw, s, font) <= max_w:
        return s
    ell = "…"
    while s and text_w(draw, s + ell, font) > max_w:
        s = s[:-1]
    return (s + ell) if s else ell


def draw_header(draw: ImageDraw.ImageDraw, state: Dict[str, Any], w: int, s: float, is_night: bool) -> int:
    hdr_h = int(round(52 * s))
    pad_x = int(round(36 * s))
    clock = state.get("clock") if isinstance(state.get("clock"), dict) else {}
    t_str = safe_text(clock.get("time"), "--:--")
    wk = safe_text(clock.get("weekday"), "")
    d_str = safe_text(clock.get("date"), "")
    date_full = f"{wk}, {d_str}".strip(", ")
    mode_str = safe_text(state.get("header_label"), "E-INK").upper()

    f_time = get_font("sans_bold", int(round(28 * s)))
    f_date = get_font("sans", int(round(19 * s)))
    f_mode = get_font("sans_bold", int(round(17 * s)))

    cy = hdr_h // 2
    draw.text((pad_x, cy), t_str, fill=BLACK, font=f_time, anchor="lm")
    tw = text_w(draw, t_str, f_time)
    cd = state.get("countdown") if isinstance(state.get("countdown"), dict) else None
    cd_str = ""
    if cd and not is_night:
        days = int(cd.get("days", 0))
        lbl = safe_text(cd.get("label"), "Egzamin")
        cd_str = f" · {lbl}: {days} dni" if days >= 0 else f" · {lbl}: minęło"
    if date_full or cd_str:
        draw.text((pad_x + int(tw) + int(round(18 * s)), cy + int(round(2 * s))), date_full + cd_str, fill=BLACK, font=f_date, anchor="lm")

    if not is_night and mode_str:
        draw.text((w - pad_x, cy), mode_str, fill=BLACK, font=f_mode, anchor="rm")
        draw.line([(0, hdr_h), (w, hdr_h)], fill=BLACK, width=max(1, int(round(1.5 * s))))

    return hdr_h


def draw_section_label(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, label: str, s: float) -> int:
    f_sec = get_font("sans_bold", int(round(15.5 * s)))
    txt = safe_text(label).upper()
    draw.text((x, y), truncate_line(draw, txt, f_sec, width), fill=BLACK, font=f_sec)
    lh = line_height(f_sec, 1.15)
    line_y = y + lh + int(round(4 * s))
    draw.line([(x, line_y), (x + width, line_y)], fill=BLACK, width=max(2, int(round(2 * s))))
    return line_y + int(round(12 * s))


def draw_legend_zone(
    draw: ImageDraw.ImageDraw,
    x: int,
    y_bottom: int,
    width: int,
    legend: Dict[str, Any],
    s: float,
) -> int:
    """Dedicated bottom legend split into SKRÓTY and POJĘCIA."""
    skroty = legend.get("skroty") if isinstance(legend.get("skroty"), dict) else {}
    pojecia = legend.get("pojecia") if isinstance(legend.get("pojecia"), dict) else {}
    if not skroty and not pojecia:
        return y_bottom

    f_lbl = get_font("sans_bold", int(round(17 * s)))
    f_txt = get_font("sans", int(round(19.5 * s)))
    lh_txt = line_height(f_txt, 1.28)
    pad_v = int(round(13 * s))
    line_gap = int(round(10 * s))
    lbl_w = int(round(126 * s))

    rows: List[Tuple[str, List[str]]] = []
    if skroty:
        s_str = " · ".join(f"{safe_text(k)} = {safe_text(v)}" for k, v in skroty.items() if safe_text(k))
        if s_str:
            wrapped = wrap_text(draw, s_str, f_txt, max(120.0, width - lbl_w - int(round(20 * s))), max_lines=3, preserve_blank_lines=False)
            rows.append(("SKRÓTY", wrapped))
    if pojecia:
        p_str = " · ".join(f"{safe_text(k)} = {safe_text(v)}" for k, v in pojecia.items() if safe_text(k))
        if p_str:
            wrapped = wrap_text(draw, p_str, f_txt, max(120.0, width - lbl_w - int(round(20 * s))), max_lines=4, preserve_blank_lines=False)
            rows.append(("POJĘCIA", wrapped))

    if not rows:
        return y_bottom

    total_h = pad_v * 2
    for idx, (_, wlines) in enumerate(rows):
        total_h += max(1, len(wlines)) * lh_txt
        if idx < len(rows) - 1:
            total_h += line_gap

    top_y = y_bottom - total_h
    draw.rectangle([x, top_y, x + width, y_bottom], outline=BLACK, width=max(2, int(round(2 * s))))

    cy = top_y + pad_v
    for idx, (label, wlines) in enumerate(rows):
        draw.text((x + int(round(16 * s)), cy + int(round(2 * s))), label, fill=BLACK, font=f_lbl)
        for ln in wlines:
            draw.text((x + lbl_w + int(round(10 * s)), cy), ln, fill=BLACK, font=f_txt)
            cy += lh_txt
        if idx < len(rows) - 1:
            cy += line_gap // 2
            draw.line([(x + int(round(12 * s)), cy), (x + width - int(round(12 * s)), cy)], fill=GRAY_LINE, width=1)
            cy += line_gap - (line_gap // 2)

    return top_y


def draw_flashcard(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    """Adaptive full-display 3-slide ICD-11 flashcard renderer (10.1" wall display)."""
    pad_x = int(round(36 * s))
    pad_y = int(round(18 * s))
    content = state.get("content") if isinstance(state.get("content"), dict) else {}
    card = content.get("card") if isinstance(content.get("card"), dict) else None

    if not card:
        f_msg = get_font("sans", int(round(30 * s)))
        draw.text((w // 2, (top_y + h) // 2), "Brak fiszek do wyświetlenia.", fill=BLACK, font=f_msg, anchor="mm")
        return

    layout = safe_text(content.get("card_layout") or state.get("card_layout"), "slides")
    slide = int(content.get("slide") or 1)
    total_slides = int(content.get("total_slides") or 3)
    if layout != "slides":
        total_slides = 1

    y = top_y + pad_y
    inner_w = w - 2 * pad_x

    # Header: Title + black slide badge
    f_title = get_font("serif_bold", int(round(46 * s)))
    f_pill = get_font("sans_bold", int(round(19 * s)))
    pill_names = {1: "1 / 3 · CO TO JEST", 2: "2 / 3 · RÓŻNICOWANIE", 3: "3 / 3 · GABINET"}
    pill_w = 0
    if total_slides > 1:
        pill_txt = pill_names.get(slide, f"{slide} / {total_slides}")
        pill_pad_x = int(round(18 * s))
        pill_w = int(text_w(draw, pill_txt, f_pill)) + 2 * pill_pad_x
        pill_h = line_height(f_pill, 1.48)
        px1 = w - pad_x - pill_w
        py1 = y + int(round(4 * s))
        draw.rectangle([px1, py1, w - pad_x, py1 + pill_h], fill=BLACK)
        draw.text((px1 + pill_w // 2, py1 + pill_h // 2), pill_txt, fill=WHITE, font=f_pill, anchor="mm")

    title_max_w = inner_w - (pill_w + int(round(20 * s)) if pill_w else 0)
    title_str = safe_text(card.get("tytul"), "Fiszka")
    title_lines = wrap_text(draw, title_str, f_title, title_max_w, max_lines=1, preserve_blank_lines=False)
    tlh = line_height(f_title, 1.12)
    draw.text((pad_x, y), title_lines[0], fill=BLACK, font=f_title)
    y += tlh + int(round(4 * s))

    # Subtitle: Czas + Dział
    f_dur = get_font("sans_bold", int(round(23 * s)))
    f_dzial = get_font("sans_bold", int(round(18 * s)))
    dur_txt = "Czas (ICD-11): " + safe_text(card.get("czas_skrot"), "—")
    dzial_txt = safe_text(card.get("dzial"), "").upper()
    dzial_w = text_w(draw, dzial_txt, f_dzial)
    dur_max_w = max(200.0, inner_w - dzial_w - int(round(24 * s))) if dzial_txt else inner_w
    draw.text((pad_x, y), truncate_line(draw, dur_txt, f_dur, dur_max_w), fill=BLACK, font=f_dur)
    if dzial_txt:
        draw.text((w - pad_x, y + int(round(4 * s))), dzial_txt, fill=BLACK, font=f_dzial, anchor="ra")

    y += line_height(f_dur, 1.24) + int(round(8 * s))
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(3 * s))))
    y += int(round(18 * s))

    # Reserve bottom footer + dedicated legend zone
    f_foot = get_font("sans", int(round(16.5 * s)))
    f_foot_b = get_font("sans_bold", int(round(16.5 * s)))
    foot_h = line_height(f_foot, 1.35) + int(round(10 * s))
    foot_top = h - pad_y - foot_h

    if layout != "slides":
        # Merge skroty/pojecia for compact single-screen mode
        merged_skroty: Dict[str, str] = {}
        merged_pojecia: Dict[str, str] = {}
        for lk in ("legenda_s1", "legenda_s2"):
            ld = card.get(lk)
            if isinstance(ld, dict):
                if isinstance(ld.get("skroty"), dict):
                    merged_skroty.update(ld["skroty"])
                if isinstance(ld.get("pojecia"), dict):
                    merged_pojecia.update(ld["pojecia"])
        legend_data = {"skroty": dict(list(merged_skroty.items())[:4]), "pojecia": dict(list(merged_pojecia.items())[:2])}
    else:
        legend_key = f"legenda_s{slide}" if f"legenda_s{slide}" in card else "legenda_s1"
        legend_data = card.get(legend_key) if isinstance(card.get(legend_key), dict) else {}

    if state.get("hide_legend"):
        legend_top = foot_top - int(round(6 * s))
    else:
        legend_top = draw_legend_zone(draw, pad_x, foot_top - int(round(14 * s)), inner_w, legend_data, s)
    body_bottom = legend_top - int(round(16 * s))
    avail_h = max(120, body_bottom - y)

    if layout != "slides":
        # Compact 1-screen mode with full-height usage
        obraz_txt = safe_text(card.get("obraz") or card.get("tlo_organiczne"), "—")
        f_ob = get_font("serif", int(round(22 * s)))
        ob_lines = wrap_text(draw, obraz_txt, f_ob, inner_w, max_lines=3, preserve_blank_lines=False)
        lh_ob = line_height(f_ob, 1.28)
        for ln in ob_lines:
            draw.text((pad_x, y), ln, fill=BLACK, font=f_ob)
            y += lh_ob
        y += int(round(14 * s))

        col_gap = int(round(32 * s))
        left_w = int((inner_w - col_gap) * 0.56)
        right_w = inner_w - col_gap - left_w
        right_x = pad_x + left_w + col_gap

        ly = draw_section_label(draw, pad_x, y, left_w, "Różnicowanie (≠ co przesądza)", s)
        odroznic = [r for r in (card.get("odroznic") if isinstance(card.get("odroznic"), list) else []) if isinstance(r, dict)]
        f_u = get_font("sans_bold", int(round(21 * s)))
        f_d = get_font("sans", int(round(20.5 * s)))
        u_w = int(left_w * 0.27)
        d_x = pad_x + u_w + int(round(12 * s))
        d_w = left_w - u_w - int(round(12 * s))
        for row in odroznic[:4]:
            ul = wrap_text(draw, safe_text(row.get("jednostka"), "—"), f_u, u_w, max_lines=2, preserve_blank_lines=False)
            dl = wrap_text(draw, "≠ " + safe_text(row.get("rozne"), "—"), f_d, d_w, max_lines=3, preserve_blank_lines=False)
            rh = max(len(ul) * line_height(f_u, 1.22), len(dl) * line_height(f_d, 1.24))
            if ly + rh > body_bottom:
                break
            uy = ly
            for ln in ul:
                draw.text((pad_x, uy), ln, fill=BLACK, font=f_u)
                uy += line_height(f_u, 1.22)
            dy = ly
            for ln in dl:
                draw.text((d_x, dy), ln, fill=BLACK, font=f_d)
                dy += line_height(f_d, 1.24)
            ly += rh + int(round(10 * s))

        bar_w = max(3, int(round(4 * s)))
        rx = right_x + bar_w + int(round(14 * s))
        r_in = right_w - bar_w - int(round(14 * s))
        ry_start = y
        ry = draw_section_label(draw, rx, y, r_in, "▲ Pułapki i organika", s)
        f_rf = get_font("sans", int(round(19.5 * s)))
        lh_rf = line_height(f_rf, 1.26)
        pulapki = [safe_text(p) for p in (card.get("pulapki") if isinstance(card.get("pulapki"), list) else []) if safe_text(p)]
        for item in pulapki[:2]:
            for ln in wrap_text(draw, "▸ " + item, f_rf, r_in, max_lines=3, preserve_blank_lines=False):
                if ry + lh_rf > body_bottom:
                    break
                draw.text((rx, ry), ln, fill=BLACK, font=f_rf)
                ry += lh_rf
            ry += int(round(6 * s))
        draw.rectangle([right_x, ry_start, right_x + bar_w, min(ry, body_bottom)], fill=BLACK)
        if ry + int(round(48 * s)) < body_bottom:
            ry += int(round(10 * s))
            for ln in wrap_text(draw, "Organika: " + safe_text(card.get("organika") or card.get("tlo_organiczne"), "—"), f_rf, right_w, max_lines=4, preserve_blank_lines=False):
                if ry + lh_rf > body_bottom:
                    break
                draw.text((right_x, ry), ln, fill=BLACK, font=f_rf)
                ry += lh_rf

    elif slide == 1:
        # SLIDE 1/3: Adaptive font sizing so Obraz + Objawy osiowe fill the full stage
        obraz_txt = safe_text(card.get("obraz") or card.get("tlo_organiczne"), "—")
        osiowe = [safe_text(it) for it in (card.get("objawy_osiowe") if isinstance(card.get("objawy_osiowe"), list) else []) if safe_text(it)][:4]
        col_gap = int(round(36 * s))
        col_w = (inner_w - col_gap) // 2

        chosen = None
        for ob_sz, ax_sz in [(34, 28), (32, 27), (30, 26), (28, 25), (26, 23), (24, 21)]:
            f_ob = get_font("serif", int(round(ob_sz * s)))
            f_ax = get_font("sans_bold", int(round(ax_sz * s)))
            ob_lines = wrap_text(draw, obraz_txt, f_ob, inner_w, preserve_blank_lines=False)
            ob_h = len(ob_lines) * line_height(f_ob, 1.34)
            lh_ax = line_height(f_ax, 1.30)
            col_h = [0, 0]
            ax_wrapped: List[List[str]] = []
            for idx_a, it in enumerate(osiowe):
                wl = wrap_text(draw, "▸ " + it, f_ax, col_w, max_lines=3, preserve_blank_lines=False)
                ax_wrapped.append(wl)
                col_h[idx_a % 2] += len(wl) * lh_ax + int(round(12 * s))
            total_needed = int(round(34 * s)) + ob_h + (int(round(58 * s)) + max(col_h) if osiowe else 0)
            chosen = (f_ob, ob_lines, f_ax, ax_wrapped, total_needed)
            if total_needed <= avail_h:
                break

        assert chosen is not None
        f_ob, ob_lines, f_ax, ax_wrapped, total_needed = chosen
        extra_gap = max(0, min(int(round(34 * s)), (avail_h - total_needed) // 2))

        y = draw_section_label(draw, pad_x, y, inner_w, "Obraz z gabinetu", s)
        lh_ob = line_height(f_ob, 1.34)
        for ln in ob_lines:
            if y + lh_ob > body_bottom:
                break
            draw.text((pad_x, y), ln, fill=BLACK, font=f_ob)
            y += lh_ob

        if osiowe and y + int(round(60 * s)) < body_bottom:
            y += int(round(20 * s)) + extra_gap
            y = draw_section_label(draw, pad_x, y, inner_w, "Objawy osiowe", s)
            lh_ax = line_height(f_ax, 1.30)
            ys = [y, y]
            for idx_a, wl in enumerate(ax_wrapped):
                col = idx_a % 2
                cx = pad_x + col * (col_w + col_gap)
                cy = ys[col]
                for ln in wl:
                    if cy + lh_ax > body_bottom:
                        break
                    draw.text((cx, cy), ln, fill=BLACK, font=f_ax)
                    cy += lh_ax
                ys[col] = cy + int(round(12 * s))

    elif slide == 2:
        # SLIDE 2/3: Adaptive Różnicowanie with even vertical rhythm across the full stage
        y = draw_section_label(draw, pad_x, y, inner_w, "Z czym to pomylić (≠ co przesądza)", s)
        avail_rows_h = max(100, body_bottom - y)
        odroznic = [r for r in (card.get("odroznic") if isinstance(card.get("odroznic"), list) else []) if isinstance(r, dict)]
        col1_w = int(inner_w * 0.25)
        col_gap = int(round(24 * s))
        col2_x = pad_x + col1_w + col_gap
        col2_w = inner_w - col1_w - col_gap

        chosen = None
        for u_sz, d_sz in [(34, 31), (32, 29), (30, 28), (28, 26), (26, 24), (24, 22)]:
            f_u = get_font("sans_bold", int(round(u_sz * s)))
            f_d = get_font("sans", int(round(d_sz * s)))
            lh_u = line_height(f_u, 1.24)
            lh_d = line_height(f_d, 1.28)
            rows_wrapped = []
            sum_h = 0
            min_pad = int(round(18 * s))
            for row in odroznic:
                ul = wrap_text(draw, safe_text(row.get("jednostka"), "—"), f_u, col1_w, max_lines=2, preserve_blank_lines=False)
                dl = wrap_text(draw, "≠ " + safe_text(row.get("rozne"), "—"), f_d, col2_w, max_lines=4, preserve_blank_lines=False)
                rh = max(len(ul) * lh_u, len(dl) * lh_d)
                rows_wrapped.append((ul, dl, rh))
                sum_h += rh
            total_needed = sum_h + min_pad * max(0, len(rows_wrapped) - 1)
            chosen = (f_u, f_d, lh_u, lh_d, rows_wrapped, sum_h)
            if total_needed <= avail_rows_h:
                break

        assert chosen is not None
        f_u, f_d, lh_u, lh_d, rows_wrapped, sum_h = chosen
        n_rows = len(rows_wrapped)
        if n_rows > 1:
            row_pad = max(int(round(14 * s)), min(int(round(52 * s)), (avail_rows_h - sum_h) // n_rows))
        else:
            row_pad = int(round(20 * s))
        # Gently center vertically if few rows
        total_used = sum_h + row_pad * max(0, n_rows - 1)
        if total_used < avail_rows_h:
            y += min(int(round(28 * s)), (avail_rows_h - total_used) // 3)

        for idx_r, (ul, dl, rh) in enumerate(rows_wrapped):
            if y + int(round(30 * s)) > body_bottom:
                break
            uy = y
            for ln in ul:
                draw.text((pad_x, uy), ln, fill=BLACK, font=f_u)
                uy += lh_u
            dy = y
            for ln in dl:
                draw.text((col2_x, dy), ln, fill=BLACK, font=f_d)
                dy += lh_d
            y += rh + row_pad
            if idx_r < n_rows - 1 and y - row_pad // 2 < body_bottom:
                div_y = y - row_pad // 2
                step = max(4, int(round(8 * s)))
                for dx in range(pad_x, w - pad_x, step):
                    draw.line([(dx, div_y), (min(dx + 3, w - pad_x), div_y)], fill=GRAY_LINE, width=1)

    else:
        # SLIDE 3/3: Adaptive Gabinet — Pułapki + Organika + Różnica DSM-5 / ICD-10
        col_gap = int(round(36 * s))
        left_w = int((inner_w - col_gap) * 0.55)
        right_w = inner_w - col_gap - left_w
        right_x = pad_x + left_w + col_gap

        bar_w = max(4, int(round(6 * s)))
        lx = pad_x + bar_w + int(round(18 * s))
        l_inner = left_w - bar_w - int(round(18 * s))

        pulapki = [safe_text(p) for p in (card.get("pulapki") if isinstance(card.get("pulapki"), list) else []) if safe_text(p)]
        org_txt = safe_text(card.get("organika") or card.get("tlo_organiczne"), "—")
        sys_diff = safe_text(card.get("roznica_systemowa") or card.get("uwaga_systemowa"), "")

        # Auto-fit left column (Pułapki)
        left_pick = None
        for rf_sz in (30, 28, 26, 24, 22, 20):
            f_rf = get_font("sans", int(round(rf_sz * s)))
            lh_rf = line_height(f_rf, 1.32)
            wrapped_rf = [wrap_text(draw, "▸ " + it, f_rf, l_inner, preserve_blank_lines=False) for it in pulapki]
            need_l = int(round(38 * s)) + sum(len(wl) * lh_rf + int(round(16 * s)) for wl in wrapped_rf)
            left_pick = (f_rf, lh_rf, wrapped_rf)
            if need_l <= avail_h:
                break

        # Auto-fit right column (Organika + optional Różnica)
        right_pick = None
        for org_sz, sys_sz in [(28, 24), (26, 23), (24, 21), (22, 20), (20, 18)]:
            f_org = get_font("sans", int(round(org_sz * s)))
            f_sys = get_font("serif_italic", int(round(sys_sz * s)))
            lh_org = line_height(f_org, 1.34)
            lh_sys = line_height(f_sys, 1.32)
            w_org = wrap_text(draw, org_txt, f_org, right_w, preserve_blank_lines=False)
            w_sys = wrap_text(draw, sys_diff, f_sys, right_w, preserve_blank_lines=False) if sys_diff else []
            need_r = int(round(38 * s)) + len(w_org) * lh_org
            if w_sys:
                need_r += int(round(62 * s)) + len(w_sys) * lh_sys
            right_pick = (f_org, lh_org, w_org, f_sys, lh_sys, w_sys)
            if need_r <= avail_h:
                break

        assert left_pick is not None and right_pick is not None
        f_rf, lh_rf, wrapped_rf = left_pick
        f_org, lh_org, w_org, f_sys, lh_sys, w_sys = right_pick

        draw.rectangle([pad_x, y, pad_x + bar_w, body_bottom], fill=BLACK)
        ly = draw_section_label(draw, lx, y, l_inner, "▲ Pułapki i czerwone flagi", s)
        for wl in wrapped_rf:
            if ly + lh_rf > body_bottom:
                break
            for ln in wl:
                if ly + lh_rf > body_bottom:
                    break
                draw.text((lx, ly), ln, fill=BLACK, font=f_rf)
                ly += lh_rf
            ly += int(round(16 * s))

        ry = draw_section_label(draw, right_x, y, right_w, "Organika i leki do wykluczenia", s)
        for ln in w_org:
            if ry + lh_org > body_bottom:
                break
            draw.text((right_x, ry), ln, fill=BLACK, font=f_org)
            ry += lh_org

        if w_sys and ry + int(round(60 * s)) < body_bottom:
            ry += int(round(24 * s))
            ry = draw_section_label(draw, right_x, ry, right_w, "Różnica DSM-5 / ICD-10", s)
            for ln in w_sys:
                if ry + lh_sys > body_bottom:
                    break
                draw.text((right_x, ry), ln, fill=BLACK, font=f_sys)
                ry += lh_sys

    # Discreet bottom footer: ICD-11 · ICD-10 · DSM-5 | Dzień · Karta
    draw.line([(pad_x, foot_top), (w - pad_x, foot_top)], fill=BLACK, width=max(1, int(round(1.5 * s))))
    sys_dict = card.get("systemy") if isinstance(card.get("systemy"), dict) else {}
    codes = []
    if safe_text(sys_dict.get("icd11")):
        codes.append("ICD-11: " + safe_text(sys_dict.get("icd11")))
    if safe_text(sys_dict.get("icd10")):
        codes.append("ICD-10: " + safe_text(sys_dict.get("icd10")))
    if safe_text(sys_dict.get("dsm5")):
        codes.append("DSM-5: " + safe_text(sys_dict.get("dsm5")))
    codes_str = " · ".join(codes)

    meta = [f"Dzień {state.get('plan_day', 1)}/30", f"Karta {content.get('index', 0)}/{content.get('total', 0)}"]
    if content.get("is_hard"):
        meta.append("★ TRUDNA")
    meta_str = " · ".join(meta)
    meta_w = text_w(draw, meta_str, f_foot_b)

    fy = foot_top + int(round(8 * s))
    draw.text((pad_x, fy), truncate_line(draw, codes_str, f_foot, max(120.0, inner_w - meta_w - int(round(20 * s)))), fill=BLACK, font=f_foot)
    draw.text((w - pad_x, fy), meta_str, fill=BLACK, font=f_foot_b, anchor="ra")


def draw_gospel(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    """Full-display adaptive Gospel renderer (1 wide book column or 2 balanced columns)."""
    pad_x = int(round(44 * s))
    pad_y = int(round(22 * s))
    g = state.get("content") if isinstance(state.get("content"), dict) else {}
    y = top_y + pad_y
    inner_w = w - 2 * pad_x

    title_raw = safe_text(g.get("tytul"), "Ewangelia dnia").replace("(tryb offline)", "").strip() or "Ewangelia dnia"
    sigla = safe_text(g.get("sigla"), "")
    source = safe_text(g.get("zrodlo"), "")

    f_title = get_font("serif_bold", int(round(40 * s)))
    f_sigla = get_font("serif_italic", int(round(27 * s)))
    draw.text((pad_x, y), title_raw, fill=BLACK, font=f_title)
    if sigla:
        draw.text((w - pad_x, y + int(round(9 * s))), sigla, fill=BLACK, font=f_sigla, anchor="ra")
    y += line_height(f_title, 1.20) + int(round(8 * s))
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(2.5 * s))))
    y += int(round(22 * s))

    # Discreet footer
    f_foot = get_font("sans", int(round(14.5 * s)))
    foot_h = line_height(f_foot, 1.3) + int(round(8 * s))
    body_bottom = h - pad_y - foot_h
    avail_h = max(140, body_bottom - y)

    raw_text = str(g.get("tekst") or "").strip()

    # Phase 1: Try 1 wide, book-like column (92% of inner width) at generous sizes 36..26
    one_col_w = int(inner_w * 0.94)
    one_col_x = pad_x + (inner_w - one_col_w) // 2
    fitted_one = None
    for sz in (36, 34, 32, 30, 28, 26):
        f_b = get_font("serif", int(round(sz * s)))
        lh = line_height(f_b, 1.46)
        lines = wrap_text(draw, raw_text, f_b, one_col_w, preserve_blank_lines=True)
        total_h = len(lines) * lh
        if total_h <= avail_h:
            fitted_one = (f_b, lh, lines, total_h)
            break

    if fitted_one is not None:
        f_b, lh, lines, total_h = fitted_one
        cy = y + max(0, (avail_h - total_h) // 3)
        for ln in lines:
            if ln:
                draw.text((one_col_x, cy), ln, fill=BLACK, font=f_b)
            cy += lh
    else:
        # Phase 2: Balanced 2-column layout (never leaves right column empty!)
        col_gap = int(round(48 * s))
        col_w = (inner_w - col_gap) // 2
        fitted_two = None
        for sz in (25, 24, 23, 22, 21, 20, 19, 18, 17, 16):
            f_b = get_font("serif", int(round(sz * s)))
            lh = line_height(f_b, 1.42)
            lines = wrap_text(draw, raw_text, f_b, col_w, preserve_blank_lines=True)
            max_rows = max(1, avail_h // lh)
            fitted_two = (f_b, lh, lines, max_rows)
            if len(lines) <= max_rows * 2:
                break

        assert fitted_two is not None
        f_b, lh, lines, max_rows = fitted_two
        # Split evenly across both columns (capped at max_rows per column)
        visible = lines[: max_rows * 2]
        split_at = min(max_rows, (len(visible) + 1) // 2)
        col1 = visible[:split_at]
        col2 = visible[split_at:]
        while col2 and col2[0] == "":
            col2.pop(0)

        used_rows = max(len(col1), len(col2))
        top_offset = max(0, (avail_h - used_rows * lh) // 3)
        cy = y + top_offset
        for ln in col1:
            if ln:
                draw.text((pad_x, cy), ln, fill=BLACK, font=f_b)
            cy += lh
        cy = y + top_offset
        for ln in col2:
            if ln:
                draw.text((pad_x + col_w + col_gap, cy), ln, fill=BLACK, font=f_b)
            cy += lh

    # Subtle source line
    if source:
        src_label = "Czytanie z bazy offline" if source == "offline-fallback" else f"Źródło: {source}"
        draw.text((w - pad_x, h - pad_y), src_label, fill=GRAY_LINE, font=f_foot, anchor="rb")


def draw_psalm(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    """Full-display adaptive Psalm renderer with prominent refrain and balanced stanzas."""
    pad_x = int(round(44 * s))
    pad_y = int(round(22 * s))
    p = state.get("content") if isinstance(state.get("content"), dict) else {}
    y = top_y + pad_y
    inner_w = w - 2 * pad_x

    f_title = get_font("serif_bold", int(round(40 * s)))
    f_sigla = get_font("serif_italic", int(round(27 * s)))
    draw.text((pad_x, y), "Psalm dnia", fill=BLACK, font=f_title)
    draw.text((w - pad_x, y + int(round(9 * s))), safe_text(p.get("sigla"), ""), fill=BLACK, font=f_sigla, anchor="ra")
    y += line_height(f_title, 1.20) + int(round(10 * s))

    # Prominent framed refrain
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(2 * s))))
    y += int(round(14 * s))
    refren_txt = "„" + safe_text(p.get("refren"), "") + "”"
    f_ref = get_font("serif_italic", int(round(28 * s)))
    ref_lines = wrap_text(draw, refren_txt, f_ref, inner_w - int(round(24 * s)), max_lines=2, preserve_blank_lines=False)
    lh_ref = line_height(f_ref, 1.30)
    for ln in ref_lines:
        draw.text((w // 2, y), ln, fill=BLACK, font=f_ref, anchor="ma")
        y += lh_ref
    y += int(round(12 * s))
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(2 * s))))
    y += int(round(22 * s))

    body_bottom = h - pad_y - int(round(14 * s))
    avail_h = max(120, body_bottom - y)

    zwrotki = [str(z or "").strip() for z in (p.get("zwrotki") if isinstance(p.get("zwrotki"), list) else []) if str(z or "").strip()][:6]
    if not zwrotki:
        return

    use_two_cols = len(zwrotki) >= 3
    col_gap = int(round(52 * s))
    col_w = (inner_w - col_gap) // 2 if use_two_cols else int(inner_w * 0.86)
    start_x = pad_x if use_two_cols else pad_x + (inner_w - col_w) // 2

    chosen = None
    for sz in (28, 26, 24, 22, 20, 19, 18, 17):
        f_st = get_font("serif", int(round(sz * s)))
        lh = line_height(f_st, 1.42)
        stanza_gap = int(round(24 * s))
        cols_h = [0, 0] if use_two_cols else [0]
        wrapped_all = []
        for idx_z, ztxt in enumerate(zwrotki):
            wl = wrap_text(draw, ztxt, f_st, col_w, preserve_blank_lines=False)
            wrapped_all.append(wl)
            c = idx_z % 2 if use_two_cols else 0
            cols_h[c] += len(wl) * lh + stanza_gap
        max_col_h = max(cols_h) - stanza_gap
        chosen = (f_st, lh, stanza_gap, wrapped_all, max_col_h)
        if max_col_h <= avail_h:
            break

    assert chosen is not None
    f_st, lh, stanza_gap, wrapped_all, max_col_h = chosen
    top_offset = max(0, (avail_h - max_col_h) // 3)
    ys = [y + top_offset, y + top_offset] if use_two_cols else [y + top_offset]

    for idx_z, wl in enumerate(wrapped_all):
        c = idx_z % 2 if use_two_cols else 0
        cx = start_x + c * (col_w + col_gap)
        cy = ys[c]
        for ln in wl:
            if cy + lh > body_bottom:
                break
            draw.text((cx, cy), ln, fill=BLACK, font=f_st)
            cy += lh
        ys[c] = cy + stanza_gap


def draw_night(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    """Serene, full-display Biblical Night / Sleep screen readable from across the room."""
    content = state.get("content") if isinstance(state.get("content"), dict) else {}
    q = content.get("quote") if isinstance(content.get("quote"), dict) else {}
    tekst = safe_text(q.get("tekst"), "W pokoju się położę i zaraz zasnę, bo jedynie Ty, Panie, pozwalasz mi mieszkać bezpiecznie.")
    autor = safe_text(q.get("autor"), "Psalm 4, 9")

    pad_y = int(round(36 * s))
    box_w = int(w * 0.86)
    x1 = (w - box_w) // 2
    x2 = x1 + box_w
    avail_h = max(200, h - top_y - 2 * pad_y)

    f_eyebrow = get_font("sans_bold", int(round(16 * s)))
    f_author = get_font("sans_bold", int(round(23 * s)))
    lh_author = line_height(f_author, 1.25)

    # Auto-fit large monumental Serif typography for the Scripture verse
    chosen = None
    for sz in (46, 42, 38, 35, 32, 29, 26):
        f_q = get_font("serif", int(round(sz * s)))
        lh_q = line_height(f_q, 1.42)
        lines = wrap_text(draw, f"„{tekst}”", f_q, box_w - int(round(20 * s)), preserve_blank_lines=False)
        quote_h = len(lines) * lh_q
        frame_h = int(round(44 * s)) + quote_h + (int(round(32 * s)) + lh_author if autor else 0) + int(round(42 * s))
        chosen = (f_q, lh_q, lines, frame_h)
        if frame_h <= avail_h - int(round(56 * s)):
            break

    assert chosen is not None
    f_q, lh_q, lines, frame_h = chosen

    y_top = top_y + max(pad_y, (h - top_y - frame_h) // 2)

    # Quiet top label above rule
    eyebrow = "SŁOWO NA SPOKOJNĄ NOC"
    draw.text((w // 2, y_top - int(round(26 * s))), eyebrow, fill=GRAY_LINE, font=f_eyebrow, anchor="ma")

    # Crisp editorial top rule with centered ornament
    draw.line([(x1, y_top), (x2, y_top)], fill=BLACK, width=max(2, int(round(2 * s))))

    cy = y_top + int(round(44 * s))
    for ln in lines:
        draw.text((w // 2, cy), ln, fill=BLACK, font=f_q, anchor="ma")
        cy += lh_q

    if autor:
        cy += int(round(28 * s))
        draw.text((w // 2, cy), "—  " + autor.upper() + "  —", fill=BLACK, font=f_author, anchor="ma")
        cy += lh_author

    cy += int(round(38 * s))
    draw.line([(x1, cy), (x2, cy)], fill=BLACK, width=max(2, int(round(2 * s))))


def draw_pomodoro(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    pad_x = int(round(44 * s))
    pad_y = int(round(24 * s))
    p = state.get("content") if isinstance(state.get("content"), dict) else {}
    y = top_y + pad_y
    inner_w = w - 2 * pad_x

    task_name = safe_text(p.get("task_name"), "Sesja nauki")
    status = safe_text(p.get("status"), "idle")
    phase = safe_text(p.get("phase"), "work")
    status_map = {
        "running": "○ PRZERWA" if phase == "break" else "● PRACA",
        "paused": "|| PAUZA",
        "finished": "✓ UKOŃCZONO",
        "idle": "GOTOWY",
    }
    phase_lbl = status_map.get(status, "POMODORO")

    f_task = get_font("serif_bold", int(round(36 * s)))
    f_phase = get_font("sans_bold", int(round(20 * s)))
    draw.text((pad_x, y), truncate_line(draw, task_name, f_task, inner_w * 0.72), fill=BLACK, font=f_task)
    draw.text((w - pad_x, y + int(round(10 * s))), phase_lbl, fill=BLACK, font=f_phase, anchor="ra")
    y += line_height(f_task, 1.22) + int(round(8 * s))
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(2 * s))))

    rem = int(p.get("remaining_minutes") or 0)
    block = max(1, int(p.get("block") or 1))
    total = min(max(1, int(p.get("total_blocks") or 4)), 24)
    work_m = int(p.get("work_minutes") or 25)
    break_m = int(p.get("break_minutes") or 5)

    mid_y = (y + h - int(round(64 * s))) // 2
    f_big = get_font("sans_bold", int(round(164 * s)))
    f_unit = get_font("sans", int(round(36 * s)))
    f_sub = get_font("sans", int(round(24 * s)))

    num_str = str(rem)
    unit_str = " min"
    nw = text_w(draw, num_str, f_big)
    uw = text_w(draw, unit_str, f_unit)
    start_x = (w - int(nw + uw)) // 2
    draw.text((start_x, mid_y - int(round(46 * s))), num_str, fill=BLACK, font=f_big, anchor="lm")
    draw.text((start_x + int(nw), mid_y - int(round(8 * s))), unit_str, fill=BLACK, font=f_unit, anchor="lm")

    sub_str = f"Blok {block} z {total} · Praca {work_m} min / Przerwa {break_m} min"
    draw.text((w // 2, mid_y + int(round(66 * s))), sub_str, fill=BLACK, font=f_sub, anchor="ma")

    bar_total_w = min(int(round(780 * s)), w - 2 * pad_x)
    gap = max(6, int(round(14 * s)))
    seg_w = max(8, (bar_total_w - gap * (total - 1)) // total)
    actual_w = seg_w * total + gap * (total - 1)
    bx = (w - actual_w) // 2
    by = mid_y + int(round(112 * s))
    bh = max(10, int(round(14 * s)))
    for i in range(1, total + 1):
        sx1 = bx + (i - 1) * (seg_w + gap)
        sx2 = sx1 + seg_w
        if status == "finished" or i < block:
            draw.rectangle([sx1, by, sx2, by + bh], fill=BLACK, outline=BLACK)
        elif i == block:
            draw.rectangle([sx1, by, sx2, by + bh], outline=BLACK, width=max(2, int(round(3 * s))))
        else:
            draw.rectangle([sx1, by, sx2, by + bh], outline=BLACK, width=max(1, int(round(1.5 * s))))

    f_foot = get_font("sans", int(round(16 * s)))
    draw.text(
        (w // 2, h - pad_y),
        "1× start/pauza · 2× reset · 3× wstecz · przytrzymaj 2 s: powrót",
        fill=BLACK,
        font=f_foot,
        anchor="mb",
    )


def draw_note(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    """Adaptive full-display monospace Note / Chords renderer."""
    pad_x = int(round(40 * s))
    pad_y = int(round(22 * s))
    n = state.get("content") if isinstance(state.get("content"), dict) else {}
    y = top_y + pad_y
    inner_w = w - 2 * pad_x

    f_title = get_font("serif_bold", int(round(38 * s)))
    draw.text((pad_x, y), safe_text(n.get("title"), "Notatka / Akordy"), fill=BLACK, font=f_title)
    y += line_height(f_title, 1.20) + int(round(8 * s))
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(2 * s))))
    y += int(round(20 * s))

    body = str(n.get("body") or "(Wpisz treść notatki w panelu /control)")
    avail_h = max(120, h - pad_y - y)

    # Try 1 wide column first for short notes/chords
    fitted_one = None
    for sz in (30, 27, 24, 22):
        f_m = get_font("mono", int(round(sz * s)))
        lh = line_height(f_m, 1.42)
        lines = wrap_text(draw, body, f_m, inner_w, preserve_blank_lines=True)
        if len(lines) * lh <= avail_h:
            fitted_one = (f_m, lh, lines)
            break

    if fitted_one is not None:
        f_m, lh, lines = fitted_one
        cy = y
        for ln in lines:
            draw.text((pad_x, cy), ln, fill=BLACK, font=f_m)
            cy += lh
        return

    col_gap = int(round(40 * s))
    col_w = (inner_w - col_gap) // 2
    fitted_two = None
    for sz in (22, 20, 19, 18, 17, 16):
        f_m = get_font("mono", int(round(sz * s)))
        lh = line_height(f_m, 1.40)
        lines = wrap_text(draw, body, f_m, col_w, preserve_blank_lines=True)
        max_rows = max(1, avail_h // lh)
        fitted_two = (f_m, lh, lines, max_rows)
        if len(lines) <= max_rows * 2:
            break

    assert fitted_two is not None
    f_m, lh, lines, max_rows = fitted_two
    visible = lines[: max_rows * 2]
    split_at = min(max_rows, (len(visible) + 1) // 2)
    cy = y
    for ln in visible[:split_at]:
        draw.text((pad_x, cy), ln, fill=BLACK, font=f_m)
        cy += lh
    cy = y
    for ln in visible[split_at:]:
        draw.text((pad_x + col_w + col_gap, cy), ln, fill=BLACK, font=f_m)
        cy += lh


def draw_priorities(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int, w: int, h: int, s: float) -> None:
    """Minimalist 3-priorities board with large readable typography."""
    pad_x = int(round(56 * s))
    pad_y = int(round(36 * s))
    content = state.get("content") if isinstance(state.get("content"), dict) else {}
    items = content.get("items") if isinstance(content.get("items"), list) else []
    y = top_y + pad_y
    inner_w = w - 2 * pad_x

    f_title = get_font("serif_bold", int(round(44 * s)))
    draw.text((pad_x, y), "3 priorytety na dziś", fill=BLACK, font=f_title)
    y += line_height(f_title, 1.2) + int(round(12 * s))
    draw.line([(pad_x, y), (w - pad_x, y)], fill=BLACK, width=max(2, int(round(3 * s))))
    y += int(round(36 * s))

    f_item = get_font("sans_bold", int(round(36 * s)))
    lh = line_height(f_item, 1.32)
    avail_h = max(200, h - pad_y - y)
    row_step = avail_h // 3

    for i in range(3):
        it = items[i] if i < len(items) and isinstance(items[i], dict) else {}
        txt = safe_text(it.get("text"), f"Priorytet {i + 1} (ustaw w panelu /control)")
        done = bool(it.get("done", False))
        ry = y + i * row_step
        box_sz = int(round(36 * s))
        draw.rectangle([pad_x, ry + int(round(4 * s)), pad_x + box_sz, ry + int(round(4 * s)) + box_sz], outline=BLACK, width=max(2, int(round(3 * s))))
        if done:
            draw.line([(pad_x + 6, ry + int(round(4 * s)) + box_sz // 2), (pad_x + box_sz // 2, ry + box_sz - 2)], fill=BLACK, width=max(2, int(round(4 * s))))
            draw.line([(pad_x + box_sz // 2, ry + box_sz - 2), (pad_x + box_sz - 4, ry + int(round(10 * s)))], fill=BLACK, width=max(2, int(round(4 * s))))
        tx = pad_x + box_sz + int(round(26 * s))
        tw = inner_w - box_sz - int(round(26 * s))
        lines = wrap_text(draw, txt, f_item, tw, max_lines=2, preserve_blank_lines=False)
        cy = ry
        for ln in lines:
            draw.text((tx, cy), ln, fill=GRAY_LINE if done else BLACK, font=f_item)
            if done:
                lw = text_w(draw, ln, f_item)
                draw.line([(tx, cy + lh // 2), (tx + int(lw), cy + lh // 2)], fill=GRAY_LINE, width=max(2, int(round(2.5 * s))))
            cy += lh


def render_state_image(state: Dict[str, Any], width: int = WIDTH, height: int = HEIGHT) -> Image.Image:
    font_scale = float(state.get("font_scale", 1.0) or 1.0)
    font_scale = max(0.85, min(1.15, font_scale))
    orientation = safe_text(state.get("orientation"), "landscape")
    if orientation == "portrait":
        rw, rh = height, width
    else:
        rw, rh = width, height

    s = min(rw / 1280.0, rh / 800.0) * font_scale
    img = Image.new("L", (rw, rh), WHITE)
    draw = ImageDraw.Draw(img)

    view = safe_text(state.get("view"), "flashcards")
    top_y = draw_header(draw, state, rw, s, is_night=(view in ("night", "guest")))

    if view == "flashcards":
        draw_flashcard(draw, state, top_y, rw, rh, s)
    elif view == "gospel":
        draw_gospel(draw, state, top_y, rw, rh, s)
    elif view == "psalm":
        draw_psalm(draw, state, top_y, rw, rh, s)
    elif view in ("night", "guest"):
        draw_night(draw, state, top_y, rw, rh, s)
    elif view == "priorities":
        draw_priorities(draw, state, top_y, rw, rh, s)
    elif view == "pomodoro":
        draw_pomodoro(draw, state, top_y, rw, rh, s)
    elif view == "note":
        draw_note(draw, state, top_y, rw, rh, s)
    else:
        f_msg = get_font("sans", int(round(28 * s)))
        draw.text((rw // 2, (top_y + rh) // 2), f"Widok: {view}", fill=BLACK, font=f_msg, anchor="mm")

    if view in ("night", "guest") and state.get("night_invert"):
        img = img.point(lambda p: 255 - p)

    if orientation == "portrait":
        img = img.rotate(90, expand=True)

    return img


_LAST_SAVED_MTIME = 0


def atomic_save_png(img: Image.Image, out_path: Path) -> None:
    global _LAST_SAVED_MTIME
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.parent / f".{out_path.name}.{os.getpid()}.tmp"
    img.save(tmp, format="PNG", compress_level=1)
    now_sec = int(time.time())
    next_mtime = max(now_sec, _LAST_SAVED_MTIME + 2)
    _LAST_SAVED_MTIME = next_mtime
    try:
        os.utime(tmp, (next_mtime, next_mtime))
    except OSError:
        pass
    os.replace(tmp, out_path)


def notify_feh_reload() -> None:
    try:
        if FEH_PID_FILE.exists():
            pid = int(FEH_PID_FILE.read_text(encoding="utf-8").strip())
            if pid > 1:
                os.kill(pid, signal.SIGUSR1)
    except (OSError, ValueError):
        pass


def write_solid_flash(out_path: Path, width: int, height: int) -> None:
    for color in (BLACK, WHITE):
        atomic_save_png(Image.new("L", (width, height), color), out_path)
        notify_feh_reload()
        time.sleep(FLASH_HOLD_SEC)


def fetch_state(url: str) -> Optional[Dict[str, Any]]:
    try:
        with urllib.request.urlopen(url, timeout=6) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None


def main() -> int:
    logger.info("Starting eink_renderer.py (%dx%d -> %s, polling %s)", WIDTH, HEIGHT, OUT_PATH, STATE_URL)
    last_hash: Optional[str] = None
    last_epoch: Optional[Any] = None
    changes_since_flash = 0

    while True:
        state = fetch_state(STATE_URL)
        if state is None:
            if not OUT_PATH.exists():
                placeholder = Image.new("L", (WIDTH, HEIGHT), WHITE)
                d = ImageDraw.Draw(placeholder)
                f = get_font("sans_bold", int(round(32 * min(WIDTH / 1280.0, HEIGHT / 800.0))))
                d.text((WIDTH // 2, HEIGHT // 2), "Łączenie z serwerem E-Ink...", fill=BLACK, font=f, anchor="mm")
                atomic_save_png(placeholder, OUT_PATH)
                notify_feh_reload()
            time.sleep(2.0)
            continue

        epoch = state.get("refresh_epoch")
        render_sig = json.dumps(
            {
                "clock": state.get("clock"),
                "view": state.get("view"),
                "header": state.get("header_label"),
                "plan_day": state.get("plan_day"),
                "content": state.get("content"),
            },
            sort_keys=True,
            ensure_ascii=False,
        )

        auto_flash_every = int(state.get("auto_flash_every", 0) or 0)
        auto_flash_due = (
            auto_flash_every > 0
            and last_hash is not None
            and render_sig != last_hash
            and (changes_since_flash + 1) >= auto_flash_every
        )
        need_flash = (last_epoch is not None and epoch != last_epoch) or auto_flash_due
        if need_flash or render_sig != last_hash or not OUT_PATH.exists():
            try:
                img = render_state_image(state, WIDTH, HEIGHT)
                if need_flash:
                    write_solid_flash(OUT_PATH, WIDTH, HEIGHT)
                atomic_save_png(img, OUT_PATH)
                notify_feh_reload()
                if need_flash:
                    time.sleep(0.45)
                    notify_feh_reload()
                if need_flash:
                    changes_since_flash = 0
                else:
                    changes_since_flash += 1
                last_hash = render_sig
                last_epoch = epoch
            except Exception:
                logger.exception("Error while rendering frame")

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
