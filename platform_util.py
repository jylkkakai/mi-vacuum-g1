"""Small helpers that differ between Windows, Linux and macOS."""
import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"


def data_dir():
    """Where the Xiaomi login session is kept (outside the project folder).

    Windows: %LOCALAPPDATA%\\mi-vacuum   Linux/macOS: $XDG_CONFIG_HOME/mi-vacuum or ~/.config/mi-vacuum
    MI_VACUUM_DATA overrides both (the Linux cron entries set it so scheduled runs find the session).
    """
    if os.environ.get("MI_VACUUM_DATA"):
        return Path(os.environ["MI_VACUUM_DATA"])
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "mi-vacuum"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "mi-vacuum"


def open_file(path):
    """Open a file (image, log) with the system's default program."""
    path = str(path)
    if IS_WINDOWS:
        os.startfile(path)
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def gui_python():
    """Python interpreter for background runs: pythonw.exe on Windows (no console window)."""
    exe = Path(sys.executable)
    if IS_WINDOWS:
        w = exe.with_name("pythonw.exe")
        if w.exists():
            return str(w)
    return str(exe)


_FAMILY = None


def font(size, bold=False):
    """A Tk font tuple using a family that exists on this system (Segoe UI is Windows-only)."""
    global _FAMILY
    if IS_WINDOWS:
        return ("Segoe UI Semibold" if bold else "Segoe UI", size)
    if _FAMILY is None:
        from tkinter import font as tkfont
        available = set(tkfont.families())
        preferred = ("SF Pro Text", "Helvetica Neue") if IS_MAC else ()
        preferred += ("Inter", "Noto Sans", "Ubuntu", "Cantarell", "DejaVu Sans", "Liberation Sans", "Helvetica")
        _FAMILY = next((f for f in preferred if f in available), "TkDefaultFont")
    return (_FAMILY, size, "bold") if bold else (_FAMILY, size)
