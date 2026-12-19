#!/bin/sh
# Steam launch-option wrapper for the visible gamescope session.
# The PID written here is the gamescope process because of exec.
RUNTIME="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
printf '{"pid": %d}\n' "$$" > "$RUNTIME/ok-nte-gamescope.json"
exec gamescope --backend wayland \
  -W 1920 -H 1080 -w 1920 -h 1080 -r 60 -f --force-windows-fullscreen \
  -- "$@" >> "$RUNTIME/ok-nte-gamescope.log" 2>&1
