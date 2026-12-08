"""A video Premiere cannot open is linked through an H.264 copy.

Premiere has no VP9 decoder: a web download ("nikki vid 2.mp4", VP9 in an
.mp4) failed to import with "The importer reported a generic error", and
the clip could not then be relinked to the sound alone ("its type (audio)
does not match the original file's type (audio and video)").
"""
import os
import subprocess

import pytest

import engines


def _ffmpeg(*args):
    r = subprocess.run(engines._ffmpeg_cmd() + ["-y", "-v", "error"] + list(args),
                       capture_output=True)
    if r.returncode != 0:
        pytest.skip("ffmpeg could not make the test media: {}".format(
            r.stderr.decode(errors="replace")[-200:]))


@pytest.fixture
def media(tmp_path):
    vp9 = str(tmp_path / "web clip.mp4")
    h264 = str(tmp_path / "camera.mp4")
    src = ["-f", "lavfi", "-i", "testsrc=s=64x64:r=30:d=2",
           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2",
           "-ac", "1", "-c:a", "aac", "-shortest"]
    _ffmpeg(*(src + ["-c:v", "libvpx-vp9", "-b:v", "100k", vp9]))
    _ffmpeg(*(src + ["-c:v", "libx264", "-pix_fmt", "yuv420p", h264]))
    engines._premiere_copies.clear()
    yield vp9, h264
    engines._premiere_copies.clear()


def _frames(path):
    return engines._ffprobe_csv(path, "stream=nb_frames", select="v:0")


def test_only_what_premiere_cannot_open_is_copied(media):
    vp9, h264 = media
    assert engines.premiere_unreadable(vp9) == "vp9"
    assert engines.premiere_unreadable(h264) is None
    said = []
    made, failed = engines.make_premiere_copies([vp9, h264, vp9],
                                                progress_cb=said.append)
    copy = os.path.splitext(vp9)[0] + " (H264).mp4"
    assert made == {vp9: copy} and failed == []
    assert engines._probe_codec(copy, "v:0") == "h264"
    assert engines._probe_codec(copy, "a:0") == "aac"
    assert engines.probe_audio_channels(copy) == 1
    assert _frames(copy) == _frames(vp9)            # every in/out still holds
    assert engines.premiere_path(vp9) == copy
    assert engines.premiere_path(h264) == h264
    assert len(said) == 1 and "VP9" in said[0]
    assert not os.path.exists(os.path.splitext(copy)[0] + ".part.mp4")


def test_a_copy_already_there_is_used(media):
    vp9, _h264 = media
    made, _ = engines.make_premiere_copies([vp9])
    stamp = os.path.getmtime(made[vp9])
    said = []
    again, failed = engines.make_premiere_copies([vp9], progress_cb=said.append)
    assert again == made and failed == [] and said == []
    assert os.path.getmtime(made[vp9]) == stamp


def test_the_xml_links_the_copy(media):
    vp9, _h264 = media
    made, _ = engines.make_premiere_copies([vp9])
    ci = engines._make_clipitem("clip-1", "file-v-x", vp9, 0, 30, 0, 30, 30.0,
                                True, True)
    url = ci.find("file/pathurl").text
    assert url.endswith("web%20clip%20(H264).mp4") or url.endswith("web clip (H264).mp4")
    assert ci.find("name").text == "web clip (H264).mp4"
    assert ci.find("file/media/audio/channelcount").text == "1"


def test_a_copy_that_cannot_be_made_is_said(media, monkeypatch):
    vp9, _h264 = media
    monkeypatch.setattr(engines, "_ffmpeg_cmd", lambda: ["ffmpeg-is-not-here"])
    made, failed = engines.make_premiere_copies([vp9])
    assert made == {} and len(failed) == 1 and failed[0][0] == vp9
    assert engines.premiere_path(vp9) == vp9         # linked as it is
    assert "web clip.mp4" in engines.premiere_copy_warning(failed)
