"""The Assembly's script search: Ctrl+F opens a field over the script, every
place the words are found is tinted, Enter walks them and puts the insertion
point on each.  (Find in recording moved to Ctrl+Shift+F.)

Built on test_assembly_edit's stand-in app.  Needs tkinter and a display;
skips otherwise.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

tk = pytest.importorskip("tkinter")

from test_assembly_edit import view, _key  # noqa: E402,F401

CTRL = 0x0004


def _hits(win):
    r = win.text.tag_ranges("find")
    return [win.text.get(r[i], r[i + 1]) for i in range(0, len(r), 2)]


def _cur(win):
    r = win.text.tag_ranges("findcur")
    return win.text.get(r[0], r[1]) if r else None


def test_ctrl_f_opens_the_field_and_finds_as_you_type(view):
    app, win = view
    _key(app, win.cv, "f", CTRL)
    assert win.view == "cut"                 # not Find in recording
    bar = win._find_bar
    assert bar is not None and bar["frame"].winfo_ismapped()
    bar["var"].set("RIDGE")                  # any case
    app.update()
    assert _hits(win) == ["ridge"] and _cur(win) == "ridge"
    assert bar["count"].cget("text") == "1 of 1"

    bar["var"].set("zebra")
    app.update()
    assert _hits(win) == [] and bar["count"].cget("text") == "Not found"

    # Typing in the field is typing: no shortcut fires.
    _key(app, bar["entry"], "m")
    assert not win.markers


def test_enter_walks_the_hits_and_moves_the_insertion_point(view):
    app, win = view
    win.find_text()
    bar = win._find_bar
    bar["var"].set("d")                      # walkeD, riDge, Dawn, moveD
    app.update()
    n = len(_hits(win))
    assert n == 4 and bar["count"].cget("text") == "1 of 4"

    bar["var"].set("moved")                  # in pull 2, at 4.5 s on the track
    app.update()
    win.set_insert(1.0)
    _key(app, bar["entry"], "Return")        # the one on show, first
    assert bar["count"].cget("text") == "1 of 1"
    assert win.sel_order == 2
    assert win.playhead == pytest.approx(win._clip(2).start, abs=0.5)

    bar["var"].set("the ridge")
    app.update()
    _key(app, bar["entry"], "Return")
    assert win.sel_order == 1
    assert 0.0 < win.insert < win._clip(1).end


def test_enter_goes_round_and_shift_enter_goes_back(view):
    app, win = view
    win.find_text()
    bar = win._find_bar
    bar["var"].set("d")
    app.update()
    seen = []
    for _ in range(5):
        _key(app, bar["entry"], "Return")
        seen.append(bar["count"].cget("text"))
    assert seen == ["1 of 4", "2 of 4", "3 of 4", "4 of 4", "1 of 4"]
    _key(app, bar["entry"], "Return", 0x0001)
    assert bar["count"].cget("text") == "4 of 4"


def test_the_search_survives_the_text_being_redrawn_and_esc_closes_it(view):
    app, win = view
    win.find_text()
    bar = win._find_bar
    bar["var"].set("dawn")
    app.update()
    win._tx_shape = None                     # force the whole text again
    win._render_script()
    assert _hits(win) == ["dawn"] and _cur(win) == "dawn"

    _key(app, bar["entry"], "Escape")
    assert win._find_bar is None
    assert not win.text.tag_ranges("find")
    assert not win.text.tag_ranges("findcur")
    win.find_text()                          # and opens again
    assert win._find_bar is not None


def test_a_straight_quote_finds_a_curly_one(view):
    app, win = view
    assert win._find_pattern("don't  stop") == "don['’‘]t\\s+stop"
    assert win._find_pattern("  ") == ""
    assert win._find_pattern("a.b") == "a\\.b"
