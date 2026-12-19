"""Linux interaction backend for gamescope using libei."""

from __future__ import annotations

import threading
import time

from ok import Logger
from ok.device.interaction import BaseInteraction
from src.interaction.NTEInteraction import NTEInteraction

from linux_port.input_libei import BTN_LEFT, BTN_MIDDLE, BTN_RIGHT, LibeiInput
from linux_port.runtime import resolve_gamescope_pid

logger = Logger.get_logger(__name__)

# Linux evdev key codes (input-event-codes.h).
_EVDEV_KEYS = {
    "esc": 1, "escape": 1,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "minus": 12, "-": 12, "equal": 13, "=": 13, "backspace": 14, "tab": 15,
    "q": 16, "w": 17, "e": 18, "r": 19, "t": 20, "y": 21, "u": 22, "i": 23, "o": 24, "p": 25,
    "leftbrace": 26, "[": 26, "rightbrace": 27, "]": 27, "enter": 28, "return": 28,
    "leftctrl": 29, "leftcontrol": 29, "lctrl": 29, "ctrl": 29, "control": 29,
    "a": 30, "s": 31, "d": 32, "f": 33, "g": 34, "h": 35, "j": 36, "k": 37, "l": 38,
    "semicolon": 39, ";": 39, "apostrophe": 40, "'": 40, "grave": 41, "`": 41,
    "leftshift": 42, "lshift": 42, "shift": 42, "backslash": 43, "\\": 43,
    "z": 44, "x": 45, "c": 46, "v": 47, "b": 48, "n": 49, "m": 50,
    "comma": 51, ",": 51, "dot": 52, "period": 52, ".": 52, "slash": 53, "/": 53,
    "rightshift": 54, "rshift": 54, "kpasterisk": 55, "leftalt": 56, "lalt": 56, "alt": 56,
    "space": 57, "spacebar": 57, "capslock": 58, "caps_lock": 58,
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63, "f6": 64,
    "f7": 65, "f8": 66, "f9": 67, "f10": 68, "f11": 87, "f12": 88,
    "numlock": 69, "scrolllock": 70, "kp7": 71, "kp8": 72, "kp9": 73, "kpminus": 74,
    "kp4": 75, "kp5": 76, "kp6": 77, "kpplus": 78, "kp1": 79, "kp2": 80, "kp3": 81,
    "kp0": 82, "kpdot": 83, "zenkakuhankaku": 85, "ro": 89, "katakana": 90,
    "hiragana": 91, "henkan": 92, "katakanahiragana": 93, "muhenkan": 94,
    "kpenter": 96, "rightctrl": 97, "rctrl": 97, "kpslash": 98, "sysrq": 99,
    "rightalt": 100, "ralt": 100, "linefeed": 101, "home": 102, "up": 103,
    "pageup": 104, "page_up": 104, "left": 105, "right": 106, "end": 107,
    "down": 108, "pagedown": 109, "page_down": 109, "insert": 110, "delete": 111,
    "leftmeta": 125, "leftwin": 125, "win": 125, "cmd": 125, "meta": 125,
    "rightmeta": 126, "rightwin": 126, "compose": 127, "pause": 119,
    "leftbrace2": 26, "num": 69,
}

_BUTTONS = {
    "left": BTN_LEFT,
    "right": BTN_RIGHT,
    "middle": BTN_MIDDLE,
}


def _key_code(key) -> int | None:
    if isinstance(key, int):
        return key
    name = str(key).strip().lower()
    if len(name) == 1:
        return _EVDEV_KEYS.get(name)
    return _EVDEV_KEYS.get(name.replace(" ", "_"), _EVDEV_KEYS.get(name))


class LinuxNTEInteraction(NTEInteraction):
    """Replacement for the Win32 NTEInteraction using libei into gamescope."""

    def __init__(self, capture, hwnd_window=None, pid: int | None = None):
        BaseInteraction.__init__(self, capture)
        self.hwnd_window = hwnd_window
        self.pid = pid
        self._input: LibeiInput | None = None
        self._input_lock = threading.RLock()
        self._operating = False
        self._block_depth = 0
        self._destroyed = False

    def _ensure_input(self) -> LibeiInput:
        with self._input_lock:
            if self._input is None:
                pid = self.pid if self.pid is not None else resolve_gamescope_pid()
                self._input = LibeiInput(pid=pid)
                self._input.open()
            return self._input

    def should_capture(self) -> bool:
        return True

    def clickable(self) -> bool:
        return True

    def on_run(self) -> None:
        pass

    def on_destroy(self) -> None:
        with self._input_lock:
            self._destroyed = True
            inp, self._input = self._input, None
        if inp is not None:
            inp.close()

    def activate(self, hwnd=None):
        """Windows PostMessage activation is not needed; verify libei is usable."""
        try:
            self._ensure_input()
            return True
        except Exception as exc:
            logger.warning(f"libei input is not available: {exc}")
            return False

    def deactivate(self, hwnd=None):
        return True

    def try_activate(self, force=False):
        return self.activate()

    def block_input(self):
        with self._input_lock:
            self._block_depth += 1

    def unblock_input(self):
        with self._input_lock:
            self._block_depth = max(0, self._block_depth - 1)

    def operate(self, fun, block=False, restore_cursor=True):
        with self._input_lock:
            self._operating = True
            try:
                return fun()
            finally:
                self._operating = False

    @staticmethod
    def _center(capture) -> tuple[float, float]:
        return round(capture.width * 0.5), round(capture.height * 0.5)

    def _resolve_xy(self, x, y) -> tuple[float, float]:
        if x is None or y is None or x < 0 or y < 0:
            return self._center(self.capture)
        return float(x), float(y)

    def click(self, x=-1, y=-1, move_back=False, name=None, down_time=0.01, move=True, key="left"):
        button = _BUTTONS.get(str(key).lower(), BTN_LEFT)
        px, py = self._resolve_xy(x, y)
        with self._input_lock:
            inp = self._ensure_input()
            if move:
                inp.move_abs(px, py)
                time.sleep(0.03)
            inp.mouse_down(button)
            time.sleep(max(0.001, down_time))
            inp.mouse_up(button)
        return True

    def move(self, x, y, down_btn=0):
        px, py = self._resolve_xy(x, y)
        with self._input_lock:
            self._ensure_input().move_abs(px, py)
        return True

    def mouse_down(self, x=-1, y=-1, name=None, key="left", **kwargs):
        button = kwargs.get("button", key)
        btn = _BUTTONS.get(str(button).lower(), BTN_LEFT)
        px, py = self._resolve_xy(x, y)
        with self._input_lock:
            inp = self._ensure_input()
            if x is not None and y is not None and x >= 0 and y >= 0:
                inp.move_abs(px, py)
            inp.mouse_down(btn)
        return True

    def mouse_up(self, key="left", **kwargs):
        button = kwargs.get("button", key)
        btn = _BUTTONS.get(str(button).lower(), BTN_LEFT)
        with self._input_lock:
            self._ensure_input().mouse_up(btn)
        return True

    def right_click(self, x=-1, y=-1, move_back=False, name=None):
        return self.click(x, y, move_back=move_back, name=name, key="right")

    def swipe(self, x1, y1, x2, y2, duration=500, settle_time=0):
        start = self._resolve_xy(x1, y1)
        end = self._resolve_xy(x2, y2)
        steps = max(2, min(60, int(duration / 15) + 1))
        with self._input_lock:
            inp = self._ensure_input()
            inp.move_abs(*start)
            time.sleep(0.03)
            inp.mouse_down(BTN_LEFT)
            total = max(0.0, duration / 1000.0)
            for i in range(1, steps + 1):
                t = i / steps
                inp.move_abs(start[0] + (end[0] - start[0]) * t, start[1] + (end[1] - start[1]) * t)
                time.sleep(total / steps)
            time.sleep(max(0.0, settle_time))
            inp.mouse_up(BTN_LEFT)
        return True

    def send_key(self, key, down_time=0.01):
        code = _key_code(key)
        if code is None:
            logger.error(f"unsupported key for libei: {key!r}")
            return False
        with self._input_lock:
            inp = self._ensure_input()
            inp.key_down(code)
            time.sleep(max(0.001, down_time))
            inp.key_up(code)
        return True

    def send_key_down(self, key, activate=True):
        code = _key_code(key)
        if code is None:
            logger.error(f"unsupported key for libei: {key!r}")
            return False
        with self._input_lock:
            self._ensure_input().key_down(code)
        return True

    def send_key_up(self, key):
        code = _key_code(key)
        if code is None:
            logger.error(f"unsupported key for libei: {key!r}")
            return False
        with self._input_lock:
            self._ensure_input().key_up(code)
        return True

    def input_text(self, text, activate=True):
        with self._input_lock:
            self._ensure_input().text(str(text))
        return True

    def scroll(self, x, y, scroll_amount):
        px, py = self._resolve_xy(x, y)
        with self._input_lock:
            inp = self._ensure_input()
            if x is not None and y is not None and x > 0 and y > 0:
                inp.move_abs(px, py)
                time.sleep(0.03)
            inp.scroll(0, int(scroll_amount))
        return True

    def move_mouse_relative(self, dx, dy):
        with self._input_lock:
            self._ensure_input().relative_move(dx, dy)
        return True

    def slide(self, x1, y1, x2, y2, duration=500, settle_time=0):
        return self.swipe(x1, y1, x2, y2, duration=duration, settle_time=settle_time)
