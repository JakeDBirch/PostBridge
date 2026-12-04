"""Reading Pro Tools' edits back into the cut (pt_roundtrip), and the
Assembly's "Read Pro Tools edits" that applies them.

The cut: three pulls of one recording, 0.5 s apart.

    #1  1.0-2.0, 2.5-4.0    timeline 0.0-1.0, 1.0-2.5
    #2  5.0-6.0             timeline 3.0-4.0
    #3  7.0-8.0             timeline 4.5-5.5

Pro Tools has it OFF seconds later on its own timeline.
"""
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import engines  # noqa: E402
import pt_check  # noqa: E402
import pt_roundtrip as rt  # noqa: E402
import ptx_reader  # noqa: E402
from test_pt_check import _ptx  # noqa: E402

SR = 48000
OFF = 10.0
WAV = os.path.join(ROOT, "tests", "_no_such_guest.wav")   # never opened


def _pull(order, segs, **kw):
    r = {"order": order, "token": "GUEST", "status": "ok", "part_index": 0,
         "segments": [list(s) for s in segs], "gap_after": True}
    r.update(kw)
    return r


def _cut():
    return [_pull(1, [(1.0, 2.0), (2.5, 4.0)]), _pull(2, [(5.0, 6.0)]),
            _pull(3, [(7.0, 8.0)])]


def _pulls(results=None):
    placed = engines.layout_timeline(results or _cut(), 0.5, SR,
                                     {"GUEST": [WAV]})[0]
    return rt.pulls_from_layout(placed, SR)


# As imported, untouched: (source start, length, timeline).
SAME = [(1.0, 1.0, 0.0), (2.5, 1.5, 1.0), (5.0, 1.0, 3.0), (7.0, 1.0, 4.5)]


def _session(tmp_path, clips, extra=()):
    """A session holding these clips of the recording, OFF seconds on."""
    recs = [("_no_such_guest.wav-{:02d}".format(i + 1), 0, a, n)
            for i, (a, n, _tl) in enumerate(clips)]
    placed = [(i, OFF + tl, False) for i, (_a, _n, tl) in enumerate(clips)]
    for name, a, n, tl in extra:
        placed.append((len(recs), OFF + tl, False))
        recs.append((name, 1, a, n))
    path = _ptx(str(tmp_path / "s.ptx"), ["9F00.wav", "music.wav"], recs,
                [("GUEST", placed)], mention="cut.aaf")
    return ptx_reader.read_session(path)


def test_the_cut_as_pulls():
    p1, p2, p3 = _pulls()
    assert (p1.segments, p1.starts) == ([(1.0, 2.0), (2.5, 4.0)], [0.0, 1.0])
    assert (p2.starts, p3.starts) == ([3.0], [4.5])
    assert p1.gap_after == 0.5 and p1.sources == [("_no_such_guest", 0.0)]


def test_an_untouched_session_brings_nothing_back(tmp_path):
    back = rt.read_back(_pulls(), _session(tmp_path, SAME))
    assert back.empty and not back.notes and back.matched == 3
    assert "nothing to bring back" in back.summary()


def test_a_trim_comes_back_and_the_other_edges_are_exact(tmp_path):
    clips = [(1.2, 0.8, 0.2)] + SAME[1:]
    back = rt.read_back(_pulls(), _session(tmp_path, clips))
    # The session is at 44.1 kHz: only the moved edge is a new number.
    assert back.edits == {1: ([(1.2, 2.0), (2.5, 4.0)], [0.0])}
    assert not back.ignores and not back.gaps_after
    assert repr(back.changes[0]) == "#1 GUEST trimmed: in +0.20s"


def test_a_clip_cut_in_two_comes_back_with_its_silence(tmp_path):
    clips = SAME[:2] + [(5.0, 0.4, 3.0), (5.6, 0.4, 3.6)] + SAME[3:]
    back = rt.read_back(_pulls(), _session(tmp_path, clips))
    assert back.edits == {2: ([(5.0, 5.4), (5.6, 6.0)], [0.2])}
    assert [c.kind for c in back.changes] == [rt.SPLIT]


def test_a_deleted_pull_is_ignored_and_the_gap_is_what_is_left(tmp_path):
    clips = SAME[:2] + [(7.0, 1.0, 2.7)]          # #2 gone, #3 pulled up
    back = rt.read_back(_pulls(), _session(tmp_path, clips))
    assert back.ignores == [2] and not back.edits
    assert back.gaps_after == {1: 0.2}
    assert "1 removed" in back.summary() and "1 gaps changed" in back.summary()


def test_a_deleted_region_shortens_its_pull(tmp_path):
    back = rt.read_back(_pulls(), _session(tmp_path, SAME[1:]))
    assert back.edits == {1: ([(2.5, 4.0)], [])}
    assert not back.ignores


def test_pulls_moved_past_each_other_are_left_alone(tmp_path):
    clips = SAME[:2] + [(5.0, 1.0, 4.5), (7.0, 1.0, 3.0)]     # #2 and #3 swapped
    back = rt.read_back(_pulls(), _session(tmp_path, clips))
    assert back.empty
    assert sum("moved over or past" in n for n in back.notes) == 2


def test_audio_added_in_pro_tools_is_noted_not_brought_back(tmp_path):
    back = rt.read_back(_pulls(), _session(
        tmp_path, SAME, extra=[("_no_such_guest.wav-99", 30.0, 2.0, 8.0)]))
    assert back.empty
    assert "1 clip in Pro Tools" in back.notes[0]


def test_a_pull_changed_here_since_the_export_is_left_alone(tmp_path):
    sent = [pt_check.Sent("GUEST", "_no_such_guest.wav", a, n, tl)
            for a, n, tl in SAME]
    changed = _cut()
    changed[1]["segments"] = [[5.0, 5.8]]        # trimmed here after export
    pulls = _pulls(changed)
    assert rt.unsent(pulls, sent) == [2]
    back = rt.read_back(pulls, _session(tmp_path, SAME), skip=[2])
    assert 2 not in back.edits and 2 not in back.ignores


# ── In the Assembly ────────────────────────────────────────────────────────
from test_assembly_edit import view, _res  # noqa: E402,F401


def test_read_pro_tools_edits_applies_as_one_undo_step(view, tmp_path):
    """The fixture's cut: #1 10-14, #2 20-22, 0.5 s apart.  In Pro Tools
    #1 lost its first half second and #2 was slid a half second later."""
    app, win = view
    queue = []
    app._ui = queue.append
    path = _ptx(str(tmp_path / "ep.ptx"), ["9F00.wav"],
                [("_no_such_guest.wav-01", 0, 10.5, 3.5),
                 ("_no_such_guest.wav-02", 0, 20.0, 2.0)],
                [("GUEST", [(0, OFF + 0.5, False), (1, OFF + 5.0, False)])])
    win.read_pro_tools_back(path)
    t0 = time.time()
    while not queue and time.time() - t0 < 30:
        time.sleep(0.02)
    for cb in queue:
        cb()
    app.update()
    assert win._pt_back_win.winfo_exists() and win._pt_back_apply
    win._pt_back_apply()
    app.update()
    assert [tuple(s) for s in _res(app, 1)["segments"]] == [(10.5, 14.0)]
    assert _res(app, 1)["gap_after_s"] == 1.0
    assert [tuple(s) for s in _res(app, 2)["segments"]] == [(20.0, 22.0)]
    app._s4_undo()
    assert [tuple(s) for s in _res(app, 1)["segments"]] == [(10.0, 14.0)]
    assert "gap_after_s" not in _res(app, 1)
