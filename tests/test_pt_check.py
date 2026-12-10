"""Reading a Pro Tools session (ptx_reader) and checking an AAF import
against it (pt_check).

The sessions here are written by _ptx() below in the layout the reader was
worked out against on real sessions: enough of one to hold a clip list, the
tracks and what is placed on them.
"""
import os
import struct
import wave

import pytest

import engines
import pt_check
import ptx_reader

aaf2 = pytest.importorskip("aaf2")
S = 48000
PT_RATE = 44100              # the session's rate differs from the AAF's


# ── A session file ─────────────────────────────────────────────────────────
def _block(kind, payload=b"", kids=b""):
    body = struct.pack("<H", kind) + payload + kids
    return b"\x5a" + struct.pack("<HI", 1, len(body)) + body


def _s(text):
    raw = text.encode("utf-8")
    return struct.pack("<I", len(raw)) + raw


def _ptx(path, files, clips, tracks, mention="", kind=0x05, rate=PT_RATE,
         alternates=None, timecode=None):
    """files: names.  clips: (name, file index, src start s, length s).
    tracks: (name, [(clip index, start s, is_fade[, is_muted])]).
    alternates: names among `tracks` that are playlists no track is using;
    given (even empty), the file lists its tracks as Pro Tools does."""
    body = _block(0x1028, b"\x00\x00" + struct.pack("<I", rate))
    names = _s("Audio Files") + b"\x00" * 9
    for f in files:
        names += _s(f) + b"EVAW" + b"\x00" * 5
    body += _block(0x1004, struct.pack("<I", len(files)),
                   _block(0x103a, b"\x00" * 9 + names))
    regions = b""
    for name, fidx, start, length in clips:
        regions += _block(
            0x2628, _s(name) + bytes([0, 0x40, 0x40, 0, 0]) +
            struct.pack("<II", int(round(start * rate)),
                        int(round(length * rate))) + b"\x00" * 8)
        regions += struct.pack("<I", fidx)
    body += _block(0x262a, b"", regions)
    tlist = b""
    tmap = b""
    used = b""
    for ch, (name, placed) in enumerate(tracks):
        ident = struct.pack("<IIQ", 0, 0x2a, 77 + ch)
        tlist += _block(0x1014, _s(name) + b"\x00" +
                        struct.pack("<IH", 1, ch) +
                        (ident if alternates is not None else b""))
        if alternates is not None and name not in alternates:
            used += _block(0x210b, struct.pack("<I", 0) + _s(name) + ident)
        entries = b""
        for idx, start, fade, *more in placed:
            sub = _block(0x104f, (b"\x01\x00" if more and more[0]
                                  else b"\x00\x00") +
                         struct.pack("<I", idx) +
                         b"\x00" + struct.pack("<I", int(round(start * rate))))
            pad = bytearray(30)
            pad[46 - 2 - len(sub)] = 1 if fade else 0
            entries += _block(0x1050, b"", sub + bytes(pad))
        tmap += _block(0x1052, _s(name), entries)
    body += _block(0x1015, b"", tlist) + _block(0x1054, b"", tmap)
    if alternates is not None:
        body += _block(0x2107, b"", used)
    if mention:
        body += _block(0x2067, _s(mention))
    if timecode:                    # "24:00:00;00": the session's format
        body += _block(0x204d, struct.pack("<I", 5) + b"\x00" * 17 +
                       _s(timecode))
    head = bytearray(0x14)
    head[0] = 0x03
    head[0x12], head[0x13] = kind, 0x2f
    # The mask is its own inverse: masking the plain file writes it.
    with open(path, "wb") as fh:
        fh.write(ptx_reader.decode(bytes(head) + body))
    return path


# ── An AAF, and the session Pro Tools would make of it ─────────────────────
def _wav(tmp_path, name="guest.wav", seconds=10):
    path = str(tmp_path / name)
    with wave.open(path, "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(S)
        w.writeframes(b"\x00\x00" * S * seconds)
    return path


def _pull(order, segs, **kw):
    r = {"order": order, "token": "GUEST", "status": "ok", "part_index": 0,
         "segments": [list(s) for s in segs], "gap_after": True}
    r.update(kw)
    return r


@pytest.fixture
def aaf(tmp_path):
    out = str(tmp_path / "cut.aaf")
    results = [_pull(1, [(1.0, 2.0), (2.5, 4.0)]),      # a cut inside a pull
               _pull(2, [(5.0, 6.0)])]
    engines.build_aaf(results, {"GUEST": [_wav(tmp_path)]}, {}, [], "cut",
                      0.5, seq_sr=S, out_path=out, fade_secs=0.010)
    return out


SENT = [(1.0, 1.0), (2.5, 1.5), (5.0, 1.0)]             # (source start, length)


def _imported(tmp_path, clips=None, name="s.ptx", mention="cut.aaf",
              files=("0A1B2C.wav",), **kw):
    """The session after importing the fixture's AAF: Pro Tools converts
    the file under a name of its own and names each clip for the source."""
    if clips is None:
        clips = [("guest.wav-{:02d}".format(i + 1), 0, a, n)
                 for i, (a, n) in enumerate(SENT)]
    placed = [(i, 10.0 + i * 3, False) for i in range(len(clips))]
    return _ptx(str(tmp_path / name), list(files), clips,
                [("GUEST", placed)], mention=mention, **kw)


# ── The reader ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", [0x05, 0x01])
def test_reads_clips_tracks_and_rate(tmp_path, kind):
    p = _ptx(str(tmp_path / "s.ptx"), ["a.wav", "b.wav"],
             [("a", 0, 0.0, 9.0), ("a-01", 0, 1.5, 2.0), ("b-01", 1, 3.0, 0.5),
              ("fade", 0, 0.0, 0.1)],
             [("VO", [(1, 4.0, False), (3, 6.0, True)]),
              ("Dialog", [(2, 1.0, False)])], kind=kind)
    s = ptx_reader.read_session(p)
    assert s.sample_rate == PT_RATE
    assert s.audio_files == ["a.wav", "b.wav"]
    assert [(c.name, c.file_name) for c in s.clips][:3] == [
        ("a", "a.wav"), ("a-01", "a.wav"), ("b-01", "b.wav")]
    c = s.clips[1]
    assert (c.src_start, c.length) == (int(1.5 * PT_RATE), 2 * PT_RATE)
    vo, dialog = s.tracks
    # The fade on VO is not a clip; the whole-file clip "a" is on no track.
    assert [(p.clip.name, p.start) for p in vo.placements] == [
        ("a-01", 4 * PT_RATE)]
    assert [p.clip.name for p in dialog.placements] == ["b-01"]


def test_the_mask_is_the_documented_one(tmp_path):
    p = _ptx(str(tmp_path / "s.ptx"), ["a.wav"], [("a", 0, 0.0, 1.0)], [])
    raw = open(p, "rb").read()
    delta = (-next(i for i in range(256) if (i * 11) & 0xff == raw[0x13])) & 0xff
    plain = bytes(b ^ ((((i + 0x14) >> 12) & 0xff) * delta & 0xff)
                  for i, b in enumerate(raw[0x14:]))
    assert ptx_reader.decode(raw) == raw[:0x14] + plain


def test_not_a_session(tmp_path):
    p = tmp_path / "x.ptx"
    p.write_bytes(b"RIFF" + b"\x00" * 64)
    with pytest.raises(ptx_reader.PtxError):
        ptx_reader.read_session(str(p))


# ── The check ──────────────────────────────────────────────────────────────
def test_aaf_clips_are_read_as_pro_tools_cuts_them(aaf):
    sent = pt_check.read_aaf_clips(aaf)
    assert [(round(s.src_start, 3), round(s.length, 3)) for s in sent] == SENT
    assert {s.track for s in sent} == {"GUEST"}
    assert {s.source for s in sent} == {"guest.wav"}


def test_a_clean_import_is_all_as_sent(tmp_path, aaf):
    rep = pt_check.check_import(aaf, _imported(tmp_path))
    assert rep.ok and rep.names_aaf
    assert [s.status for s in rep.sent] == [pt_check.OK] * 3
    assert "3 as sent" in rep.summary()


def test_editing_since_is_not_trouble(tmp_path, aaf):
    clips = [("guest.wav-01", 0, 1.2, 0.5),      # trimmed both ends
             ("guest.wav-07", 0, 2.5, 1.5)]      # untouched; the third deleted
    rep = pt_check.check_import(aaf, _imported(tmp_path, clips))
    assert [s.status for s in rep.sent] == [
        pt_check.EDITED, pt_check.OK, pt_check.GONE]
    assert rep.ok
    assert "1 trimmed since" in rep.summary()
    assert "1 no longer there" in rep.summary()


def test_a_clip_from_the_wrong_file_is_caught(tmp_path, aaf):
    clips = [("guest.wav-01", 0, 1.0, 1.0),
             ("other take.wav-01", 1, 2.5, 1.5),  # same stretch, wrong file
             ("guest.wav-02", 0, 5.0, 1.0)]
    rep = pt_check.check_import(
        aaf, _imported(tmp_path, clips, files=("0A1B2C.wav", "9F.wav")))
    assert not rep.ok
    (w,) = rep.wrong
    assert (w.source, w.found) == ("guest.wav", "other take.wav-01")
    text = "\n".join(pt_check.lines(rep))
    assert "1 of 3 clips came in from the wrong file" in text
    assert "sent guest.wav, Pro Tools has other take.wav-01" in text


def test_a_second_microphone_deleted_since_is_not_the_wrong_file(tmp_path):
    """Two microphones of one conversation are cut at the same places.  With
    the silent one's track deleted in Pro Tools, the other's clips sit on
    exactly the stretches it was sent for: that is what was asked for, not
    Pro Tools linking the wrong file."""
    out = str(tmp_path / "cut.aaf")
    results = [_pull(1, [(1.0, 2.0), (2.5, 4.0)]), _pull(2, [(5.0, 6.0)])]
    engines.build_aaf(results, {"GUEST": [_wav(tmp_path), _wav(tmp_path, "host.wav")]},
                      {}, [], "cut", 0.5, seq_sr=S, out_path=out, fade_secs=0.010)
    assert {s.source for s in pt_check.read_aaf_clips(out)} == {"guest.wav", "host.wav"}
    rep = pt_check.check_import(out, _imported(tmp_path))      # guest.wav's clips only
    assert not rep.wrong
    assert {(s.source, s.status) for s in rep.sent} == {
        ("guest.wav", pt_check.OK), ("host.wav", pt_check.GONE)}
    assert rep.absent_sources == ["host.wav"]


def test_a_clip_renamed_in_pro_tools_is_still_its_source(tmp_path, aaf):
    clips = [("guest.wav-01", 0, 1.0, 1.0),
             ("Cold open", 0, 2.5, 1.5),          # renamed, same file
             ("guest.wav-02", 0, 5.0, 1.0)]
    rep = pt_check.check_import(aaf, _imported(tmp_path, clips))
    assert [s.status for s in rep.sent] == [pt_check.OK] * 3


def test_a_source_with_nothing_on_a_track(tmp_path, aaf):
    rep = pt_check.check_import(
        aaf, _imported(tmp_path, [("music-01", 0, 0.0, 4.0)]))
    assert not rep.ok and rep.absent_sources == ["guest.wav"]
    assert "Nothing from guest.wav" in rep.summary()


def test_a_session_that_never_imported_it_says_so(tmp_path, aaf):
    rep = pt_check.check_import(aaf, _imported(tmp_path, mention=""))
    assert rep.ok and not rep.names_aaf


def test_the_session_found_is_the_first_saved_after_the_import(tmp_path, aaf):
    made = os.path.getmtime(aaf)
    pt = tmp_path / "PRO TOOLS" / "ep"
    (pt / "Session File Backups").mkdir(parents=True)
    before = _imported(pt, name="before.ptx", mention="older.aaf")
    first = _imported(pt / "Session File Backups", name="ep.bak.003.ptx")
    later = _imported(pt, name="ep.ptx")
    other = _imported(pt, name="other.ptx", mention="something else.aaf")
    for p, dt in ((before, -60), (other, 30), (first, 60), (later, 600)):
        os.utime(p, (made + dt, made + dt))
    # The AAF sits in a sibling folder, as in an episode folder.
    assert pt_check.find_session(aaf, [str(tmp_path / "PRO TOOLS")]) == first
    assert pt_check.find_session_near(aaf) == first
    os.remove(first); os.remove(later)
    assert pt_check.find_session_near(aaf) is None


def test_a_file_is_followed_into_its_renamed_folder(tmp_path):
    old = tmp_path / "261215_GF_14_" / "01_PROJECT FILES" / "AAF" / "cut.aaf"
    new = tmp_path / "261215_GF_14_JesseJames" / "01_PROJECT FILES" / "AAF"
    new.mkdir(parents=True)
    (new / "cut.aaf").write_bytes(b"aaf")
    assert pt_check.relocate(str(new / "cut.aaf")) == str(new / "cut.aaf")
    assert pt_check.relocate(str(old)) == str(new / "cut.aaf")
    # Two folders it could have become: not guessed at.
    other = tmp_path / "261215_GF_14_Other" / "01_PROJECT FILES" / "AAF"
    other.mkdir(parents=True)
    (other / "cut.aaf").write_bytes(b"aaf")
    assert pt_check.relocate(str(old)) == ""
    # Nowhere at all.
    assert pt_check.relocate(str(tmp_path / "gone" / "cut.aaf")) == ""


def test_a_clip_that_came_in_far_longer_than_sent_is_caught(tmp_path, aaf):
    """A 0.9 s clip came in 138 s long, playing unedited tape and pushing
    everything after it later -- and the check called it 'trimmed since'."""
    clips = [("guest.wav-01", 0, 1.0, 1.0),
             ("guest.wav-03", 0, 2.5, 140.0),    # sent as 1.5 s
             ("guest.wav-02", 0, 5.0, 1.0)]
    rep = pt_check.check_import(aaf, _imported(tmp_path, clips))
    assert [s.status for s in rep.sent] == [
        pt_check.OK, pt_check.LONGER, pt_check.OK]
    assert not rep.ok
    (g,) = rep.longer
    assert round(g.extra, 1) == 138.5
    text = "\n".join(pt_check.lines(rep))
    assert "1 of 3 clips plays more of the recording than the AAF sent" in text
    assert "2:18 too long" in text and "Pro Tools plays 2:18 more" in text


def test_only_the_playlist_in_use_is_a_track(tmp_path):
    files = ["a.wav"]
    clips = [("a-01", 0, 0.0, 5.0), ("a-02", 0, 5.0, 5.0)]
    tracks = [("VO", [(0, 1.0, False)]),
              ("VO.01", [(1, 2.0, False)]),
              ("Music", [(0, 3.0, False, True)])]
    path = _ptx(str(tmp_path / "s.ptx"), files, clips, tracks,
                alternates=["VO"])
    s = ptx_reader.read_session(path)
    assert [t.name for t in s.tracks] == ["VO.01", "Music"]
    assert [(t.name, [p.clip.name for p in t.placements])
            for t in s.alternates] == [("VO", ["a-01"])]
    assert [p.muted for _t, p in s.placements()] == [False, True]
