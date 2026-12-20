"""One-shot click-target marker overlay (runs as a tiny separate process).

Usage: pythonw overlay_marker.py X Y DURATION_MS [LABEL]
X/Y are physical screen pixels. The window is click-through, never takes focus,
and is excluded from screen capture so OCR / VLM never see it.
"""
import ctypes
import os
import sys
import tkinter as tk


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    x, y, ms = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
    label = sys.argv[4] if len(sys.argv) > 4 else ""
    size = 150
    key = "#010203"
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-transparentcolor", key)
    root.configure(bg=key)
    root.geometry(f"{size}x{size + 34}+{x - size // 2}+{y - size // 2}")
    cv = tk.Canvas(root, width=size, height=size + 34, bg=key, highlightthickness=0)
    cv.pack()
    c = size // 2
    cv.create_oval(c - 54, c - 54, c + 54, c + 54, outline="#ffffff", width=7)
    cv.create_oval(c - 54, c - 54, c + 54, c + 54, outline="#ef4444", width=4)
    cv.create_oval(c - 7, c - 7, c + 7, c + 7, fill="#ef4444", outline="#ffffff", width=2)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        cv.create_line(c + dx * 54, c + dy * 54, c + dx * 72, c + dy * 72, fill="#ef4444", width=4)
    if label:
        cv.create_rectangle(2, size + 4, size - 2, size + 30, fill="#111827", outline="#ef4444")
        cv.create_text(c, size + 17, text=label[:18], fill="#ffffff", font=("Segoe UI", 10, "bold"))
    root.update()
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        GWL_EXSTYLE = -20
        ex = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        # LAYERED | TRANSPARENT (click-through) | NOACTIVATE | TOOLWINDOW
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | 0x80000 | 0x20 | 0x8000000 | 0x80)
        if os.environ.get("SNAPCAST_ALLOW_CAPTURE") != "1":
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11)  # exclude from capture
    except Exception:
        pass
    root.after(max(200, ms), root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
