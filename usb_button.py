"""Optional USB OTG / HID physical button listener using python3-evdev.

Maps a single physical USB button (keyboard, foot pedal, presentation clicker,
or macro button) to the gestures defined in the specification:
  - 1x click: start / pause / resume Pomodoro
  - 2x click: reset current Pomodoro block
  - 3x click: step back
  - Long press (> 2.0s): return to automatic schedule

Runs in a daemon thread and degrades gracefully when evdev is absent or no
USB input device is connected.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger("eink.usb_button")

LONG_PRESS_SECONDS = 2.0
MULTI_CLICK_WINDOW = 0.55

TRIGGER_KEY_CODES = {
    28,   # KEY_ENTER
    57,   # KEY_SPACE
    1,    # KEY_ESC
    103,  # KEY_UP
    108,  # KEY_DOWN
    104,  # KEY_PAGEUP
    109,  # KEY_PAGEDOWN
    164,  # KEY_PLAYPAUSE
    183,  # KEY_F13
    272,  # BTN_LEFT
}


class USBButtonListener:
    """Listens to /dev/input/event* devices if evdev is available."""

    def __init__(self, on_action: Callable[[str], None]) -> None:
        self.on_action = on_action
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._click_count = 0
        self._click_timer: Optional[threading.Timer] = None
        self._press_started: Optional[float] = None
        self._lock = threading.Lock()

    def start(self) -> None:
        try:
            import evdev  # noqa: F401
        except ImportError:
            logger.info("python3-evdev not installed; USB hardware button listener disabled (browser keyboard still works).")
            return

        self._thread = threading.Thread(target=self._run_loop, name="usb-button", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._click_timer:
            self._click_timer.cancel()

    def _emit_clicks(self) -> None:
        with self._lock:
            count = self._click_count
            self._click_count = 0
            self._click_timer = None
        if count == 1:
            self.on_action("click1")
        elif count == 2:
            self.on_action("click2")
        elif count >= 3:
            self.on_action("click3")

    def _handle_key_event(self, value: int) -> None:
        # value: 1 = down, 0 = up, 2 = autorepeat
        now = time.monotonic()
        with self._lock:
            if value == 1:
                self._press_started = now
            elif value == 0 and self._press_started is not None:
                duration = now - self._press_started
                self._press_started = None
                if duration >= LONG_PRESS_SECONDS:
                    if self._click_timer:
                        self._click_timer.cancel()
                        self._click_timer = None
                    self._click_count = 0
                    threading.Thread(target=self.on_action, args=("long_press",), daemon=True).start()
                    return

                self._click_count += 1
                if self._click_timer:
                    self._click_timer.cancel()
                self._click_timer = threading.Timer(MULTI_CLICK_WINDOW, self._emit_clicks)
                self._click_timer.daemon = True
                self._click_timer.start()

    def _run_loop(self) -> None:
        import select
        import evdev

        while not self._stop.is_set():
            devices = []
            try:
                for path in evdev.list_devices():
                    try:
                        dev = evdev.InputDevice(path)
                        caps = dev.capabilities()
                        if evdev.ecodes.EV_KEY in caps:
                            devices.append(dev)
                        else:
                            dev.close()
                    except OSError:
                        continue
            except OSError:
                time.sleep(5)
                continue

            if not devices:
                time.sleep(5)
                continue

            fd_map = {d.fd: d for d in devices}
            try:
                while not self._stop.is_set():
                    r, _, _ = select.select(list(fd_map.keys()), [], [], 2.0)
                    for fd in r:
                        dev = fd_map[fd]
                        for event in dev.read():
                            if event.type == evdev.ecodes.EV_KEY and event.code in TRIGGER_KEY_CODES:
                                self._handle_key_event(event.value)
            except OSError:
                # USB device unplugged or re-enumerated; rescan cleanly
                time.sleep(2)
            finally:
                for d in devices:
                    try:
                        d.close()
                    except OSError:
                        pass
