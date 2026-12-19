"""Input injection into gamescope through libei (EIS).

This mirrors MaaFramework's Linux EiInput backend: connect as a libei sender to
gamescope's EIS socket (for example ``$XDG_RUNTIME_DIR/gamescope-0-ei``), bind
pointer/button/keyboard capabilities, and send events directly into gamescope.
Input therefore does not depend on host compositor focus or visibility.
"""

from __future__ import annotations

import ctypes
import os
import select
import threading
import time
from pathlib import Path

from src.utils import clock

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112

# enum ei_device_capability
CAP_POINTER = 1 << 0
CAP_POINTER_ABSOLUTE = 1 << 1
CAP_KEYBOARD = 1 << 2
CAP_TOUCH = 1 << 3
CAP_SCROLL = 1 << 4
CAP_BUTTON = 1 << 5
CAP_TEXT = 1 << 6

# enum ei_event_type
EVENT_CONNECT = 1
EVENT_DISCONNECT = 2
EVENT_SEAT_ADDED = 3
EVENT_SEAT_REMOVED = 4
EVENT_DEVICE_ADDED = 5
EVENT_DEVICE_REMOVED = 6
EVENT_DEVICE_PAUSED = 7
EVENT_DEVICE_RESUMED = 8
EVENT_KEYBOARD_MODIFIERS = 9
EVENT_PONG = 90
EVENT_SYNC = 91


class LibeiError(RuntimeError):
    pass


def _socket_inodes(pid: int) -> set[int]:
    inodes: set[int] = set()
    fd_dir = Path(f"/proc/{pid}/fd")
    try:
        entries = list(fd_dir.iterdir())
    except OSError as exc:
        raise LibeiError(f"cannot inspect fds of gamescope pid {pid}: {exc}") from exc
    for entry in entries:
        try:
            target = os.readlink(entry)
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            try:
                inodes.add(int(target[8:-1]))
            except ValueError:
                pass
    return inodes


def find_eis_socket(pid: int, *, runtime_dir: str | None = None) -> str:
    """Find the gamescope EIS socket belonging to ``pid``."""
    inodes = _socket_inodes(pid)
    paths: list[str] = []
    try:
        with open("/proc/net/unix", encoding="utf-8") as f:
            next(f, None)
            for line in f:
                parts = line.split()
                if len(parts) < 8:
                    continue
                try:
                    inode = int(parts[6])
                except ValueError:
                    continue
                path = parts[7]
                if inode not in inodes:
                    continue
                if not path.endswith("-ei"):
                    continue
                if runtime_dir and not path.startswith(runtime_dir.rstrip("/") + "/"):
                    continue
                if path not in paths:
                    paths.append(path)
    except OSError as exc:
        raise LibeiError(f"cannot read /proc/net/unix: {exc}") from exc

    if paths:
        return paths[0]

    # Fallback for situations where /proc/net/unix is restricted: use a unique
    # gamescope EIS socket in the runtime directory.
    runtime = Path(runtime_dir or os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"))
    candidates = [str(p) for p in runtime.glob("gamescope-*-ei")]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise LibeiError("no gamescope EIS socket found")
    raise LibeiError(f"cannot map pid {pid} to one of {len(candidates)} gamescope EIS sockets")


class LibeiInput:
    """libei sender bound to a gamescope EIS socket."""

    def __init__(self, eis_socket_path: str | None = None, *, pid: int | None = None,
                 app_name: str = "ok-nte", width: int = 1920, height: int = 1080):
        self.eis_socket_path = eis_socket_path
        self.pid = pid
        self.app_name = app_name
        self.width = width
        self.height = height
        self._lib = None
        self._ei = None
        self._device = None
        self._fd = -1
        self._connected = False
        self._emulating = False
        self._sequence = 0
        self._lock = threading.RLock()

    @property
    def connected(self) -> bool:
        return self._connected and self._device is not None

    def _load_library(self):
        lib = ctypes.CDLL("libei.so.1")
        c_void_p = ctypes.c_void_p
        c_int = ctypes.c_int
        c_uint64 = ctypes.c_uint64

        lib.ei_new_sender.argtypes = [c_void_p]
        lib.ei_new_sender.restype = c_void_p
        lib.ei_configure_name.argtypes = [c_void_p, ctypes.c_char_p]
        lib.ei_configure_name.restype = None
        lib.ei_setup_backend_socket.argtypes = [c_void_p, ctypes.c_char_p]
        lib.ei_setup_backend_socket.restype = c_int
        lib.ei_get_fd.argtypes = [c_void_p]
        lib.ei_get_fd.restype = c_int
        lib.ei_dispatch.argtypes = [c_void_p]
        lib.ei_dispatch.restype = None
        lib.ei_get_event.argtypes = [c_void_p]
        lib.ei_get_event.restype = c_void_p
        lib.ei_event_unref.argtypes = [c_void_p]
        lib.ei_event_unref.restype = c_void_p
        lib.ei_event_get_type.argtypes = [c_void_p]
        lib.ei_event_get_type.restype = c_int
        lib.ei_event_get_seat.argtypes = [c_void_p]
        lib.ei_event_get_seat.restype = c_void_p
        lib.ei_event_get_device.argtypes = [c_void_p]
        lib.ei_event_get_device.restype = c_void_p
        lib.ei_seat_bind_capabilities.argtypes = [c_void_p]
        lib.ei_seat_bind_capabilities.restype = None
        lib.ei_device_ref.argtypes = [c_void_p]
        lib.ei_device_ref.restype = c_void_p
        lib.ei_device_unref.argtypes = [c_void_p]
        lib.ei_device_unref.restype = c_void_p
        lib.ei_device_has_capability.argtypes = [c_void_p, c_int]
        lib.ei_device_has_capability.restype = ctypes.c_bool
        lib.ei_device_start_emulating.argtypes = [c_void_p, ctypes.c_uint32]
        lib.ei_device_start_emulating.restype = None
        lib.ei_device_stop_emulating.argtypes = [c_void_p]
        lib.ei_device_stop_emulating.restype = None
        lib.ei_device_frame.argtypes = [c_void_p, c_uint64]
        lib.ei_device_frame.restype = None
        lib.ei_now.argtypes = [c_void_p]
        lib.ei_now.restype = c_uint64
        lib.ei_device_pointer_motion.argtypes = [c_void_p, ctypes.c_double, ctypes.c_double]
        lib.ei_device_pointer_motion.restype = None
        lib.ei_device_pointer_motion_absolute.argtypes = [c_void_p, ctypes.c_double, ctypes.c_double]
        lib.ei_device_pointer_motion_absolute.restype = None
        lib.ei_device_button_button.argtypes = [c_void_p, ctypes.c_uint32, ctypes.c_bool]
        lib.ei_device_button_button.restype = None
        lib.ei_device_keyboard_key.argtypes = [c_void_p, ctypes.c_uint32, ctypes.c_bool]
        lib.ei_device_keyboard_key.restype = None
        lib.ei_device_scroll_discrete.argtypes = [c_void_p, ctypes.c_int32, ctypes.c_int32]
        lib.ei_device_scroll_discrete.restype = None
        lib.ei_device_text_utf8.argtypes = [c_void_p, ctypes.c_char_p]
        lib.ei_device_text_utf8.restype = None
        lib.ei_unref.argtypes = [c_void_p]
        lib.ei_unref.restype = c_void_p
        return lib

    def _release_device(self) -> None:
        if self._device is not None and self._lib is not None:
            if self._emulating:
                self._lib.ei_device_stop_emulating(self._device)
                self._emulating = False
            self._lib.ei_device_unref(self._device)
        self._device = None
        self._connected = False

    def _handle_event(self, event) -> None:
        lib = self._lib
        event_type = lib.ei_event_get_type(event)
        if event_type == EVENT_SEAT_ADDED:
            seat = lib.ei_event_get_seat(event)
            lib.ei_seat_bind_capabilities(
                seat,
                ctypes.c_uint64(CAP_POINTER),
                ctypes.c_uint64(CAP_POINTER_ABSOLUTE),
                ctypes.c_uint64(CAP_KEYBOARD),
                ctypes.c_uint64(CAP_BUTTON),
                ctypes.c_uint64(CAP_SCROLL),
                ctypes.c_uint64(CAP_TEXT),
                ctypes.c_void_p(0),
            )
        elif event_type == EVENT_DEVICE_ADDED:
            dev = lib.ei_event_get_device(event)
            has_keyboard = lib.ei_device_has_capability(dev, CAP_KEYBOARD) if dev else False
            has_abs_pointer = lib.ei_device_has_capability(dev, CAP_POINTER_ABSOLUTE) if dev else False
            if has_keyboard and has_abs_pointer:
                if self._device is not None:
                    self._release_device()
                self._device = lib.ei_device_ref(dev)
        elif event_type == EVENT_DEVICE_RESUMED:
            dev = lib.ei_event_get_device(event)
            if dev and dev == self._device:
                self._connected = True
                if self._emulating:
                    self._sequence += 1
                    lib.ei_device_start_emulating(self._device, self._sequence)
                    lib.ei_device_frame(self._device, lib.ei_now(self._ei))
        elif event_type == EVENT_DEVICE_PAUSED:
            dev = lib.ei_event_get_device(event)
            if dev and dev == self._device:
                self._connected = False
        elif event_type == EVENT_DEVICE_REMOVED:
            dev = lib.ei_event_get_device(event)
            if dev and dev == self._device:
                self._release_device()
        elif event_type == EVENT_DISCONNECT:
            self._release_device()
        elif event_type == EVENT_SYNC:
            if self._device is not None:
                lib.ei_device_frame(self._device, lib.ei_now(self._ei))

    def _pump_locked(self, timeout: float = 0.0) -> int:
        if self._lib is None or self._ei is None or self._fd < 0:
            return 0
        self._next_event_locked()
        ready, _, _ = select.select([self._fd], [], [], timeout)
        if not ready:
            self._next_event_locked()
            return 0
        self._lib.ei_dispatch(self._ei)
        count = 0
        while True:
            event = self._lib.ei_get_event(self._ei)
            if not event:
                break
            try:
                self._handle_event(event)
            finally:
                self._lib.ei_event_unref(event)
            count += 1
        return count

    def _next_event_locked(self) -> int:
        if self._lib is None or self._ei is None:
            return 0
        count = 0
        while True:
            event = self._lib.ei_get_event(self._ei)
            if not event:
                break
            try:
                self._handle_event(event)
            finally:
                self._lib.ei_event_unref(event)
            count += 1
        return count

    def open(self, timeout: float = 5.0) -> None:
        with self._lock:
            if self._ei is not None:
                return
            if self.eis_socket_path is None:
                if self.pid is None:
                    raise LibeiError("either eis_socket_path or pid is required")
                self.eis_socket_path = find_eis_socket(self.pid)
            self._lib = self._load_library()
            ei = self._lib.ei_new_sender(None)
            if not ei:
                raise LibeiError("ei_new_sender failed")
            self._ei = ei
            self._lib.ei_configure_name(ei, self.app_name.encode("utf-8"))
            rc = self._lib.ei_setup_backend_socket(ei, self.eis_socket_path.encode("utf-8"))
            if rc < 0:
                self.close()
                raise LibeiError(f"ei_setup_backend_socket failed ({rc}) for {self.eis_socket_path}")
            self._fd = self._lib.ei_get_fd(ei)
            if self._fd < 0:
                self.close()
                raise LibeiError("ei_get_fd failed")

            deadline = clock.timer(timeout=timeout)
            while not self._connected and not deadline.expired():
                self._pump_locked(0.1)
            if not self._connected or self._device is None:
                self.close()
                raise LibeiError(f"timed out waiting for gamescope EIS device at {self.eis_socket_path}")

            self._sequence = 1
            self._lib.ei_device_start_emulating(self._device, self._sequence)
            self._lib.ei_device_frame(self._device, self._lib.ei_now(ei))
            self._emulating = True
            time.sleep(0.1)

    def close(self) -> None:
        with self._lock:
            lib, ei = self._lib, self._ei
            if lib is not None:
                self._release_device()
                if ei is not None:
                    lib.ei_unref(ei)
            self._ei = None
            self._lib = None
            self._fd = -1
            self._connected = False
            self._emulating = False

    def _require_device(self):
        with self._lock:
            if self._ei is None or self._lib is None:
                raise LibeiError("input is not open")
            self._pump_locked(0.0)
            if not self._connected or self._device is None:
                # Give a pending resume a short chance to arrive.
                self._pump_locked(0.05)
            if not self._connected or self._device is None:
                raise LibeiError("gamescope EIS device is not resumed")
            return self._lib, self._device

    def _frame(self) -> None:
        self._lib.ei_device_frame(self._device, self._lib.ei_now(self._ei))

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        return max(0.0, min(float(self.width - 1), float(x))), max(0.0, min(float(self.height - 1), float(y)))

    def move_abs(self, x: float, y: float) -> None:
        with self._lock:
            lib, dev = self._require_device()
            x, y = self._clamp(x, y)
            lib.ei_device_pointer_motion_absolute(dev, x, y)
            self._frame()

    def relative_move(self, dx: float, dy: float) -> None:
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_pointer_motion(dev, float(dx), float(dy))
            self._frame()

    def mouse_down(self, button: int = BTN_LEFT) -> None:
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_button_button(dev, button, True)
            self._frame()

    def mouse_up(self, button: int = BTN_LEFT) -> None:
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_button_button(dev, button, False)
            self._frame()

    def click(self, x: float, y: float, button: int = BTN_LEFT, press_delay: float = 0.06) -> None:
        self.move_abs(x, y)
        time.sleep(0.03)
        self.mouse_down(button)
        time.sleep(press_delay)
        self.mouse_up(button)

    def key_down(self, code: int) -> None:
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_keyboard_key(dev, int(code), True)
            self._frame()

    def key_up(self, code: int) -> None:
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_keyboard_key(dev, int(code), False)
            self._frame()

    def press_key(self, code: int, press_delay: float = 0.05) -> None:
        self.key_down(code)
        time.sleep(press_delay)
        self.key_up(code)

    def scroll(self, dx: int, dy: int) -> None:
        """Send wheel notches; positive dy scrolls up, matching Maa's EiInput sign handling.

        libei discrete scroll uses 120 units per wheel notch.
        """
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_scroll_discrete(dev, int(dx) * 120, -int(dy) * 120)
            self._frame()

    def text(self, text: str) -> None:
        with self._lock:
            lib, dev = self._require_device()
            lib.ei_device_text_utf8(dev, text.encode("utf-8"))
            self._frame()

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
