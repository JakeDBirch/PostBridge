"""The live player's deep buffer.

Its callback is Python, so other threads holding the interpreter (a
transcription pass) make buffers arrive late and the device's default
buffer runs dry.  A player that sees a late buffer reopens the device with
a deeper one and carries on from the moment being heard; it goes back to
the shallow one once the machine has been quiet for a while.

No audio device is opened: a stand-in for sounddevice records what was
asked of it.
"""
import time

import numpy as np

import playback

SR, BLOCK = 32000, 2048


class _Stream(object):
    opened = []

    def __init__(self, **kw):
        self.kw, self.active, self.closed = kw, False, False
        self.time, self.latency = 100.0, kw.get("latency") or 0.192
        _Stream.opened.append(self)

    def start(self):
        self.active = True

    def abort(self):
        self.active = False

    stop = abort

    def close(self):
        self.closed = True


class _Sd(object):
    OutputStream = _Stream


class _Info(object):
    outputBufferDacTime, currentTime = 100.2, 100.0


class _Status(object):
    def __init__(self, under):
        self.output_underflow = under


def _player(monkeypatch):
    _Stream.opened = []
    monkeypatch.setattr(playback, "_sd", _Sd)
    p = playback.LivePlayer(samplerate=SR, blocksize=BLOCK)
    rng = np.random.default_rng(0)
    p.load(rng.standard_normal(SR * 60).astype(np.float32) * 0.1)
    return p


def _buffer(p, status=None):
    p._callback(np.zeros((BLOCK, 1), dtype=np.float32), BLOCK, _Info(), status)


def _settle(p, was):
    """Wait for the swap's thread: a new stream, playing again."""
    end = time.time() + 5
    while time.time() < end and (p._stream is was or p._hold):
        time.sleep(0.01)


def test_a_quiet_machine_plays_through_the_devices_own_buffer(monkeypatch):
    p = _player(monkeypatch)
    assert p.play(start_s=10.0)
    for _ in range(20):
        _buffer(p)
    assert len(_Stream.opened) == 1 and "latency" not in _Stream.opened[0].kw
    assert not p._deep and p._strain_at is None


def test_a_late_buffer_reopens_the_device_deep_and_plays_on(monkeypatch):
    p = _player(monkeypatch)
    p.play(start_s=10.0)
    first = p._stream
    for _ in range(5):
        _buffer(p)
    at = p._pos
    _buffer(p, _Status(True))                 # the device ran dry
    _settle(p, first)
    assert first.closed and p._stream is not first
    assert p._stream.kw["latency"] == playback._DEEP_LATENCY and p._stream.active
    assert p._deep and p.is_playing() and not p._hold
    # From what was being heard, which is never past what was rendered.
    assert 10.0 <= p._pos <= at + BLOCK / float(SR) + 1e-6
    _buffer(p, _Status(True))                 # still busy: it stays as it is
    assert len(_Stream.opened) == 2


def test_a_buffer_that_comes_late_counts_as_one(monkeypatch):
    p = _player(monkeypatch)
    p.play(start_s=10.0)
    first = p._stream
    _buffer(p)
    p._last_cb -= 3 * BLOCK / float(SR)       # the last one was three ago
    _buffer(p)
    _settle(p, first)
    assert p._deep


def test_a_stop_during_the_swap_stays_stopped(monkeypatch):
    p = _player(monkeypatch)
    p.play(start_s=10.0)
    _buffer(p)
    gen = p._gen
    p.stop()
    p._go_deep(gen)                           # the swap, arriving after it
    assert not p.is_playing() and not p._hold
    assert len(_Stream.opened) == 1


def test_the_next_play_is_deep_while_busy_and_shallow_once_quiet(monkeypatch):
    p = _player(monkeypatch)
    p._strain_at = time.monotonic()
    p.play(start_s=10.0)
    assert p._deep and _Stream.opened[-1].kw["latency"] == playback._DEEP_LATENCY
    p.stop()
    p._strain_at = time.monotonic() - playback._STRAIN_HOLD_S - 1
    p.play(start_s=10.0)
    assert not p._deep and "latency" not in _Stream.opened[-1].kw
    assert _Stream.opened[-2].closed and len(_Stream.opened) == 2


def test_nothing_sounds_and_the_position_holds_during_the_swap(monkeypatch):
    p = _player(monkeypatch)
    p.play(start_s=10.0)
    _buffer(p)
    at = p._pos
    with p._lock:
        p._hold = True
    out = np.ones((BLOCK, 1), dtype=np.float32)
    p._callback(out, BLOCK, _Info(), None)
    assert not out.any() and p._pos == at and p.is_playing()
