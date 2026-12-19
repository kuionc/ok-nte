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

    from linux_port.win32_import_shim import install as install_win32_shim

    install_win32_shim()

    # ok-script must be imported before we can patch its interaction module.
    import ok  # noqa: F401

    _patch_ok_interaction_imports()

    # Install the DeviceManager replacement before OK() is constructed.
    _patch_ok_device_manager()

    from linux_port.config_linux import build_config

    config = build_config()
    if debug:
        config["debug"] = True

    ok_instance = ok.OK(config)
    ok_instance.start()
