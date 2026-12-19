# ok-nte Linux / gamescope port

This directory contains the Linux-specific adaptation layer. It is intentionally
kept separate from the upstream `src/` tree so the fork can be rebased onto
upstream without touching game tasks or vision logic.

## Target architecture

- Upstream `src/` stays unmodified whenever possible.
- Our entry point installs the Linux adapters, then starts the upstream `ok.OK`
  application.
- Capture: gamescope PipeWire `Video/Source` node, consumed through GStreamer
  `pipewiresrc`.
- Input: libei (EIS) sender connected directly to gamescope's
  `$XDG_RUNTIME_DIR/gamescope-<n>-ei` socket. This matches MaaFramework's Linux
  `EiInput` and does not depend on host compositor focus or visibility.
- Audio: a dedicated PipeWire null sink (`ok_nte_game`) receives game audio;
  its monitor is looped back to the current default output and captured by
  `parec` for the upstream sound trigger. The route runs a watcher that moves
  sink inputs whose `application.name` matches `OK_NTE_AUDIO_APPS` (default
  `NTE`) onto the sink, because NTE's PipeWire stream ignored `PULSE_SINK`.
- Windows-only features (mouse blocker, screen saver detection, updater,
  launcher integration) are disabled or replaced at the adapter boundary.
- Replacements of ok-script internals live in one bootstrap module with an
  explicit patch list, so upstream API changes are easy to locate.

## Layout

```text
run_linux.py                 entry point
linux_port/
  bootstrap.py               install adapter overrides before ok starts
  config_linux.py            overlay of the upstream config
  device.py                  DeviceManager replacement for gamescope
  capture_method.py          ok-script capture backend adapter
  interaction.py             linux NTEInteraction backed by libei
  capture_gamescope.py       PipeWire capture backend
  input_libei.py             libei/EIS input into gamescope
  audio_pipewire.py          game audio sink, loopback and monitor capture
  runtime.py                 gamescope pid/runtime file helpers
  win32_import_shim.py       import-time compatibility only
```

Audio route CLI (wraps any command, keeps the sink alive until it exits):

```sh
.venv/bin/python -m linux_port.audio_pipewire -- <gamescope command...>
```

The command runs with `PULSE_SINK=ok_nte_game`, while the sink monitor is played
back to the default physical output and captured for the sound trigger. The
sink and loopback modules are unloaded when the command exits. Sound trigger is
re-enabled in the task list and remains disabled by the task's own default
configuration until the user enables it.

The initial integration keeps the UI launchable without gamescope running: capture
and input connect lazily and report unavailable until gamescope is started. The
gamescope PID is read from `OK_NTE_GAMESCOPE_PID` or from
`$XDG_RUNTIME_DIR/ok-nte-gamescope.json` (`{"pid": ...}`).

## Runtime environment

Python 3.12 is managed by uv outside the system Python (CachyOS currently ships
3.14, while ok-nte requires 3.12):

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r linux_port/requirements-linux.txt
.venv/bin/python run_linux.py
```

`linux_port/requirements-linux.txt` pins the UI, vision and audio DSP
dependencies (librosa/scipy/soundfile; sounddevice is not needed).
PyGObject builds from source and needs meson/ninja plus glib/gstreamer/cairo
development headers (already present on this machine). `icons/`, `assets/` and
`ok_templates/` are checked out; the UI starts without missing model/preset
errors.

## Verified on 2026-12-19

- gamescope 3.17.0 exposes a `Video/Source` node named `gamescope`; the node's
  `object.serial` can be matched to the gamescope process via the PipeWire
  client's `application.process.id`.
- GStreamer `pipewiresrc` consumes that node with no portal. `capture_gamescope.py`
  returned changing 1920x1080 BGR frames from a headless gamescope running glxgears.
- To get a 1920x1080 stream, gamescope must run fullscreen (or headless). A
  windowed gamescope tiled by niri exposes its host window size instead (observed
  942x1056), which is not suitable for ok-nte's 1920x1080 templates.
- MXU's Linux-Gamescope controller uses PipeWire (screencap_method 4) plus libei
  (input_method 4) with an EIS socket such as
  `/run/user/1000/gamescope-0-ei`. It does not use uinput for this mode.
- `input_libei.py` connected to a headless gamescope EIS socket and delivered
  left/right clicks, keyboard input, relative pointer motion and discrete scroll
  to an X11/GTK probe window without host focus and without taking over the
  desktop. libei discrete scroll uses 120 units per wheel notch.
- The full LinuxDeviceManager adapter chain was exercised against a headless
  gamescope probe: capture connected, returned a 1920x1080 uint8 frame, and a
  click plus the 'a' key were received by the probe window.
- `run_linux.py` launched the upstream Qt UI both offscreen and in niri (window
  title `ok-nte dev   — ok-nte`), after fetching `icons`, `assets` and
  `ok_templates`. OCR initialized with OpenVINO on CPU and the target detector
  loaded `assets/openvino/target/best.xml` without errors.
- `audio_pipewire.py` created the null sink and loopback to the default output
  without changing the default sink, captured a test tone from its monitor, and
  removed the sink on cleanup. With the route active, SoundCombatContext started
  SoundListener using `PipeWire monitor (ok_nte_game)`.
- Real Steam launch test (AppID 4706890, headless gamescope): NTE's audio streams
  (`application.name = "NTE"`) initially went to the default sink despite
  `PULSE_SINK=ok_nte_game`; the watcher moved them to `ok_nte_game`, the monitor
  capture produced non-zero PCM, and the default sink monitor also had audio,
  confirming the loopback fan-out. The physical output stayed unchanged.
- In the same real NTE session, the PipeWire capture returned changing 1920x1080
  frames of the game; a libei click at (1868, 47) opened the in-game settings
  panel and an ESC key closed it. Steam launch options and all test processes
  were restored/cleaned up afterwards.
