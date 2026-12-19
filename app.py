"""Flask web server for the Raspberry Pi Zero W E-Ink Dashboard.

Routes:
  GET  /                  -> 10.1" E-Ink kiosk screen (polls only GET /api/state)
  GET  /control           -> Mobile/desktop control panel + 10.1" live simulator
  GET  /api/state         -> Complete current display & Pomodoro state
  POST /api/mode          -> Switch mode (auto, daily_pool, hard_only, mixed, ...)
  POST /api/hard-cards    -> Save hard cards list to data/trudne_karty.json
  POST /api/card/next     -> Advance to next flashcard
  POST /api/card/prev     -> Go to previous flashcard
  POST /api/card/hard     -> Toggle a card ID in trudne_karty.json
  POST /api/card/master   -> Toggle a card ID as mastered
  GET  /api/cards         -> Summary list of all flashcards
  POST /api/pomodoro      -> Control/configure Pomodoro timer
  POST /api/button        -> Simulate or receive physical USB button gesture
  POST /api/settings      -> Update rotation interval & 30-day plan settings
  POST /api/note          -> Update & optionally display quick note/chords
  POST /api/refresh       -> Trigger E-Ink full anti-ghosting refresh
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from scheduler import DashboardEngine, VALID_MODES
from usb_button import USBButtonListener

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__, template_folder="templates", static_folder="static")
engine = DashboardEngine(BASE_DIR)

usb_listener = USBButtonListener(on_action=engine.handle_button)


@app.route("/")
def screen_view():
    return render_template("screen.html")


@app.route("/control")
def control_view():
    return render_template("control.html")


@app.route("/api/state", methods=["GET"])
def api_state():
    return jsonify(engine.get_state())


@app.route("/api/mode", methods=["POST"])
def api_mode():
    data = request.get_json(silent=True) or {}
    mode = str(data.get("mode", "")).strip()
    if mode not in VALID_MODES:
        return jsonify({"error": f"Nieznany tryb: {mode}", "valid": sorted(VALID_MODES)}), 400
    engine.set_mode(mode)
    return jsonify({"ok": True, "mode": mode, "state": engine.get_state()})


@app.route("/api/hard-cards", methods=["POST"])
def api_hard_cards():
    raw = request.get_json(silent=True)
    if isinstance(raw, list):
        cards = raw
    elif isinstance(raw, dict) and isinstance(raw.get("cards"), list):
        cards = raw["cards"]
    else:
        return jsonify({"error": "Oczekiwano tablicy JSON lub obiektu {\"cards\": [...]}"}), 400
    count = engine.set_hard_cards(cards)
    return jsonify({"ok": True, "saved_count": count})


@app.route("/api/card/next", methods=["POST"])
def api_card_next():
    engine.step_card(1)
    return jsonify({"ok": True, "state": engine.get_state()})


@app.route("/api/card/prev", methods=["POST"])
def api_card_prev():
    engine.step_card(-1)
    return jsonify({"ok": True, "state": engine.get_state()})


@app.route("/api/card/hard", methods=["POST"])
def api_card_hard():
    data = request.get_json(silent=True) or {}
    card_id = str(data.get("id", "")).strip()
    if not card_id:
        return jsonify({"error": "Brak id fiszki"}), 400
    is_hard = engine.toggle_hard_card_id(card_id)
    return jsonify({"ok": True, "id": card_id, "is_hard": is_hard, "state": engine.get_state()})


@app.route("/api/card/master", methods=["POST"])
def api_card_master():
    data = request.get_json(silent=True) or {}
    card_id = str(data.get("id", "")).strip()
    if not card_id:
        return jsonify({"error": "Brak id fiszki"}), 400
    is_mastered = engine.toggle_mastered(card_id)
    return jsonify({"ok": True, "id": card_id, "is_mastered": is_mastered, "state": engine.get_state()})


@app.route("/api/cards", methods=["GET"])
def api_cards():
    return jsonify({"cards": engine.list_cards_summary()})


@app.route("/api/pomodoro", methods=["POST"])
def api_pomodoro():
    data = request.get_json(silent=True) or {}
    action = str(data.get("action", "config")).strip()
    config = {k: data[k] for k in ("total_blocks", "work_minutes", "break_minutes", "task_name") if k in data}
    p = engine.pomodoro_action(action, config if config else None)
    return jsonify({"ok": True, "pomodoro": p, "state": engine.get_state()})


@app.route("/api/button", methods=["POST"])
def api_button():
    data = request.get_json(silent=True) or {}
    gesture = str(data.get("gesture", "")).strip()
    res = engine.handle_button(gesture)
    return jsonify({"ok": True, "result": res, "state": engine.get_state()})


@app.route("/api/settings", methods=["POST"])
def api_settings():
    data = request.get_json(silent=True) or {}
    try:
        updated = engine.update_settings(data)
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "settings": updated, "state": engine.get_state()})


@app.route("/api/note", methods=["POST"])
def api_note():
    data = request.get_json(silent=True) or {}
    engine.set_note(
        title=str(data.get("title", "Notatka / Akordy")),
        body=str(data.get("body", "")),
        show_now=bool(data.get("show_now", True)),
    )
    return jsonify({"ok": True, "state": engine.get_state()})


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    epoch = engine.trigger_full_refresh()
    return jsonify({"ok": True, "refresh_epoch": epoch})


@app.route("/api/update", methods=["POST"])
def api_update():
    import subprocess

    script = BASE_DIR / "scripts" / "ota_update.sh"
    if not script.exists():
        return jsonify({"ok": False, "error": "Brak skryptu ota_update.sh"}), 404
    try:
        subprocess.Popen(
            ["sudo", "-n", str(script)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return jsonify({"ok": True, "message": "Pobieram aktualizację z GitHuba — ekran odświeży się za ~15 s!"})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/restart-kiosk", methods=["POST"])
def api_restart_kiosk():
    import subprocess

    try:
        subprocess.Popen(
            ["sudo", "-n", "systemctl", "restart", "eink-kiosk.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return jsonify({"ok": True, "message": "Restartuję ekran E-Ink..."})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/debug", methods=["GET"])
def api_debug():
    import subprocess

    def run_cmd(cmd: str) -> str:
        try:
            out = subprocess.check_output(cmd, shell=True, stderr=subprocess.STDOUT, timeout=3)
            return out.decode("utf-8", errors="replace").strip()
        except Exception as exc:
            return f"err: {exc}"

    def tail_file(path: str, lines: int = 35) -> str:
        p = Path(path)
        if not p.exists():
            return "(brak pliku)"
        try:
            content = p.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(content[-lines:])
        except OSError as exc:
            return f"err: {exc}"

    return jsonify({
        "arch": run_cmd("uname -m"),
        "hostname": run_cmd("hostname"),
        "version": run_cmd(f"git -C {BASE_DIR} rev-parse --short HEAD"),
        "kiosk_service": run_cmd("systemctl is-active eink-kiosk.service"),
        "processes": run_cmd("ps aux | grep -E 'Xorg|openbox|surf|chromium|epiphany|kiosk' | grep -v grep"),
        "xrandr": run_cmd("DISPLAY=:0 xrandr --current"),
        "kiosk_log": tail_file("/tmp/eink-kiosk.log"),
        "startx_log": tail_file("/tmp/eink-startx.log"),
        "ota_log": tail_file("/tmp/eink-ota.log"),
        "xorg_log": tail_file(str(Path.home() / ".local/share/xorg/Xorg.0.log"), 25),
    })


if __name__ == "__main__":
    if os.environ.get("EINK_DISABLE_USB_BUTTON", "0") != "1":
        usb_listener.start()
    host = os.environ.get("EINK_HOST", "0.0.0.0")
    port = int(os.environ.get("EINK_PORT", "8080"))
    app.run(host=host, port=port, debug=False, threaded=True)
