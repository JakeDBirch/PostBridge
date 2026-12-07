"""A pull matched in other audio than the file it is cut from.

The writer ran Pull Quotes on MP3 copies of the interviews; the editor cut
the original recordings from that transcript.  One copy ran 33 ms behind its
original (the encoder's lead-in), so every pull of that token was cut 33 ms
late in the real file.  The export now measures how far a token's files run
from the audio its pulls were matched in, and cuts them that much earlier.
"""
import os
import shutil
import sys
import wave

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engines  # noqa: E402

np = pytest.importorskip("numpy")
if not shutil.which("ffmpeg"):
    pytest.skip("ffmpeg not on PATH", allow_module_level=True)

SR = 16000


def _speechlike(secs, seed):
    """Noise in bursts: something a cross-correlation can hold on to."""
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(secs * SR)).astype(np.float32) * 0.2
    gate = (rng.random(int(secs * 4)) > 0.4).astype(np.float32)        # quarter-second bursts
    return x * np.repeat(gate, SR // 4)[:len(x)]


def _write(path, x):
    with wave.open(str(path), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return str(path)


@pytest.fixture
def files(tmp_path):
    talk = _speechlike(60.0, 1)
    lead = int(0.0333 * SR)                     # the copy starts 33.3 ms late
    return {"original": _write(tmp_path / "meet.wav", talk),
            "copy": _write(tmp_path / "LANTI.pb_audio.wav",
                           np.concatenate([np.zeros(lead, np.float32), talk])[:len(talk)]),
            "other": _write(tmp_path / "other.wav", _speechlike(60.0, 2))}


def test_the_lag_of_a_file_from_the_audio_it_was_matched_in(files):
    times = [5.0, 20.0, 40.0]
    # What is at t in the copy is 33 ms EARLIER in the original.
    assert engines.decode_lag(files["copy"], files["original"], times) == pytest.approx(-0.0333, abs=0.001)
    assert engines.decode_lag(files["original"], files["copy"], times) == pytest.approx(0.0333, abs=0.001)
    assert engines.decode_lag(files["original"], files["original"], times) == pytest.approx(0.0, abs=0.0005)
    # Different audio lines up nowhere; one place to listen is not enough.
    assert engines.decode_lag(files["copy"], files["other"], times) is None
    assert engines.decode_lag(files["copy"], files["original"], [5.0]) is None


def test_a_start_can_be_a_little_before_zero():
    key = engines.span_key("meet.wav")
    res = dict(order=1, token="LANTI", status="ok", part_index=0,
               segments=[(10.0, 12.0)], _starts={key: -0.0333})
    placed, _, _ = engines.layout_timeline([res], 0.5, 48000, {"LANTI": ["meet.wav"]})
    assert placed[0]["starts"] == [round(-0.0333 * 48000)]
    assert placed[0]["pieces"] == [(0, 96000, 480000)]       # the pull's own clock


def test_the_export_corrects_a_token_matched_in_a_copy_of_its_files(files):
    rows = [dict(order=i, token="LANTI", segments=[(t, t + 3.0)], source_audio=files["copy"])
            for i, t in enumerate((5.0, 15.0, 25.0, 35.0, 45.0), 1)]
    # Matched in its own file: nothing to correct.
    rows.append(dict(order=9, token="DAWN", segments=[(5.0, 8.0)],
                     source_audio=files["other"]))
    memo = {}
    lags, notes = engines.export_decode_lags(
        rows, {"LANTI": [files["original"]], "DAWN": [files["other"]]}, memo)
    assert set(lags) == {"LANTI"} and lags["LANTI"] == pytest.approx(-0.0333, abs=0.001)
    assert "33 ms behind" in notes["LANTI"]
    # Measured once: asked again, the files are not read again.
    called = []
    real = engines.decode_lag
    try:
        engines.decode_lag = lambda *a, **k: called.append(a) or real(*a, **k)
        assert engines.export_decode_lags(rows, {"LANTI": [files["original"]]}, memo)[0] == lags
    finally:
        engines.decode_lag = real
    assert not called
