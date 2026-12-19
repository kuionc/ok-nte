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

## Planned layout

```text
run_linux.py                 entry point (not implemented yet)
linux_port/
  bootstrap.py               install adapter overrides before ok starts
  config_linux.py            overlay of the upstream config
  capture_gamescope.py       PipeWire capture backend
  input_xtest.py             gamescope inner XWayland input
  input_uinput.py            fallback virtual input
  win32_import_shim.py       import-time compatibility only
```

## Status

Scaffolding only. No runtime adapter is implemented yet. The next step is a
minimal probe that launches gamescope, discovers its PipeWire node, and checks
whether XTest is available on the inner XWayland display.
