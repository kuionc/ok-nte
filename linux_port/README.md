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
- Input: try XTest against gamescope's inner XWayland display first; fall back to
  a `/dev/uinput` virtual mouse/keyboard with focus checks.
- Windows-only features (sound triggers, audio routing, mouse blocker, screen
  saver detection, updater, launcher integration) are disabled or replaced at
  the adapter boundary.
- Replacements of ok-script internals live in one bootstrap module with an
  explicit patch list, so upstream API changes are easy to locate.

## Layout

```text
run_linux.py                 entry point (not implemented yet)
linux_port/
  bootstrap.py               install adapter overrides before ok starts (planned)
  config_linux.py            overlay of the upstream config (planned)
  capture_gamescope.py       PipeWire capture backend (initial implementation)
  uinput.py                  virtual mouse/keyboard following Maa UInput (initial implementation)
  win32_import_shim.py       import-time compatibility only (planned)
```

## Verified on 2026-12-19

- gamescope 3.17.0 exposes a `Video/Source` node named `gamescope`; the node's
  `object.serial` can be matched to the gamescope process via the PipeWire
  client's `application.process.id`.
- GStreamer `pipewiresrc` consumes that node with no portal. `capture_gamescope.py`
  returned changing 1920x1080 BGR frames from a headless gamescope running glxgears.
- To get a 1920x1080 stream, gamescope must run fullscreen (or headless). A
  windowed gamescope tiled by niri exposes its host window size instead (observed
  942x1056), which is not suitable for ok-nte's 1920x1080 templates.
- `/dev/uinput` is writable by the current user through the `input` group.
- UInput end-to-end click/key verification through a focused gamescope window is
  still pending; it needs a short period without physical mouse/keyboard input so
  host focus does not change during the test.
