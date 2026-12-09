"""A session opened where its recordings no longer are.

A .pb_session.json names its recordings by full path.  Moved to another
computer, every path is dead: the transcript shows but nothing plays, and
the only way back was to transcribe again.  The recordings are looked for
by name beside the session file, and one that is elsewhere can be pointed
at; either way the transcript stands."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pq_workflow  # noqa: E402

OLD = "C:\\Users\\Someone Else\\Box Sync\\Show\\Assets\\"


def _session(*names, **extra):
    s = {"workflow": "interview_session", "token": "GUEST",
         "media": [OLD + n for n in names],
         "transcript": [{"word": " hello", "start": 0.0, "end": 0.4,
                         "speaker": "Guest"}]}
    s.update(extra)
    return s


def test_recordings_beside_the_session_file_are_found(tmp_path):
    (tmp_path / "Guest.mp3").write_bytes(b"abc")
    sub = tmp_path / "audio" / "host"
    sub.mkdir(parents=True)
    (sub / "Host (Guest).mp3").write_bytes(b"abcd")
    s = _session("Guest.mp3", "Host (Guest).mp3",
                 spans={OLD + "Guest.mp3": [1.5, None]},
                 audio_cache=OLD + "GUEST.pb_audio.wav")
    words = list(s["transcript"])
    moved = pq_workflow.relink_media(s, str(tmp_path))
    assert s["media"] == [str(tmp_path / "Guest.mp3"),
                          str(sub / "Host (Guest).mp3")]
    assert set(moved) == {OLD + "Guest.mp3", OLD + "Host (Guest).mp3"}
    assert s["spans"] == {str(tmp_path / "Guest.mp3"): [1.5, None]}
    assert s["transcript"] == words
    # The mix it named stayed behind, so the one beside the recording is used.
    assert "audio_cache" not in s


def test_a_recording_still_in_place_is_left_alone(tmp_path):
    here = tmp_path / "there" / "Guest.mp3"
    here.parent.mkdir()
    here.write_bytes(b"abc")
    (tmp_path / "Guest.mp3").write_bytes(b"abc")
    s = _session()
    s["media"] = [str(here)]
    assert pq_workflow.relink_media(s, str(tmp_path)) == {}
    assert s["media"] == [str(here)]


def test_a_same_named_file_of_another_size_is_not_it(tmp_path):
    (tmp_path / "Guest.mp3").write_bytes(b"abc")
    s = _session("Guest.mp3",
                 audio_signatures={OLD + "Guest.mp3": {"size": 999}})
    assert pq_workflow.relink_media(s, str(tmp_path)) == {}
    assert s["media"] == [OLD + "Guest.mp3"]
    s["audio_signatures"][OLD + "Guest.mp3"]["size"] = 3
    assert pq_workflow.relink_media(s, str(tmp_path))
    assert s["audio_signatures"] == {str(tmp_path / "Guest.mp3"): {"size": 3}}


def test_too_deep_or_hidden_is_not_searched(tmp_path):
    deep = tmp_path / "a" / "b" / "c"
    deep.mkdir(parents=True)
    (deep / "Guest.mp3").write_bytes(b"abc")
    hidden = tmp_path / ".pb_cache"
    hidden.mkdir()
    (hidden / "Guest.mp3").write_bytes(b"abc")
    s = _session("Guest.mp3")
    assert pq_workflow.relink_media(s, str(tmp_path)) == {}


def test_opening_the_session_file_relinks(tmp_path):
    (tmp_path / "Guest.mp3").write_bytes(b"abc")
    path = tmp_path / "GUEST.pb_session.json"
    path.write_text(json.dumps(_session("Guest.mp3")))
    loaded = pq_workflow.PqWorkflowMixin()._pq_load_session_file(str(path))
    assert loaded["media"] == [str(tmp_path / "Guest.mp3")]


def test_locating_one_finds_the_others_beside_it(tmp_path, monkeypatch):
    for n in ("Guest.mp3", "Host (Guest).mp3"):
        (tmp_path / n).write_bytes(b"abc")
    s = _session("Guest.mp3", "Host (Guest).mp3")
    words = list(s["transcript"])

    class App(pq_workflow.PqWorkflowMixin):
        saved = 0

        def _pq_save_session_file(self, session):
            self.saved += 1

        def _pq_render_media_list(self, session):
            pass

    monkeypatch.setattr(pq_workflow.filedialog, "askopenfilename",
                        lambda **k: str(tmp_path / "Guest.mp3"))
    app = App()
    app._pq_locate_media(s, OLD + "Guest.mp3")
    assert s["media"] == [str(tmp_path / "Guest.mp3"),
                          str(tmp_path / "Host (Guest).mp3")]
    assert s["transcript"] == words and app.saved == 1
    # Cancelled, nothing changes.
    monkeypatch.setattr(pq_workflow.filedialog, "askopenfilename", lambda **k: "")
    before = list(s["media"])
    app._pq_locate_media(s, before[0])
    assert s["media"] == before and app.saved == 1
