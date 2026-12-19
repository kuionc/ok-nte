"""Launch a visible Steam/gamescope session and ok-nte together.

Temporarily points the Steam launch option for NTE at the visible gamescope
wrapper, starts the PipeWire audio route (with NTE stream moving), launches the
game through Steam, then starts the ok-nte UI. On exit it stops everything and
restores the original Steam config.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

APPID = "4706890"
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
RUNTIME_FILE = RUNTIME_DIR / "ok-nte-gamescope.json"
WRAPPER = REPO_ROOT / "linux_port" / "gamescope_steam_wrap.sh"


def _steam_processes() -> list[psutil.Process]:
    result = []
    for proc in psutil.process_iter(["name"]):
        name = (proc.info.get("name") or "").lower()
        if name in {"steam", "steamwebhelper"}:
            result.append(proc)
    return result


def _find_launch_config() -> tuple[Path, list[str], int, int]:
    base = Path.home() / ".local/share/Steam/userdata"
    matches = []
    for path in base.glob("*/config/localconfig.vdf"):
        try:
            lines = path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(keepends=True)
        except OSError:
            continue
        block = _find_app_block(lines)
        if block is not None:
            matches.append((path.stat().st_mtime, path, lines, block[0], block[1]))
    if not matches:
        raise RuntimeError("Steam localconfig with NTE app block was not found")
    matches.sort(key=lambda item: item[0], reverse=True)
    _, path, lines, start, end = matches[0]
    return path, lines, start, end


def _find_app_block(lines: list[str]) -> tuple[int, int] | None:
    for idx, line in enumerate(lines):
        if line.strip() != f'"{APPID}"':
            continue
        if idx + 1 >= len(lines) or lines[idx + 1].strip() != "{":
            continue
        depth = 0
        for end in range(idx + 1, len(lines)):
            stripped = lines[end].strip()
            if stripped == "{":
                depth += 1
            elif stripped == "}":
                depth -= 1
                if depth == 0:
                    block = "".join(lines[idx:end + 1])
                    if '"Playtime"' in block and '"LastPlayed"' in block:
                        return idx, end
                    break
    return None


def _set_launch_options(path: Path, new_value: str) -> bytes:
    original = path.read_bytes()
    _, lines, start, end = _find_launch_config()
    # Re-read the selected file to keep indices consistent with _find_launch_config.
    lines = path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(keepends=True)
    block = _find_app_block(lines)
    if block is None:
        raise RuntimeError("NTE app block disappeared from localconfig")
    start, end = block
    launch_idx = None
    indent = None
    for idx in range(start + 1, end):
        stripped = lines[idx].lstrip()
        if indent is None and stripped.startswith('"Playtime"'):
            indent = lines[idx][:len(lines[idx]) - len(stripped)]
        if stripped.startswith('"LaunchOptions"'):
            launch_idx = idx
            break
    if indent is None:
        indent = "\t" * 6
    if launch_idx is not None:
        lines[launch_idx] = f'{indent}"LaunchOptions"\t\t"{new_value}"\n'
    else:
        lines.insert(end, f'{indent}"LaunchOptions"\t\t"{new_value}"\n')
    path.write_text("".join(lines), encoding="utf-8", errors="surrogateescape")
    return original


def _wait_for_gamescope(stop_event: threading.Event, timeout: float = 150.0) -> int | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not stop_event.is_set():
        try:
            data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
            pid = int(data["pid"])
            if psutil.pid_exists(pid):
                return pid
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.5)
    return None


def _gamescope_window_ids() -> set[int]:
    try:
        out = subprocess.check_output(["niri", "msg", "--json", "windows"], text=True, timeout=3)
        return {int(w["id"]) for w in json.loads(out) if w.get("app_id") == "gamescope"}
    except Exception:
        return set()


def _focus_window(window_id: int) -> None:
    try:
        subprocess.run(["niri", "msg", "action", "focus-window", "--id", str(window_id)],
                       check=False, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _terminate_process_group(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        proc.terminate()
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()


def _stop_steam(started_at: float) -> None:
    try:
        subprocess.run(["steam", "-shutdown"], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not _steam_processes():
            return
        time.sleep(0.5)
    for proc in _steam_processes():
        try:
            if proc.create_time() >= started_at - 1:
                proc.terminate()
        except (psutil.Error, OSError):
            pass
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and _steam_processes():
        time.sleep(0.2)


def main() -> int:
    if _steam_processes():
        print("Steam is already running; close Steam before launching this session.")
        return 1

    from linux_port.audio_pipewire import PipeWireAudioRoute

    route = PipeWireAudioRoute("ok_nte_game", connect_output=True)
    ui_proc: subprocess.Popen | None = None
    localconfig: Path | None = None
    original_config: bytes | None = None
    gamescope_pid: int | None = None
    started_at = time.time()
    stop_event = threading.Event()

    def request_stop(signum=None, frame=None):
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    try:
        route.start()
        print("audio route ready: ok_nte_game", flush=True)

        localconfig, _, _, _ = _find_launch_config()
        launch_value = f"PULSE_SINK=ok_nte_game {WRAPPER} %command%"
        original_config = _set_launch_options(localconfig, launch_value)
        print(f"temporary Steam launch option set: {launch_value}", flush=True)

        before_windows = _gamescope_window_ids()
        with open("/tmp/oknte_steam_session.log", "w") as steam_log:
            subprocess.Popen(
                ["steam", "-applaunch", APPID],
                cwd=str(Path.home()),
                stdout=steam_log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        print("waiting for visible gamescope...", flush=True)
        gamescope_pid = _wait_for_gamescope(stop_event)
        if gamescope_pid is None:
            raise RuntimeError("gamescope did not start (check /tmp/oknte_steam_session.log)")
        print(f"gamescope pid: {gamescope_pid}", flush=True)

        gamescope_windows: set[int] = set()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not stop_event.is_set():
            gamescope_windows = _gamescope_window_ids() - before_windows
            if gamescope_windows:
                break
            time.sleep(0.5)

        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        with open("/tmp/oknte_ui_session.log", "w") as ui_log:
            ui_proc = subprocess.Popen(
                [str(REPO_ROOT / ".venv/bin/python"), str(REPO_ROOT / "run_linux.py")],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=ui_log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        print("ok-nte UI started; focusing gamescope", flush=True)
        time.sleep(5)
        for wid in gamescope_windows:
            _focus_window(wid)

        print("session running. Stop this script to clean up.", flush=True)
        while not stop_event.wait(1.0):
            if gamescope_pid is not None and not psutil.pid_exists(gamescope_pid):
                print("gamescope exited", flush=True)
                break
            if ui_proc.poll() is not None:
                # Keep the game session alive even if the UI closed.
                ui_proc = None
        return 0
    finally:
        print("cleaning up...", flush=True)
        _terminate_process_group(ui_proc)
        if gamescope_pid is not None and psutil.pid_exists(gamescope_pid):
            try:
                os.kill(gamescope_pid, signal.SIGTERM)
            except OSError:
                pass
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and psutil.pid_exists(gamescope_pid):
                time.sleep(0.2)
            if psutil.pid_exists(gamescope_pid):
                try:
                    os.kill(gamescope_pid, signal.SIGKILL)
                except OSError:
                    pass
        _stop_steam(started_at)
        if localconfig is not None and original_config is not None:
            localconfig.write_bytes(original_config)
            print("Steam launch options restored", flush=True)
        route.stop()
        try:
            RUNTIME_FILE.unlink()
        except OSError:
            pass
        print("cleanup complete", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
