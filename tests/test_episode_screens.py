"""Episode screens, headless: choose a folder, scan, review, save, reopen,
and launch Script -> Session and AAF -> XML already linked.

Builds the same small real-media project as test_episode.py.  Needs
tkinter, a display and ffmpeg; skips otherwise.
"""
import json
import os
import shutil
import sys
import threading
import time
import traceback

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
    pytest.skip("ffmpeg/ffprobe not on PATH", allow_module_level=True)

from test_episode import project  # noqa: E402,F401  (module-scoped fixture)
import episode as EP  # noqa: E402


def _app_or_skip():
    tk = pytest.importorskip("tkinter")
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("no display")
    try:
        import main
        app = main.App()
    except tk.TclError as e:
        pytest.skip("Tk unavailable: {}".format(e))
    app.withdraw()
    return app


def _pump(app, n=20):
    for _ in range(n):
        app.update()
        time.sleep(0.025)


def _wait(app, cond, secs=60):
    t0 = time.time()
    while time.time() - t0 < secs:
        _pump(app, 4)
        if cond():
            return True
    return False


@pytest.fixture
def app(monkeypatch):
    import episode_workflow, aaf_workflow
    a = _app_or_skip()
    errors = []
    a.report_callback_exception = (
        lambda *x: errors.append("".join(traceback.format_exception(*x))))
    a._errors = errors
    import main as main_mod, pq_workflow
    for mod in (episode_workflow, aaf_workflow, main_mod, pq_workflow):
        for name in ("showinfo", "showwarning", "showerror"):
            monkeypatch.setattr(mod.messagebox, name,
                                lambda title, msg, *x, **k: errors.append("{}: {}".format(title, msg)))
        # A native file dialog would hang a headless run; make any
        # unexpected one a recorded failure instead.
        for name in ("askopenfilename", "asksaveasfilename", "askdirectory"):
            monkeypatch.setattr(mod.filedialog, name,
                                lambda **k: (errors.append("unexpected dialog: " + repr(k)) or ""))
    def _ask(title, msg, **k):
        errors.append("unexpected question: " + title); return False
    for mod in (main_mod, aaf_workflow, pq_workflow):
        monkeypatch.setattr(mod.messagebox, "askyesno", _ask)
        monkeypatch.setattr(mod.messagebox, "askyesnocancel", _ask)
    try:
        yield a
    finally:
        a.destroy()


def _open_fresh(app, monkeypatch, project, reset=True):
    """Choose the project folder.  The project fixture is shared across the
    module, so an earlier test's episode file is removed first unless the
    test wants to find it."""
    import episode_workflow
    if reset:
        for n in os.listdir(project):
            if n.endswith(EP.EPISODE_EXT):
                os.remove(os.path.join(project, n))
        # Sessions other tests made (the fixture's own BUTLER one stays).
        for dp, _dn, fns in os.walk(project):
            for fn in fns:
                if fn.endswith(".pb_session.json") and fn != "BUTLER.pb_session.json":
                    os.remove(os.path.join(dp, fn))
    monkeypatch.setattr(episode_workflow.filedialog, "askdirectory", lambda **k: project)
    app._select_workflow("episode")
    if not app._ep.get("media"):
        # A new project asks for its audio and video folders first; the
        # fixture's recordings and footage are all over, so: everywhere.
        assert app._ep["folders"] is None
        for var in app._ep_folder_vars.values():
            var.set("")
        app._ep_folders_done()
    assert _wait(app, lambda: bool(getattr(app, "_ep", None) and app._ep.get("media"))), \
        "scan never finished"
    _pump(app, 10)
    assert not app._errors, "\n".join(app._errors)


def test_a_new_project_asks_for_its_audio_and_video_folders(app, monkeypatch,
                                                            project):
    import episode_workflow
    for n in os.listdir(project):
        if n.endswith(EP.EPISODE_EXT):
            os.remove(os.path.join(project, n))
    monkeypatch.setattr(episode_workflow.filedialog, "askdirectory",
                        lambda **k: project)
    app._select_workflow("episode")
    # Nothing is looked through until the folders are said; the names are
    # a first guess.
    assert app._ep["folders"] is None and not app._ep["media"]
    assert app._ep_folder_vars["video"].get() == "02_MEDIA/RAW"
    app._ep_folder_vars["audio"].set("02_MEDIA")
    app._ep_folders_done()
    assert _wait(app, lambda: bool(app._ep.get("media"))), "scan never finished"
    _pump(app, 10)
    assert app._ep["folders"] == {"audio": "02_MEDIA", "video": "02_MEDIA/RAW"}
    media = app._ep["media"]
    # Footage and recordings outside their folders are put aside, unmeasured.
    for r, rec in media.items():
        under = (r + "/").startswith(app._ep["folders"][rec["kind"]] + "/")
        assert under or rec["status"] != "source", r
    outside = [r for r, rec in media.items() if rec["status"] == "outside"]
    assert all(media[r]["duration_s"] is None for r in outside)
    # Saved, the project opens as it was left: no asking again.
    app._ep_save()
    path = app._ep["file_path"]
    app._ep = None
    monkeypatch.setattr(episode_workflow.filedialog, "askopenfilename",
                        lambda **k: path)
    app._home(); _pump(app, 3)
    app._select_workflow("open_project"); _pump(app, 10)
    assert app._ep["folders"] == {"audio": "02_MEDIA", "video": "02_MEDIA/RAW"}
    assert app.workflow == "episode" and app._ep.get("media")
    assert not app._errors, "\n".join(app._errors)


def test_choose_folder_scan_save_reopen(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    ep = app._ep
    assert set(ep["sources"]) == {"Ep 7 pt 1", "Ep 7 pt 2", "Butler Interview"}
    assert ep["sources"]["Butler Interview"]["token"] == "BUTLER"
    assert app.workflow == "episode" and app._is_dirty()

    # Edit through the model the way the screen does, then save with the
    # header SAVE (quick save), which must land at the project root.
    ep["sources"]["Ep 7 pt 1"]["token"] = "NARR1"
    app._quick_save()
    path = os.path.join(project, "Ep 7" + EP.EPISODE_EXT)
    assert os.path.isfile(path) and not app._is_dirty()

    # Put a camera aside and rescan: it stays aside, the token survives.
    app._ep_exclude("02_MEDIA/RAW/Ep 7 CAM 2 01.mp4")
    app._ep_scan()
    assert _wait(app, lambda: "02_MEDIA/RAW/Ep 7 CAM 2 01.mp4" in app._ep["media"]
                 and app._ep["media"]["02_MEDIA/RAW/Ep 7 CAM 2 01.mp4"]["status"] == "excluded")
    assert app._ep["sources"]["Ep 7 pt 1"]["token"] == "NARR1"
    assert app._ep["sources"]["Ep 7 pt 1"]["video"] == ["02_MEDIA/RAW/Ep 7 CAM 1 01.mp4"]
    app._ep_save()

    # Reopen through the generic OPEN router.
    app._ep = None
    app._home(); _pump(app, 3)
    app._open_session(path); _pump(app, 10)
    assert app.workflow == "episode" and app._ep["title"] == "Ep 7"
    assert app._ep["sources"]["Ep 7 pt 1"]["token"] == "NARR1"
    # And the folder dialog finds the existing file next time.
    app._ep = None
    _open_fresh(app, monkeypatch, project, reset=False)
    assert app._ep["sources"]["Ep 7 pt 1"]["token"] == "NARR1"
    assert not app._errors, "\n".join(app._errors)


@pytest.mark.parametrize("closed", [False, True])
def test_a_scan_that_ends_after_you_left_leaves_you_where_you_are(
        app, monkeypatch, project, closed):
    """It went back to the episode screen from anywhere, wiping that screen;
    with the episode closed, it crashed."""
    _open_fresh(app, monkeypatch, project)
    scan, finish, done = EP.scan, threading.Event(), threading.Event()

    def _slow_scan(*a, **k):
        finish.wait(30)
        try:
            return scan(*a, **k)
        finally:
            done.set()
    monkeypatch.setattr(EP, "scan", _slow_scan)
    app._ep_scan()
    _pump(app, 3)
    if closed:
        app._ep = None
        app._home()
    else:
        app._ep_launch_music()            # another screen of the project
    _pump(app, 3)
    finish.set()
    assert _wait(app, done.is_set)
    _pump(app, 10)
    if closed:
        assert app.workflow is None
    else:
        assert app._mr_list.winfo_exists()

    # Home is the project's page: a scan that ends there shows on it.
    if not closed:
        finish.clear(); done.clear()
        app._ep_scan(); _pump(app, 3)
        app._home(); _pump(app, 3)
        mark = app._ep_review_mark
        finish.set()
        assert _wait(app, done.is_set)
        _pump(app, 10)
        assert app.workflow == "episode" and app._ep_review_mark is not mark
    assert not app._errors, "\n".join(app._errors)


def test_pull_quotes_session_registers_a_source(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    app._ep_launch_pq(); _pump(app, 5)
    assert app.workflow == "pull_quotes"
    assert app._pq_project["episode_file"] == os.path.join(project, "Ep 7" + EP.EPISODE_EXT)
    # Jordan makes a session for the narrator recording.
    session = {"token": "NARR1",
               "media": [os.path.join(project, "03_AUDIO", "01_VO", "Ep 7 pt 1.wav")],
               "transcript": []}
    app._pq_project["sessions"].append(session)
    assert app._pq_save_session_file(session)
    app._ep_save_flush()
    saved = EP.load(os.path.join(project, "Ep 7" + EP.EPISODE_EXT))
    src = saved["sources"]["Ep 7 pt 1"]
    assert src["token"] == "NARR1" and src["session"] == session["id"]
    assert EP.pq_sessions(saved)[session["id"]]["token"] == "NARR1"
    # The open episode saw it too.
    assert app._ep["sources"]["Ep 7 pt 1"]["token"] == "NARR1"
    # A session for a recording no source owns makes a new source.
    other = {"token": "CORY",
             "media": [os.path.join(project, "03_AUDIO", "sting.wav")], "transcript": []}
    app._pq_project["sessions"].append(other)
    assert app._pq_save_session_file(other)
    app._ep_save_flush()
    saved = EP.load(os.path.join(project, "Ep 7" + EP.EPISODE_EXT))
    assert saved["sources"]["CORY"]["audio"] == ["03_AUDIO/sting.wav"]
    # And the project save merges into the episode file instead of replacing it.
    assert app._pq_save_episode_project(prompt_path=False)
    saved = EP.load(os.path.join(project, "Ep 7" + EP.EPISODE_EXT))
    assert saved["workflow"] == "episode" and len(saved["sources"]) == 4
    assert {s["token"] for s in EP.pq_session_list(saved)} >= {"NARR1", "CORY"}
    assert not app._errors, "\n".join(app._errors)

    # Sessions straight from the episode's sources: Ep 7 pt 1 is covered
    # already; pt 2 and, its session taken out of the project, the Butler
    # interview (token known) are offered.
    app._pq_project["sessions"] = [session, other]
    app._pq_render_project_view(); _pump(app, 3)
    offered = {n: tok for n, tok, _m in app._pq_episode_sources_without_session()}
    assert set(offered) == {"Ep 7 pt 2", "Butler Interview"}
    assert offered["Butler Interview"] == "BUTLER"
    made = app._pq_create_session_from_source("Ep 7 pt 2", "narr 2", open_view=False)
    assert made and made["token"] == "NARR_2"
    assert [os.path.basename(m) for m in made["media"]] == ["Ep 7 pt 2.wav"]
    assert "_file_path" not in made          # no file of its own: it's in the episode
    app._ep_save_flush()
    saved = EP.load(os.path.join(project, "Ep 7" + EP.EPISODE_EXT))
    assert saved["sources"]["Ep 7 pt 2"]["token"] == "NARR_2"
    assert "Ep 7 pt 2" not in {n for n, _t, _m in app._pq_episode_sources_without_session()}
    assert not app._errors, "\n".join(app._errors)


def test_episode_saves_like_every_other_screen(app, monkeypatch, project):
    """Ctrl+S, the SAVED tick and the unsaved-changes prompt in Episode
    mode.  The episode screen used to take Ctrl+S over for good, so every
    stage opened from it saved the episode instead of its own file; coming
    back from a stage read as unsaved; and closing from a stage, or from
    Home, dropped unsaved episode edits without asking."""
    import main as main_mod
    _open_fresh(app, monkeypatch, project)
    path = os.path.join(project, "Ep 7" + EP.EPISODE_EXT)

    # Ctrl+S goes through the same quick save as everywhere else.
    calls = []
    real = app._quick_save
    monkeypatch.setattr(app, "_quick_save",
                        lambda btn_ref=None: (calls.append(app.workflow), real(btn_ref)))
    # Run the app-wide Ctrl+S binding itself: a withdrawn window has no
    # keyboard focus, so a generated key event would never arrive.
    import re
    app.tk.eval(re.sub(r"%[#a-zA-Z]", "0", app.bind_all("<Control-s>")))
    _pump(app, 3)
    assert calls == ["episode"]
    assert os.path.isfile(path) and not app._is_dirty()
    assert app._footer_save_btn[0].cget("text") == "SAVED ✓"

    # A stage that saves on its own leaves nothing unsaved behind it.
    app._ep_launch_pq(); _pump(app, 5)
    assert app.workflow == "pull_quotes"
    app._ep_enter(); _pump(app, 3)
    assert app.workflow == "episode" and not app._is_dirty()

    # An edit not yet saved is caught on close from a stage...
    app._ep["sources"]["Ep 7 pt 1"]["token"] = "NARR9"
    app._ep_launch_pq(); _pump(app, 5)
    asked, answer, closed = [], [None], []
    monkeypatch.setattr(main_mod.messagebox, "askyesnocancel",
                        lambda title, msg, **k: (asked.append(msg), answer[0])[1])
    app.destroy = lambda: closed.append(True)
    try:
        app._on_app_close()                      # Cancel
        assert asked and "episode has unsaved changes" in asked[0] and not closed
        # ...and Save writes it, then closes.
        answer[0] = True
        app._on_app_close()
        assert closed
        assert EP.load(path)["sources"]["Ep 7 pt 1"]["token"] == "NARR9"
        # From Home too.
        app._ep["title"] = "Ep 7 retitled"
        app._home(); _pump(app, 3)
        asked[:], closed[:], answer[0] = [], [], None
        app._on_app_close()
        assert asked and not closed
        # Ctrl+Q is the same close, asked the same question.
        asked[:] = []
        assert "_quit_key" in app.bind_all("<Control-q>")
        assert "_quit_key" in app.bind_all("<Control-Q>")   # Caps Lock
        assert app._quit_key() == "break"
        assert asked and not closed
        answer[0] = False                        # Don't Save
        app._quit_key()
        assert closed
    finally:
        del app.destroy
    assert not app._errors, "\n".join(app._errors)


def test_launch_script_session_prefills_the_pool(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    ep = app._ep
    script = os.path.join(project, "05_SCRIPT", "Ep 7.txt")
    os.makedirs(os.path.dirname(script), exist_ok=True)
    with open(script, "w", encoding="utf-8") as f:
        f.write("[PART Open]\n[VO PART_0_NARRATOR]\nA quiet morning.\n"
                "[BUTLER 00:00:05-00:00:20]\nWe went out at four.\n")
    ep["links"]["script"] = EP.rel(ep, script)
    app._ep_save()
    app._ep_launch_s2s()
    ok = _wait(app, lambda: getattr(app, "_pool", None) is not None
               and len(app._pool._rows) >= 9, secs=30)
    _pump(app, 10)
    _rows = getattr(getattr(app, "_pool", None), "_rows", None)
    assert ok, "workflow={} rows={} errors={}".format(
        app.workflow, None if _rows is None else [os.path.basename(r["path"]) for r in _rows],
        app._errors)
    rows = {os.path.basename(r["path"]): r["var"].get() for r in app._pool._rows}
    assert rows["Butler Interview_JORDAN.wav"] == "BUTLER"
    assert rows["Butler Interview_CARY.wav"] == "BUTLER"
    assert rows["Butler Interview.MP4"] == "BUTLER"
    # One narrated part, narrator sources carry no token: assigned to it.
    assert rows["Ep 7 pt 1.wav"] == "VO: Open"
    assert rows["Ep 7 pt 2.wav"] == "VO: Open"
    assert "Ep 7 CAM 1 01.mp4" in rows and "bed.wav" not in rows
    assert not app._errors, "\n".join(app._errors)


def test_launch_aaf_prefills_setup(app, monkeypatch, project):
    import parsers, aaf_workflow
    _open_fresh(app, monkeypatch, project)
    ep = app._ep
    aaf = os.path.join(project, "01_PROJECT FILES", "Ep 7.aaf")
    open(aaf, "wb").close()

    def clip(name, sf, t0):
        return {"clip_name": name, "start_secs": t0, "end_secs": t0 + 5,
                "src_in_secs": 10.0, "src_out_secs": 15.0, "state": "Unmuted",
                "source_file": sf, "fade_in_secs": 0.0, "fade_out_secs": 0.0}
    pt1 = os.path.join(project, "03_AUDIO", "01_VO", "Ep 7 pt 1.wav")
    bj = os.path.join(project, "03_AUDIO", "00_RAW AUDIO", "Butler Interview_JORDAN.wav")
    def fake_parse(path):
        return {"session_name": "Ep 7", "fps": 23.976, "sample_rate": 48000, "markers": [],
                "start_tc_secs": 0.0, "start_tc_frames": 0, "tc_fps": 23.976,
                "tracks": [{"name": "VO", "clips": [clip("Ep 7 pt 1.wav-01", pt1, 0)]},
                           {"name": "INT", "clips": [clip("Butler Interview_JORDAN.wav-03", bj, 10)]}]}
    monkeypatch.setattr(parsers, "parse_aaf_session", fake_parse)
    monkeypatch.setattr(aaf_workflow, "parse_aaf_session", fake_parse)
    ep["links"]["aaf"] = EP.rel(ep, aaf)
    app._ep_save()
    app._ep_launch_aaf()
    assert _wait(app, lambda: app.workflow == "aaf_xml"
                 and "Ep 7 pt 1" in getattr(app, "_aaf_source_file_vars", {})
                 and app._aaf_source_file_vars["Ep 7 pt 1"].get() == "Ep 7 CAM 1 01.mp4", secs=30)
    _pump(app, 10)
    assert app._aaf_source_slot_counts["Ep 7 pt 1"] == 2
    assert [v.get() for v in app._aaf_source_extra_vars["Ep 7 pt 1"]] == ["Ep 7 CAM 2 01.mp4"]
    assert app._aaf_source_syncaudio_vars["Ep 7 pt 1"].get() == pt1
    assert app._aaf_source_file_vars["Butler Interview_JORDAN"].get() == "Butler Interview.MP4"
    assert app._aaf_source_syncaudio_vars["Butler Interview_JORDAN"].get() == bj
    assert app._aaf_mix_var.get().endswith("Ep 7_FOR VID.wav")
    assert app._aaf_group_var.get() == "custom"
    assert not app._errors, "\n".join(app._errors)

    # Sync a source, save: the episode holds the setup AND the sync itself,
    # with no setup file and no dialog.
    app._aaf_source_offset_vars["Ep 7 pt 1"].set("1.234")
    app._aaf_source_sync_vars["Ep 7 pt 1"].set(True)
    app._aaf_sync_state_vars["Ep 7 pt 1"].set("manual")
    app._aaf_sync_locked_vars["Ep 7 pt 1"].set(True)
    app._aaf_set_drift("Ep 7 pt 1", {"ppm": 8.4, "t_ref": 50.0})
    app._quick_save()
    assert not app._errors, "\n".join(app._errors)
    saved = EP.load(os.path.join(project, "Ep 7" + EP.EPISODE_EXT))
    assert EP.get_stage(saved, EP.STAGE_AAF)["sync"]["Ep 7 pt 1"]["offset"] == "1.234"
    assert not os.path.exists(os.path.join(project, "01_PROJECT FILES", "Ep 7_setup.json"))
    st = saved["sources"]["Ep 7 pt 1"]["aaf_sync"]
    assert st["offset"] == "1.234" and st["state"] == "manual" and st["locked"]
    assert st["video"] == "02_MEDIA/RAW/Ep 7 CAM 1 01.mp4" and st["audio"] == "03_AUDIO/01_VO/Ep 7 pt 1.wav"
    assert st["drift"]["ppm"] == 8.4

    # A fresh AAF of the same session, with no saved setup: opens synced.
    app._ep["stages"].pop(EP.STAGE_AAF, None)
    app._ep_save()
    app.workflow = "episode"
    app._home(); _pump(app, 3)
    app._ep_launch_aaf()
    assert _wait(app, lambda: app.workflow == "aaf_xml"
                 and app._aaf_source_offset_vars.get("Ep 7 pt 1") is not None
                 and app._aaf_source_offset_vars["Ep 7 pt 1"].get() == "1.234", secs=30)
    assert app._aaf_sync_state_vars["Ep 7 pt 1"].get() == "manual"
    assert app._aaf_sync_locked_vars["Ep 7 pt 1"].get()
    assert app._aaf_get_drift("Ep 7 pt 1")["ppm"] == 8.4
    assert not app._errors, "\n".join(app._errors)


def _click(app, win, text):
    """Press the app-style button labelled *text* inside *win*."""
    import tkinter as tk
    stack = [win]
    while stack:
        w = stack.pop()
        try:
            if isinstance(w, tk.Label) and w.cget("text") == text:
                # A withdrawn window may not deliver generated mouse events;
                # the app's buttons expose their action directly.
                w._pb_cmd()
                return True
        except tk.TclError:
            pass
        stack.extend(w.winfo_children())
    return False


def test_google_doc_fix_format_repairs_the_doc_and_checks_again(app, monkeypatch, project):
    import gdocs
    from tkinter import messagebox as ew_messagebox
    _open_fresh(app, monkeypatch, project)
    broken = ("Ep 7\nPart 1\n[VO PART_1_NARRATOR]\nA quiet morning.\n---\n"
              "[BUTLER 00:00:05-00:00:20]\n“We went out.”\n")
    fixed = "Ep 7\n[PART Part 1]\n[VO PART_1_NARRATOR]\nA quiet morning.\n" \
            "[BUTLER 00:00:05-00:00:20]\n“We went out.”\n"
    doc = {"text": broken}
    calls = []
    monkeypatch.setattr(gdocs, "is_configured", lambda: True)
    monkeypatch.setattr(gdocs, "is_ready", lambda: True)
    monkeypatch.setattr(gdocs, "list_tabs", lambda creds, doc_id, docs=None: [("t.0", "Tab 1")])
    monkeypatch.setattr(gdocs, "get_credentials", lambda interactive=True: object())
    monkeypatch.setattr(gdocs, "fetch_text", lambda creds, doc_id, tab=None: (
        doc["text"], {"name": "Ep 7 script", "version": "3", "modifiedTime": "t"}))

    def _fix(creds, doc_id, title=None, tab=None, docs=None):
        calls.append((doc_id, title))
        doc["text"] = fixed
        return ["Removed 1 divider line"]
    monkeypatch.setattr(gdocs, "fix_format", _fix)
    app._ep["links"]["gdoc"] = {"id": "doc123", "name": "Ep 7 script"}

    # Saying no leaves the Doc alone.
    monkeypatch.setattr(ew_messagebox, "askyesno", lambda *a, **k: False)
    app._ep_gdoc_fetch()
    assert _wait(app, lambda: getattr(app, "_ep_findings_win", None) is not None, secs=10)
    _pump(app, 3)
    first = app._ep_findings_win
    assert _click(app, first, "FIX FORMAT IN DOC")
    _pump(app, 3)
    assert not calls

    # Saying yes fixes it, then fetches and checks again in a new window,
    # which has nothing left to fix.
    monkeypatch.setattr(ew_messagebox, "askyesno", lambda *a, **k: True)
    _fetched = app._ep_fetch_count
    assert _click(app, first, "FIX FORMAT IN DOC")
    assert _wait(app, lambda: app._ep_fetch_count > _fetched, secs=10)
    _pump(app, 3)
    assert calls == [("doc123", "Ep 7 script")]
    assert app._ep_findings_win is first          # the same window, refreshed
    assert not _click(app, app._ep_findings_win, "FIX FORMAT IN DOC")
    assert open(os.path.join(project, "Ep 7 script.txt"), encoding="utf-8").read() == fixed
    _click(app, app._ep_findings_win, "CLOSE")
    app._ep_findings_win = None
    assert not app._errors, "\n".join(app._errors)


def test_a_view_only_doc_offers_no_writes_and_says_whose_it_is(app, monkeypatch, project):
    """A Doc shared view-only fetched and checked fine, then FIX FORMAT IN
    DOC failed with a raw 403.  Nothing that writes is offered for it."""
    import gdocs
    _open_fresh(app, monkeypatch, project)
    broken = ("Ep 7\nPart 1\n[VO PART_1_NARRATOR]\nA quiet morning.\n---\n"
              "[BUTLER 00:00:05-00:00:20]\n“We went out.”\n")
    monkeypatch.setattr(gdocs, "is_configured", lambda: True)
    monkeypatch.setattr(gdocs, "is_ready", lambda: True)
    monkeypatch.setattr(gdocs, "list_tabs", lambda creds, doc_id, docs=None: [("t.0", "Tab 1")])
    monkeypatch.setattr(gdocs, "get_credentials", lambda interactive=True: object())
    monkeypatch.setattr(gdocs, "fetch_text", lambda creds, doc_id, tab=None: (
        broken, {"name": "Ep 7 script", "version": "3", "modifiedTime": "t",
                 "capabilities": {"canEdit": False},
                 "owners": [{"displayName": "Jordan Sillars"}]}))
    app._ep["links"]["gdoc"] = {"id": "doc123", "name": "Ep 7 script"}
    app._ep_gdoc_fetch()
    assert _wait(app, lambda: getattr(app, "_ep_findings_win", None) is not None, secs=10)
    _pump(app, 3)
    win = app._ep_findings_win
    for label in ("FIX FORMAT IN DOC", "WRITE NOTES INTO DOC", "CLEAR NOTES IN DOC"):
        assert not _click(app, win, label), label

    def _texts(w):
        out = []
        for c in w.winfo_children():
            try:
                out.append(c.cget("text"))
            except Exception:
                pass
            out += _texts(c)
        return out
    assert any("Jordan Sillars" in t and "View only" in t for t in _texts(win))

    # The project copy can be fixed instead -- and stays fixed on every
    # fetch, while the Doc itself is never written.
    from tkinter import messagebox as ew_messagebox
    import script_normalize
    monkeypatch.setattr(ew_messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(gdocs, "fix_format", lambda *a, **k: pytest.fail("wrote the Doc"))
    fixed = script_normalize.normalize(broken, title="Ep 7 script")[0]
    copy = os.path.join(project, "Ep 7 script.txt")
    assert open(copy, encoding="utf-8").read() == broken
    _fetched = app._ep_fetch_count
    assert _click(app, win, "FIX FORMAT IN PROJECT COPY")
    assert _wait(app, lambda: app._ep_fetch_count > _fetched, secs=10)
    _pump(app, 3)
    win = app._ep_findings_win
    assert app._ep["links"]["gdoc"]["fix_local"] is True
    assert open(copy, encoding="utf-8").read() == fixed != broken
    assert not _click(app, win, "FIX FORMAT IN PROJECT COPY")
    assert any("Fixed in the project copy" in t for t in _texts(win))
    _click(app, win, "CLOSE")
    _fetched = app._ep_fetch_count
    app._ep_gdoc_fetch()                    # a later fetch: still fixed
    assert _wait(app, lambda: app._ep_fetch_count > _fetched, secs=10)
    _pump(app, 3)
    win = app._ep_findings_win
    assert open(copy, encoding="utf-8").read() == fixed

    # Turned off, the Doc comes down exactly as it is again.
    _fetched = app._ep_fetch_count
    assert _click(app, win, "STOP FIXING THE COPY")
    assert _wait(app, lambda: app._ep_fetch_count > _fetched, secs=10)
    _pump(app, 3)
    assert "fix_local" not in app._ep["links"]["gdoc"]
    assert open(copy, encoding="utf-8").read() == broken
    _click(app, app._ep_findings_win, "CLOSE")
    app._ep_findings_win = None
    assert not app._errors, "\n".join(app._errors)


def test_google_doc_link_fetch_notes_and_launch(app, monkeypatch, project):
    import gdocs
    _open_fresh(app, monkeypatch, project)
    ep = app._ep
    doc_text = ("[PART Open]\n[VO PART_0_NARRATOR]\nA quiet morning.\n"
                "[BUTLER 00:00:05-00:00:20]\nWe went out at four.\n"
                "[JENA 00:00:05-00:00:20]\nNo such session.\n")
    calls = {}
    monkeypatch.setattr(gdocs, "is_configured", lambda: True)
    monkeypatch.setattr(gdocs, "is_ready", lambda: True)
    monkeypatch.setattr(gdocs, "list_tabs", lambda creds, doc_id, docs=None: [("t.0", "Tab 1")])
    monkeypatch.setattr(gdocs, "get_credentials", lambda interactive=True: object())
    monkeypatch.setattr(gdocs, "pick_document",
                        lambda creds, timeout=300: {"id": "doc123", "name": "Ep 7 script"})
    monkeypatch.setattr(gdocs, "fetch_text", lambda creds, doc_id, tab=None: (
        doc_text, {"name": "Ep 7 script", "version": "3", "modifiedTime": "t"}))
    monkeypatch.setattr(gdocs, "write_notes", lambda creds, doc_id, notes, tab=None, docs=None: (
        calls.update(doc_id=doc_id, notes=notes) or (len(notes), [])))

    # Link through the (faked) picker, from the button on the Stages card.
    assert _click(app, app, "LINK GOOGLE DOC…")
    assert _wait(app, lambda: (app._ep["links"].get("gdoc") or {}).get("id") == "doc123", secs=10)
    _pump(app, 3)

    # Fetch: the Doc becomes the episode's script, version-stamped, checked.
    assert _click(app, app, "VIEW SCRIPT")      # nothing fetched yet: it fetches
    assert _wait(app, lambda: getattr(app, "_ep_findings_win", None) is not None, secs=10)
    _pump(app, 3)
    script = os.path.join(project, "Ep 7 script.txt")
    assert os.path.isfile(script)
    assert open(script, encoding="utf-8").read() == doc_text
    assert ep["links"]["script"] == "Ep 7 script.txt"
    assert ep["links"]["gdoc"]["version"] == "3"

    # Write the findings into the Doc: the unknown-session finding is
    # anchored to its header line.
    assert _click(app, app._ep_findings_win, "WRITE NOTES INTO DOC")
    assert _wait(app, lambda: "notes" in calls, secs=10)
    assert calls["doc_id"] == "doc123"
    anchors = [a for a, _m in calls["notes"]]
    assert "[JENA 00:00:05-00:00:20]" in anchors, calls["notes"]
    # The confirmation is an info box, which the fixture records like any
    # dialog; it is the expected outcome here.
    assert any("notes written" in e for e in app._errors), app._errors
    app._errors[:] = [e for e in app._errors if "notes written" not in e]
    _click(app, app._ep_findings_win, "CLOSE")
    app._ep_findings_win = None

    # Launching Script -> Session fetches first, then continues into Step 2
    # with the sources assigned.
    app._ep_launch_s2s()
    assert _wait(app, lambda: getattr(app, "_ep_findings_win", None) is not None, secs=10)
    _pump(app, 3)
    assert _click(app, app._ep_findings_win, "CONTINUE  →")
    assert _wait(app, lambda: getattr(app, "_pool", None) is not None
                 and len(app._pool._rows) >= 9, secs=30)
    _pump(app, 10)
    rows = {os.path.basename(r["path"]): r["var"].get() for r in app._pool._rows}
    assert rows["Butler Interview.MP4"] == "BUTLER"
    assert rows["Ep 7 pt 1.wav"] == "VO: Open"
    assert not app._errors, "\n".join(app._errors)


def _send_setup(app, monkeypatch, parts, mark=False):
    """A pull selected, a Doc linked with *parts*; records what gets sent."""
    import gdocs
    sent = []
    monkeypatch.setattr(gdocs, "is_configured", lambda: True)
    monkeypatch.setattr(gdocs, "is_ready", lambda: True)
    monkeypatch.setattr(gdocs, "list_tabs", lambda creds, doc_id, docs=None: [("t.0", "Tab 1")])
    monkeypatch.setattr(gdocs, "get_credentials", lambda interactive=True: object())
    monkeypatch.setattr(gdocs, "send_targets", lambda creds, doc_id, tab=None, docs=None:
                        {"mark": mark, "parts": parts})
    monkeypatch.setattr(gdocs, "insert_at_mark", lambda creds, doc_id, text, tab=None, docs=None:
                        sent.append((doc_id, text, "@@")))
    monkeypatch.setattr(gdocs, "park_pull", lambda creds, doc_id, text, tab=None, docs=None:
                        sent.append((doc_id, text, "cursor")) or 0)
    monkeypatch.setattr(gdocs, "append_to_part", lambda creds, doc_id, text, part, tab=None, docs=None:
                        sent.append((doc_id, text, part)))
    monkeypatch.setattr(gdocs, "append_block", lambda creds, doc_id, text, after_marker=None, tab=None, docs=None:
                        sent.append((doc_id, text, None)))
    monkeypatch.setattr(app, "_pq_build_pull_block", lambda: (
        "[BUTLER 00:00:05-00:00:20]\nWe went out.\n", "00:00:05", "00:00:20"))
    app._ep_save()
    app._ep["links"]["gdoc"] = {"id": "doc123", "name": "Ep 7 script"}
    monkeypatch.setattr(app, "_ep_bound", lambda path: app._ep)
    app._pq_project = {"episode_file": app._ep["file_path"]}
    return sent


def test_send_to_script_asks_which_section(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    sent = _send_setup(app, monkeypatch, ["Open", "Part 1: The Lake"])
    app._pq_part_win = None

    # Cancel sends nothing.
    app._pq_send_to_script()
    assert _wait(app, lambda: app._pq_part_win is not None, secs=10)
    _pump(app, 3)
    assert _click(app, app._pq_part_win, "CANCEL")
    _pump(app, 3)
    assert not sent

    # A section sends it there, and is remembered for the next pull.
    app._pq_part_win = None
    app._pq_send_to_script()
    assert _wait(app, lambda: app._pq_part_win is not None, secs=10)
    _pump(app, 3)
    assert _click(app, app._pq_part_win, "Part 1: The Lake")
    assert _wait(app, lambda: bool(sent), secs=10)
    assert sent == [("doc123", "[BUTLER 00:00:05-00:00:20]\nWe went out.\n", "Part 1: The Lake")]
    assert app._pq_last_part == "Part 1: The Lake"
    assert not app._pq_part_win.winfo_exists()
    assert not app._errors, "\n".join(app._errors)


def test_send_to_script_goes_to_the_mark_without_asking(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    sent = _send_setup(app, monkeypatch, ["Open", "Part 1: The Lake"], mark=True)
    app._pq_part_win = None
    app._pq_send_to_script()
    assert _wait(app, lambda: bool(sent), secs=10)
    assert sent[0][2] == "@@" and app._pq_part_win is None
    assert not app._errors, "\n".join(app._errors)


def test_send_to_script_with_no_sections_offers_the_cursor_or_the_end(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    sent = _send_setup(app, monkeypatch, [])
    app._pq_part_win = None
    app._pq_send_to_script()
    assert _wait(app, lambda: app._pq_part_win is not None, secs=10)
    _pump(app, 3)
    assert _click(app, app._pq_part_win, "END OF THE DOC")
    assert _wait(app, lambda: bool(sent), secs=10)
    assert sent[0][2] is None
    assert not app._errors, "\n".join(app._errors)


def test_send_to_script_at_the_cursor_and_its_setup(app, monkeypatch, project):
    import gdocs
    _open_fresh(app, monkeypatch, project)
    sent = _send_setup(app, monkeypatch, ["Open", "Part 1: The Lake"])
    app._pq_part_win = None
    app._pq_send_to_script()
    assert _wait(app, lambda: app._pq_part_win is not None, secs=10)
    _pump(app, 3)

    # The set-up window hands over the script that goes in the Doc.
    app._pq_setup_win = None
    assert _click(app, app._pq_part_win, "SET UP THE PANEL\u2026")
    _pump(app, 3)
    assert app._pq_setup_win is not None
    assert _click(app, app._pq_setup_win, "COPY SCRIPT")
    assert "function pbPlacePending" in app.clipboard_get()
    assert gdocs.PENDING_RANGE in app.clipboard_get()

    # INSTALL IN THE DOC asks for the wider permission, installs, and the
    # episode remembers the script so the next install is an update.
    asked = []
    monkeypatch.setattr(gdocs, "get_credentials", lambda interactive=True, extra=():
                        asked.append(list(extra)) or object())
    monkeypatch.setattr(gdocs, "install_cursor_script", lambda creds, doc_id, script_id=None, session=None:
                        "script-9" if (doc_id, script_id) == ("doc123", None) else "wrong")
    assert _click(app, app._pq_setup_win, "INSTALL IN THE DOC")
    assert _wait(app, lambda: app._ep["links"]["gdoc"].get("cursor_script") == "script-9", secs=10)
    assert [gdocs.SCRIPT_SCOPE] in asked
    assert _click(app, app._pq_setup_win, "CLOSE")

    assert _click(app, app._pq_part_win, "AT THE CURSOR")
    assert _wait(app, lambda: bool(sent), secs=10)
    assert sent[0][2] == "cursor" and app._pq_last_part == gdocs.SEND_CURSOR
    assert not app._errors, "\n".join(app._errors)


def test_a_doc_with_tabs_asks_which_is_the_script_once(app, monkeypatch, project):
    import gdocs
    _open_fresh(app, monkeypatch, project)
    tabs = [("t.0", "Production Notes"), ("t.1", "Script"), ("t.2", "Dramatizations")]
    fetched = []
    monkeypatch.setattr(gdocs, "is_ready", lambda: True)
    monkeypatch.setattr(gdocs, "get_credentials", lambda interactive=True: object())
    monkeypatch.setattr(gdocs, "list_tabs", lambda creds, doc_id, docs=None: tabs)
    monkeypatch.setattr(gdocs, "fetch_text", lambda creds, doc_id, tab=None: (
        fetched.append(tab) or ("Ep 11\nA paragraph read aloud.\n",
                                {"name": "Ep 11", "version": "1", "modifiedTime": "t"})))
    app._ep_save()
    # Linked before tabs were asked about: the next fetch asks first.
    app._ep["links"]["gdoc"] = {"id": "doc123", "name": "Ep 11"}
    app._ep_tab_win = None
    app._ep_findings_win = None
    app._ep_gdoc_fetch()
    assert _wait(app, lambda: app._ep_tab_win is not None, secs=10)
    _pump(app, 3)
    assert not fetched
    assert _click(app, app._ep_tab_win, "Script")
    assert _wait(app, lambda: fetched == ["t.1"], secs=10)
    gd = app._ep["links"]["gdoc"]
    assert gd["tab"] == "t.1" and gd["tab_name"] == "Script"
    assert EP.load(app._ep["file_path"])["links"]["gdoc"]["tab"] == "t.1"
    assert _wait(app, lambda: app._ep_findings_win is not None, secs=10)
    _click(app, app._ep_findings_win, "CLOSE")

    # Asked once: the next fetch goes straight to that tab.
    app._ep_tab_win = None
    app._ep_findings_win = None
    app._ep_gdoc_fetch()
    assert _wait(app, lambda: len(fetched) == 2, secs=10)
    assert fetched[1] == "t.1" and app._ep_tab_win is None
    assert _wait(app, lambda: app._ep_findings_win is not None, secs=10)
    _click(app, app._ep_findings_win, "CLOSE")

    # The Stages card names the tab, and CHANGE TAB asks again.
    app._ep_view(); _pump(app, 3)
    assert _click(app, app, "CHANGE TAB…")
    assert _wait(app, lambda: app._ep_tab_win is not None, secs=10)
    _pump(app, 3)
    assert _click(app, app._ep_tab_win, "Production Notes")
    _pump(app, 5)
    assert app._ep["links"]["gdoc"]["tab"] == "t.0"
    assert not app._errors, "\n".join(app._errors)


def test_google_docs_setup_walks_through_choosing_the_files(app, monkeypatch, project, tmp_path):
    import gdocs
    from tkinter import filedialog, messagebox
    _open_fresh(app, monkeypatch, project)
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    monkeypatch.setattr(gdocs, "app_state_dir", lambda: str(appdata))
    monkeypatch.setattr(gdocs, "_candidates", lambda name: [str(appdata / name)])
    client, key = tmp_path / "client.json", tmp_path / "key.txt"
    client.write_text(json.dumps({"installed": {"client_id": "1-a", "client_secret": "s"}}),
                      encoding="utf-8")
    key.write_text("AIza" + "C" * 35, encoding="utf-8")
    asked = []
    monkeypatch.setattr(messagebox, "askokcancel", lambda title, msg, **k: asked.append(msg) or True)
    picks = iter([str(client), str(key)])
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: next(picks))

    assert app._gdocs_ready()
    assert "OAuth client file" in asked[0] and "Picker API key" in asked[0]
    assert gdocs.is_ready()
    # Set up once: the next time asks nothing.
    assert app._gdocs_ready() and len(asked) == 1

    # Cancelling a choice leaves it not set up, and says nothing more.
    (appdata / gdocs.PICKER_FILE).unlink()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: "")
    assert not app._gdocs_ready()
    assert "Picker API key" in asked[1] and "OAuth client" not in asked[1]

    # A wrong file says what is wrong.
    bad = tmp_path / "bad.txt"
    bad.write_text("nope", encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(bad))
    shown = []
    monkeypatch.setattr(messagebox, "showerror", lambda title, msg, **k: shown.append(msg))
    assert not app._gdocs_ready()
    assert "AIza" in shown[0]


def test_send_to_script_needs_a_selection_and_a_doc(app, monkeypatch, project):
    _open_fresh(app, monkeypatch, project)
    app._ep_launch_pq(); _pump(app, 5)
    # No session view open: nothing to send; the guard says so.
    app._pq_send_to_script()
    assert any("Select the words" in e for e in app._errors)
    app._errors.clear()


def test_the_export_is_named_after_the_episode(app, monkeypatch, project):
    """Not "roughcut": the sequence and the file the save dialog offers take
    the episode's name, and the dialog opens in the episode's folder."""
    _open_fresh(app, monkeypatch, project)
    ep = app._ep
    ep["title"] = "GF_07: Dodge City"
    script = os.path.join(project, "05_SCRIPT", "draft.txt")
    os.makedirs(os.path.dirname(script), exist_ok=True)
    with open(script, "w", encoding="utf-8") as f:
        f.write("[PART Open]\n[BUTLER 00:00:05-00:00:20]\nWe went out at four.\n")
    ep["links"]["script"] = EP.rel(ep, script)
    app._ep_save()
    app._ep_launch_s2s()
    assert _wait(app, lambda: getattr(app, "_pool", None) is not None, secs=30)
    assert app.seq_name.get() == "GF_07: Dodge City (AUTO)"
    assert app._export_file_stem() == "GF_07_ Dodge City (AUTO)"
    assert app._export_initial_dir() == {"initialdir": ep["root"]}
    app.seq_name.set("my own name")
    assert app._export_file_stem() == "my own name"
    assert not app._errors, "\n".join(app._errors)


def test_session_converter_checks_the_pro_tools_import(app, monkeypatch, tmp_path):
    """Session Converter reads the Pro Tools session and says whether the
    import of the last AAF built came in right."""
    import config
    import pt_check
    aaf = tmp_path / "cut.aaf"
    aaf.write_bytes(b"aaf")
    monkeypatch.setattr(app, "_save_prefs", lambda: None)
    app._pt_check_remember(str(aaf))
    app._clear()
    out = app._pt_check_card(app.body)
    _pump(app, 3)
    assert app._pt_check_var.get() == str(aaf)

    def _answer(needle):
        for _ in range(200):
            _pump(app, 1)
            if needle in out.cget("text"):
                return True
        return False

    # No session has imported it yet.
    monkeypatch.setattr(pt_check, "find_session_near", lambda p: None)
    app._pt_check_run(str(aaf), out)
    assert _answer("No Pro Tools session"), out.cget("text")
    assert out.cget("fg") == config.WARN

    # One has, and every clip came in right.
    ptx = tmp_path / "ep.ptx"
    ptx.write_bytes(b"ptx")
    rep = pt_check.Report(str(aaf), str(ptx))
    rep.sent = [pt_check.Sent("VO", "guest.wav", 1.0, 2.0, 0.0)]
    rep.sent[0].status = pt_check.OK
    rep.names_aaf = True
    monkeypatch.setattr(pt_check, "find_session_near", lambda p: str(ptx))
    monkeypatch.setattr(pt_check, "check_import", lambda a, p: rep)
    app._pt_check_run(str(aaf), out)
    assert _answer("came in from the right files"), out.cget("text")
    assert "Read ep.ptx" in out.cget("text")
    assert out.cget("fg") == config.SUCCESS

    # One clip linked to the wrong file.
    rep.sent[0].status, rep.sent[0].found = pt_check.WRONG, "other.wav-01"
    app._pt_check_run(str(aaf), out)
    assert _answer("came in from the wrong file"), out.cget("text")
    assert out.cget("fg") == config.ERR

    # The episode folder renamed since the export: the AAF is followed
    # there, and the export path with it.
    rep.sent[0].status = pt_check.OK
    moved = tmp_path / "ep_Titled"
    moved.mkdir()
    (moved / "cut.aaf").write_bytes(b"aaf")
    var = app._pt_check_var
    var.set(str(tmp_path / "ep_" / "cut.aaf"))
    out.config(text="")
    app._pt_check_run(var.get(), out, var=var)
    assert _answer("came in from the right files"), out.cget("text")
    assert var.get() == str(moved / "cut.aaf")
    assert not app._errors, "\n".join(app._errors)


def test_opening_an_episode_says_which_aaf_links_it_repaired(app, tmp_path):
    """An AAF names its audio by full path, so a renamed episode folder left
    it finding nothing in Pro Tools.  Opening the episode repairs the links
    -- and says so on the page, rather than only in the log."""
    pytest.importorskip("aaf2")
    from test_aaf_repoint import _export, _links
    old = tmp_path / "261215_GF_14_"
    (old / "AAF").mkdir(parents=True)
    _export(str(old / "AAF"))
    path = EP.save(EP.new_episode(str(old)))
    new = tmp_path / "261215_GF_14_JesseJames"
    old.rename(new)
    path = os.path.join(str(new), os.path.basename(path))

    app._open_session(path)
    assert _wait(app, lambda: bool(getattr(app, "_ep_links_note", None))), \
        "no notice"
    note = app._ep_links_lbl.cget("text")
    assert "Repaired 2 audio links" in note and "Ep 14 (AUTO).aaf" in note
    assert app._ep_links_lbl.winfo_manager() == "pack"
    assert all(os.path.isfile(p)
               for p in _links(str(new / "AAF" / "Ep 14 (AUTO).aaf")))

    # It comes back with the page, and goes when the episode is reopened
    # with nothing left to repair.
    app._ep_view(); _pump(app, 3)
    assert "Repaired" in app._ep_links_lbl.cget("text")
    app._open_session(path); _pump(app, 20)
    assert app._ep_links_lbl.winfo_manager() == ""
    assert not app._errors, "\n".join(app._errors)
