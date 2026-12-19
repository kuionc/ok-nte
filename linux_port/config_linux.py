"""Linux overlay over the upstream ok-nte configuration."""

from __future__ import annotations

import copy

# Upstream task entries that are Windows-only for now.
_WINDOWS_ONLY_TASKS = {
    "src.tasks.onetime.LauncherTask",
    "src.tasks.trigger.SoundTriggerTask",
    "src.tasks.trigger.AutoLoginTask",
}


def _filter_tasks(tasks):
    return [task for task in tasks if task[0] not in _WINDOWS_ONLY_TASKS]


def build_config() -> dict:
    """Build the ok-nte config without editing upstream src/config.py."""
    # Audio routing is not ported yet; avoid importing sounddevice/PortAudio
    # when upstream config builds the (later removed) routing option.
    from src.audio import routing_config

    routing_config.discover_output_devices = lambda: list(routing_config.DEFAULT_DEVICE_OPTIONS)

    from src import config as upstream_config
    from linux_port.interaction import LinuxNTEInteraction
    from linux_port.device import CAPTURE_NAME

    cfg = copy.copy(upstream_config.config)

    # Keep global options, but remove the Windows SVCL audio routing option.
    background_option = getattr(upstream_config, "background_audio_routing_config_option", None)
    if background_option is not None:
        cfg["global_configs"] = [
            option for option in cfg.get("global_configs", []) if option is not background_option
        ]

    windows = dict(cfg.get("windows") or {})
    windows.pop("hwnd_class", None)
    windows.update(
        {
            "interaction": [LinuxNTEInteraction],
            "capture_method": [CAPTURE_NAME],
            "require_bg": False,
            "start_exe": False,
            "check_hdr": False,
            "force_no_hdr": False,
        }
    )
    cfg["windows"] = windows

    # Do not load third-party plugin repositories in the initial Linux port.
    cfg["plugin"] = False
    cfg.pop("plugin_repositories", None)

    cfg["onetime_tasks"] = _filter_tasks(cfg.get("onetime_tasks", []))
    cfg["trigger_tasks"] = _filter_tasks(cfg.get("trigger_tasks", []))

    return cfg
