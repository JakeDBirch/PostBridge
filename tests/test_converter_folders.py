"""The episode's audio and video folders reach the Session Converter.

Only what a source had claimed used to arrive: a narrator's cameras sitting
unclaimed in the video folder, and a mix bounced since the episode was last
read, had to be linked again by hand on the converter's own screen.
"""
import os
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import episode as EP  # noqa: E402
import episode_workflow  # noqa: E402
import parsers  # noqa: E402

_Mixin = next(c for c in vars(episode_workflow).values()
              if isinstance(c, type) and "_ep_aaf_setup_for" in vars(c))


def _touch(root, rel, age=0):
    p = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"x")
    if age:
        t = time.time() - age
        os.utime(p, (t, t))
    return os.path.normpath(p)


@pytest.fixture
def ep(tmp_path):
    for r in ("02_MEDIA/RAW/CAM 1.mp4", "02_MEDIA/RAW/CAM 2.mp4",
              "02_MEDIA/RAW/._CAM 1.mp4", "02_MEDIA/camera audio.wav",
              "03_AUDIO/RAW/MIC4.WAV", "03_AUDIO/RAW/put aside.wav",
              "03_AUDIO/SFX/door.wav", "03_AUDIO/RAW/KPM_KPM_0876_07701_Theme_APM.wav",
              "01_PROJECT/PT/Audio Files/MIC4.wav", "01_PROJECT/old cut.mp4"):
        _touch(tmp_path, r)
    _touch(tmp_path, "03_AUDIO/MIXED/Ep_MIX.wav", age=50)
    _touch(tmp_path, "03_AUDIO/MIXED/Ep_FOR VID.wav", age=100)
    e = EP.new_episode(str(tmp_path))
    EP.set_folders(e, str(tmp_path / "03_AUDIO"), str(tmp_path / "02_MEDIA"))
    e["excluded"] = ["03_AUDIO/RAW/put aside.wav"]
    e["sources"]["MIC4"] = {"token": None, "vo_part": "Narration", "session": None,
                            "audio": ["03_AUDIO/RAW/MIC4.WAV"], "video": []}
    return e


def _names(paths):
    return [os.path.basename(p) for p in paths]


def test_what_is_in_the_folders_now(ep, tmp_path):
    got = EP.folder_media(ep)
    assert _names(got["video"]) == ["CAM 1.mp4", "CAM 2.mp4"]
    # Recordings and mixes: not the library music, the effects, Pro Tools'
    # copy, what was put aside, or audio kept among the footage.
    assert _names(got["audio"]) == ["Ep_FOR VID.wav", "Ep_MIX.wav", "MIC4.WAV"]
    assert os.path.basename(got["mix"]) == "Ep_FOR VID.wav"      # over a newer mix
    os.remove(got["mix"])
    assert os.path.basename(EP.folder_media(ep)["mix"]) == "Ep_MIX.wav"
    # Until the folders have been said, nothing is assumed.
    ep["folders"] = None
    assert EP.folder_media(ep) == {"video": [], "audio": [], "mix": None}


def _setup(ep, monkeypatch, bases=("MIC4",)):
    monkeypatch.setattr(parsers, "parse_aaf_session", lambda p: {"tracks": [
        {"name": "VO", "clips": [{"clip_name": b + ".wav"} for b in bases]}]})
    me = types.SimpleNamespace(_ep=ep)
    return _Mixin._ep_aaf_setup_for(me, os.path.join(ep["root"], "cut.ptx"))


def test_the_folders_come_with_the_session(ep, monkeypatch):
    s = _setup(ep, monkeypatch)
    assert _names(s["video_paths"]) == ["CAM 1.mp4", "CAM 2.mp4"]
    assert _names(s["audio_paths"]) == ["MIC4.WAV", "Ep_FOR VID.wav", "Ep_MIX.wav"]
    # No mix was linked: the one in the folder is the stereo mix.
    assert os.path.basename(s["mix_path"]) == "Ep_FOR VID.wav"
    # One microphone in the episode and no camera claimed: they are its.
    assert s["assignments"] == {"MIC4": "CAM 1.mp4"}
    assert s["extra_assignments"] == {"MIC4": ["CAM 2.mp4"]}
    assert s["slot_counts"] == {"MIC4": 2}


def test_cameras_are_not_handed_out_between_two_sources(ep, monkeypatch):
    _touch(ep["root"], "03_AUDIO/RAW/GUEST.wav")
    ep["sources"]["GUEST"] = {"token": "GUEST", "session": None, "vo_part": None,
                              "audio": ["03_AUDIO/RAW/GUEST.wav"], "video": []}
    s = _setup(ep, monkeypatch, ("MIC4", "GUEST"))
    assert s["assignments"] == {} and s["slot_counts"] == {}
    assert _names(s["video_paths"]) == ["CAM 1.mp4", "CAM 2.mp4"]      # still to hand


def test_a_claimed_camera_and_a_linked_mix_stay_as_they_were(ep, monkeypatch):
    ep["sources"]["MIC4"]["video"] = ["02_MEDIA/RAW/CAM 2.mp4"]
    ep["links"]["mix"] = "03_AUDIO/MIXED/Ep_MIX.wav"
    s = _setup(ep, monkeypatch)
    assert s["assignments"] == {"MIC4": "CAM 2.mp4"} and not s["extra_assignments"]
    assert _names(s["video_paths"]) == ["CAM 2.mp4", "CAM 1.mp4"]
    assert os.path.basename(s["mix_path"]) == "Ep_MIX.wav"
