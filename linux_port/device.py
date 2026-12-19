"""ok-script DeviceManager replacement for gamescope on Linux."""

from __future__ import annotations

from ok import Logger, og
from ok.core.events import communicate
from ok.device.DeviceManager import DeviceManager

from linux_port.runtime import resolve_gamescope_pid

logger = Logger.get_logger(__name__)

CAPTURE_NAME = "Gamescope"
INTERACTION_NAME = "LinuxNTEInteraction"


class GamescopeWindow:
    """Minimal window facade so upstream foreground checks keep working."""

    def __init__(self, device_manager, width: int = 1920, height: int = 1080):
        self.device_manager = device_manager
        self.hwnd = 1
        self.title = "gamescope"
        self.exe_full_path = ""
        self.exists = True
        self.visible = True
        self.x = 0
        self.y = 0
        self.width = width
        self.height = height
        self.real_x_offset = 0
        self.real_y_offset = 0
        self.real_width = width
        self.real_height = height
        self.frame_aspect_ratio = width / height

    def is_foreground(self) -> bool:
        return True

    def bring_to_front(self) -> bool:
        return True

    def get_abs_cords(self, x, y):
        return x, y

    def report_frame_size(self, width, height):
        self.width = width
        self.height = height
        self.real_width = width
        self.real_height = height

    def stop(self):
        pass


class LinuxDeviceManager(DeviceManager):
    """DeviceManager with a single gamescope device instead of Win32/ADB."""

    def __init__(self, app_config, exit_event=None, global_config=None):
        sanitized = dict(app_config)
        for key in ("windows", "browser", "adb", "child_session"):
            sanitized.pop(key, None)
        super().__init__(sanitized, exit_event, global_config)

        self.app_config = app_config
        self.windows_capture_config = dict(app_config.get("windows") or {})
        self.browser_config = None
        self.adb_capture_config = None
        self.child_session_config = None
        self.win_interaction_class = None
        self._linux_pid = resolve_gamescope_pid()
        self.hwnd_window = GamescopeWindow(self)
        self._linux_device = {
            "imei": "gamescope",
            "device": "windows",
            "model": "",
            "nick": "gamescope",
            "width": 1920,
            "height": 1080,
            "hwnd": "gamescope",
            "capture": CAPTURE_NAME,
            "connected": False,
            "full_path": "",
            "real_hwnd": 1,
            "exe": "HTGame.exe",
            "resolution": "1920x1080",
        }
        self.device_dict = {"gamescope": self._linux_device}
        self.config["preferred"] = "gamescope"
        self.config["capture"] = CAPTURE_NAME
        self.config["interaction"] = INTERACTION_NAME
        og.hwnd = self.hwnd_window
        self.windows_capture_config.setdefault(
            "interaction", [self._interaction_class()]
        )
        self.windows_capture_config["capture_method"] = [CAPTURE_NAME]

    @staticmethod
    def _interaction_class():
        from linux_port.interaction import LinuxNTEInteraction

        return LinuxNTEInteraction

    def _ensure_ready(self, force: bool = False) -> None:
        if force and self.capture_method is not None:
            self.capture_method.close()
            self.capture_method = None
        if self.capture_method is None:
            from linux_port.capture_method import GamescopeCaptureMethod

            self.capture_method = GamescopeCaptureMethod(self.exit_event, pid=self._linux_pid)
        if self.interaction is None:
            cls = self._interaction_class()
            self.interaction = cls(self.capture_method, self.hwnd_window, pid=self._linux_pid)
        else:
            self.interaction.capture = self.capture_method
        self._linux_device["width"] = self.hwnd_window.width
        self._linux_device["height"] = self.hwnd_window.height
        self._linux_device["resolution"] = f"{self.hwnd_window.width}x{self.hwnd_window.height}"
        og.hwnd = self.hwnd_window

    def get_preferred_device(self):
        return self._linux_device

    def get_devices(self):
        return [self._linux_device]

    def get_resolution(self, device=None):
        return self.hwnd_window.width, self.hwnd_window.height

    def update_resolution_for_hwnd(self):
        pass

    def get_local_overlay_source(self):
        return None

    def available_capture_methods(self, device=None):
        return [CAPTURE_NAME]

    def available_interaction_methods(self, device=None):
        return [INTERACTION_NAME]

    def get_preferred_capture(self):
        return CAPTURE_NAME

    def get_preferred_interaction(self):
        return INTERACTION_NAME

    def set_capture(self, capture):
        name = getattr(capture, "__name__", str(capture))
        if name not in (CAPTURE_NAME, "Gamescope"):
            logger.warning(f"unsupported capture method on Linux: {capture!r}")
            return
        if self.capture_method is None:
            self.start()

    def set_interaction(self, interaction):
        name = interaction.__name__ if isinstance(interaction, type) else str(interaction)
        if name not in (INTERACTION_NAME, "NTEInteraction"):
            logger.warning(f"unsupported interaction method on Linux: {interaction!r}")
            return
        if self.interaction is None:
            self.start()

    def ensure_capture(self, config=None):
        self._ensure_ready()
        return self.capture_method

    def update_capture(self, config):
        self._ensure_ready()

    def use_windows_capture(self):
        self._ensure_ready()

    def ensure_hwnd(self, *args, **kwargs):
        return self.hwnd_window

    def start(self):
        if self.handler is None:
            self.do_start()
        else:
            self.handler.post(self.do_start, remove_existing=True, skip_if_running=True)

    def _sync_start(self, timeout: float = 10.0):
        self.do_start()

    def do_start(self, notify: bool = True):
        try:
            self._ensure_ready()
            self._linux_device["connected"] = True
        except Exception as exc:
            logger.error(f"gamescope device init failed: {exc}")
            self._linux_device["connected"] = False
        if notify:
            communicate.adb_devices.emit(True)

    def refresh(self):
        if self.handler is None:
            self.do_start()
        else:
            self.handler.post(self.do_refresh, remove_existing=True, skip_if_running=True)

    def do_refresh(self, current=False):
        self.do_start(notify=False)
        communicate.adb_devices.emit(True)

    def stop_hwnd(self):
        pass

    def close(self):
        capture, self.capture_method = self.capture_method, None
        if capture is not None:
            try:
                capture.close()
            except Exception as exc:
                logger.error(f"capture close failed: {exc}")
        interaction, self.interaction = self.interaction, None
        if interaction is not None:
            try:
                interaction.on_destroy()
            except Exception as exc:
                logger.error(f"interaction close failed: {exc}")
