"""ok-script capture backend backed by gamescope's PipeWire node."""

from __future__ import annotations

import threading

from ok import Logger
from ok.device.capture_methods.base import BaseCaptureMethod

from linux_port.capture_gamescope import GamescopeCapture
from linux_port.runtime import load_runtime_info, resolve_gamescope_pid

logger = Logger.get_logger(__name__)


class GamescopeCaptureMethod(BaseCaptureMethod):
    name = "Gamescope"
    description = "gamescope PipeWire capture"

    def __init__(self, exit_event=None, pid: int | None = None):
        super().__init__()
        self.exit_event = exit_event or threading.Event()
        info = load_runtime_info()
        self.pid = pid if pid is not None else resolve_gamescope_pid()
        self.node_serial = info.get("pipewire_serial")
        self._capture: GamescopeCapture | None = None
        self._start_lock = threading.Lock()
        self._last_error: str | None = None

    def _ensure_started(self) -> bool:
        with self._start_lock:
            if self._capture is not None:
                return True
            try:
                node = None
                if self.node_serial is not None:
                    from linux_port.capture_gamescope import GamescopeNode

                    node = GamescopeNode(node_id=0, serial=int(self.node_serial), pid=self.pid)
                capture = GamescopeCapture(pid=self.pid, node=node)
                capture.start(timeout=3.0)
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"gamescope capture unavailable: {self._last_error}")
                return False
            self._capture = capture
            return True

    def connected(self) -> bool:
        return self._ensure_started() and self._capture is not None

    def do_get_frame(self):
        if not self._ensure_started():
            return None
        try:
            return self._capture.capture()
        except Exception as exc:
            logger.warning(f"gamescope capture failed: {exc}")
            return None

    def close(self) -> None:
        with self._start_lock:
            capture, self._capture = self._capture, None
        if capture is not None:
            capture.stop()

    def get_abs_cords(self, x, y):
        return x, y

    def clickable(self) -> bool:
        return True
