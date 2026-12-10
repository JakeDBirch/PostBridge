"""AAF → XML from the Pro Tools session itself, in place of an AAF.

parse_aaf_session() given a .ptx returns what it returns for an AAF of that
session, every track included; the load asks which tracks to bring in (what
"Export Selected Tracks" was for), keeps the answer in the setup, and asks
again only when the session is read again.

The app tests need tkinter and a display; they skip otherwise.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import parsers
from test_pt_check import _ptx, PT_RATE
from test_aaf_reimport import _app_or_skip, _pump


def _session(tmp_path, name="ep.ptx", extra_track=False):
    """Two people on mono tracks, music on a stereo one, in a session
    folder with its Audio Files."""
    folder = tmp_path / "PRO TOOLS" / "ep"
    (folder / "Audio Files").mkdir(parents=True, exist_ok=True)
    files = ["host.wav", "guest.wav", "theme.wav", "elsewhere.wav"]
    for f in files[:3]:
        (folder / "Audio Files" / f).write_bytes(b"")
    (folder / "Bounced").mkdir(exist_ok=True)
    (folder / "Bounced" / "elsewhere.wav").write_bytes(b"")
    clips = [("host", 0, 0.0, 600.0),           # 0  whole file
             ("host-01", 0, 10.0, 5.0),         # 1
             ("host-02", 0, 40.0, 2.5),         # 2
             ("guest-01", 1, 12.0, 4.0),        # 3
             ("guest-02", 1, 50.0, 3.0),        # 4  muted where placed
             ("Fade 1", 1, 0.0, 0.1),           # 5
             ("theme-01.L", 2, 0.0, 30.0),      # 6
             ("elsewhere-01", 3, 1.0, 2.0)]     # 7
    tracks = [("HOST", [(1, 100.0, False), (2, 105.0, False)]),
              ("GUEST", [(3, 100.0, False), (5, 104.0, True),
                         (4, 110.0, False, True), (7, 120.0, False)]),
              ("MUSIC", [(6, 0.0, False)])]
    if extra_track:
        tracks.append(("CALLER", [(1, 200.0, False)]))
    return _ptx(str(folder / name), files, clips, tracks)


# ── The parse ──────────────────────────────────────────────────────────────
def test_a_session_parses_as_its_aaf_would(tmp_path):
    path = _session(tmp_path)
    assert parsers.is_pt_session(path)
    got = parsers.parse_aaf_session(path)
    assert got["pt_session"] is True
    assert got["session_name"] == "ep"
    assert got["sample_rate"] == PT_RATE
    assert got["start_tc_secs"] == 0.0 and got["drop_frame"] is False
    assert [t["name"] for t in got["tracks"]] == ["HOST", "GUEST", "MUSIC"]
    host = got["tracks"][0]["clips"]
    assert [c["clip_name"] for c in host] == ["host-01", "host-02"]
    a, b = host
    assert (a["start_secs"], a["end_secs"]) == pytest.approx((100.0, 105.0))
    assert (a["src_in_secs"], a["src_out_secs"]) == pytest.approx((10.0, 15.0))
    assert (b["start_secs"], b["end_secs"]) == pytest.approx((105.0, 107.5))
    assert a["fade_in_secs"] == 0.0 and a["fade_out_secs"] == 0.0
    assert a["state"] == "Unmuted"
    folder = os.path.dirname(path)
    assert a["source_file"] == os.path.join(folder, "Audio Files", "host.wav")


def test_muted_clips_come_in_and_fades_are_left_out(tmp_path):
    got = parsers.parse_aaf_session(_session(tmp_path))
    guest = got["tracks"][1]["clips"]
    assert [(c["clip_name"], c["state"]) for c in guest] == [
        ("guest-01", "Unmuted"), ("guest-02", "Muted"),
        ("elsewhere-01", "Unmuted")]
    muted = guest[1]
    assert (muted["start_secs"], muted["end_secs"]) == pytest.approx(
        (110.0, 113.0))
    assert muted["src_in_secs"] == pytest.approx(50.0)


def test_audio_outside_audio_files_is_found_in_the_session_folder(tmp_path):
    path = _session(tmp_path)
    got = parsers.parse_aaf_session(path)
    clip = got["tracks"][1]["clips"][-1]
    assert clip["source_file"] == os.path.join(
        os.path.dirname(path), "Bounced", "elsewhere.wav")


def test_an_unreadable_session_says_so(tmp_path):
    import ptx_reader
    bad = tmp_path / "bad.ptx"
    bad.write_bytes(b"not a session")
    with pytest.raises(ptx_reader.PtxError):
        parsers.parse_aaf_session(str(bad))


def test_drop_frame_is_read_from_the_session(tmp_path):
    import ptx_reader
    one = ("a.wav",), [("a-01", 0, 0.0, 5.0)], [("VO", [(0, 1.0, False)])]
    for n, (tc, want) in enumerate((("24:00:00;00", True),
                                    ("24:00:00:00", False), (None, None))):
        path = _ptx(str(tmp_path / "s{}.ptx".format(n)), *one, timecode=tc)
        assert ptx_reader.read_session(path).drop_frame is want
        assert parsers.parse_aaf_session(path)["drop_frame"] is bool(want)


# ── The app ────────────────────────────────────────────────────────────────
class _Fx:
    def __init__(self, tmp_path, monkeypatch):
        import aaf_workflow
        self.asked = []          # what the track picker was shown ticked
        self.answer = ["HOST", "GUEST"]
        self.dialogs = []
        for name in ("showinfo", "showwarning", "showerror"):
            monkeypatch.setattr(
                aaf_workflow.messagebox, name,
                lambda title, msg, *a, _n=name, **k:
                    self.dialogs.append((_n, title)))
        self.app = _app_or_skip()

        def pick(path, parsed, ticked=None):
            self.asked.append(ticked)
            return self.answer
        monkeypatch.setattr(self.app, "_aaf_pick_pt_tracks", pick)


@pytest.fixture
def fx(tmp_path, monkeypatch):
    f = _Fx(tmp_path, monkeypatch)
    try:
        yield f
    finally:
        f.app.destroy()


def test_opening_a_session_asks_for_its_tracks(fx, tmp_path):
    app = fx.app
    path = _session(tmp_path)
    app._aaf_load(path); _pump(app, 15)
    assert fx.asked == [["HOST", "GUEST"]]    # first time: the mono tracks
    assert [t["name"] for t in app._aaf_data["tracks"]] == ["HOST", "GUEST"]
    assert app._aaf_sources == ["elsewhere", "guest", "host"]
    assert app._aaf_source_media["host"].endswith("host.wav")
    assert app._aaf_build_setup_data()["pt_tracks"] == ["HOST", "GUEST"]
    assert not [d for d in fx.dialogs if d[0] == "showerror"]


def test_the_first_ticks_are_the_mono_tracks(fx, tmp_path):
    parsed = parsers.parse_aaf_session(_session(tmp_path))
    assert fx.app._aaf_pt_default_tracks(parsed) == ["HOST", "GUEST"]


def test_tracks_chosen_before_are_ticked_by_name_next_time(fx, tmp_path):
    app = fx.app
    fx.answer = ["GUEST"]                     # HOST and MUSIC left out
    app._aaf_load(_session(tmp_path)); _pump(app, 15)
    assert app._prefs["pt_tracks_chosen"] == ["guest"]
    other = _session(tmp_path / "next episode", extra_track=True)
    fx.asked[:] = []
    app._aaf_load(other); _pump(app, 15)
    assert fx.asked == [["GUEST"]]
    # A session with none of the remembered names: the mono tracks again.
    app._prefs["pt_tracks_chosen"] = ["narrator"]
    parsed = parsers.parse_aaf_session(other)
    assert app._aaf_pt_first_ticks(parsed) == ["HOST", "GUEST", "CALLER"]


def test_backing_out_of_the_tracks_opens_nothing(fx, tmp_path):
    app = fx.app
    fx.answer = None
    app._aaf_data = None
    app._aaf_load(_session(tmp_path)); _pump(app, 5)
    assert not app._aaf_data


def test_a_saved_setup_opens_without_asking(fx, tmp_path):
    app = fx.app
    path = _session(tmp_path)
    app._aaf_load(path); _pump(app, 15)
    saved = app._aaf_build_setup_data()
    fx.asked[:] = []
    fx.answer = ["MUSIC"]                     # would show, if it asked
    app._open_session_data(saved); _pump(app, 15)
    assert fx.asked == []
    assert [t["name"] for t in app._aaf_data["tracks"]] == ["HOST", "GUEST"]


def test_reading_again_asks_with_the_tracks_in_use_ticked(fx, tmp_path):
    app = fx.app
    path = _session(tmp_path)
    app._aaf_load(path); _pump(app, 15)
    _session(tmp_path, extra_track=True)      # saved again, a track added
    os.utime(path, (1, 1))                    # not the file parsed before
    fx.asked[:] = []
    fx.answer = ["HOST", "GUEST", "CALLER"]
    app._aaf_reimport(path); _pump(app, 20)
    assert fx.asked == [["HOST", "GUEST"]]
    assert [t["name"] for t in app._aaf_data["tracks"]] == [
        "HOST", "GUEST", "CALLER"]
    assert app._aaf_build_setup_data()["pt_tracks"] == [
        "HOST", "GUEST", "CALLER"]


def test_the_track_picker_itself(tmp_path, monkeypatch):
    """The real dialog: OPEN returns the ticked names in session order."""
    app = _app_or_skip()
    try:
        parsed = parsers.parse_aaf_session(_session(tmp_path))
        seen = {}

        def press_open(win):
            seen["title"] = win.title()

            def walk(w):
                yield w
                for kid in w.winfo_children():
                    yield from walk(kid)
            [btn] = [w for w in walk(win)
                     if getattr(w, "_pb_cmd", None) and w.cget("text") == "OPEN"]
            btn._pb_cmd()
        monkeypatch.setattr(
            app, "wait_window",
            lambda win: (app.update(), press_open(win), app.update()))
        got = app._aaf_pick_pt_tracks("ep.ptx", parsed, ["MUSIC", "HOST"])
        assert seen["title"] == "Tracks"
        assert got == ["HOST", "MUSIC"]
    finally:
        app.destroy()
