"""Where a pull's quote is looked for when its script timecodes fit badly.

A script's timecodes are whole seconds, so a quote's first words often sit
just before them.  That read as "the timecodes point at the wrong audio",
and the quote was then searched for across the whole recording with nothing
keeping the match in one place: a quote Whisper had half heard at its own
timecodes was completed with the same words from minutes away, and the pull
was cut from slivers of all of them (0.8 s from 22:08 spliced onto 38:53).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engines  # noqa: E402


def _say(text, start, each=0.3):
    """Words of *text* one after another from *start*."""
    out = []
    for i, w in enumerate(text.split()):
        out.append({"word": w, "text": " " + w, "start": round(start + i * each, 3),
                    "end": round(start + i * each + each * 0.8, 3)})
    return out


def _pull(a, b, quote):
    return {"order": 1, "token": "G", "in_seconds": a, "out_seconds": b,
            "quote_text": quote, "in_tc": "", "out_tc": "", "part_index": 0}


def _match(pull, tape):
    return engines.reconcile_pull_from_session(
        pull, {"transcript": tape, "audio_cache": "", "media": []})


FILLER = "so anyway that was a long time ago and nobody remembers much of it now"


def test_a_quote_is_not_assembled_from_words_minutes_apart():
    quote = ("We do get people that float through town and then on to the next town, "
             "but he seemed like he was actually trying to get himself established.")
    tape = (_say(FILLER, 250.0)
            # Its own place: the second sentence half heard.
            + _say("we do get people that float through town and then on to the next "
                   "town trying to get it self established", 277.7)
            + _say(FILLER, 300.0)
            # The missing words, said about someone else, a quarter of an hour on.
            + _say("but he seemed like he was", 1167.0) + _say(FILLER, 1175.0)
            + _say("actually trying to get himself", 1181.0) + _say(FILLER, 1190.0))
    r = _match(_pull(278.0, 286.0, quote), tape)
    assert r["status"] == "ok"
    assert all(270.0 <= a and b <= 295.0 for a, b in r["segments"]), r["segments"]
    assert not r.get("_text_fallback")              # it is where the script said


def test_words_just_outside_whole_second_timecodes_are_taken_in():
    tape = (_say(FILLER, 3560.0)
            + _say("it just made absolute no sense and um so", 3576.4)
            + _say(FILLER, 3590.0))
    r = _match(_pull(3577.0, 3579.0, "It just made absolute no sense."), tape)
    assert r["matched_text"].startswith("it just made absolute no sense")
    assert r["segments"][0][0] <= 3576.5
    assert not r.get("_text_fallback")              # the right place, not wrong audio
    assert "runs past the script's timecodes" in r["_diag"]


def test_timecodes_that_do_point_at_the_wrong_audio_are_still_caught():
    quote = "he wanted to be a dad so bad and it kind of breaks my heart"
    tape = (_say(FILLER, 90.0) + _say(quote, 100.0) + _say(FILLER, 120.0)
            + _say(FILLER + " " + FILLER, 500.0))
    r = _match(_pull(500.0, 508.0, quote), tape)
    assert r.get("_text_fallback") and r["confidence"] == 0.75
    assert 99.0 <= r["segments"][0][0] <= 101.0 and r["segments"][-1][1] <= 106.0


def test_a_match_stays_within_the_span_given():
    quote = "one two three four five six seven eight"
    tape = (_say("one two three", 10.0) + _say(FILLER, 20.0)
            + _say("four five six seven eight", 900.0))
    wide = engines.fuzzy_locate_quote(tape, quote, min_ratio=0.5)
    assert wide[1] - wide[0] > 800.0                 # unbounded: both ends of the tape
    near = engines.fuzzy_locate_quote(tape, quote, min_ratio=0.5, max_span_s=30.0)
    assert 900.0 <= near[0] and near[1] <= 902.0     # the denser of the two places
    assert near[2] == 5 / 8.0
    # Half of it in one place is not enough of it.
    assert engines.fuzzy_locate_quote(tape, quote, min_ratio=0.7, max_span_s=30.0) is None
    assert engines.quote_span_limit(quote) == 30.0
    assert engines.quote_span_limit(quote, tc_span=40.0) == 120.0
