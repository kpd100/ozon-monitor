from pathlib import Path
import sys
import tkinter as tk


def create_root():
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OzonMonitor.Favorites")
    root = tk.Tk()
    if sys.platform == "win32":
        icon = Path(__file__).resolve().parent.parent / "assets" / "ozon-favorites.ico"
        root.iconbitmap(default=str(icon))
        root.iconbitmap(str(icon))
    return root
