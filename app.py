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

import json
import logging
import os
import subprocess
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file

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


def _read_version() -> str:
    ver_path = BASE_DIR / "VERSION"
    try:
        if ver_path.exists():
            return ver_path.read_text(encoding="utf-8", errors="replace").strip() or "unknown"
    except OSError:
        pass
    return "unknown"


@app.route("/")
def screen_view():
    return render_template("screen.html", version=_read_version())


@app.route("/control")
def control_view():
    return render_template("control.html", version=_read_version())


@app.route("/api/state", methods=["GET"])
def api_state():
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify(state)


@app.route("/api/mode", methods=["POST"])
def api_mode():
    data = request.get_json(silent=True) or {}
    mode = str(data.get("mode", "")).strip()
    if mode not in VALID_MODES:
        return jsonify({"ok": False, "error": f"Nieznany tryb: {mode}", "valid": sorted(VALID_MODES)}), 400
    engine.set_mode(mode)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "mode": mode, "state": state})


@app.route("/api/hard-cards", methods=["POST"])
def api_hard_cards():
    raw = request.get_json(silent=True)
    if isinstance(raw, list):
        cards = raw
    elif isinstance(raw, dict) and isinstance(raw.get("cards"), list):
        cards = raw["cards"]
    else:
        return jsonify({"ok": False, "error": "Oczekiwano tablicy JSON lub obiektu {\"cards\": [...]}"}), 400
    count = engine.set_hard_cards(cards)
    return jsonify({"ok": True, "saved_count": count})


@app.route("/api/card/next", methods=["POST"])
def api_card_next():
    engine.step_card(1)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "state": state})


@app.route("/api/card/prev", methods=["POST"])
def api_card_prev():
    engine.step_card(-1)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "state": state})


@app.route("/api/card/hard", methods=["POST"])
def api_card_hard():
    data = request.get_json(silent=True) or {}
    card_id = str(data.get("id", "")).strip()
    if not card_id:
        return jsonify({"ok": False, "error": "Brak id fiszki"}), 400
    is_hard = engine.toggle_hard_card_id(card_id)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "id": card_id, "is_hard": is_hard, "state": state})


@app.route("/api/card/master", methods=["POST"])
def api_card_master():
    data = request.get_json(silent=True) or {}
    card_id = str(data.get("id", "")).strip()
    if not card_id:
        return jsonify({"ok": False, "error": "Brak id fiszki"}), 400
    is_mastered = engine.toggle_mastered(card_id)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "id": card_id, "is_mastered": is_mastered, "state": state})


@app.route("/api/cards", methods=["GET"])
def api_cards():
    return jsonify({"cards": engine.list_cards_summary()})


@app.route("/api/pomodoro", methods=["POST"])
def api_pomodoro():
    data = request.get_json(silent=True) or {}
    action = str(data.get("action", "config")).strip()
    config = {k: data[k] for k in ("total_blocks", "work_minutes", "break_minutes", "task_name") if k in data}
    try:
        p = engine.pomodoro_action(action, config if config else None)
    except (ValueError, TypeError) as exc:
        return jsonify({"ok": False, "error": f"Nieprawidłowe parametry Pomodoro: {exc}"}), 400
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "pomodoro": p, "state": state})


@app.route("/api/button", methods=["POST"])
def api_button():
    data = request.get_json(silent=True) or {}
    gesture = str(data.get("gesture", "")).strip()
    source = str(data.get("source", "browser")).strip() or "browser"
    res = engine.handle_button(gesture, source=source)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "result": res, "state": state})


@app.route("/api/settings", methods=["POST"])
def api_settings():
    data = request.get_json(silent=True) or {}
    try:
        updated = engine.update_settings(data)
    except (ValueError, TypeError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "settings": updated, "state": state})


@app.route("/api/note", methods=["POST"])
def api_note():
    data = request.get_json(silent=True) or {}
    engine.set_note(
        title=str(data.get("title", "Notatka / Akordy")),
        body=str(data.get("body", "")),
        show_now=bool(data.get("show_now", True)),
    )
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "state": state})


@app.route("/api/slide", methods=["POST"])
def api_slide():
    data = request.get_json(silent=True) or {}
    delta = int(data.get("delta", 1))
    slide = engine.step_slide(delta)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "slide": slide, "state": state})


@app.route("/manifest.json")
def pwa_manifest():
    return jsonify({
        "name": "Pilot E-Ink",
        "short_name": "E-Ink",
        "start_url": "/control",
        "display": "standalone",
        "background_color": "#f3f4f6",
        "theme_color": "#111827",
        "icons": [],
    })


@app.route("/api/pause", methods=["POST"])
def api_pause():
    data = request.get_json(silent=True) or {}
    minutes = int(data.get("minutes", 15))
    paused = engine.set_pause(minutes)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "paused": paused, "state": state})


@app.route("/api/guest", methods=["POST"])
def api_guest():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get("enabled", True))
    minutes = int(data.get("minutes", 60))
    res = engine.set_guest_mode(minutes=minutes, enabled=enabled)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "guest": res, "state": state})


@app.route("/api/quote/next", methods=["POST"])
def api_quote_next():
    data = request.get_json(silent=True) or {}
    delta = int(data.get("delta", 1))
    engine.next_quote(delta)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "state": state})


@app.route("/api/custom-cards", methods=["GET", "POST"])
def api_custom_cards():
    if request.method == "GET":
        return jsonify({"ok": True, "cards": list(engine.custom_fiszki)})
    data = request.get_json(silent=True) or {}
    try:
        card = engine.add_custom_card(data)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "card": card, "state": state})


@app.route("/api/custom-cards/<card_id>", methods=["DELETE"])
def api_delete_custom_card(card_id: str):
    deleted = engine.delete_custom_card(card_id)
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": deleted, "state": state})


@app.route("/api/notes-lib", methods=["GET", "POST"])
def api_notes_lib():
    if request.method == "GET":
        return jsonify({"ok": True, "notes": list(engine.notes_lib)})
    data = request.get_json(silent=True) or {}
    title = str(data.get("title") or "")
    body = str(data.get("body") or "")
    notes = engine.save_note_template(title, body)
    return jsonify({"ok": True, "notes": notes})


@app.route("/api/notes-lib/<note_id>", methods=["DELETE"])
def api_delete_note_lib(note_id: str):
    notes = engine.delete_note_template(note_id)
    return jsonify({"ok": True, "notes": notes})


@app.route("/api/priorities", methods=["POST"])
def api_priorities():
    data = request.get_json(silent=True) or {}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    pr = engine.set_priorities(items)
    if data.get("show_now"):
        engine.set_mode("priorities")
    state = engine.get_state()
    state["version"] = _read_version()
    return jsonify({"ok": True, "priorities": pr, "state": state})


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    epoch = engine.trigger_full_refresh()
    return jsonify({"ok": True, "refresh_epoch": epoch})


@app.route("/api/update", methods=["POST"])
def api_update():
    data = request.get_json(silent=True) or {}
    full = bool(data.get("full", False))
    script = BASE_DIR / "scripts" / "ota_update.sh"
    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    if not script.exists():
        return jsonify({"ok": False, "error": "Brak skryptu ota_update.sh"}), 404

    try:
        # Prefer launching OTA outside Flask's cgroup via sys_ctl.sh (systemd-run)
        if ctl.exists():
            chk_ctl = subprocess.run(["sudo", "-n", "-l", str(ctl)], capture_output=True, text=True, timeout=3)
            if chk_ctl.returncode == 0:
                subcmd = "start-ota-full" if full else "start-ota"
                res = subprocess.run(["sudo", "-n", str(ctl), subcmd], capture_output=True, text=True, timeout=8)
                if res.returncode == 0:
                    return jsonify({"ok": True, "message": "Aktualizacja uruchomiona w osobnym procesie — śledzę postęp..."})
                err_msg = (res.stderr or res.stdout).strip() or "Nie udało się uruchomić OTA przez sys_ctl.sh"
                return jsonify({"ok": False, "error": err_msg}), 500

        chk = subprocess.run(["sudo", "-n", "-l", str(script)], capture_output=True, text=True, timeout=3)
        if chk.returncode != 0:
            return jsonify({"ok": False, "error": "Brak uprawnień sudo dla OTA (uruchom najpierw install.sh)."}), 403
        cmd = ["sudo", "-n", str(script)]
        if full:
            cmd.append("--full")
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return jsonify({"ok": True, "message": "Aktualizacja uruchomiona — śledzę postęp..."})
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Przekroczono czas uruchamiania aktualizacji OTA."}), 504
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/ota-status", methods=["GET"])
def api_ota_status():
    status_path = Path("/run/eink-ota.status.json")
    log_path = Path("/tmp/eink-ota.log")
    status = {"state": "idle", "step": "Gotowy"}
    if status_path.exists():
        try:
            loaded = json.loads(status_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                status = loaded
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
        "version": _read_version(),
        "auto_update_on_boot": (BASE_DIR / "data" / "auto_update_on_boot").exists(),
        "log": log_tail,
    })


@app.route("/api/auto-update", methods=["POST"])
def api_auto_update():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get("enabled", False))
    flag = BASE_DIR / "data" / "auto_update_on_boot"
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        if enabled:
            tmp = flag.parent / f".{flag.name}.{os.getpid()}.tmp"
            with tmp.open("w", encoding="utf-8") as fh:
                fh.write("1\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, flag)
        else:
            flag.unlink(missing_ok=True)
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "auto_update_on_boot": flag.exists()})


@app.route("/api/restart-kiosk", methods=["POST"])
def api_restart_kiosk():
    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    try:
        res = subprocess.run(["sudo", "-n", str(ctl), "restart-kiosk"], capture_output=True, text=True, timeout=6)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Przekroczono czas odpowiedzi podczas restartu ekranu."}), 504
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    if res.returncode != 0:
        return jsonify({"ok": False, "error": (res.stderr or res.stdout).strip() or "Brak uprawnień sudo"}), 500
    return jsonify({"ok": True, "message": "Restartuję ekran E-Ink..."})


@app.route("/api/reboot", methods=["POST"])
def api_reboot():
    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    try:
        res = subprocess.run(["sudo", "-n", str(ctl), "reboot"], capture_output=True, text=True, timeout=6)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Przekroczono czas odpowiedzi podczas zlecenia restartu Pi."}), 504
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    if res.returncode != 0:
        return jsonify({"ok": False, "error": (res.stderr or res.stdout).strip() or "Brak uprawnień sudo"}), 500
    return jsonify({"ok": True, "message": "Raspberry Pi uruchamia się ponownie (~1–2 min)..."})


@app.route("/api/screenshot", methods=["GET"])
def api_screenshot():
    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"
    try:
        res = subprocess.run(["sudo", "-n", str(ctl), "screenshot"], capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Przekroczono czas oczekiwania na zrzut HDMI (X11/scrot)."}), 504
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    if res.returncode != 0:
        return jsonify({"ok": False, "error": (res.stderr or res.stdout).strip() or "Nie udało się zrobić zrzutu HDMI"}), 500
    img_path = Path("/run/eink-kiosk/screen.png")
    if not img_path.exists():
        return jsonify({"ok": False, "error": "Brak pliku zrzutu ekranu (/run/eink-kiosk/screen.png)"}), 404
    resp = send_file(str(img_path), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/debug", methods=["GET"])
def api_debug():
    ctl = BASE_DIR / "scripts" / "sys_ctl.sh"

    def run_cmd(cmd: list[str] | str, shell: bool = False) -> str:
        try:
            out = subprocess.check_output(cmd, shell=shell, stderr=subprocess.STDOUT, timeout=10)
            return out.decode("utf-8", errors="replace").strip()
        except subprocess.TimeoutExpired:
            return "err: timeout"
        except Exception as exc:
            return f"err: {exc}"

    def tail_file(path: str, lines: int = 35, missing_msg: str = "(brak pliku)") -> str:
        p = Path(path)
        if not p.exists():
            return missing_msg
        try:
            content = p.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(content[-lines:])
        except OSError as exc:
            return f"err: {exc}"

    return jsonify({
        "version": _read_version(),
        "commit": run_cmd(["git", "-c", f"safe.directory={BASE_DIR}", "-C", str(BASE_DIR), "rev-parse", "--short", "HEAD"]),
        "arch": run_cmd(["uname", "-m"]),
        "hostname": run_cmd(["hostname"]),
        "auto_update_on_boot": (BASE_DIR / "data" / "auto_update_on_boot").exists(),
        "dashboard_service": run_cmd(["systemctl", "is-active", "eink-dashboard.service"]),
        "kiosk_service": run_cmd(["systemctl", "is-active", "eink-kiosk.service"]),
        "processes": run_cmd("ps aux | grep -E 'Xorg|openbox|feh|eink_renderer|surf|chromium|kiosk' | grep -v grep", shell=True),
        "xrandr": run_cmd(["sudo", "-n", str(ctl), "xrandr"]),
        "kiosk_log": tail_file("/run/eink-kiosk/kiosk.log", missing_msg="(logi kiosku zapisywane w journald — patrz SYSTEM LOGS)"),
        "ota_log": tail_file("/tmp/eink-ota.log"),
        "system_logs": run_cmd(["sudo", "-n", str(ctl), "logs"]),
    })


if __name__ == "__main__":
    if os.environ.get("EINK_DISABLE_USB_BUTTON", "0") != "1":
        usb_listener.start()
    host = os.environ.get("EINK_HOST", "0.0.0.0")
    port = int(os.environ.get("EINK_PORT", "8080"))
    app.run(host=host, port=port, debug=False, threaded=True)
