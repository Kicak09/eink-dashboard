"""Optional USB OTG / HID physical button listener using python3-evdev.

Maps a single physical USB button (keyboard, foot pedal, presentation clicker,
or macro button) to the gestures defined in the specification:
  - 1x click: start / pause / resume Pomodoro
  - 2x click: reset current Pomodoro block
  - 3x click: step back
  - Long press (> 2.0s): return to automatic schedule

Runs in a daemon thread and degrades gracefully when evdev is absent or no
USB input device is connected. Periodically rescans /dev/input/event* for
hot-plugged devices and guards all callbacks and timers safely.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional, Set

logger = logging.getLogger("eink.usb_button")

LONG_PRESS_SECONDS = 2.0
MULTI_CLICK_WINDOW = 0.55
RESCAN_INTERVAL_SECONDS = 20.0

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

        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="usb-button", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self._click_timer is not None:
                self._click_timer.cancel()
                self._click_timer = None
            self._click_count = 0
            self._press_started = None

    def _safe_invoke(self, gesture: str) -> None:
        try:
            self.on_action(gesture)
        except Exception:
            logger.exception("USB button callback failed for gesture '%s'", gesture)

    def _emit_clicks(self) -> None:
        with self._lock:
            count = self._click_count
            self._click_count = 0
            self._click_timer = None
        if count == 1:
            self._safe_invoke("click1")
        elif count == 2:
            self._safe_invoke("click2")
        elif count >= 3:
            self._safe_invoke("click3")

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
                    if self._click_timer is not None:
                        self._click_timer.cancel()
                        self._click_timer = None
                    self._click_count = 0
                    threading.Thread(target=self._safe_invoke, args=("long_press",), daemon=True).start()
                    return

                self._click_count += 1
                if self._click_timer is not None:
                    self._click_timer.cancel()
                self._click_timer = threading.Timer(MULTI_CLICK_WINDOW, self._emit_clicks)
                self._click_timer.daemon = True
                self._click_timer.start()

    def _open_key_devices(self, evdev_mod) -> tuple[list, Set[str]]:
        devices = []
        seen_paths: Set[str] = set()
        for path in evdev_mod.list_devices():
            seen_paths.add(path)
            try:
                dev = evdev_mod.InputDevice(path)
                caps = dev.capabilities()
                if evdev_mod.ecodes.EV_KEY in caps:
                    devices.append(dev)
                else:
                    dev.close()
            except OSError:
                continue
        return devices, seen_paths

    def _run_loop(self) -> None:
        import select
        import evdev

        while not self._stop.is_set():
            devices = []
            seen_paths: Set[str] = set()
            try:
                devices, seen_paths = self._open_key_devices(evdev)
            except OSError:
                self._stop.wait(5.0)
                continue

            if not devices:
                self._stop.wait(5.0)
                continue

            fd_map = {d.fd: d for d in devices}
            last_rescan = time.monotonic()
            try:
                while not self._stop.is_set():
                    r, _, _ = select.select(list(fd_map.keys()), [], [], 2.0)
                    for fd in r:
                        dev = fd_map.get(fd)
                        if dev is None:
                            continue
                        try:
                            for event in dev.read():
                                if event.type == evdev.ecodes.EV_KEY and event.code in TRIGGER_KEY_CODES:
                                    self._handle_key_event(event.value)
                        except BlockingIOError:
                            # Spurious wakeup on non-blocking fd; keep devices open
                            continue

                    now = time.monotonic()
                    if (now - last_rescan) >= RESCAN_INTERVAL_SECONDS:
                        last_rescan = now
                        try:
                            current_paths = set(evdev.list_devices())
                        except OSError:
                            current_paths = seen_paths
                        if current_paths != seen_paths:
                            logger.info("USB input device list changed; rescanning...")
                            break
            except (OSError, ValueError):
                # USB device unplugged, closed fd, or re-enumerated; rescan cleanly
                self._stop.wait(2.0)
            except Exception:
                logger.exception("Unexpected error in USBButtonListener loop; recovering")
                self._stop.wait(2.0)
            finally:
                for d in devices:
                    try:
                        d.close()
                    except OSError:
                        pass
