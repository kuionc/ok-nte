"""Import-time stubs for Windows-only modules on Linux.

The upstream ok-nte tree imports win32 modules at module scope in several
places. These stubs let those modules load so the Linux adapter can replace the
actual behaviour. Calling a stubbed Windows API raises WindowsOnlyError instead
of silently doing nothing.
"""

from __future__ import annotations

import ctypes
import sys
import types


class WindowsOnlyError(OSError):
    """Raised when upstream code tries to use a Windows-only API on Linux."""


class _Unavailable:
    def __init__(self, name: str):
        self._name = name

    def __call__(self, *args, **kwargs):
        raise WindowsOnlyError(f"{self._name} is only available on Windows")

    def __getattr__(self, item: str):
        if item.startswith("__"):
            raise AttributeError(item)
        return _Unavailable(f"{self._name}.{item}")


class _StubModule(types.ModuleType):
    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        if name in {"error", "com_error"}:
            return WindowsOnlyError
        if name.isupper():
            # Win32 constants used as dictionary keys or defaults at import time.
            value = (sum(ord(c) * (i + 1) for i, c in enumerate(name)) & 0x7FFF) + 0x100
            setattr(self, name, value)
            return value
        value = _Unavailable(f"{self.__name__}.{name}")
        setattr(self, name, value)
        return value


def _dummy_library(name: str) -> _Unavailable:
    return _Unavailable(f"ctypes library {name}")


class _DummyWindll:
    def __getattr__(self, name: str):
        # Match native Linux ctypes, where ctypes.windll does not exist. Upstream
        # feature probes catch AttributeError and fall back to cross-platform paths.
        raise AttributeError(f"ctypes.windll.{name} is only available on Windows")


_WINDOWS_MODULES = (
    "win32api",
    "win32con",
    "win32gui",
    "win32process",
    "win32ts",
    "win32event",
    "win32file",
    "win32pipe",
    "win32security",
    "win32pdh",
    "win32clipboard",
    "win32com",
    "win32com.client",
    "pywintypes",
    "pythoncom",
    "winreg",
    "winsound",
    "comtypes",
    "comtypes.client",
    "comtypes.hresult",
)

class _StubGuid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, value=None):
        super().__init__()
        if isinstance(value, str):
            self._text = value
        elif value is not None:
            self._text = str(value)


class _StubComObject:
    pass


class _StubComtypesIUnknown:
    pass


def _configure_comtypes(mod: _StubModule) -> None:
    mod.GUID = _StubGuid
    mod.IUnknown = _StubComtypesIUnknown
    mod.COMObject = _StubComObject
    mod.COMMETHOD = lambda *args, **kwargs: None
    mod.HRESULT = ctypes.c_long
    mod.COINIT_MULTITHREADED = 0
    mod.CoInitializeEx = _Unavailable("comtypes.CoInitializeEx")
    mod.CoUninitialize = _Unavailable("comtypes.CoUninitialize")


_installed = False


def install() -> None:
    """Install win32 import stubs. Safe to call more than once."""
    global _installed
    if _installed or sys.platform == "win32":
        return
    _installed = True

    for name in _WINDOWS_MODULES:
        if name in sys.modules:
            continue
        mod = _StubModule(name)
        if name == "comtypes":
            _configure_comtypes(mod)
        elif name == "comtypes.hresult":
            mod.S_OK = 0
        sys.modules[name] = mod

    # ctypes exposes windll/WinDLL only on Windows.
    if not hasattr(ctypes, "windll"):
        ctypes.windll = _DummyWindll()
    if not hasattr(ctypes, "WinDLL"):
        ctypes.WinDLL = lambda *args, **kwargs: _dummy_library("ctypes.WinDLL")
    if not hasattr(ctypes, "WINFUNCTYPE"):
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
