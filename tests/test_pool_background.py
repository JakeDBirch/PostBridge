"""The pool's background work never touches Tk from its thread.

Adding a file measures its length on a thread, to link it with the files
of the same length.  The thread used to call after() itself, which raises
"main thread is not in main loop" unless the app's event loop is running
at that very moment: not yet at startup, not any more at close, never in
a test.  The thread now hands its result back and the pool picks it up.
"""
import os
import sys
import threading
import time
import tkinter as tk

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import gui_components  # noqa: E402
from gui_components import MediaPool  # noqa: E402


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setattr(gui_components, "HAS_DND", False)
    monkeypatch.setattr(gui_components, "_get_dur_key", lambda p: "60")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip("Tk unavailable: {}".format(exc))
    root.withdraw()
    root.errors = []
    root.report_callback_exception = lambda *exc: root.errors.append(exc)
    raised = []
    monkeypatch.setattr(threading, "excepthook", lambda args: raised.append(args))
    p = MediaPool(root, ["GUEST1", "GUEST2"], [])
    p.pack()
    p.raised = raised
    yield p
    try:
        root.destroy()
    except tk.TclError:
        pass


def _pump(pool, until, secs=3.0):
    end = time.time() + secs
    while time.time() < end and not until():
        pool.winfo_toplevel().update()
        time.sleep(0.01)


def test_a_files_length_reaches_its_row_with_no_event_loop_running(pool):
    pool._add("a.wav")
    pool._add("b.wav")
    _pump(pool, lambda: all(r.get("link_id") for r in pool._rows))
    assert [r.get("link_id") for r in pool._rows] == ["60", "60"]
    assert not pool.raised and not pool.winfo_toplevel().errors
    # Nothing left running once the work is in.
    _pump(pool, lambda: not pool._bg_watching, 1.0)
    assert pool._bg_busy == 0 and not pool._bg_watching


def test_a_pool_closed_before_the_work_is_done(pool, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(gui_components, "_get_dur_key", lambda p: go.wait(2) and "60")
    pool._add("a.wav")
    root = pool.winfo_toplevel()
    pool.destroy()
    go.set()
    end = time.time() + 0.5
    while time.time() < end:
        root.update()
        time.sleep(0.01)
    assert not pool.raised and not root.errors
