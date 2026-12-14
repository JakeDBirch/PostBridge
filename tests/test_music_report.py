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
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
            w.writeframes(b"\x00\x00" * 8000 * seconds)
        os.utime(str(path), (when, when))

    _wav(mixes / "GF14 mix v1.wav", 30, 1000)
    _wav(mixes / "GF14 mix v2.wav", 42, 2000)
    _wav(other / "GF13 mix.wav", 99, 3000)          # another episode's
    ptx = _session(pt, "GF14.ptx")
    _session(pt / "Session File Backups", "GF14.bak.001.ptx")
    assert music_report.find_session(str(ep)) == ptx
    assert music_report.find_mix(ptx) == str(mixes / "GF14 mix v2.wav")
    rep = music_report.read(ptx)
    if rep.length_from:                             # ffprobe is there
        assert rep.length_from == "GF14 mix v2.wav"
        assert rep.length == pytest.approx(42.0, abs=0.1)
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
        app._home()
        assert any(isinstance(w, tk.Label) and w.cget("text") == "Music Report"
                   for w in _all_widgets(app))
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
    assert report.read_text(encoding="utf-8").count("PASS") == 3
