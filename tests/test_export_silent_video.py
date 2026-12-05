"""A video with no audio track is never exported as audio.

A token with no audio file of its own is exported from its video's sound.
Riverside's "raw-video" files carry none: one of those became a track of
clips pointing at the mp4 itself, and Pro Tools refused the AAF's
reference to it ("does not support import of AAF/OMF references to
multi-channel audio files").
"""
import subprocess
import wave

import pytest

import engines

aaf2 = pytest.importorskip("aaf2")
S = 48000


def _ffmpeg(*args):
    r = subprocess.run(engines._ffmpeg_cmd() + ["-y", "-v", "error"] + list(args),
                       capture_output=True)
    if r.returncode != 0:
        pytest.skip("ffmpeg could not make the test media: {}".format(
            r.stderr.decode(errors="replace")[-200:]))


@pytest.fixture
def media(tmp_path):
    silent = str(tmp_path / "riverside_guest_raw-video-cfr_0001.mp4")
    sounding = str(tmp_path / "meet recording.mp4")
    _ffmpeg("-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=6",
            "-pix_fmt", "yuv420p", silent)
    _ffmpeg("-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6",
            "-ac", "2", "-pix_fmt", "yuv420p", "-shortest", sounding)
    wav = str(tmp_path / "guest.wav")
    with wave.open(wav, "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(S)
        w.writeframes(b"\x00\x00" * S * 6)
    return silent, sounding, wav


def _pull(order=1):
    return {"order": order, "token": "GUEST", "status": "ok", "part_index": 0,
            "segments": [[1.0, 2.0], [3.0, 4.0]], "gap_after": True}


def _locators(path):
    with aaf2.open(path, "r") as f:
        tracks = [sl.name for sl in next(f.content.toplevel()).slots]
        urls = [loc["URLString"].value
                for mob in f.content.mobs if type(mob).__name__ == "SourceMob"
                for loc in mob.descriptor["Locator"].value]
    return tracks, urls


def test_a_silent_video_is_not_a_source_of_audio(media):
    silent, sounding, wav = media
    r = _pull()
    assert engines.interview_export_paths(r, {"GUEST": [silent, sounding]}) == [sounding]
    assert engines.interview_export_paths(r, {"GUEST": [silent]}) == []
    # With an audio file of its own the videos are not asked at all.
    assert engines.interview_export_paths(r, {"GUEST": [silent, wav]}) == [wav]
    assert engines.silent_export_videos([r], {"GUEST": [silent, sounding]}) == \
        {"GUEST": [silent]}
    assert engines.silent_export_videos([r], {"GUEST": [silent, wav]}) == {}


def test_the_aaf_links_only_converted_audio(media, tmp_path):
    silent, sounding, _wav = media
    out = str(tmp_path / "cut.aaf")
    said = []
    engines.build_aaf([_pull()], {"GUEST": [silent, sounding]}, {}, [], "cut",
                      0.5, seq_sr=S, out_path=out, progress_cb=said.append)
    tracks, urls = _locators(out)
    assert tracks == ["GUEST"]                       # no second, empty-handed track
    assert urls and all(u.lower().endswith(".wav") for u in urls)
    assert any("no audio track" in str(m) and "raw-video" in str(m) for m in said)


def test_a_token_with_only_a_silent_video_is_left_out(media, tmp_path):
    silent, _sounding, wav = media
    out = str(tmp_path / "cut.aaf")
    other = dict(_pull(2), token="OTHER")
    _path, skipped = engines.build_aaf(
        [_pull(), other], {"GUEST": [silent], "OTHER": [wav]}, {}, [], "cut",
        0.5, seq_sr=S, out_path=out)
    tracks, urls = _locators(out)
    assert tracks == ["OTHER"]
    assert [r["order"] for r in skipped] == [1]
    assert all(u.lower().endswith(".wav") for u in urls)


def test_a_source_that_will_not_convert_stops_the_export(tmp_path):
    bad = str(tmp_path / "broken.wav")
    with open(bad, "wb") as fh:
        fh.write(b"this is not audio at all" * 50)
    out = str(tmp_path / "cut.aaf")
    with pytest.raises(RuntimeError) as exc:
        engines.build_aaf([_pull()], {"GUEST": [bad]}, {}, [], "cut", 0.5,
                          seq_sr=S, out_path=out)
    assert "broken.wav" in str(exc.value)
