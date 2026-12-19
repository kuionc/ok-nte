"""Install Linux adapters and start ok-nte."""

from __future__ import annotations


def _patch_ok_interaction_imports() -> None:
    """Provide names that upstream NTEInteraction imports at module scope."""
    import ok.device.intercation as intercation

    for name in ("INPUT", "MOUSEINPUT", "SendInput"):
        if not hasattr(intercation, name):
            setattr(intercation, name, _Unavailable(name))
    for name in ("PostMessageInteraction", "GenshinInteraction"):
        if not hasattr(intercation, name):
            setattr(intercation, name, type(name, (), {}))


class _Unavailable:
    def __init__(self, name: str):
        self._name = name

    def __call__(self, *args, **kwargs):
        from linux_port.win32_import_shim import WindowsOnlyError

        raise WindowsOnlyError(f"{self._name} is only available on Windows")

    def __getattr__(self, item):
        if item.startswith("__"):
            raise AttributeError(item)
        return _Unavailable(f"{self._name}.{item}")


def _patch_ok_screenshot_fonts() -> None:
    """Avoid ok-script's None font path on Linux when %WINDIR% has no fonts."""
    import ok.core.screenshot as screenshot

    original = screenshot.find_first_existing_file

    def find_first(names, folder):
        return original(names, folder) or ""

    screenshot.find_first_existing_file = find_first


def _patch_ok_windows_only_ui() -> None:
    """Disable ok-script UI paths that assume Win32 APIs on Linux."""
    from ok.ui.qt import MainWindow as main_window_module
    from ok.ui.qt.shell import run_bar

    cls = main_window_module.MainWindow
    cls._system_accent = lambda self, *args, **kwargs: None
    cls._startup_update_check = lambda self: None

    run_bar.RunBar._release_hotkey = lambda self: None
    run_bar.RunBar._check_hotkey = lambda self: None
    run_bar.RunBar._rebind_hotkey = staticmethod(lambda hotkey: None)


def _install_audio_capture() -> None:
    """Replace WASAPI process loopback with the PipeWire sink-monitor source."""
    import sys
    import types

    fake = types.ModuleType("src.sound_trigger.capture.process_loopback")

    class ProcessLoopbackSource:
        pass

    fake.ProcessLoopbackSource = ProcessLoopbackSource
    sys.modules.setdefault("src.sound_trigger.capture.process_loopback", fake)

    import src.sound_trigger.capture as capture_module
    from linux_port.audio_pipewire import create_capture_source

    capture_module.create_capture_source = create_capture_source
    capture_module.ProcessLoopbackSource = ProcessLoopbackSource


def _mark_game_capture_ready(ok_instance) -> None:
    """The Windows LauncherTask is filtered out, so set its readiness flag here."""
    executor = getattr(ok_instance, "task_executor", None)
    scene = getattr(executor, "scene", None)
    if scene is not None and hasattr(scene, "set_game_capture_ready"):
        scene.set_game_capture_ready(True)


def _patch_ok_device_manager() -> None:
    import ok
    import ok.device.DeviceManager as dm

    from linux_port.device import LinuxDeviceManager

    dm.DeviceManager = LinuxDeviceManager
    if hasattr(ok, "DeviceManager"):
        ok.DeviceManager = LinuxDeviceManager


def main(*, debug: bool = False) -> None:
    import os
    import sys

    import multiprocessing

    multiprocessing.freeze_support()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(repo_root)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    # ok-script's Screenshot init reads %WINDIR%\Fonts even on Linux; it falls
    # back to Pillow's default font when no Windows font is found.
    os.environ.setdefault("WINDIR", "/nonexistent")

    from linux_port.win32_import_shim import install as install_win32_shim

    install_win32_shim()

    # ok-script must be imported before we can patch its interaction module.
    import ok  # noqa: F401

    _patch_ok_interaction_imports()
    _patch_ok_screenshot_fonts()
    _patch_ok_windows_only_ui()
    _install_audio_capture()

    # Install the DeviceManager replacement before OK() is constructed.
    _patch_ok_device_manager()

    from linux_port.config_linux import build_config

    config = build_config()
    if debug:
        config["debug"] = True

    ok_instance = ok.OK(config)
    _mark_game_capture_ready(ok_instance)
    ok_instance.start()
