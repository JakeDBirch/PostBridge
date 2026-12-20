"""The APM music report read from a Pro Tools session (music_report) and
its screen (music_report_view)."""
import csv
import os
import wave

import pytest

import music_report
from test_pt_check import _ptx, PT_RATE

KING = "KING_KING_0213_00901_A_New_Stagecoach_In_Town"


def _session(tmp_path, name="261215_GF_14_JesseJames.ptx"):
    files = [KING + "_STEM_(Acoustic_Guitar)_APM.L.wav",     # 0
             KING + "_STEM_(Keys)_APM.L.wav",                # 1
             "0A1B2C3D.wav",                                 # 2: converted
             "Old_Time_Country_Roads_CEZ_CEZ_4452_00701_APM.wav",   # 3
             "LEM_LEM_0309_01501_Runaway_Stagecoach_APM.wav",       # 4
             "01MIC1.wav", "sting.wav"]                      # 5, 6
    clips = [
        (KING + "_STEM_(Acoustic_Guitar)_APM-02.L", 0, 0.0, 60.0),
        (KING + "_STEM_(Keys)_APM-03.L", 1, 0.0, 60.0),
        (KING + "_STEM_(Acoustic_Guitar)_APM-04.L", 0, 60.0, 30.0),
        ("KPM_KPM_2160_00401_Drum_n_Grass__a__APM.wav-07", 2, 5.0, 20.0),
        ("Old_Time_Country_Roads_CEZ_CEZ_4452_00701_APM-01", 3, 0.0, 10.0),
        # In the clip list, never put on a track: auditioned, not used.
        ("LEM_LEM_0309_01501_Runaway_Stagecoach_APM", 4, 0.0, 90.0),
        ("01MIC1.WAV-158", 5, 0.0, 600.0),
        ("sting-01", 6, 0.0, 2.0),
        ("renamed by hand", 3, 20.0, 5.0),
    ]
    tracks = [
        ("VO", [(6, 100.0, False)]),
        ("Music 1", [(0, 200.0, False), (2, 400.0, False), (7, 500.0, False),
                     (4, 650.0, False)]),
        ("Music 2", [(1, 220.0, False), (3, 300.0, False),
                     (8, 680.0, False)]),
    ]
    return _ptx(str(tmp_path / name), files, clips, tracks)


def test_track_ids():
    tid = music_report.track_id
    assert tid(KING + "_STEM_(Acoustic_Guitar)_APM-02.L") == (
        "KING_KING_0213_00901", KING + "_APM")
    assert tid("KPM_KPM_2160_00401_Drum_n_Grass__a__APM.wav-07")[1] == \
        "KPM_KPM_2160_00401_Drum_n_Grass__a__APM"
    assert tid("AURA_AURA_0016_00201_Grave_Robbers_STEM_"
               "(Grave_Robbers_Acoustic_Guitars_stem)_APM.L.wav")[1] == \
        "AURA_AURA_0016_00201_Grave_Robbers_APM"
    # Title first, as older downloads are named; and a bare code.
    assert tid("Funky_Groovin_TCS_TCS_0053_00101_APM.wav") == (
        "TCS_TCS_0053_00101", "Funky_Groovin_TCS_TCS_0053_00101_APM")
    assert tid("LQC_LQC_0029_04801.mp3-02") == (
        "LQC_LQC_0029_04801", "LQC_LQC_0029_04801")
    assert tid("2FM_2FM_0061_03901_Honest_Work_Underscore_APM")[0] == \
        "2FM_2FM_0061_03901"
    # A library's letters run past six.
    assert tid("SPARKLE_SPARKLE_0036_01901_Calculating__b__APM-12.L") == (
        "SPARKLE_SPARKLE_0036_01901",
        "SPARKLE_SPARKLE_0036_01901_Calculating__b__APM")
    # Stems split out by hand carry no _APM: they fold into the track.
    for stem in ("Bass-05.L", "GuitarOstinato.L.wav", "Synths-11.R"):
        assert tid("ELSVN_ELSVN_0030_00101_Abandoned_Village_JBSTEMS_"
                   + stem) == ("ELSVN_ELSVN_0030_00101",
                               "ELSVN_ELSVN_0030_00101_Abandoned_Village_APM")
    for other in ("01MIC1.WAV-158", "gunshot_01-01", "Inflection 1", ""):
        assert tid(other) is None


def test_one_row_a_track_in_order_of_first_use(tmp_path):
    rep = music_report.read(_session(tmp_path), mix=False)
    assert [c.track_id for c in rep.cues] == [
        KING + "_APM",
        "KPM_KPM_2160_00401_Drum_n_Grass__a__APM",
        "Old_Time_Country_Roads_CEZ_CEZ_4452_00701_APM"]
    king, kpm, old = rep.cues
    # Two stems over each other count once: 200-280 and 400-430.
    assert king.used == pytest.approx(110.0, abs=0.01)
    assert (king.first, king.pieces) == (pytest.approx(200.0), 3)
    assert king.tracks == ["Music 1", "Music 2"]
    assert kpm.used == pytest.approx(20.0, abs=0.01)
    # A clip renamed in Pro Tools is still the library file it plays.
    assert (old.pieces, old.used) == (2, pytest.approx(15.0, abs=0.01))
    # On the music tracks, not APM's: shown, not reported.  The VO is not.
    assert rep.others == ["sting"]
    # The first clip's start (100) to the last end (the VO's, 700).
    assert rep.length == pytest.approx(600.0, abs=0.01)
    assert (rep.title, rep.date) == ("GF 14 JesseJames", "12/15/2026")


def test_a_name_s_date_may_have_its_year_in_full(tmp_path):
    rep = music_report.read(
        _session(tmp_path, "20260423_BT_10_Timothy Blythe-06.ptx"), mix=False)
    assert (rep.title, rep.date) == ("BT 10 Timothy Blythe", "4/23/2026")
    # Six digits that only look like a full year are still year, month, day.
    assert music_report._name_date("201231_Show.ptx") == "12/31/2020"
    assert music_report._name_date("20261340_Show.ptx") == ""
    # The file's own date before its folder's; the folder's when it has none.
    (tmp_path / "260430_BT_S2_Timothy Blythe").mkdir()
    inside = tmp_path / "260430_BT_S2_Timothy Blythe"
    assert music_report._name_date(
        str(inside / "20260423_BT_10.ptx")) == "4/23/2026"
    assert music_report._name_date(str(inside / "Blythe.ptx")) == "4/30/2026"
    assert music_report._name_title("261118_BG_525_Inuit_02-01.ptx") \
        == "BG 525 Inuit 02"


def test_rows_paste_into_the_sheet(tmp_path):
    rep = music_report.read(_session(tmp_path), mix=False)
    rws = music_report.rows(rep, "Gunfighters Ep. 14", length="0:44:25")
    assert rws[0] == ("Gunfighters Ep. 14", "Podcast + Youtube", "0:44:25",
                      KING + "_APM", "12/15/2026")
    assert len(rws) == 3 and all(len(r) == 5 and all(r) for r in rws)
    text = music_report.as_tsv(rws)
    assert [ln.split("\t") for ln in text.split("\n")] == [list(r) for r in rws]
    out = music_report.write_csv(str(tmp_path / "r.csv"), rws)
    with open(out, encoding="utf-8-sig", newline="") as fh:
        got = list(csv.reader(fh))
    assert got[0] == list(music_report.HEADER)
    assert got[1:] == [list(r) for r in rws]


def test_length_and_date_fallbacks(tmp_path):
    assert music_report.fmt_length(2628.4) == "0:43:48"
    assert music_report.fmt_length(3619) == "1:00:19"
    rep = music_report.read(_session(tmp_path, "Bear Grease.ptx"), mix=False)
    assert rep.title == "Bear Grease"
    assert rep.date == music_report.today()


def test_the_length_is_the_episodes_newest_mix(tmp_path):
    ep = tmp_path / "261215_GF_14_JesseJames"
    pt = ep / "01_PROJECT FILES" / "PRO TOOLS" / "GF14"
    mixes = ep / "03_AUDIO" / "04_MIXED AUDIO"
    other = tmp_path / "261201_GF_13_" / "03_AUDIO" / "04_MIXED AUDIO"
    for d in (pt / "Session File Backups", mixes, other):
        os.makedirs(str(d))

    def _wav(path, seconds, when):
        with wave.open(str(path), "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(100)
            w.writeframes(b"\x00\x00" * 100 * seconds)
        os.utime(str(path), (when, when))

    _wav(mixes / "GF14 mix v1.wav", 630, 1000)
    _wav(mixes / "GF14 mix v2.wav", 642, 2000)
    _wav(other / "GF13 mix.wav", 99, 3000)          # another episode's
    ptx = _session(pt, "GF14.ptx")
    _session(pt / "Session File Backups", "GF14.bak.001.ptx")
    assert music_report.find_session(str(ep)) == ptx
    assert music_report.find_mix(ptx) == str(mixes / "GF14 mix v2.wav")
    rep = music_report.read(ptx)
    if rep.length_from:                             # ffprobe is there
        assert rep.length_from == "GF14 mix v2.wav"
        assert rep.length == pytest.approx(642.0, abs=0.1)
    # Bounced beside the episode later: a promo, and another show's cut
    # of about the right length.  Neither is this session's mix.
    _wav(mixes / "GF14 Promo 60.wav", 60, 5000)
    _wav(mixes / "Extract.wav", 600, 6000)
    assert music_report.read(ptx).length_from == "GF14 mix v2.wav"
    # Nothing that runs about as long as the session: no mix at all, and
    # the length is the session's own.
    for f in ("GF14 mix v1.wav", "GF14 mix v2.wav", "Extract.wav"):
        os.remove(str(mixes / f))
    rep = music_report.read(ptx)
    assert (rep.length_from, rep.length) == ("", pytest.approx(600.0))
    # A session on its own never takes a mix from the folders around it.
    lone = tmp_path / "loose"
    os.makedirs(str(lone / "mixes"))
    _wav(lone / "mixes" / "x.wav", 5, 4000)
    assert music_report.find_mix(_session(lone, "s.ptx")) is None


def test_the_screen_shows_and_copies_the_rows(tmp_path, monkeypatch):
    from test_tk_screens import _app_or_skip, _all_widgets
    tk = pytest.importorskip("tkinter")
    ptx = _session(tmp_path)
    app = _app_or_skip()
    app.withdraw()
    try:
        # A worker's result arrives on the UI queue: run it here instead.
        import threading
        monkeypatch.setattr(threading.Thread, "start",
                            lambda self: self.run())
        monkeypatch.setattr(app, "_ui", lambda cb: cb())
        # The home page is the two ways into a project until one is open;
        # the workflows follow.
        def _tiles():
            return [w.cget("text") for w in _all_widgets(app)
                    if isinstance(w, tk.Label)]
        app._home()
        assert "Load project folder" in _tiles() and "Open project" in _tiles()
        assert "Music Report" not in _tiles()
        import episode as EP
        app._ep = EP.new_episode(str(tmp_path))
        # One whose folders were never looked through is still being set up.
        app._home()
        assert "LOOK THROUGH THE FOLDERS \u2192" in _tiles()
        app._ep["file_path"] = str(tmp_path / ("x" + EP.EPISODE_EXT))
        app._home()
        # With a project open, Home is the project's page and its stages.
        assert app.workflow == "episode"
        assert "APM REPORT" in _tiles() and "SESSION CONVERTER" in _tiles()
        assert "FORMAT SCRIPT" in _tiles() and "Another project:" in _tiles()
        app._ep = None
        app._music_report(ptx)
        app.update()
        assert app._mr_title.get() == "GF 14 JesseJames"
        assert app._mr_date.get() == "12/15/2026"
        shown = app._mr_list.get("1.0", "end")
        assert KING + "_APM" in shown and "STEM" not in shown
        assert "sting" in shown and "Runaway_Stagecoach" not in shown
        app._mr_title.set("Gunfighters Ep. 14")
        app._mr_kind.set("Podcast")
        app._mr_copy()
        lines = app.clipboard_get().split("\n")
        assert len(lines) == 3
        assert lines[0].split("\t")[:2] == ["Gunfighters Ep. 14", "Podcast"]
        assert lines[0].split("\t")[3] == KING + "_APM"
        assert app._prefs["music_report_kind"] == "Podcast"
        # A file that is not a session says so and leaves the rows be.
        bad = tmp_path / "x.ptx"
        bad.write_bytes(b"RIFF" + b"\x00" * 64)
        app._mr_read(str(bad))
        assert "couldn't be read" in app._mr_status.cget("text")
    finally:
        app.destroy()


def test_muted_clips_are_not_reported(tmp_path):
    files = [KING + "_APM.wav", "AURA_AURA_0016_00201_Grave_Robbers_APM.wav",
             "01MIC1.wav"]
    clips = [(KING + "_APM-01", 0, 0.0, 60.0),
             (KING + "_APM-02", 0, 60.0, 30.0),
             ("AURA_AURA_0016_00201_Grave_Robbers_APM-01", 1, 0.0, 40.0),
             ("01MIC1.WAV-1", 2, 0.0, 300.0)]
    tracks = [("VO", [(3, 0.0, False)]),
              # One piece of a cue muted: the cue is still used, by the
              # piece that plays.
              ("Music 1", [(0, 10.0, False), (1, 100.0, False, True)]),
              # Every piece muted, and past the end of everything heard.
              ("Music 2", [(2, 400.0, False, True)])]
    path = _ptx(str(tmp_path / "s.ptx"), files, clips, tracks)
    rep = music_report.read(path, mix=False)
    assert [c.track_id for c in rep.cues] == [KING + "_APM"]
    assert (rep.cues[0].pieces, rep.cues[0].used) == (
        1, pytest.approx(60.0, abs=0.01))
    assert rep.muted == ["AURA_AURA_0016_00201_Grave_Robbers_APM"]
    assert rep.length == pytest.approx(300.0, abs=0.01)
    assert len(music_report.rows(rep)) == 1


def test_an_alternate_playlist_is_not_reported(tmp_path):
    files = [KING + "_APM.wav", "AURA_AURA_0016_00201_Grave_Robbers_APM.wav"]
    clips = [(KING + "_APM-01", 0, 0.0, 60.0),
             ("AURA_AURA_0016_00201_Grave_Robbers_APM-01", 1, 0.0, 40.0)]
    tracks = [("Music 1", [(1, 500.0, False)]),      # an earlier try
              ("Music 1.01", [(0, 10.0, False)])]    # what the track plays
    path = _ptx(str(tmp_path / "s.ptx"), files, clips, tracks,
                alternates=["Music 1"])
    rep = music_report.read(path, mix=False)
    assert [c.track_id for c in rep.cues] == [KING + "_APM"]
    assert rep.length == pytest.approx(60.0, abs=0.01)


def test_a_mix_s_length_is_read_without_ffprobe(tmp_path):
    import struct
    wav = str(tmp_path / "m.wav")
    with wave.open(wav, "w") as w:
        w.setnchannels(2); w.setsampwidth(3); w.setframerate(48000)
        w.writeframes(bytes(48000 * 6 * 7))
    assert music_report._wav_length(wav) == pytest.approx(7.0, abs=0.01)
    # An MP3 at a constant 128 kbps behind an ID3 tag: 16000 bytes a second.
    mp3 = tmp_path / "m.mp3"
    frame = b"\xff\xfb\x90\x00" + b"\x00" * 413          # MPEG 1, 44.1k
    mp3.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x0a" + b"\x00" * 10 +
                    frame * 400)
    assert music_report._mp3_length(str(mp3)) == pytest.approx(
        len(frame) * 400 / 16000.0, abs=0.01)
    # A variable-rate one says how many frames it holds.
    vbr = tmp_path / "v.mp3"
    vbr.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32 + b"Xing" +
                    struct.pack(">II", 1, 1000) + b"\x00" * 400)
    assert music_report._mp3_length(str(vbr)) == pytest.approx(
        1000 * 1152 / 44100.0, abs=0.01)
    # An MP4's movie header: 90 seconds at a timescale of 600.
    mvhd = struct.pack(">I4s", 108, b"mvhd") + b"\x00" * 12 + \
        struct.pack(">II", 600, 54000) + b"\x00" * 80
    mp4 = tmp_path / "m.m4a"
    mp4.write_bytes(struct.pack(">I4s", 16, b"ftyp") + b"M4A \x00\x00\x00\x00" +
                    struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd)
    assert music_report._mp4_length(str(mp4)) == pytest.approx(90.0)
    for path in (str(mp3), str(vbr), str(mp4), wav):
        assert music_report._media_length(path) > 0
    assert music_report._wav_length(str(mp3)) == 0.0
    assert music_report._mp4_length(wav) == 0.0


def test_musicreporter_is_the_screen_on_its_own(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    import threading
    import music_reporter
    monkeypatch.setattr(music_reporter.MusicReporter, "_prefs_path",
                        lambda self: str(tmp_path / "prefs.json"))
    monkeypatch.setattr(threading.Thread, "start", lambda self: self.run())
    monkeypatch.setattr(music_reporter.MusicReporter, "_ui",
                        lambda self, cb: cb())
    try:
        app = music_reporter.MusicReporter(_session(tmp_path))
    except tk.TclError:
        pytest.skip("no display")
    try:
        app.withdraw()
        app.update()
        labels = [w.cget("text") for w in app.body.winfo_children()[0]
                  .winfo_children() if isinstance(w, tk.Label)]
        assert labels[0] == "MusicReporter" and "← Back" not in labels
        assert KING + "_APM" in app._mr_list.get("1.0", "end")
        rws = app._mr_rows()
        assert len(rws) == 3 and rws[0][3] == KING + "_APM"
        assert os.path.isfile(str(tmp_path / "prefs.json"))
    finally:
        app.destroy()
    # The built app's own check, as the installer builds run it.
    report = tmp_path / "selftest.txt"
    assert music_reporter.run_self_test(str(report)) == 0
    assert report.read_text(encoding="utf-8").count("PASS") == 4


# ── Premiere ───────────────────────────────────────────────────────────────
GRAVE = "AURA_AURA_0016_00201_Grave_Robbers"


def _premiere(tmp_path, name="261215_GF_14_JesseJames.prproj"):
    """A project with a selects sequence, a nested music bed and the cut:
    A1 narration, A2 and A3 music, A4 muted, A5 the nest."""
    from test_premiere_aaf import _Project
    m = "/Volumes/Media/Music/"
    p = _Project()
    p.sequence("Selects", audio=[[
        dict(start=0, end=5, src_in=0, path=m + "LEM_LEM_0309_01501_Runaway_Stagecoach_APM.wav")]])
    # The nest: a cue from 0 to 100 of its own time, and one past the part
    # of it the cut plays.
    bed = p.sequence("Music bed", audio=[[
        dict(start=0, end=100, src_in=0, path=m + "KPM_KPM_2160_00401_Drum_n_Grass__a__APM.wav"),
        dict(start=200, end=260, src_in=0, path=m + "KOS_KOS_0548_11801_Lazy_Country_APM.wav")]])
    p.sequence("GF 14 cut", video=[[
        dict(start=0, end=620, src_in=0, path="/Volumes/Media/CAM 1.mp4")]],
        audio=[
            [dict(start=0, end=600, src_in=0, path="/Volumes/Media/01MIC1.WAV")],
            [dict(start=200, end=260, src_in=0, path=m + KING + "_STEM_(Keys)_APM.wav"),
             dict(start=400, end=430, src_in=60, path=m + KING + "_STEM_(Keys)_APM.wav"),
             dict(start=500, end=502, src_in=0, path=m + "sting.wav")],
            [dict(start=220, end=280, src_in=0, path=m + KING + "_STEM_(Guitar)_APM.wav"),
             # Switched off on the timeline.
             dict(start=300, end=340, src_in=0, path=m + GRAVE + "_APM.mp3", off=True)],
            # A muted track.
            [dict(start=350, end=380, src_in=0, path=m + "KOS_KOS_0548_11401_Nostalgic_Country_APM.wav")],
            # The nest, from 20 s of it, for 60 s, at 100 s of the cut.
            [dict(start=100, end=160, src_in=20, nested=bed)],
        ], muted=(3,))
    return p.save(tmp_path / name)


def test_a_premiere_sequence_reports_what_is_heard(tmp_path):
    rep = music_report.read(_premiere(tmp_path))
    assert (rep.kind, rep.sequence) == ("Premiere", "GF 14 cut")
    assert rep.sequences == ["GF 14 cut", "Music bed", "Selects"]
    assert [c.track_id for c in rep.cues] == [
        "KPM_KPM_2160_00401_Drum_n_Grass__a__APM", KING + "_APM"]
    drum, king = rep.cues
    # Inside the nest the cue runs 0-100; the cut plays 20-80 of the nest
    # at 100, so it is heard from 100 to 160.  The nest's later cue is not.
    assert (drum.first, drum.used) == (pytest.approx(100.0),
                                       pytest.approx(60.0))
    assert drum.tracks == ["A5"]
    # Stems fold: 200-280 and 400-430.
    assert (king.first, king.used, king.tracks) == (
        pytest.approx(200.0), pytest.approx(110.0), ["A2", "A3"])
    # A clip switched off and a clip on a muted track are named, not used.
    assert rep.muted == [GRAVE + "_APM",
                         "KOS_KOS_0548_11401_Nostalgic_Country_APM"]
    assert rep.others == ["sting"]
    # The sequence's own length, picture included; no mix is looked for.
    assert (rep.length, rep.length_from) == (pytest.approx(620.0), "")
    assert (rep.title, rep.date) == ("GF 14 JesseJames", "12/15/2026")
    rws = music_report.rows(rep)
    assert [r[3] for r in rws] == [c.track_id for c in rep.cues]
    assert rws[0][2] == "0:10:20"


def test_another_premiere_sequence_can_be_asked_for(tmp_path):
    path = _premiere(tmp_path)
    rep = music_report.read(path, sequence="Selects")
    assert rep.sequence == "Selects"
    assert [c.track_id for c in rep.cues] == [
        "LEM_LEM_0309_01501_Runaway_Stagecoach_APM"]
    # A sequence that isn't there: the fullest is read.
    assert music_report.read(path, sequence="gone").sequence == "GF 14 cut"


def test_what_cannot_be_read_says_so(tmp_path):
    for name in ("x.prproj", "x.ptx"):
        bad = tmp_path / name
        bad.write_bytes(b"RIFF" + b"\x00" * 64)
        with pytest.raises(music_report.ReadError):
            music_report.read(str(bad))
    from test_premiere_aaf import _Project
    p = _Project()
    p.sequence("TEMPLATE")
    with pytest.raises(music_report.ReadError, match="sound"):
        music_report.read(p.save(tmp_path / "empty.prproj"))


def test_the_newest_of_a_session_and_a_project_is_found(tmp_path):
    ep = tmp_path / "261215_GF_14_JesseJames"
    (ep / "pt").mkdir(parents=True)
    (ep / "Adobe Premiere Pro Auto-Save").mkdir()
    ptx = _session(ep / "pt", "GF14.ptx")
    proj = _premiere(ep, "GF14.prproj")
    auto = _premiere(ep / "Adobe Premiere Pro Auto-Save", "GF14-1.prproj")
    tmpl = _premiere(ep, "Template.prproj")
    for path, when in ((ptx, 1000), (proj, 2000), (auto, 3000), (tmpl, 4000)):
        os.utime(path, (when, when))
    assert music_report.find_session(str(ep)) == proj
    os.utime(ptx, (2500, 2500))
    assert music_report.find_session(str(ep)) == ptx


def test_the_screen_reads_a_project_and_offers_its_sequences(tmp_path,
                                                             monkeypatch):
    tk = pytest.importorskip("tkinter")
    import threading
    import music_reporter
    monkeypatch.setattr(music_reporter.MusicReporter, "_prefs_path",
                        lambda self: str(tmp_path / "prefs.json"))
    monkeypatch.setattr(threading.Thread, "start", lambda self: self.run())
    monkeypatch.setattr(music_reporter.MusicReporter, "_ui",
                        lambda self, cb: cb())
    try:
        app = music_reporter.MusicReporter(_premiere(tmp_path))
    except tk.TclError:
        pytest.skip("no display")
    try:
        app.withdraw()
        app.update()
        assert app._mr_seq.get() == "GF 14 cut"
        assert "Drum_n_Grass" in app._mr_list.get("1.0", "end")
        assert "sequence" in app._mr_length_lbl.cget("text")
        assert app._mr_length.get() == "0:10:20"
        # Another sequence chosen: its rows, and the typed title stays.
        app._mr_title.set("Gunfighters Ep. 14")
        app._mr_read(app._mr_ptx, sequence="Selects")
        app.update()
        shown = app._mr_list.get("1.0", "end")
        assert "Runaway_Stagecoach" in shown and "Drum_n_Grass" not in shown
        assert app._mr_seq.get() == "Selects"
        assert app._mr_title.get() == "Gunfighters Ep. 14"
        # READ AGAIN stays on the sequence chosen.
        app._mr_again()
        app.update()
        assert app._mr_report.sequence == "Selects"
        # A Pro Tools session next: no sequences to choose from.
        app._mr_read(_session(tmp_path))
        app.update()
        assert not app._mr_seq_row.winfo_children()
    finally:
        app.destroy()


def test_what_is_typed_stays_within_a_production(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    import threading
    import music_reporter
    monkeypatch.setattr(music_reporter.MusicReporter, "_prefs_path",
                        lambda self: str(tmp_path / "prefs.json"))
    monkeypatch.setattr(threading.Thread, "start", lambda self: self.run())
    monkeypatch.setattr(music_reporter.MusicReporter, "_ui",
                        lambda self, cb: cb())
    # Two sessions of one production, and one of another.
    ep = tmp_path / "261215_GF_14_JesseJames"
    (ep / "Pro Tools").mkdir(parents=True)
    one = _session(ep / "Pro Tools", "261215_GF_14_JesseJames.ptx")
    two = _session(ep / "Pro Tools", "261215_GF_14_JesseJames_Trailer.ptx")
    (tmp_path / "261222_GF_15_BillyTheKid").mkdir()
    other = _session(tmp_path / "261222_GF_15_BillyTheKid",
                     "261222_GF_15_BillyTheKid.ptx")
    assert music_report.production(one) == music_report.production(two)
    assert music_report.production(one) != music_report.production(other)
    try:
        app = music_reporter.MusicReporter(one)
    except tk.TclError:
        pytest.skip("no display")
    try:
        app.withdraw()
        app.update()
        assert app._mr_title.get() == "GF 14 JesseJames"
        assert not app._mr_kept_row.winfo_manager()
        # The title typed over: it stays for the production's other file,
        # and the screen says what was kept and what the file gives.
        app._mr_title.set("Gunfighters")
        app._mr_read(two)
        app.update()
        assert app._mr_title.get() == "Gunfighters"
        note = app._mr_kept_lbl.cget("text")
        assert app._mr_kept_row.winfo_manager()
        assert "the title" in note and "GF 14 JesseJames Trailer" in note
        assert app._mr_rows()[0][0] == "Gunfighters"
        # Leaving the screen and coming back keeps it too.
        app._music_report(one)
        app.update()
        assert app._mr_title.get() == "Gunfighters"
        # A typed length is its own file's: read again it stays, another
        # file of the production has its own.
        app._mr_length.set("0:44:00")
        app._mr_read(one)
        app.update()
        assert app._mr_length.get() == "0:44:00"
        assert "title, length" in app._mr_kept_lbl.cget("text")
        app._mr_read(two)
        app.update()
        assert (app._mr_title.get(), app._mr_length.get()) == (
            "Gunfighters", "0:10:00")
        # USE THIS FILE'S puts all back.
        app._mr_unkeep()
        assert app._mr_title.get() == "GF 14 JesseJames Trailer"
        assert not app._mr_kept_row.winfo_manager() and not app._mr_kept
        # Another production: nothing typed for the last one comes along.
        app._mr_title.set("Gunfighters")
        app._mr_date.set("1/1/2027")
        app._mr_read(other)
        app.update()
        assert (app._mr_title.get(), app._mr_date.get()) == (
            "GF 15 BillyTheKid", "12/22/2026")
        assert not app._mr_kept_row.winfo_manager() and not app._mr_kept
        # Nor does it come back with the first production.
        app._mr_read(one)
        app.update()
        assert app._mr_title.get() == "GF 14 JesseJames"
    finally:
        app.destroy()
