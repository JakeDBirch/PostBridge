"""The AAF build's reference-origin check measures instead of guessing.

A clip's source in-point counts from the start of the AAF's own file;
picture is synced to a reference file the user picked.  Those are often
two files of one recording (Pro Tools' mono copy of a stereo original),
which used to draw a warning on every build.  measure_start_gap says how
far apart they start, so only a real difference warns.

Needs numpy and ffmpeg; skips otherwise.
"""
import os
import sys
import wave

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

np = pytest.importorskip("numpy")
import engines  # noqa: E402

SR = 48000


def _write(path, x, channels=1):
    pcm = (np.clip(x, -1, 1) * 32000).astype("<i2")
    if channels == 2:
        pcm = np.repeat(pcm[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    try:
        engines._run(engines._ffmpeg_cmd() + ["-version"], capture_output=True,
                     timeout=30)
    except Exception:
        pytest.skip("no ffmpeg")
    d = tmp_path_factory.mktemp("gap")
    rng = np.random.default_rng(7)
    # Noise under a slow swell: nothing periodic for the match to slip on.
    n = SR * 40
    x = rng.standard_normal(n) * (0.2 + 0.1 * np.sin(np.arange(n) / SR))
    _write(d / "raw_stereo.wav", x, channels=2)
    _write(d / "pt_mono_copy.wav", x)
    _write(d / "trimmed.wav", x[int(SR * 1.5):])        # starts 1.5 s later
    _write(d / "other.wav", rng.standard_normal(n) * 0.2)
    return d


def test_mono_copy_of_the_same_recording_has_no_gap(session):
    gap = engines.measure_start_gap(str(session / "raw_stereo.wav"),
                                    str(session / "pt_mono_copy.wav"))
    assert gap is not None and abs(gap) < 0.002


def test_a_trimmed_copy_reports_how_far_apart_they_start(session):
    # The same sound sits 1.5 s later in the untrimmed reference.
    gap = engines.measure_start_gap(str(session / "raw_stereo.wav"),
                                    str(session / "trimmed.wav"))
    assert gap == pytest.approx(1.5, abs=0.002)
    back = engines.measure_start_gap(str(session / "trimmed.wav"),
                                     str(session / "raw_stereo.wav"))
    assert back == pytest.approx(-1.5, abs=0.002)


def test_a_different_recording_is_not_matched(session):
    assert engines.measure_start_gap(str(session / "raw_stereo.wav"),
                                     str(session / "other.wav")) is None
