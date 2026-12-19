#!/usr/bin/env python3
"""Native high-contrast 1920x1080 E-Ink renderer for Raspberry Pi Zero W (ARMv6).

Polls GET http://127.0.0.1:8080/api/state and renders crisp Swiss editorial
black-on-white PNG frames directly using Pillow (PIL), displayed fullscreen by
`feh --fullscreen --hide-pointer --reload 2`.

Uses ~18 MB RAM (vs 350+ MB for Chromium/WebKitGTK) and never suffers from
ARMv6 SIGILL or WebKitGTK blank white screen bugs.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

from PIL import Image, ImageDraw, ImageFont

STATE_URL = os.environ.get("EINK_STATE_URL", "http://127.0.0.1:8080/api/state")
OUT_PATH = Path(os.environ.get("EINK_OUT_PNG", "/run/eink-kiosk/eink_display.png"))
WIDTH = int(os.environ.get("EINK_WIDTH", "1920"))
HEIGHT = int(os.environ.get("EINK_HEIGHT", "1080"))
POLL_SEC = float(os.environ.get("EINK_POLL_SEC", "5.0"))

FONT_CANDIDATES = {
    "sans": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ],
    "sans_bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
    "serif": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    ],
    "serif_bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    ],
    "mono": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ],
}

_FONT_CACHE: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}


def get_font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    key = (kind, size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    for path in FONT_CANDIDATES.get(kind, []):
        if os.path.exists(path):
            f = ImageFont.truetype(path, size=size)
            _FONT_CACHE[key] = f
            return f
    f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> List[str]:
    lines: List[str] = []
    for raw_para in str(text or "").split("\n"):
        words = raw_para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            test = cur + " " + w
            if draw.textlength(test, font=font) <= max_w:
                cur = test
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def draw_wrapped(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    max_w: int,
    max_y: int,
    font: ImageFont.FreeTypeFont,
    line_h: int,
    fill: int = 0,
) -> int:
    for ln in wrap_text(draw, text, font, max_w):
        if y + line_h > max_y:
            break
        draw.text((x, y), ln, font=font, fill=fill)
        y += line_h
    return y


def draw_header(draw: ImageDraw.ImageDraw, state: Dict[str, Any], is_night: bool) -> int:
    pad_x = 56
    hdr_h = 74
    clock = state.get("clock") or {}
    t_str = clock.get("time", "--:--")
    d_str = (f"{clock.get('weekday', '')}, " if clock.get("weekday") else "") + clock.get("date", "")
    mode_str = str(state.get("header_label", "")).upper()

    f_time = get_font("sans_bold", 38)
    f_date = get_font("sans", 24)
    f_mode = get_font("sans_bold", 22)

    draw.text((pad_x, 18), t_str, font=f_time, fill=0)
    tw = int(draw.textlength(t_str, font=f_time))
    draw.text((pad_x + tw + 24, 28), d_str, font=f_date, fill=0)

    if not is_night and mode_str:
        mw = int(draw.textlength(mode_str, font=f_mode))
        draw.text((WIDTH - pad_x - mw, 26), mode_str, font=f_mode, fill=0)
        draw.line([(0, hdr_h), (WIDTH, hdr_h)], fill=0, width=2)

    return hdr_h


def draw_flashcard(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int) -> None:
    pad_x = 56
    content_w = WIDTH - 2 * pad_x
    c = state.get("content") or {}
    card = c.get("card")
    if not card:
        draw.text((pad_x, top_y + 120), "Brak fiszek do wyświetlenia.", font=get_font("sans", 36), fill=0)
        return

    layout = c.get("card_layout") or state.get("card_layout") or "slides"
    slide = int(c.get("slide") or 1)
    total_slides = int(c.get("total_slides") or 1)

    y = top_y + 24
    f_title = get_font("serif_bold", 48)
    f_pill = get_font("sans_bold", 22)
    f_dur = get_font("sans_bold", 29)
    f_dzial = get_font("sans", 22)
    f_sec = get_font("sans_bold", 20)

    pill_text = ""
    pill_w = 0
    if total_slides > 1:
        pill_text = "1 / 2  ·  RÓŻNICOWANIE" if slide == 1 else "2 / 2  ·  PUŁAPKI I TŁO"
        pill_w = int(draw.textlength(pill_text, font=f_pill)) + 34

    title_max_w = content_w - (pill_w + 24 if pill_w else 0)
    title_lines = wrap_text(draw, card.get("tytul", ""), f_title, title_max_w)[:2]
    ty = y
    for ln in title_lines:
        draw.text((pad_x, ty), ln, font=f_title, fill=0)
        ty += 56

    if pill_text:
        px1 = WIDTH - pad_x - pill_w
        draw.rectangle([px1, y + 4, WIDTH - pad_x, y + 48], outline=0, width=2)
        draw.text((px1 + 17, y + 12), pill_text, font=f_pill, fill=0)

    y = ty + 8
    dur_str = "Czas: " + str(card.get("czas_skrot") or "—")
    dzial_str = str(card.get("dzial") or "").upper()
    dw = int(draw.textlength(dzial_str, font=f_dzial))
    draw_wrapped(draw, dur_str, pad_x, y, content_w - dw - 24, y + 44, f_dur, 36)
    draw.text((WIDTH - pad_x - dw, y + 6), dzial_str, font=f_dzial, fill=0)

    y += 46
    draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=3)
    y += 22

    # Footer reserved at bottom
    footer_y = HEIGHT - 62
    body_max_y = footer_y - 18

    if layout == "slides" and slide == 1:
        draw.text((pad_x, y), "KLUCZ RÓŻNICOWANIA  (≠ CO ODRÓŻNIA  ·  = CO PODOBNE)", font=f_sec, fill=0)
        y += 30
        draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=2)
        y += 16

        f_unit = get_font("sans_bold", 31)
        f_key = get_font("sans_bold", 30)
        f_sim = get_font("sans", 24)
        left_w = int(content_w * 0.24)
        right_x = pad_x + left_w + 30
        right_w = content_w - left_w - 30

        rows = card.get("odroznic") or []
        for idx, row in enumerate(rows):
            if y >= body_max_y - 40:
                break
            row_top = y
            y_left = draw_wrapped(draw, str(row.get("jednostka", "")), pad_x, row_top, left_w, body_max_y, f_unit, 38)
            y_right = draw_wrapped(draw, "≠ " + str(row.get("rozne", "")), right_x, row_top, right_w, body_max_y, f_key, 38)
            y_right = draw_wrapped(draw, "= " + str(row.get("podobne", "")), right_x, y_right + 4, right_w, body_max_y, f_sim, 31)
            y = max(y_left, y_right) + 16
            if idx < len(rows) - 1 and y < body_max_y - 10:
                draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=1)
                y += 16

    elif layout == "slides" and slide == 2:
        col_gap = 54
        left_w = int((content_w - col_gap) * 0.57)
        right_x = pad_x + left_w + col_gap
        right_w = content_w - left_w - col_gap

        # Left column: Red flags with thick left accent bar
        draw.line([(pad_x, y), (pad_x, body_max_y)], fill=0, width=6)
        rx = pad_x + 26
        rw = left_w - 26
        ly = y
        draw.text((rx, ly), "▲ PUŁAPKI EGZAMINACYJNE / RED FLAGS", font=f_sec, fill=0)
        ly += 30
        draw.line([(rx, ly), (pad_x + left_w, ly)], fill=0, width=2)
        ly += 18

        f_rf = get_font("sans", 29)
        for p in (card.get("pulapki") or []):
            if ly >= body_max_y - 30:
                break
            ly = draw_wrapped(draw, "• " + str(p), rx, ly, rw, body_max_y, f_rf, 39)
            ly += 16

        # Right column: Organic + System note
        ry = y
        draw.text((right_x, ry), "WYKLUCZ TŁO ORGANICZNE I LEKI", font=f_sec, fill=0)
        ry += 30
        draw.line([(right_x, ry), (WIDTH - pad_x, ry)], fill=0, width=2)
        ry += 18
        ry = draw_wrapped(draw, str(card.get("tlo_organiczne") or "—"), right_x, ry, right_w, body_max_y, get_font("sans", 28), 38)

        sys_note = str(card.get("uwaga_systemowa") or "").strip()
        if sys_note and ry < body_max_y - 90:
            ry += 32
            draw.text((right_x, ry), "RÓŻNICE DSM-5 / ICD-11 / ICD-10", font=f_sec, fill=0)
            ry += 30
            draw.line([(right_x, ry), (WIDTH - pad_x, ry)], fill=0, width=2)
            ry += 16
            draw_wrapped(draw, sys_note, right_x, ry, right_w, body_max_y, get_font("serif", 26), 36)

    else:
        # Single-screen compact mode
        col_gap = 48
        left_w = int((content_w - col_gap) * 0.55)
        right_x = pad_x + left_w + col_gap
        right_w = content_w - left_w - col_gap

        ly = y
        draw.text((pad_x, ly), "KLUCZ RÓŻNICOWANIA (≠ CO ODRÓŻNIA)", font=f_sec, fill=0)
        ly += 28
        draw.line([(pad_x, ly), (pad_x + left_w, ly)], fill=0, width=2)
        ly += 14
        u_w = int(left_w * 0.28)
        k_x = pad_x + u_w + 18
        k_w = left_w - u_w - 18
        for row in (card.get("odroznic") or [])[:3]:
            if ly >= body_max_y - 30:
                break
            yl = draw_wrapped(draw, str(row.get("jednostka", "")), pad_x, ly, u_w, body_max_y, get_font("sans_bold", 26), 34)
            yr = draw_wrapped(draw, "≠ " + str(row.get("rozne", "")), k_x, ly, k_w, body_max_y, get_font("sans", 26), 34)
            ly = max(yl, yr) + 14
            draw.line([(pad_x, ly), (pad_x + left_w, ly)], fill=0, width=1)
            ly += 14

        ry = y
        draw.line([(right_x, ry), (right_x, ry + 320)], fill=0, width=5)
        rfx = right_x + 20
        rfw = right_w - 20
        draw.text((rfx, ry), "▲ PUŁAPKI / RED FLAGS", font=f_sec, fill=0)
        ry += 28
        draw.line([(rfx, ry), (WIDTH - pad_x, ry)], fill=0, width=2)
        ry += 14
        for p in (card.get("pulapki") or [])[:2]:
            ry = draw_wrapped(draw, "• " + str(p), rfx, ry, rfw, body_max_y, get_font("sans", 24), 33)
            ry += 12

        ry += 20
        if ry < body_max_y - 80:
            draw.text((right_x, ry), "TŁO ORGANICZNE / LEKI", font=f_sec, fill=0)
            ry += 28
            draw.line([(right_x, ry), (WIDTH - pad_x, ry)], fill=0, width=2)
            ry += 14
            draw_wrapped(draw, str(card.get("tlo_organiczne") or "—"), right_x, ry, right_w, body_max_y, get_font("sans", 23), 31)

    # Discreet 1-line bottom footer (DSM/ICD codes demoted here)
    draw.line([(pad_x, footer_y), (WIDTH - pad_x, footer_y)], fill=0, width=1)
    sys_codes = card.get("systemy") or {}
    parts = []
    if sys_codes.get("dsm5"):
        parts.append(f"DSM-5: {sys_codes['dsm5']}")
    if sys_codes.get("icd11"):
        parts.append(f"ICD-11: {sys_codes['icd11']}")
    if sys_codes.get("icd10"):
        parts.append(f"ICD-10: {sys_codes['icd10']}")
    codes_str = "  ·  ".join(parts)

    meta_parts = [f"Dzień {state.get('plan_day', 1)}/30", f"Karta {c.get('index', 0)}/{c.get('total', 0)}"]
    if c.get("is_hard"):
        meta_parts.append("★ TRUDNA")
    meta_str = "  ·  ".join(meta_parts)

    f_foot = get_font("sans", 20)
    f_foot_b = get_font("sans_bold", 20)
    draw.text((pad_x, footer_y + 14), codes_str, font=f_foot, fill=0)
    mw = int(draw.textlength(meta_str, font=f_foot_b))
    draw.text((WIDTH - pad_x - mw, footer_y + 14), meta_str, font=f_foot_b, fill=0)


def draw_gospel(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int) -> None:
    pad_x = 56
    content_w = WIDTH - 2 * pad_x
    g = state.get("content") or {}
    y = top_y + 24

    f_title = get_font("serif_bold", 42)
    f_sigla = get_font("serif", 28)
    title = str(g.get("tytul") or "Ewangelia dnia")
    sigla = str(g.get("sigla") or "")
    draw.text((pad_x, y), title, font=f_title, fill=0)
    sw = int(draw.textlength(sigla, font=f_sigla))
    draw.text((WIDTH - pad_x - sw, y + 10), sigla, font=f_sigla, fill=0)
    y += 58
    draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=2)
    y += 28

    col_gap = 64
    col_w = (content_w - col_gap) // 2
    f_body = get_font("serif", 28)
    line_h = 42
    all_lines = wrap_text(draw, str(g.get("tekst") or ""), f_body, col_w)
    max_lines_col = max(1, (HEIGHT - y - 40) // line_h)

    cy = y
    for ln in all_lines[:max_lines_col]:
        draw.text((pad_x, cy), ln, font=f_body, fill=0)
        cy += line_h

    cy = y
    for ln in all_lines[max_lines_col : max_lines_col * 2]:
        draw.text((pad_x + col_w + col_gap, cy), ln, font=f_body, fill=0)
        cy += line_h


def draw_psalm(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int) -> None:
    pad_x = 56
    content_w = WIDTH - 2 * pad_x
    p = state.get("content") or {}
    y = top_y + 24

    f_title = get_font("serif_bold", 42)
    f_sigla = get_font("serif", 28)
    sigla = str(p.get("sigla") or "")
    draw.text((pad_x, y), "Psalm dnia", font=f_title, fill=0)
    sw = int(draw.textlength(sigla, font=f_sigla))
    draw.text((WIDTH - pad_x - sw, y + 10), sigla, font=f_sigla, fill=0)
    y += 60

    # Refrain between clean top/bottom rules
    draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=2)
    y += 18
    f_ref = get_font("serif_bold", 32)
    ref_text = f"„{p.get('refren', '')}”"
    ref_lines = wrap_text(draw, ref_text, f_ref, content_w)
    for ln in ref_lines[:2]:
        lw = int(draw.textlength(ln, font=f_ref))
        draw.text(((WIDTH - lw) // 2, y), ln, font=f_ref, fill=0)
        y += 42
    y += 12
    draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=2)
    y += 30

    col_gap = 64
    col_w = (content_w - col_gap) // 2
    f_st = get_font("serif", 27)
    stanzas = p.get("zwrotki") or []
    col_ys = [y, y]
    for idx, st in enumerate(stanzas):
        ci = idx % 2
        cx = pad_x + ci * (col_w + col_gap)
        col_ys[ci] = draw_wrapped(draw, str(st), cx, col_ys[ci], col_w, HEIGHT - 40, f_st, 38) + 28


def draw_night(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int) -> None:
    q = (state.get("content") or {}).get("quote") or {"tekst": "Dobranoc.", "autor": ""}
    f_q = get_font("serif", 44)
    f_a = get_font("sans", 24)
    max_w = int(WIDTH * 0.72)
    lines = wrap_text(draw, f"„{q.get('tekst', '')}”", f_q, max_w)
    total_h = len(lines) * 62 + 90
    y = top_y + (HEIGHT - top_y - total_h) // 2

    rule_x1 = (WIDTH - max_w) // 2
    rule_x2 = WIDTH - rule_x1
    draw.line([(rule_x1, y - 36), (rule_x2, y - 36)], fill=0, width=2)

    for ln in lines:
        lw = int(draw.textlength(ln, font=f_q))
        draw.text(((WIDTH - lw) // 2, y), ln, font=f_q, fill=0)
        y += 62

    author = str(q.get("autor") or "").upper()
    if author:
        y += 20
        aw = int(draw.textlength(author, font=f_a))
        draw.text(((WIDTH - aw) // 2, y), author, font=f_a, fill=0)
        y += 38

    draw.line([(rule_x1, y + 26), (rule_x2, y + 26)], fill=0, width=2)


def draw_pomodoro(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int) -> None:
    pad_x = 56
    p = state.get("content") or {}
    y = top_y + 28

    f_task = get_font("serif_bold", 44)
    f_phase = get_font("sans_bold", 26)
    status_map = {
        "running": "○ PRZERWA" if p.get("phase") == "break" else "● PRACA",
        "paused": "|| PAUZA",
        "finished": "✓ UKOŃCZONO",
        "idle": "GOTOWY",
    }
    phase_lbl = status_map.get(p.get("status", ""), "POMODORO")
    draw.text((pad_x, y), str(p.get("task_name") or "Sesja nauki"), font=f_task, fill=0)
    pw = int(draw.textlength(phase_lbl, font=f_phase))
    draw.text((WIDTH - pad_x - pw, y + 12), phase_lbl, font=f_phase, fill=0)
    y += 64
    draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=2)

    # Big minutes readout
    f_big = get_font("sans_bold", 210)
    f_unit = get_font("sans", 48)
    mins_str = str(p.get("remaining_minutes", 25))
    mw = int(draw.textlength(mins_str, font=f_big))
    uw = int(draw.textlength(" min", font=f_unit))
    cx = (WIDTH - mw - uw) // 2
    cy = top_y + 240
    draw.text((cx, cy), mins_str, font=f_big, fill=0)
    draw.text((cx + mw, cy + 138), " min", font=f_unit, fill=0)

    sub = f"Blok {p.get('block', 1)} z {p.get('total_blocks', 4)}  ·  Praca {p.get('work_minutes', 25)} min / Przerwa {p.get('break_minutes', 5)} min"
    f_sub = get_font("sans", 28)
    sw = int(draw.textlength(sub, font=f_sub))
    draw.text(((WIDTH - sw) // 2, cy + 250), sub, font=f_sub, fill=0)

    # Sleek Braun-style segment bars
    total = max(1, int(p.get("total_blocks") or 4))
    block = int(p.get("block") or 1)
    bar_total_w = 1040
    gap = 20
    seg_w = (bar_total_w - gap * (total - 1)) // total
    bx = (WIDTH - bar_total_w) // 2
    by = cy + 325
    for i in range(1, total + 1):
        x1 = bx + (i - 1) * (seg_w + gap)
        x2 = x1 + seg_w
        if p.get("status") == "finished" or i < block:
            draw.rectangle([x1, by, x2, by + 16], fill=0, outline=0, width=2)
        elif i == block:
            draw.rectangle([x1, by, x2, by + 16], fill=255, outline=0, width=4)
        else:
            draw.rectangle([x1, by, x2, by + 16], fill=255, outline=0, width=2)

    foot = "Przycisk USB: 1× start/pauza  ·  2× reset  ·  3× wstecz  ·  przytrzymaj 2 s: powrót"
    f_foot = get_font("sans", 22)
    fw = int(draw.textlength(foot, font=f_foot))
    draw.text(((WIDTH - fw) // 2, HEIGHT - 54), foot, font=f_foot, fill=0)


def draw_note(draw: ImageDraw.ImageDraw, state: Dict[str, Any], top_y: int) -> None:
    pad_x = 56
    content_w = WIDTH - 2 * pad_x
    n = state.get("content") or {}
    y = top_y + 24
    draw.text((pad_x, y), str(n.get("title") or "Notatka / Akordy"), font=get_font("serif_bold", 42), fill=0)
    y += 58
    draw.line([(pad_x, y), (WIDTH - pad_x, y)], fill=0, width=2)
    y += 24
    col_gap = 56
    col_w = (content_w - col_gap) // 2
    f_mono = get_font("mono", 28)
    line_h = 40
    lines = wrap_text(draw, str(n.get("body") or "(Wpisz treść notatki w panelu /control)"), f_mono, col_w)
    max_lines = max(1, (HEIGHT - y - 40) // line_h)
    cy = y
    for ln in lines[:max_lines]:
        draw.text((pad_x, cy), ln, font=f_mono, fill=0)
        cy += line_h
    cy = y
    for ln in lines[max_lines : max_lines * 2]:
        draw.text((pad_x + col_w + col_gap, cy), ln, font=f_mono, fill=0)
        cy += line_h


def render_state_to_png(state: Dict[str, Any], out_path: Path) -> None:
    img = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(img)
    view = state.get("view", "flashcards")
    top_y = draw_header(draw, state, is_night=(view == "night"))

    if view == "flashcards":
        draw_flashcard(draw, state, top_y)
    elif view == "gospel":
        draw_gospel(draw, state, top_y)
    elif view == "psalm":
        draw_psalm(draw, state, top_y)
    elif view == "night":
        draw_night(draw, state, top_y)
    elif view == "pomodoro":
        draw_pomodoro(draw, state, top_y)
    elif view == "note":
        draw_note(draw, state, top_y)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp.png")
    img.save(tmp, format="PNG")
    os.chmod(tmp, 0o644)
    tmp.replace(out_path)


def write_solid_flash(out_path: Path, level: int) -> None:
    img = Image.new("L", (WIDTH, HEIGHT), level)
    tmp = out_path.with_suffix(".tmp.png")
    img.save(tmp, format="PNG")
    os.chmod(tmp, 0o644)
    tmp.replace(out_path)


def fetch_state() -> Dict[str, Any]:
    with urllib.request.urlopen(STATE_URL, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    print(f"eink_renderer starting ({WIDTH}x{HEIGHT} -> {OUT_PATH})", flush=True)
    last_hash = ""
    last_epoch = None

    while True:
        try:
            state = fetch_state()
            epoch = state.get("refresh_epoch")
            render_key = json.dumps(
                {
                    "clock": state.get("clock"),
                    "view": state.get("view"),
                    "header": state.get("header_label"),
                    "content": state.get("content"),
                    "plan_day": state.get("plan_day"),
                },
                sort_keys=True,
                ensure_ascii=False,
            )

            if last_epoch is not None and epoch != last_epoch:
                write_solid_flash(OUT_PATH, 0)
                time.sleep(0.35)
                write_solid_flash(OUT_PATH, 255)
                time.sleep(0.35)
                last_hash = ""
            last_epoch = epoch

            if render_key != last_hash:
                render_state_to_png(state, OUT_PATH)
                last_hash = render_key
                print(f"Rendered view={state.get('view')} header={state.get('header_label')}", flush=True)
        except Exception as exc:
            print(f"Renderer poll error: {exc}", file=sys.stderr, flush=True)
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
