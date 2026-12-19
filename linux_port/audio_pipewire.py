"""PipeWire audio routing and capture for ok-nte sound triggers.

Creates a dedicated virtual sink for gamescope's game audio, loops its monitor
back to the current physical/default sink so the user still hears the game, and
exposes the virtual sink monitor as an upstream AudioCaptureSource.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import types

import numpy as np

# Avoid importing the Windows-only WASAPI loopback module when the capture
# package is imported. The real ProcessLoopbackSource is never used on Linux.
if "src.sound_trigger.capture.process_loopback" not in sys.modules:
    _fake_loopback = types.ModuleType("src.sound_trigger.capture.process_loopback")
    _fake_loopback.ProcessLoopbackSource = type("ProcessLoopbackSource", (), {})
    sys.modules["src.sound_trigger.capture.process_loopback"] = _fake_loopback

from src.sound_trigger.capture.base import CAPTURE_SAMPLE_RATE, AudioCaptureSource

DEFAULT_SINK_NAME = "ok_nte_game"
DEFAULT_CHUNK_BYTES = 8192


def _pactl(*args: str, timeout: float = 10.0) -> str:
    result = subprocess.run(
        ["pactl", *args], capture_output=True, text=True, timeout=timeout
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"pactl {' '.join(args)} failed ({result.returncode}): {detail}")
    return result.stdout.strip()


class PipeWireAudioRoute:
    """Dedicated game sink fanned out to the physical output and a monitor."""

    def __init__(
        self,
        sink_name: str = DEFAULT_SINK_NAME,
        *,
        connect_output: bool = True,
        latency_msec: int = 20,
        app_names: tuple[str, ...] | None = None,
    ):
        self.sink_name = sink_name
        self.connect_output = connect_output
        self.latency_msec = latency_msec
        if app_names is None:
            configured = os.environ.get("OK_NTE_AUDIO_APPS", "NTE")
            app_names = tuple(name.strip() for name in configured.split(",") if name.strip())
        self.app_names = app_names
        self._null_module: str | None = None
        self._loopback_module: str | None = None
        self.output_sink: str | None = None
        self._watch_stop = threading.Event()
        self._watch_thread: threading.Thread | None = None

    @property
    def env(self) -> dict[str, str]:
        return {"PULSE_SINK": self.sink_name}

    def start(self) -> None:
        if self._null_module is not None:
            return
        try:
            self._null_module = _pactl(
                "load-module",
                "module-null-sink",
                f"sink_name={self.sink_name}",
                "sink_properties=device.description=ok-nte-game-audio",
            )
            if self.connect_output:
                self.output_sink = _pactl("get-default-sink")
                self._loopback_module = _pactl(
                    "load-module",
                    "module-loopback",
                    f"source={self.sink_name}.monitor",
                    f"sink={self.output_sink}",
                    f"latency_msec={self.latency_msec}",
                    "source_dont_move=true",
                )
            if self.app_names:
                self._watch_stop = threading.Event()
                self._watch_thread = threading.Thread(
                    target=self._watch_streams, name="ok-nte-audio-route", daemon=True
                )
                self._watch_thread.start()
        except Exception:
            self.stop()
            raise

    def _sink_index(self, name: str) -> str | None:
        for line in _pactl("list", "short", "sinks").splitlines():
            fields = line.split("\t")
            if len(fields) > 1 and fields[1] == name:
                return fields[0]
        return None

    def _move_matching_streams(self, target_index: str) -> None:
        import re

        output = _pactl("list", "sink-inputs")
        blocks = re.split(r"(?=^Sink Input #)", output, flags=re.M)
        wanted = set(self.app_names)
        for block in blocks:
            match = re.match(r"Sink Input #(\d+)", block)
            if not match:
                continue
            app = re.search(r'application\.name = "([^"]*)"', block)
            if not app or app.group(1) not in wanted:
                continue
            sink = re.search(r"^\s*Sink: (\d+)", block, flags=re.M)
            if sink and sink.group(1) == target_index:
                continue
            _pactl("move-sink-input", match.group(1), self.sink_name)

    def _watch_streams(self) -> None:
        while not self._watch_stop.is_set():
            try:
                target = self._sink_index(self.sink_name)
                if target is not None:
                    self._move_matching_streams(target)
            except Exception:
                pass
            self._watch_stop.wait(0.5)

    def stop(self) -> None:
        self._watch_stop.set()
        thread, self._watch_thread = self._watch_thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        loopback, self._loopback_module = self._loopback_module, None
        null, self._null_module = self._null_module, None
        for module in (loopback, null):
            if module:
                try:
                    _pactl("unload-module", module)
                except Exception:
                    pass

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()


class LinuxPipeWireCaptureSource(AudioCaptureSource):
    """Capture mono float32 @48 kHz from the dedicated sink monitor with parec."""

    def __init__(self, sink_name: str | None = None, *, queue_max: int = 8):
        super().__init__(queue_max=queue_max)
        self.sink_name = sink_name or os.environ.get("OK_NTE_AUDIO_SINK") or DEFAULT_SINK_NAME
        self.sample_rate = CAPTURE_SAMPLE_RATE
        self._proc: subprocess.Popen | None = None
        self._proc_lock = threading.Lock()

    @property
    def name(self) -> str:
        return f"PipeWire monitor ({self.sink_name})"

    def _command(self) -> list[str]:
        return [
            "parec",
            f"--device={self.sink_name}.monitor",
            "--format=float32le",
            f"--rate={self.sample_rate}",
            "--channels=1",
            "--raw",
            "--latency-msec=20",
        ]

    def _monitor_exists(self) -> bool:
        try:
            result = subprocess.run(
                ["pactl", "list", "short", "sources"],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if result.returncode != 0:
            return False
        monitor = f"{self.sink_name}.monitor"
        for line in result.stdout.splitlines():
            fields = line.split("\t")
            if len(fields) > 1 and fields[1] == monitor:
                return True
        return False

    def _produce(self, push) -> None:
        # parec silently falls back to the default source (possibly a microphone)
        # when --device does not exist, so verify the dedicated monitor first.
        if not self._monitor_exists():
            raise RuntimeError(f"PipeWire monitor {self.sink_name}.monitor is not available")
        proc = subprocess.Popen(
            self._command(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        with self._proc_lock:
            self._proc = proc
        received = False
        remainder = b""
        try:
            assert proc.stdout is not None
            while not self._stop.is_set():
                data = proc.stdout.read(DEFAULT_CHUNK_BYTES)
                if not data:
                    break
                data = remainder + data
                cut = len(data) - (len(data) % 4)
                remainder = data[cut:]
                if cut == 0:
                    continue
                chunk = np.frombuffer(data[:cut], dtype="<f4").astype(np.float32, copy=True)
                received = True
                self._mark_ready()
                push(chunk)
            if not received and not self._stop.is_set():
                code = proc.wait(timeout=1)
                raise RuntimeError(f"parec exited with code {code}")
        finally:
            with self._proc_lock:
                self._proc = None
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if proc.stdout is not None:
                proc.stdout.close()

    def stop(self) -> None:
        with self._proc_lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
        super().stop()


def create_capture_source(
    mode: str = "process",
    *,
    process_name: str | None = None,
    hwnd: int | None = None,
) -> AudioCaptureSource:
    """Drop-in replacement for src.sound_trigger.capture.create_capture_source."""
    return LinuxPipeWireCaptureSource()


def _main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--":
        args = args[1:]
    if not args:
        print("usage: python -m linux_port.audio_pipewire -- <command> [args...]")
        return 2
    import signal

    sink = os.environ.get("OK_NTE_AUDIO_SINK") or DEFAULT_SINK_NAME
    route = PipeWireAudioRoute(sink, connect_output=True)
    route.start()
    proc = None
    try:
        env = dict(os.environ, **route.env)
        proc = subprocess.Popen(args, env=env)

        def _forward(signum, frame):
            if proc.poll() is None:
                proc.terminate()

        signal.signal(signal.SIGTERM, _forward)
        signal.signal(signal.SIGINT, _forward)
        return proc.wait()
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        route.stop()


if __name__ == "__main__":
    raise SystemExit(_main())
