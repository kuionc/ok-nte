"""Virtual mouse and keyboard through Linux /dev/uinput.

The device setup follows MaaFramework's Linux UInput backend: a combined
virtual pointer/keyboard with absolute X/Y in screen pixels, relative movement,
buttons, wheel and keyboard keys.
"""

from __future__ import annotations

import fcntl
import os
import struct
import threading
import time

EV_SYN = 0
EV_KEY = 1
EV_REL = 2
EV_ABS = 3
SYN_REPORT = 0

REL_X = 0
REL_Y = 1
REL_HWHEEL = 6
REL_WHEEL = 8
ABS_X = 0
ABS_Y = 1

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112

UINPUT_MAX_NAME_SIZE = 80
ABS_CNT = 64
BUS_VIRTUAL = 0x06


def _iow(typ: str, nr: int, size: int) -> int:
    return (1 << 30) | (size << 16) | (ord(typ) << 8) | nr


def _io(typ: str, nr: int) -> int:
    return (ord(typ) << 8) | nr


UI_DEV_CREATE = _io("U", 1)
UI_DEV_DESTROY = _io("U", 2)
UI_SET_EVBIT = _iow("U", 100, 4)
UI_SET_KEYBIT = _iow("U", 101, 4)
UI_SET_RELBIT = _iow("U", 102, 4)
UI_SET_ABSBIT = _iow("U", 103, 4)


class UInputError(RuntimeError):
    pass


class UInputDevice:
    def __init__(self, width: int = 1920, height: int = 1080, device: str = "/dev/uinput",
                 name: str = "ok-nte Virtual Input"):
        if width <= 1 or height <= 1:
            raise ValueError("screen dimensions must be greater than 1")
        self.width = width
        self.height = height
        self.device = device
        self.name = name
        self._fd: int | None = None
        self._lock = threading.RLock()

    def open(self) -> None:
        with self._lock:
            if self._fd is not None:
                return
            fd = os.open(self.device, os.O_WRONLY | os.O_NONBLOCK)
            try:
                self._setup(fd)
            except Exception:
                os.close(fd)
                raise
            self._fd = fd
            time.sleep(0.5)

    def _setbit(self, fd: int, request: int, value: int) -> None:
        try:
            fcntl.ioctl(fd, request, value)
        except OSError as exc:
            raise UInputError(f"uinput ioctl 0x{request:x} value {value} failed: {exc}") from exc

    def _setup(self, fd: int) -> None:
        for ev_type in (EV_SYN, EV_KEY, EV_REL, EV_ABS):
            self._setbit(fd, UI_SET_EVBIT, ev_type)
        for key in range(0, 105):
            self._setbit(fd, UI_SET_KEYBIT, key)
        for button in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE):
            self._setbit(fd, UI_SET_KEYBIT, button)
        for axis in (ABS_X, ABS_Y):
            self._setbit(fd, UI_SET_ABSBIT, axis)
        for axis in (REL_X, REL_Y, REL_WHEEL, REL_HWHEEL):
            self._setbit(fd, UI_SET_RELBIT, axis)

        # Legacy struct uinput_user_dev: name, input_id, ff_effects_max,
        # absmax[64], absmin[64], absfuzz[64], absflat[64].
        buf = bytearray(UINPUT_MAX_NAME_SIZE + 8 + 4 + ABS_CNT * 4 * 4)
        raw_name = self.name.encode("utf-8")[: UINPUT_MAX_NAME_SIZE - 1]
        buf[: len(raw_name)] = raw_name
        struct.pack_into("HHHH", buf, UINPUT_MAX_NAME_SIZE, BUS_VIRTUAL, 0x3255, 0x7999, 1)
        struct.pack_into("I", buf, UINPUT_MAX_NAME_SIZE + 8, 0)
        absmax_offset = UINPUT_MAX_NAME_SIZE + 12
        absmin_offset = absmax_offset + ABS_CNT * 4
        struct.pack_into("i", buf, absmax_offset + ABS_X * 4, self.width - 1)
        struct.pack_into("i", buf, absmax_offset + ABS_Y * 4, self.height - 1)
        struct.pack_into("i", buf, absmin_offset + ABS_X * 4, 0)
        struct.pack_into("i", buf, absmin_offset + ABS_Y * 4, 0)
        if os.write(fd, buf) != len(buf):
            raise UInputError("short write while configuring uinput device")
        try:
            fcntl.ioctl(fd, UI_DEV_CREATE, 0)
        except OSError as exc:
            raise UInputError(f"failed to create uinput device: {exc}") from exc

    def close(self) -> None:
        with self._lock:
            fd, self._fd = self._fd, None
            if fd is None:
                return
            try:
                fcntl.ioctl(fd, UI_DEV_DESTROY, 0)
            except OSError:
                pass
            os.close(fd)

    def _require_fd(self) -> int:
        if self._fd is None:
            raise UInputError("uinput device is not open")
        return self._fd

    def _emit(self, ev_type: int, code: int, value: int) -> None:
        with self._lock:
            fd = self._require_fd()
            os.write(fd, struct.pack("qqHHi", 0, 0, ev_type, code, value))

    def _syn(self) -> None:
        self._emit(EV_SYN, SYN_REPORT, 0)

    def _clamp_x(self, x: int | float) -> int:
        return max(0, min(self.width - 1, round(x)))

    def _clamp_y(self, y: int | float) -> int:
        return max(0, min(self.height - 1, round(y)))

    def move_abs(self, x: int | float, y: int | float) -> None:
        with self._lock:
            self._emit(EV_ABS, ABS_X, self._clamp_x(x))
            self._emit(EV_ABS, ABS_Y, self._clamp_y(y))
            self._syn()

    def mouse_down(self, button: int = BTN_LEFT) -> None:
        with self._lock:
            self._emit(EV_KEY, button, 1)
            self._syn()

    def mouse_up(self, button: int = BTN_LEFT) -> None:
        with self._lock:
            self._emit(EV_KEY, button, 0)
            self._syn()

    def click(self, x: int | float, y: int | float, button: int = BTN_LEFT,
              press_delay: float = 0.06) -> None:
        self.move_abs(x, y)
        time.sleep(0.05)
        self.mouse_down(button)
        time.sleep(press_delay)
        self.mouse_up(button)

    def key_down(self, code: int) -> None:
        with self._lock:
            self._emit(EV_KEY, code, 1)
            self._syn()

    def key_up(self, code: int) -> None:
        with self._lock:
            self._emit(EV_KEY, code, 0)
            self._syn()

    def press_key(self, code: int, press_delay: float = 0.05) -> None:
        self.key_down(code)
        time.sleep(press_delay)
        self.key_up(code)

    def relative_move(self, dx: int, dy: int) -> None:
        with self._lock:
            self._emit(EV_REL, REL_X, round(dx))
            self._emit(EV_REL, REL_Y, round(dy))
            self._syn()

    def scroll(self, clicks: int, horizontal: bool = False) -> None:
        with self._lock:
            self._emit(EV_REL, REL_HWHEEL if horizontal else REL_WHEEL, round(clicks))
            self._syn()

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
