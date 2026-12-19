"""Capture frames from a gamescope PipeWire video node.

This follows MaaFramework's Linux PipeWire capture approach: connect directly
to the Video/Source node published by gamescope instead of going through a
desktop portal. GStreamer's pipewiresrc is used as the PipeWire consumer.
"""

from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import dataclass

import numpy as np

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

Gst.init(None)


@dataclass(frozen=True)
class GamescopeNode:
    node_id: int
    serial: int
    pid: int | None


def _pw_dump() -> list[dict]:
    output = subprocess.check_output(["pw-dump"], text=True)
    return json.loads(output)


def find_gamescope_node(pid: int | None = None, *, dump: list[dict] | None = None) -> GamescopeNode:
    """Find the gamescope Video/Source node, optionally restricted to a PID."""
    objects = dump if dump is not None else _pw_dump()

    clients: dict[int, dict] = {}
    for obj in objects:
        if obj.get("type") != "PipeWire:Interface:Client":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        clients[obj["id"]] = props

    matches: list[GamescopeNode] = []
    for obj in objects:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Video/Source" or props.get("node.name") != "gamescope":
            continue
        client_id = props.get("client.id")
        try:
            client_props = clients[int(client_id)] if client_id is not None else {}
        except (TypeError, ValueError):
            client_props = {}
        proc_pid = client_props.get("application.process.id")
        try:
            node_pid = int(proc_pid) if proc_pid is not None else None
        except (TypeError, ValueError):
            node_pid = None
        serial = props.get("object.serial")
        if serial is None:
            continue
        matches.append(GamescopeNode(node_id=int(obj["id"]), serial=int(serial), pid=node_pid))

    if pid is not None:
        matches = [m for m in matches if m.pid == pid]
    if not matches:
        raise RuntimeError("no gamescope PipeWire Video/Source node found")
    if len(matches) > 1 and pid is None:
        pids = ", ".join(str(m.pid) for m in matches)
        raise RuntimeError(f"multiple gamescope PipeWire nodes found (pids: {pids}); specify pid")
    return matches[0]


class GamescopeCapture:
    """Latest-frame capture consumer for a gamescope PipeWire node."""

    def __init__(self, *, pid: int | None = None, node: GamescopeNode | None = None,
                 client_name: str = "ok-nte"):
        self.pid = pid
        self._node = node
        self.client_name = client_name
        self._pipeline = None
        self._sink = None
        self._frame: np.ndarray | None = None
        self._first_frame = threading.Event()
        self._lock = threading.Lock()
        self._error: str | None = None

    @property
    def node(self) -> GamescopeNode | None:
        return self._node

    def _on_new_sample(self, sink):
        try:
            sample = sink.emit("pull-sample")
            if sample is None:
                return Gst.FlowReturn.OK
            buffer = sample.get_buffer()
            ok, info = buffer.map(Gst.MapFlags.READ)
            if not ok:
                return Gst.FlowReturn.OK
            try:
                caps = sample.get_caps().get_structure(0)
                width = caps.get_value("width")
                height = caps.get_value("height")
                if width <= 0 or height <= 0:
                    return Gst.FlowReturn.OK
                frame = np.frombuffer(info.data, dtype=np.uint8).reshape(height, width, 3).copy()
            finally:
                buffer.unmap(info)
            with self._lock:
                self._frame = frame
            self._first_frame.set()
        except Exception as exc:  # keep GStreamer thread alive and report on start()
            self._error = f"{type(exc).__name__}: {exc}"
        return Gst.FlowReturn.OK

    def start(self, timeout: float = 5.0) -> None:
        if self._pipeline is not None:
            return
        self._node = self._node or find_gamescope_node(self.pid)
        self._first_frame.clear()
        self._error = None
        desc = (
            f"pipewiresrc target-object={self._node.serial} client-name={self.client_name} "
            "do-timestamp=true ! videoconvert ! video/x-raw,format=BGR ! "
            "appsink name=sink max-buffers=1 drop=true sync=false emit-signals=true"
        )
        pipeline = Gst.parse_launch(desc)
        sink = pipeline.get_by_name("sink")
        sink.set_property("emit-signals", True)
        sink.connect("new-sample", self._on_new_sample)
        pipeline.set_state(Gst.State.PLAYING)
        self._pipeline = pipeline
        self._sink = sink

        if not self._first_frame.wait(timeout):
            self.stop()
            raise RuntimeError(self._error or f"timed out waiting for a frame from gamescope node {self._node}")

    def capture(self) -> np.ndarray:
        """Return the latest complete BGR frame."""
        with self._lock:
            if self._frame is None:
                raise RuntimeError("no frame captured; call start() first")
            return self._frame.copy()

    def stop(self) -> None:
        pipeline, self._pipeline = self._pipeline, None
        if pipeline is not None:
            pipeline.set_state(Gst.State.NULL)
        self._sink = None

    def close(self) -> None:
        self.stop()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()
