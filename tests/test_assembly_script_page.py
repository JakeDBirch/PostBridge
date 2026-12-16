"""The Assembly script's margins and text size: dragged, kept in prefs, and
never squeezing the text away.  Built on test_assembly_edit's stand-in app.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

pytest.importorskip("tkinter")

from test_assembly_edit import view, _key  # noqa: E402,F401
import assembly_view  # noqa: E402

SHIFT, CTRL = 0x0001, 0x0004


def _box(app, win):
    app.update()
    return (win.text.winfo_x(), win.text.winfo_width(), win._page.winfo_width())


def test_the_margins_mirror_each_other_and_are_kept(view):  # noqa: F811
    app, win = view
    app._prefs = {}
    x, tw, w = _box(app, win)
    assert x == pytest.approx(0.2 * w, abs=2) and tw == pytest.approx(0.6 * w, abs=3)
    win._drag_margin("left", 0.1 * w)
    win._keep_script_text()
    x, tw, w = _box(app, win)
    assert x == pytest.approx(0.1 * w, abs=2)
    assert x + tw == pytest.approx(0.9 * w, abs=3)         # the other mirrors it
    win._drag_margin("right", w + 50)                      # off the pane: none
    x, tw, w = _box(app, win)
    assert x + tw == w
    assert app._prefs["assembly_script_text"]["margin"] == pytest.approx(0.1, abs=0.01)
    win.reset_script_margins()
    assert _box(app, win)[0] == pytest.approx(0.2 * w, abs=2)


def test_the_margins_leave_the_text_its_least_width(view):  # noqa: F811
    app, win = view
    _x, _tw, w = _box(app, win)
    win._drag_margin("left", w)
    assert _box(app, win)[1] >= assembly_view.SCRIPT_MIN_PX - 2
    win._script_margin = 0.5                               # a pane got narrow
    win._place_script()
    assert _box(app, win)[1] >= assembly_view.SCRIPT_MIN_PX - 2


def test_the_text_size_changes_everything_in_step_and_is_kept(view):  # noqa: F811
    app, win = view
    app._prefs = {}

    def sizes():
        return [win._script_fonts[k].cget("size") for k in ("text", "part", "tok")]
    assert sizes() == [12, 13, 10]
    _key(app, win.cv, "greater", SHIFT | CTRL)
    assert sizes() == [13, 14, 11]
    assert app._prefs["assembly_script_text"]["size"] == 13
    _key(app, win.cv, "less", SHIFT | CTRL)
    assert sizes() == [12, 13, 10]
    win.text.event_generate("<Control-MouseWheel>", delta=120)
    app.update()
    assert sizes()[0] == 13
    win.set_script_size(500)
    assert sizes()[0] == assembly_view.SCRIPT_PT_MAX


def test_a_window_opens_as_the_script_was_left(view):  # noqa: F811
    app, win = view
    win.close()
    app._prefs = {"assembly_script_text": {"size": 16, "margin": 0.05}}
    again = assembly_view.AssemblyWindow(app)
    try:
        assert again._script_pt == 16
        assert again._script_margin == 0.05
    finally:
        again.close()


def test_margins_once_set_apart_meet_halfway(view):  # noqa: F811
    app, win = view
    win.close()
    app._prefs = {"assembly_script_text": {"size": 12, "left": 0.1, "right": 0.3}}
    again = assembly_view.AssemblyWindow(app)
    try:
        assert again._script_margin == pytest.approx(0.2)
    finally:
        again.close()
