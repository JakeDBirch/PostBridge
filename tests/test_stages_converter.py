"""STAGES: one Session Converter button that goes by the file, and the APM
report."""
import os
import sys
import tkinter as tk

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import episode as EP

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("no display", allow_module_level=True)


@pytest.fixture
def app(tmp_path, monkeypatch):
    import main
    try:
        a = main.App()
    except tk.TclError as e:
        pytest.skip("Tk unavailable: {}".format(e))
    a.withdraw()
    monkeypatch.setattr(a, "_save_prefs", lambda: None)
    for n in ("ep.ptx", "recut.ptx", "cut.prproj"):
        (tmp_path / n).write_bytes(b"x")
    a._ep = EP.new_episode(str(tmp_path))
    EP.save(a._ep, str(tmp_path / ("T" + EP.EPISODE_EXT)))
    yield a
    a._ep = None
    a.destroy()


def _texts(w):
    out = [w.cget("text")] if isinstance(w, tk.Label) else []
    for c in w.winfo_children():
        out += _texts(c)
    return out


def _pick(monkeypatch, path):
    import episode_workflow
    asked = []
    monkeypatch.setattr(episode_workflow.filedialog, "askopenfilename",
                        lambda **k: asked.append(k) or (str(path) if path else ""))
    return asked


def test_the_file_decides_the_direction(app, tmp_path, monkeypatch):
    pt, pr = [], []
    monkeypatch.setattr(app, "_ep_open_aaf", lambda p, keep=None: pt.append((p, keep)))
    monkeypatch.setattr(app, "_premiere_aaf", lambda p=None, **k: pr.append((p, k)))
    asked = _pick(monkeypatch, tmp_path / "ep.ptx")
    app._ep_launch_converter()
    assert pt == [(str(tmp_path / "ep.ptx"), None)] and not pr
    assert "*.prproj" in asked[0]["filetypes"][0][1]
    _pick(monkeypatch, tmp_path / "cut.prproj")
    app._ep_launch_converter()
    assert pr == [(str(tmp_path / "cut.prproj"), {"from_episode": True})]
    # Anything else says so; backing out does nothing.
    import episode_workflow
    errs = []
    monkeypatch.setattr(episode_workflow.messagebox, "showerror",
                        lambda *a, **k: errs.append(a))
    _pick(monkeypatch, tmp_path / "x.wav")
    app._ep_launch_converter()
    assert "not a Pro Tools session" in errs[0][1]
    _pick(monkeypatch, None)
    app._ep_launch_converter()
    assert len(pt) == len(pr) == len(errs) == 1


def test_the_button_opens_the_last_one_used(app, tmp_path, monkeypatch):
    went = []
    monkeypatch.setattr(app, "_ep_launch_aaf", lambda p=None: went.append("pt"))
    monkeypatch.setattr(app, "_ep_launch_premiere", lambda: went.append("pr"))
    asked = _pick(monkeypatch, None)
    app._ep_converter_used("aaf", str(tmp_path / "ep.ptx"))
    app._ep_launch_converter()
    was = app._ep_stages_shows()
    app._ep_converter_used("prproj", str(tmp_path / "cut.prproj"))
    assert app._ep_stages_shows() != was
    app._ep_launch_converter()
    assert went == ["pt", "pr"] and not asked
    # Both are on the card, and the choice is in the file.
    shown = "\n".join(_texts(app._ep_render_stages(app.body)))
    assert "cut.prproj   →   AAF for Pro Tools" in shown
    assert "ep.ptx   →   XML for Premiere" in shown
    assert "APM REPORT" in shown and "AAF → XML" not in shown
    again = EP.load(app._ep["file_path"])
    assert again["links"]["converter"] == "prproj"
    # The file has gone: choose again.
    os.remove(str(tmp_path / "cut.prproj"))
    app._ep_launch_converter()
    assert len(asked) == 1 and len(went) == 2


def test_another_session_keeps_the_setup(app, tmp_path, monkeypatch):
    saved = {"aaf": str(tmp_path / "ep.ptx"), "video_paths": ["a.mp4"],
             "audio_paths": [], "assignments": {"VO": "a.mp4"},
             "slot_counts": {}, "extra_assignments": {}, "pt_tracks": ["VO 1"],
             "sync": {"VO": {"offset": "1.5", "locked": True}}}
    EP.set_stage(app._ep, EP.STAGE_AAF, saved)
    opened, stage = [], []
    monkeypatch.setattr(app, "_ep_open_aaf", lambda p, keep=None: opened.append((p, keep)))
    monkeypatch.setattr(app, "_open_session_data", stage.append)
    app._ep_launch_aaf(str(tmp_path / "ep.ptx"))      # the one it was made on
    assert len(stage) == 1 and not opened
    app._ep_launch_aaf(str(tmp_path / "recut.ptx"))
    path, keep = opened[0]
    assert path.endswith("recut.ptx") and keep["sync"]["VO"]["offset"] == "1.5"
    fresh = {"aaf": path, "video_paths": ["a.mp4", "b.mp4"], "audio_paths": [],
             "assignments": {"VO": "b.mp4", "New": "b.mp4"},
             "slot_counts": {"VO": 2}, "extra_assignments": {"VO": ["a.mp4"]},
             "sync": {"VO": {"offset": "0.000"}, "New": {"offset": "0.000"}}}
    out = app._ep_aaf_setup_over(fresh, keep)
    assert out["aaf"] == path and out["pt_tracks"] == ["VO 1"]
    assert out["assignments"] == {"VO": "a.mp4", "New": "b.mp4"}
    assert out["slot_counts"] == {} and out["sync"]["VO"]["offset"] == "1.5"
    assert out["video_paths"] == ["a.mp4", "b.mp4"]


def test_a_session_that_would_not_open_is_not_linked(app, tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(threading.Thread, "start", lambda self: self.run())
    monkeypatch.setattr(app, "_ui", lambda cb: cb())
    monkeypatch.setattr(app, "_ep_aaf_setup_for", lambda p: {"aaf": p})
    monkeypatch.setattr(app, "_aaf_load", lambda p: None)
    app._ep_open_aaf(str(tmp_path / "ep.ptx"))
    assert not app._ep["links"].get("aaf")
    monkeypatch.setattr(app, "_aaf_load", lambda p: setattr(app, "_aaf_data", {}))
    app._ep_open_aaf(str(tmp_path / "ep.ptx"))
    assert app._ep["links"]["aaf"] == "ep.ptx"


def test_the_apm_report_goes_back_to_the_episode(app, monkeypatch):
    read, back = [], []
    monkeypatch.setattr(app, "_mr_read", lambda p, folder=None, **k: read.append(folder))
    monkeypatch.setattr(app, "_ep_view", lambda: back.append(1))
    app._ep_launch_music()
    assert read == [app._ep["root"]]

    def walk(w):
        yield w
        for c in w.winfo_children():
            yield from walk(c)
    b = next(w for w in walk(app.body)
             if isinstance(w, tk.Label) and w.cget("text") == "← Back")
    b._pb_cmd()
    assert back == [1]


def test_the_projects_own_session_dropped_on_the_screen_opens_as_the_projects(
        app, tmp_path, monkeypatch):
    """A session dropped on the Session Converter screen used to open bare,
    with none of the open project's cameras or recordings."""
    ours, bare = [], []
    monkeypatch.setattr(app, "_ep_launch_aaf", lambda p=None: ours.append(p))
    monkeypatch.setattr(app, "_aaf_load", lambda p: bare.append(p))
    app._sc_take(str(tmp_path / "ep.ptx"))
    assert ours == [str(tmp_path / "ep.ptx")] and not bare
    # One from somewhere else is nothing to do with the project.
    away = tmp_path.parent / "elsewhere.ptx"
    away.write_bytes(b"x")
    app._sc_take(str(away))
    assert bare == [str(away)] and len(ours) == 1
