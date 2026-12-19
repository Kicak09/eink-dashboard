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

    data = request.get_json(silent=True) or {}
    full = bool(data.get("full", False))
    script = BASE_DIR / "scripts" / "ota_update.sh"
    if not script.exists():
        return jsonify({"ok": False, "error": "Brak skryptu ota_update.sh"}), 404
    cmd = ["sudo", "-n", str(script)]
    if full:
        cmd.append("--full")
    try:
        # Quick preflight check that sudoers rule is active
        chk = subprocess.run(["sudo", "-n", "-l", str(script)], capture_output=True, text=True, timeout=3)
        if chk.returncode != 0:
            return jsonify({"ok": False, "error": "Brak uprawnień sudo dla OTA (zainstaluj najpierw v2.0 z karty SD)."}), 403
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return jsonify({"ok": True, "message": "Aktualizacja uruchomiona — śledzę postęp..."})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/ota-status", methods=["GET"])
def api_ota_status():
    import json as _json

    status_path = Path("/run/eink-ota.status.json")
    log_path = Path("/tmp/eink-ota.log")
    ver_path = BASE_DIR / "VERSION"
    status = {"state": "idle", "step": "Gotowy"}
    if status_path.exists():
        try:
            status = _json.loads(status_path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            pass
    log_tail = ""
    if log_path.exists():
        try:
            log_tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:])
        except OSError:
            pass
    return jsonify({
        "status": status,
        "version": ver_path.read_text(encoding="utf-8").strip() if ver_path.exists() else "unknown",
        "auto_update_on_boot": (BASE_DIR / "data" / "auto_update_on_boot").exists(),
        "log": log_tail,
    })


@app.route("/api/auto-update", methods=["POST"])
def api_auto_update():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get("enabled", False))
    flag = BASE_DIR / "data" / "auto_update_on_boot"
    if enabled:
        flag.write_text("1\n", encoding="utf-8")
    else:
        flag.unlink(missing_ok=True)
    return jsonify({"ok": True, "auto_update_on_boot": flag.exists()})


@app.route("/api/restart-kiosk", methods=["POST"])
def api_restart_kiosk():
    import subprocess

    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    res = subprocess.run(["sudo", "-n", str(ctl), "restart-kiosk"], capture_output=True, text=True, timeout=5)
    if res.returncode != 0:
        return jsonify({"ok": False, "error": (res.stderr or res.stdout).strip() or "Brak uprawnień sudo"}), 500
    return jsonify({"ok": True, "message": "Restartuję ekran E-Ink..."})


@app.route("/api/reboot", methods=["POST"])
def api_reboot():
    import subprocess

    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    res = subprocess.run(["sudo", "-n", str(ctl), "reboot"], capture_output=True, text=True, timeout=5)
    if res.returncode != 0:
        return jsonify({"ok": False, "error": (res.stderr or res.stdout).strip() or "Brak uprawnień sudo"}), 500
    return jsonify({"ok": True, "message": "Raspberry Pi uruchamia się ponownie (~1–2 min)..."})


@app.route("/api/screenshot", methods=["GET"])
def api_screenshot():
    import subprocess
    from flask import send_file

    # Prefer the exact live frame rendered by eink_renderer.py if present
    live_png = Path("/run/eink-kiosk/eink_display.png")
    if live_png.exists() and live_png.stat().st_size > 0:
        resp = send_file(str(live_png), mimetype="image/png")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    res = subprocess.run(["sudo", "-n", str(ctl), "screenshot"], capture_output=True, text=True, timeout=8)
    if res.returncode != 0:
        return jsonify({"ok": False, "error": (res.stderr or res.stdout).strip() or "Nie udało się zrobić zrzutu HDMI"}), 500
    img_path = Path("/run/eink-kiosk/screen.png")
    if not img_path.exists():
        return jsonify({"ok": False, "error": "Brak pliku zrzutu ekranu"}), 404
    resp = send_file(str(img_path), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/debug", methods=["GET"])
def api_debug():
    import subprocess

    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"

    def run_cmd(cmd: str) -> str:
        try:
            out = subprocess.check_output(cmd, shell=True, stderr=subprocess.STDOUT, timeout=4)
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

    ver_path = BASE_DIR / "VERSION"
    return jsonify({
        "version": ver_path.read_text(encoding="utf-8").strip() if ver_path.exists() else "unknown",
        "commit": run_cmd(f"git -c safe.directory={BASE_DIR} -C {BASE_DIR} rev-parse --short HEAD"),
        "arch": run_cmd("uname -m"),
        "hostname": run_cmd("hostname"),
        "auto_update_on_boot": (BASE_DIR / "data" / "auto_update_on_boot").exists(),
        "dashboard_service": run_cmd("systemctl is-active eink-dashboard.service"),
        "kiosk_service": run_cmd("systemctl is-active eink-kiosk.service"),
        "processes": run_cmd("ps aux | grep -E 'Xorg|openbox|surf|chromium|kiosk' | grep -v grep"),
        "xrandr": run_cmd(f"sudo -n {ctl} xrandr"),
        "kiosk_log": tail_file("/run/eink-kiosk/kiosk.log"),
        "ota_log": tail_file("/tmp/eink-ota.log"),
        "system_logs": run_cmd(f"sudo -n {ctl} logs"),
    })


if __name__ == "__main__":
    if os.environ.get("EINK_DISABLE_USB_BUTTON", "0") != "1":
        usb_listener.start()
    host = os.environ.get("EINK_HOST", "0.0.0.0")
    port = int(os.environ.get("EINK_PORT", "8080"))
    app.run(host=host, port=port, debug=False, threaded=True)
