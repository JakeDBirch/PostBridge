"""Measure what Windows charges this machine for one on-screen control.

Every label, button and row frame in PostBridge is a native window, and a
screen is several hundred of them, so the time to build a screen is this
number times the screen's size.  It should be a few hundredths of a
millisecond.  When another running program watches every window that opens
(dictation and accessibility tools, screen overlays, window managers), it can
be a whole millisecond, and every screen in every app like this one gets slow.

Usage:
    python window_cost_check.py

Run it, quit one background program, run it again: the number drops when the
one responsible is gone.  Windows only; touches nothing.
"""
import ctypes
import os
import sys
import time

N = 800


def main():
    if sys.platform != "win32":
        print("Windows only.")
        return
    from ctypes import wintypes as W
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
    try:
        from conftest import send_windows_to_asus
        send_windows_to_asus()
    except Exception:
        pass
    import tkinter as tk

    user32 = ctypes.windll.user32
    user32.CreateWindowExW.restype = W.HWND
    user32.CreateWindowExW.argtypes = [
        W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
    root = tk.Tk()
    root.title("window cost check")
    root.geometry("900x700")
    root.update()
    parent = int(root.frame(), 16)
    child_visible = 0x40000000 | 0x10000000

    t0 = time.perf_counter()
    made = [user32.CreateWindowExW(0, "STATIC", "x", child_visible,
                                   5, (i % 60) * 10, 80, 9, parent, None, None, None)
            for i in range(N)]
    t1 = time.perf_counter()
    for h in made:
        user32.DestroyWindow(W.HWND(h))
    t2 = time.perf_counter()
    root.destroy()

    make = (t1 - t0) * 1000 / N
    drop = (t2 - t1) * 1000 / N
    print("\n  one control: {:.3f} ms to open, {:.3f} ms to close".format(make, drop))
    print("  an 850-control screen (the episode page): about {:.1f} s to draw".format(
        make * 850 / 1000))
    if make > 0.2:
        print("\n  That is far above normal (about 0.03 ms).  Something running on")
        print("  this machine is slowing every window Windows opens.  Quit background")
        print("  programs one at a time and run this again to find which.")
    else:
        print("\n  Normal.")


if __name__ == "__main__":
    main()
