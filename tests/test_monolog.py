"""Monolog: a plain narration script cut from a raw single-voice read.

The reads here are synthetic word lists (no audio, so edges fall back to
Whisper's word times).  Each test is one thing a narrator does to a raw
read -- a false start, a restart, a pickup, a reworded line, a stumble,
talk between takes -- and checks which words the cut keeps.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import monolog  # noqa: E402
import parsers  # noqa: E402

WORD_S, GAP_S = 0.3, 0.1


class Read(object):
    """A take built up phrase by phrase: say() appends words, pause() silence."""

    def __init__(self):
        self.words, self.t = [], 0.0

    def say(self, text):
        for w in text.lower().replace(",", "").replace(".", "").split():
            self.words.append({"word": w, "start": round(self.t, 3),
                               "end": round(self.t + WORD_S, 3)})
            self.t += WORD_S + GAP_S
        return self

    def pause(self, s):
        self.t += s
        return self


def _blocks(*paras):
    text = "Title\n" + "\n".join(paras)
    return parsers.parse_plain_script(text)[3]


def _kept(results, read, apath="take1.wav"):
    """The words of `read` inside the cut, in cut order."""
    out = []
    for r in results:
        if r.get("source_audio") != apath:
            continue
        for a, b in r.get("segments") or []:
            out += [w["word"] for w in read.words
                    if a <= (w["start"] + w["end"]) / 2 <= b]
    return " ".join(out)


def _run(blocks, *reads):
    takes = [(rd.words, 0.0, None, "take{}.wav".format(k + 1), None)
             for k, rd in enumerate(reads)]
    return monolog.reconcile(blocks, takes)


P1 = ("The first herds rumbled in during the spring. The Texans were amazed "
      "to find a hotel waiting for them.")
P2 = ("By the next year the town had become a boomtown with bars and dance "
      "halls on every corner.")


# ── The plain script ──────────────────────────────────────────────────────────
def test_plain_script_paragraphs_and_doc_comments_no_parts():
    text = ("John Wesley Hardin vs Wild Bill Hickok\n"
            "First paragraph, read aloud.\n"
            "Second paragraph that wraps\n"
            "onto a second line.\n"
            "________________\n\n\n"
            "Third paragraph with a comment anchor gasped[a]. The end.\n\n"
            "[a]SFX not VO\n")
    assert parsers.is_plain_script(text)
    tokens, parts, pulls, blocks, title, warnings = parsers.parse_plain_script(text)
    assert title == "John Wesley Hardin vs Wild Bill Hickok"
    assert [b["text"] for b in blocks] == [
        "First paragraph, read aloud.",
        "Second paragraph that wraps onto a second line.",
        "Third paragraph with a comment anchor gasped. The end."]
    # The underscore rule only ends a paragraph: no parts, so the export
    # carries no PARTS markers.
    assert parts == [] and {b["part_index"] for b in blocks} == {1}
    assert all(b["plain"] for b in blocks) and not pulls and not warnings


def test_bracketed_script_is_not_plain():
    assert not parsers.is_plain_script("Title\n[VO PART_1]\nSome words.\n")


# ── The cut ───────────────────────────────────────────────────────────────────
def test_false_start_and_talk_are_cut_last_full_read_kept():
    rd = (Read().say("the first herds rumbled").pause(1.5)
          .say("hang on let me get some water okay we are rolling").pause(3)
          .say(P1).pause(0.8).say(P2).pause(2)
          .say("yeah that was good i think we got it"))
    res = _run(_blocks(P1, P2), rd)
    assert [r["status"] for r in res] == ["ok"]
    kept = _kept(res, rd)
    assert kept == " ".join(w["word"] for w in Read().say(P1).say(P2).words)
    assert "water" not in kept and "good" not in kept


def test_a_read_straight_across_a_paragraph_is_one_region():
    """Nothing was taken out at the paragraph break, so nothing marks it."""
    rd = Read().say(P1).pause(0.8).say(P2)
    res = _run(_blocks(P1, P2), rd)
    assert len(res) == 1 and len(res[0]["segments"]) == 1
    assert res[0]["quote_text"] == P1 + "\n" + P2
    assert res[0]["status"] == "ok" and res[0]["n_internal_cuts"] == 0


def test_a_retake_across_a_paragraph_still_starts_a_new_pull():
    rd = (Read().say(P1).pause(0.8)
          .say("by the next year the town had become").pause(7)
          .say("okay again").pause(3).say(P2))
    res = _run(_blocks(P1, P2), rd)
    assert _kept(res, rd) == " ".join(w["word"] for w in Read().say(P1).say(P2).words)
    assert sum(len(r["segments"]) for r in res) == 2


def test_a_line_reworded_as_it_was_read_is_not_cut_out():
    """Ep 10: script "a memoir from 1912. Siringo claimed", read "a memoir he
    published years later in nineteen twelve. Siringo claimed".  Cutting the
    rewording left "a memoir he Siringo claimed"."""
    para = ("The second version comes from the famed range detective Charles "
            "Siringo in a memoir from that year. Siringo claimed he was one of the "
            "Texans who had been recruited to provide backup.")
    rd = (Read().say("the second version comes from the famed range detective "
                     "charles siringo in a memoir he published years later in "
                     "nineteen twelve").pause(1.8)
          .say("siringo claimed he was one of the texans who had been recruited "
               "to provide backup"))
    res = _run(_blocks(para), rd)
    assert sum(len(r["segments"]) for r in res) == 1
    assert "he published years later in nineteen twelve siringo claimed" in _kept(res, rd)


def test_a_few_words_added_mid_sentence_stay_in():
    """Ep 10: script "because he was like this super evil guy", read "because
    Clay Allison was this super evil guy": the cut left "because Clay this"."""
    para = ("There was an argument he was sure and it is not because he was like "
            "this super evil guy either what clay allison was was unpredictable.")
    rd = Read().say("there was an argument he was sure and it is not because clay "
                    "allison was this super evil guy either what clay allison was "
                    "was unpredictable")
    res = _run(_blocks(para), rd)
    assert sum(len(r["segments"]) for r in res) == 1
    assert "because clay allison was this super evil" in _kept(res, rd)


def test_a_retake_right_beside_it_is_still_cut():
    """Ep 10: "[That fall, he complained,] that fall, he complained to the mayor"."""
    para = ("Kennedy did not take this well. That fall he complained to the mayor "
            "of Dodge City who defended the deputy and warned him to behave.")
    rd = Read().say("kennedy did not take this well that fall he complained that fall "
                    "he complained to the mayor of dodge city who defended the deputy "
                    "and warned him to behave")
    assert _kept(_run(_blocks(para), rd), rd) == (
        "kennedy did not take this well that fall he complained to the mayor of "
        "dodge city who defended the deputy and warned him to behave")


def test_talk_after_a_stop_stays_out_however_short():
    """Words the narrator stopped to say are not a rewording."""
    para = ("The first herds rumbled in during the spring and the Texans were "
            "amazed to find a hotel waiting for them that first long season.")
    rd = (Read().say("the first herds rumbled in during the spring").pause(2)
          .say("sorry give me a second").pause(2)
          .say("and the texans were amazed to find a hotel waiting for them that "
               "first long season"))
    kept = _kept(_run(_blocks(para), rd), rd)
    assert "sorry" not in kept and "second" not in kept


def _heal_case(*pieces_at):
    """Pieces (script a, b, tape i_a, i_b) of one take of twenty words, as
    _pieces would hand them to _heal, in script order."""
    rd = Read().say("the first herds rumbled during spring while texans watched "
                    "hotels rising beside dusty rail yards every morning until summer came")
    words = [{"word": w["word"], "start": w["start"], "end": w["end"]} for w in rd.words]
    R = monolog._Read([{"words": words}])
    pieces = [monolog._Piece(0, a, b, i_a, i_b) for a, b, i_a, i_b in pieces_at]
    dels = [type("D", (), {"take": 0})()]
    monolog._heal(pieces, dels, R)
    return pieces


def test_short_tape_between_two_stretches_goes_back():
    first, second = _heal_case((0, 5, 0, 5), (6, 13, 12, 19))
    assert first.i_b == 11 and second.joined


def test_tape_a_pickup_plays_is_not_put_back_as_well():
    """Ep 10: a later line's reading sat in the gap, so "five of them decided"
    went out twice, 3.67 s of it."""
    first, second, pickup = _heal_case((0, 5, 0, 5), (6, 13, 12, 19), (14, 16, 7, 9))
    assert first.i_b == 5 and not second.joined


def test_only_a_long_pause_inside_a_reading_is_trimmed():
    para = ("The first herds rumbled in during the spring and the Texans were "
            "amazed to find a hotel waiting for them that first long season.")
    def _read(pause):
        return (Read().say("the first herds rumbled in during the spring").pause(pause)
                .say("and the texans were amazed to find a hotel waiting for them "
                     "that first long season"))
    assert len(_run(_blocks(para), _read(3.0))[0]["segments"]) == 1
    assert len(_run(_blocks(para), _read(5.0))[0]["segments"]) == 2


def test_restart_mid_paragraph_stitches_the_last_delivery():
    rd = (Read().say("the first herds rumbled in during the spring the texans were "
                     "amazed to fond").pause(2)
          .say("sorry").pause(2)
          .say("the texans were amazed to find a hotel waiting for them"))
    res = _run(_blocks(P1), rd)
    kept = _kept(res, rd)
    assert kept == ("the first herds rumbled in during the spring "
                    "the texans were amazed to find a hotel waiting for them")
    assert "fond" not in kept and "sorry" not in kept


def test_pickup_after_the_paragraph_replaces_its_line():
    para = ("He was the most famous lawman in the West. But Hickok was the first. "
            "To my mind the most impressive thing is that he grew into the legend.")
    rd = (Read().say("he was the most famous lawman in the west but hickok was "
                     "first to my mind the most impressive thing is that he grew "
                     "into the legend").pause(3)
          .say("let me do that one line").pause(2)
          .say("but hickok was the first"))
    res = _run(_blocks(para), rd)
    # The pickup lands in place: one pull up to and including it, then the
    # rest of the paragraph from the first reading.
    assert len(res) == 2
    assert _kept(res, rd) == ("he was the most famous lawman in the west "
                              "but hickok was the first "
                              "to my mind the most impressive thing is that he "
                              "grew into the legend")


def test_reworded_ending_is_kept_with_the_sentence():
    para = "Hardin had spent barely two months in Kansas and killed seven or possibly eight men."
    rd = (Read().say("hardin had spent barely two months in kansas and killed "
                     "depending on how you count it seven or maybe eight men")
          .pause(4).say("yeah"))
    res = _run(_blocks(para), rd)
    assert _kept(res, rd).endswith("killed depending on how you count it seven "
                                   "or maybe eight men")


def test_stumble_read_straight_through_is_cut():
    para = "Hickok shot him in the neck. Both killings, at least according to the coroner, were justified."
    rd = Read().say("hickok shot him in the neck both these killing both these "
                    "killings at least according to the coroner were justified")
    kept = _kept(_run(_blocks(para), rd), rd)
    assert kept == ("hickok shot him in the neck both these killings at least "
                    "according to the coroner were justified")


def test_line_never_read_is_flagged_not_dropped_silently():
    rd = Read().say(P1)
    res = _run(_blocks(P1, P2), rd)
    assert [r["status"] for r in res] == ["ok", "no_match"]
    assert res[1]["quote_text"].startswith("By the next year")
    assert not res[1]["segments"]


def test_later_recording_wins_and_earlier_reading_is_an_alternative():
    first = Read().say(P1).say(P2)
    second = Read().pause(1).say(P2)
    res = _run(_blocks(P1, P2), first, second)
    assert [r["source_audio"] for r in res] == ["take1.wav", "take2.wav"]
    td = res[1]["takes_data"]
    assert len(td) == 2 and {t["apath"] for t in td} == {"take1.wav", "take2.wav"}
    assert td[res[1]["best_take_index"]]["apath"] == "take2.wav"
    # Every pull is numbered in cut order and is a VO row build_aaf can place.
    assert [r["order"] for r in res] == [1, 2]
    assert all(r["is_vo"] and r["monolog"] for r in res)


# ── While the first pass is hearing the read ─────────────────────────────
_P1 = "In the spring of that year the riders came down from the northern hills into town."
_P2 = "Nobody in the valley had seen so many horses since before the long and bitter war."
_P3 = "By the end of summer every one of those men was dead or gone for good and all."


def _past(blocks, read, frontier, landed=(), **kw):
    return monolog.paragraphs_past(blocks, [(read.words, 0.0, None, "take1.wav", None)],
                                   "take1.wav", frontier, set(landed), **kw)


def test_the_script_stands_in_for_the_cut_a_paragraph_a_row():
    rows = monolog.pending_rows(_blocks(_P1, "", _P2, "", _P3))
    assert [r["order"] for r in rows] == [1, 2, 3]
    assert [r["status"] for r in rows] == ["not_run"] * 3
    assert all(r["is_vo"] and r["monolog"] and r["segments"] == [] for r in rows)
    assert rows[0]["quote_text"] == _P1
    # Spans run on along the script, as a cut's do.
    assert rows[1]["script_span"][0] == rows[0]["script_span"][1] + 1


def test_a_paragraph_goes_in_once_the_read_is_past_it():
    blocks = _blocks(_P1, "", _P2, "", _P3)
    rd = Read().say(_P1)
    heard_to = rd.t
    assert _past(blocks, rd, heard_to) == []          # might not be finished
    rd.pause(1.0).say(_P2)
    got = _past(blocks, rd, rd.t)
    assert [r["order"] for r in got] == [1]
    assert got[0]["status"] == "ok" and got[0]["segments"]
    assert got[0]["segments"][-1][1] <= heard_to + monolog.TAIL_S + 0.01
    assert got[0]["quote_text"] == _P1
    assert got[0]["script_span"] == monolog.pending_rows(blocks)[0]["script_span"]
    assert got[0]["best_take_index"] == 0 and len(got[0]["takes_data"]) == 1
    # Nothing goes in twice; the next one comes in its turn.
    rd.pause(1.0).say(_P3)
    assert [r["order"] for r in _past(blocks, rd, rd.t, {1})] == [2]


def test_half_a_paragraph_stays_out_even_with_the_read_gone_on_elsewhere():
    blocks = _blocks(_P1, "", _P2)
    rd = Read().say("in the spring of that year")
    rd.pause(3.0).say("sorry can we stop there a moment and get some water please")
    assert _past(blocks, rd, rd.t + 10.0) == []


def test_a_false_start_inside_a_paragraph_stays_cut():
    blocks = _blocks(_P1, "", _P2)
    rd = Read().say("in the spring of that").pause(1.0).say(_P1).pause(1.0).say(_P2)
    got = _past(blocks, rd, rd.t)
    assert got[0]["order"] == 1
    assert _kept(got, rd).split()[:6] == "in the spring of that year".split()
    assert len(_kept(got, rd).split()) == len(_P1.split())


def test_only_the_next_few_paragraphs_are_looked_for():
    paras = []
    for n in "alpha bravo charlie delta echo foxtrot".split():
        paras += ["The {} patrol rode out at dawn and came back long after dark that day.".format(n), ""]
    blocks = _blocks(*paras)
    rd = Read()
    for p in paras:
        if p:
            rd.say(p).pause(1.0)
    assert [r["order"] for r in _past(blocks, rd, rd.t + 10.0, ahead=2)] == [1, 2]
    assert [r["order"] for r in _past(blocks, rd, rd.t + 10.0, {1, 2}, ahead=2)] == [3, 4]


def test_the_real_cut_keeps_a_paragraph_you_worked_on_and_cuts_round_it():
    blocks = _blocks(_P1, "", _P2)
    rd = Read().say(_P1).pause(1.0).say(_P2).pause(10.0)
    takes = [(rd.words, 0.0, None, "take1.wav", None)]
    first = _past(blocks, rd, rd.t)
    assert first
    worked = dict(first[0], _s4_accepted=True, segments=[(0.5, first[0]["segments"][-1][1])])
    rows = monolog.recut_around(blocks, takes, [worked], lambda r: r.get("_s4_accepted"))
    assert rows[0]["_s4_accepted"] and rows[0]["segments"] == worked["segments"]
    assert rows[0]["order"] == 1
    assert _kept(rows[1:], rd).startswith("nobody in the valley")


# ── One paragraph's tail over the next one's start ───────────────────────

def _row(order, segs, path="read.wav"):
    return {"order": order, "segments": [tuple(s) for s in segs],
            "source_audio": path, "best_take_index": 0,
            "takes_data": [{"segments": [tuple(s) for s in segs], "apath": path}],
            "rec_out_s": segs[-1][1]}


def test_a_tail_over_the_next_pulls_start_ends_where_it_comes_in():
    import monolog
    rows = [_row(1, [(10.0, 15.0), (16.0, 20.6)]), _row(2, [(20.0, 25.0)]),
            _row(3, [(24.0, 30.0)], path="other.wav"),       # another take
            _row(4, [(31.0, 33.0)]), _row(5, [(5.0, 8.0)])]   # a pickup
    assert monolog._no_overlap(rows) == 1
    assert rows[0]["segments"] == [(10.0, 15.0), (16.0, 20.0)]
    assert rows[0]["takes_data"][0]["segments"] == [(10.0, 15.0), (16.0, 20.0)]
    assert rows[0]["rec_out_s"] == 20.0
    assert rows[1]["segments"] == [(20.0, 25.0)]
    assert rows[3]["segments"] == [(31.0, 33.0)]
    assert monolog._no_overlap(rows) == 0                     # once is all


# ── A paragraph's stand-in holds the whole paragraph, or says it doesn't ──
_S1 = "The marshal rode north out of Abilene before the sun was fully up that morning."
_S2 = "Nobody in town expected to see him alive again after what happened there."


def _all_paragraphs(blocks, read):
    return monolog.paragraphs_past(blocks, [(read.words, 0.0, None, "take1.wav", None)],
                                   None, float("inf"), set(), ahead=None)


def test_a_stretch_from_earlier_in_the_tape_does_not_swallow_the_rest():
    """Episode 12: a scrap of tape from further on sat second in a paragraph,
    and every stretch after it was merged away into it -- 152 words of script
    left with nine seconds of tape, and marked ok."""
    assert monolog._in_script_order([[10, 20], [50, 52], [21, 30], [30, 40]]) == \
        [[10, 20], [50, 52], [21, 40]]
    assert monolog._join([[10, 20], [50, 52], [21, 30], [30, 40]]) == [[10, 20], [50, 52]]


def test_a_first_line_picked_up_afterwards_keeps_the_line_after_it():
    blocks = _blocks(_S1 + " " + _S2, "", _P2)
    rd = Read().say(_S1).say(_S2).pause(1.0).say(_P2).pause(3.0).say(_S1).pause(10.0)
    got = _all_paragraphs(blocks, rd)
    kept = _kept(got[:1], rd).split()
    said = (_S1 + " " + _S2).lower().replace(".", "").split()
    assert kept == said                       # the pickup, then the line it never retook
    assert got[0]["segments"][0][0] > got[0]["segments"][1][0]


def test_a_paragraph_takes_no_scraps_of_another_paragraphs_tape():
    """Cut on its own, a paragraph was offered the whole read, and filled a
    word it lacked from wherever else it was said."""
    blocks = _blocks(_P1, "", _P2, "", _P3)
    rd = Read().say(_P1).pause(1.0).say(_P2).pause(1.0).say(_P3).pause(10.0)
    got = _all_paragraphs(blocks, rd)
    assert [r["order"] for r in got] == [1, 2, 3]
    for r, nxt in zip(got, got[1:]):
        assert len(r["segments"]) == 1
        assert r["segments"][-1][1] <= nxt["segments"][0][0] + 0.01


def test_a_paragraph_missing_a_line_is_never_ok():
    blocks = _blocks(_S1 + " " + _S2, "", _P3)
    rd = Read().say(_S1).pause(1.0).say(_P3).pause(10.0)        # _S2 never read
    got = {r["order"]: r for r in _all_paragraphs(blocks, rd)}
    assert got[1]["status"] == "low_confidence"
    assert "expected to see him alive again" in got[1]["diag"]
    assert got[2]["status"] == "ok" and "diag" not in got[2]


# ── Is the whole script in the cut? ──────────────────────────────────────
def _audit_cut(blocks, rd):
    rows = _all_paragraphs(blocks, rd)
    return rows, (lambda path: rd.words)


def test_a_cut_that_says_every_line_has_nothing_to_report():
    blocks = _blocks(_P1, "", _P2, "", _P3)
    rd = Read().say(_P1).pause(1.0).say(_P2).pause(1.0).say(_P3).pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    assert monolog.audit(blocks, rows, words_of) == []


def test_a_line_trimmed_out_of_its_pull_is_reported_whatever_the_pull_says():
    blocks = _blocks(_S1 + " " + _S2, "", _P2)
    rd = Read().say(_S1).say(_S2).pause(1.0).say(_P2).pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    assert monolog.audit(blocks, rows, words_of) == []
    cut_at = rd.words[len(_S1.split()) - 1]["end"] + 0.05      # an edit: _S2 gone
    rows[0]["segments"] = [(rows[0]["segments"][0][0], cut_at)]
    assert rows[0]["status"] == "ok"                            # and nothing says so
    found = monolog.audit(blocks, rows, words_of)
    assert len(found) == 1 and found[0]["order"] == 1
    assert found[0]["text"].startswith("Nobody in town expected")
    assert found[0]["why"] == "not in this pull's audio"


def test_a_line_put_back_inside_another_pull_is_not_missing():
    """Episode 12: half the show was rebuilt by hand inside one pull, and the
    paragraphs it replaced were ignored."""
    blocks = _blocks(_P1, "", _P2, "", _P3)
    rd = Read().say(_P1).pause(1.0).say(_P2).pause(1.0).say(_P3).pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    rows[1]["_s4_ignored"] = True
    found = monolog.audit(blocks, rows, words_of)
    assert [(d["order"], d["why"]) for d in found] == [(2, "its pull is ignored")]
    rows[0]["segments"] = list(rows[0]["segments"]) + list(rows[1]["segments"])
    assert monolog.audit(blocks, rows, words_of) == []


def test_a_line_no_pull_answers_for_is_reported():
    blocks = _blocks(_P1, "", _P2, "", _P3)
    rd = Read().say(_P1).pause(1.0).say(_P2).pause(1.0).say(_P3).pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    found = monolog.audit(blocks, [rows[0], rows[2]], words_of)
    assert [(d["order"], d["why"]) for d in found] == [(None, "no pull covers this")]
    assert found[0]["text"] == _P2


def test_a_number_written_out_is_not_a_missing_line():
    blocks = _blocks("It took someone a hundred and twenty years to ask the question at all.")
    rd = Read().say("it took someone 120 years to ask the question at all").pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    assert rows and monolog.audit(blocks, rows, words_of) == []


def test_the_export_screen_lists_what_is_not_in_the_cut():
    import pytest
    tk = pytest.importorskip("tkinter")
    import refine

    class _App(refine.RefineMixin):
        _monolog = True
        _s4_is_live = lambda self: False

    blocks = _blocks(_S1 + " " + _S2, "", _P3)
    rd = Read().say(_S1).say(_S2).pause(1.0).say(_P3).pause(10.0)
    rows, _w = _audit_cut(blocks, rd)
    app = _App()
    app.vo_blocks, app.results = blocks, rows
    app._refine_words = lambda path: rd.words
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip("Tk unavailable: {}".format(exc))
    try:
        root.withdraw()
        said = lambda f: " ".join(w.cget("text") for w in f.winfo_children()
                                  if isinstance(w, tk.Label))
        assert "every line of the script is in the cut" in said(app._coverage_panel(root))
        cut_at = rd.words[len(_S1.split()) - 1]["end"] + 0.05
        rows[0]["segments"] = [(rows[0]["segments"][0][0], cut_at)]
        frame = app._coverage_panel(root)
        assert "1 line of the script" in said(frame) and "is not in the cut" in said(frame)
        box = app._cov_views[-1].box
        listed = box.get("1.0", "end")
        assert "#001" in listed and "expected to see him alive again" in listed
        # In its place: the script and the cut around it, and the read of it.
        rows_ = {ln.split("\t")[0]: ln.split("\t")[1] for ln in listed.splitlines() if "\t" in ln}
        before, after = _S1.split()[-3:], _P3.split()[:3]
        assert " ".join(before) in rows_["SCRIPT"] and " ".join(after) in rows_["SCRIPT"]
        assert set(rows_) == {"SCRIPT", "THE CUT", "RECORDING"}
        assert "alive" in rows_["RECORDING"] and "alive" not in rows_["THE CUT"]
        # The list takes the rest of the page, and scrolls.
        assert int(frame.pack_info()["expand"]) and frame.pack_info()["fill"] == "both"
        assert int(box.pack_info()["expand"]) and box.pack_info()["fill"] == "both"
        app._monolog = False
        assert app._coverage_panel(root) is None       # a script of pulls: nothing to say
    finally:
        root.destroy()


def test_step_4_and_the_assembly_hear_when_a_line_drops_out():
    import pytest
    tk = pytest.importorskip("tkinter")
    import coverage_view
    import refine

    class _Clip(object):
        start = 12.5

    class _Assembly(object):
        def __init__(self, win):
            self.win, self.heard, self.went = win, [], []
        show_coverage = lambda self, found: self.heard.append(found)
        _clip = lambda self, order: _Clip()
        select = lambda self, order: self.went.append(("select", order))
        seek = lambda self, t, center=False: self.went.append(("seek", t))
        _timeline_time = lambda self, order, s: 12.5 + s

    class _App(refine.RefineMixin):
        _monolog = True
        _s4_is_live = lambda self: True

    blocks = _blocks(_S1 + " " + _S2, "", _P3)
    rd = Read().say(_S1).say(_S2).pause(1.0).say(_P3).pause(10.0)
    rows, _w = _audit_cut(blocks, rd)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip("Tk unavailable: {}".format(exc))
    try:
        root.withdraw()
        app = _App()
        app.vo_blocks, app.results = blocks, rows
        app._refine_words = lambda path: rd.words
        app.after, app.after_cancel = root.after, root.after_cancel
        app.body = tk.Frame(root)
        tk.Label(app.body, text="STEP 4").pack()
        tk.Label(app.body, text="cards").pack()
        ignore = tk.BooleanVar(root, value=False)
        app._rv = [{"res": rows[1], "skip_var": ignore}]
        a = app._assembly = _Assembly(root)

        assert app._coverage_refresh() == []
        frame, label, show = app._cov_strip
        assert app.body.pack_slaves()[1] is frame          # under the title
        assert "every line of the script is in the cut" in label.cget("text")
        assert not show.winfo_manager() and a.heard == [[]]

        # An edit takes the second sentence out of pull 1.
        cut_at = rd.words[len(_S1.split()) - 1]["end"] + 0.05
        rows[0]["segments"] = [(rows[0]["segments"][0][0], cut_at)]
        app._coverage_changed()
        app._coverage_changed()                            # a burst of edits: one check
        assert len(a.heard) == 1
        root.after(coverage_view.COVERAGE_MS + 200, root.quit)
        root.mainloop()
        assert len(a.heard) == 2 and len(a.heard[1]) == 1
        assert "1 line of the script" in label.cget("text") and show.winfo_manager()

        # Ignoring a pull is Step 4's to say, and is not written on the row.
        ignore.set(True)
        found = app._coverage_refresh()
        assert [d["order"] for d in found] == [1, 2] and "_s4_ignored" not in rows[1]
        ignore.set(False)
        assert [d["order"] for d in app._coverage_refresh()] == [1]

        # The list, and a click on a line of it.
        top = app._coverage_show(root)
        view = app._cov_win[1]
        head, box = view.head, view.box
        assert "1 line of the script" in head.cget("text")
        assert "#001" in box.get("1.0", "end")
        assert view.buttons[(app._cov[0]["span"], "go")].cget("text") == "Show in the Assembly"
        app._coverage_goto(app._cov[0])                    # the very cut, not its pull
        assert a.went == [("select", 1), ("seek", 12.5 + cut_at)]
        rows[0]["segments"] = [(rows[0]["segments"][0][0], rd.t)]     # put back
        app._coverage_refresh()
        assert "every line" in head.cget("text") and box.get("1.0", "end").strip() == ""
        top.destroy()
    finally:
        root.destroy()


def test_a_pull_with_no_recording_is_reported_not_looked_up():
    """A row can carry its lines and no recording.  Asking for the
    transcript of no file raised, and the whole check failed on every
    pass ("Coverage check failed: ... not NoneType")."""
    blocks = _blocks(_P1, "", _P2, "", _P3)
    rd = Read().say(_P1).pause(1.0).say(_P2).pause(1.0).say(_P3).pause(10.0)
    rows, _words = _audit_cut(blocks, rd)
    rows = [dict(r) for r in rows]
    lost = rows[1]
    lost["source_audio"] = None

    def words_of(path):
        assert path, "asked for the transcript of no file"
        return rd.words

    # Its lines are still said in the tape the other pulls play... but not
    # by any pull, so they are reported.
    found = monolog.audit(blocks, rows, words_of)
    assert [f["order"] for f in found] == [lost["order"]]
    assert found[0]["why"] == "not found in the recording"


# ── Where a missing line belongs, and what the cut is heard to say ────────────
def _dropped(blocks=None):
    """Pull 1 with its second sentence cut out: (blocks, rows, words_of, read)."""
    blocks = blocks or _blocks(_S1 + " " + _S2, "", _P3)
    rd = Read().say(_S1).say(_S2).pause(1.0).say(_P3).pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    cut_at = rd.words[len(_S1.split()) - 1]["end"] + 0.05
    rows[0]["segments"] = [(rows[0]["segments"][0][0], cut_at)]
    return blocks, rows, words_of, rd, cut_at


def _as_heard(text):
    return [{"word": w.lower().strip(".,"), "text": w, "start": i * 0.4, "end": i * 0.4 + 0.3}
            for i, w in enumerate(text.split())]


def test_a_missing_line_is_placed_in_the_script_the_cut_and_the_recording():
    blocks, rows, words_of, rd, cut_at = _dropped()
    d, = monolog.place(blocks, rows, words_of, monolog.audit(blocks, rows, words_of))
    assert d["before"].endswith(_S1.split()[-1]) and _P3.split()[0] in d["after"]
    assert d["spot"] == {"order": 1, "src": cut_at}
    # What is listened to runs across the cut, from one pull into the next.
    assert [p[3] for p in d["listen"]] == [1, 2] and d["listen"][0][2] == cut_at
    assert abs(d["split"] - (cut_at - d["listen"][0][1])) < 1e-6
    tape = monolog.on_tape(blocks, d["span"], [rows[0]["source_audio"]], words_of)
    first = rd.words[len(_S1.split())]
    assert tape["in"] == first["start"] and len(tape["text"].split()) == len(_S2.split())


def test_a_line_heard_in_the_cut_is_not_missing_whatever_the_transcript_says():
    """Episode 17: 10 of 13 lines reported were in the cut.  Whisper had timed
    them seconds away, after a pause, on tape the cut leaves out."""
    blocks, rows, words_of, _rd, _c = _dropped()
    d, = monolog.place(blocks, rows, words_of, monolog.audit(blocks, rows, words_of))
    assert monolog.settle(blocks, d, _as_heard(" ".join([_S1, _S2, _P3]))) == []
    left, = monolog.settle(blocks, d, _as_heard(_S1 + " " + _P3))
    assert left["kind"] == "missing" and left["span"] == d["span"]
    assert left["cut"][1] == "" and left["cut"][0].endswith(_S1.split()[-1])


def test_a_line_said_in_other_words_shows_what_was_said():
    blocks = _blocks("They rented a house in town. They sank the money they had into "
                     "mining claims and vacant lots.")
    d = {"order": 1, "span": (6, 12), "text": "", "why": "", "listen": [], "tape": None}
    left, = monolog.settle(blocks, d, _as_heard(
        "They rented a house in town. They sank their savings into mining claims "
        "and vacant lots."))
    assert (left["kind"], left["text"]) == ("reworded", "the money they had")
    assert left["cut"][1] == "their savings"


def test_a_phrase_another_line_shares_does_not_hide_a_missing_one():
    """Episode 17: "on the corner of Fremont and Fifth Streets" was dropped, and
    passed, because pull 3 says "on Fremont and Fifth Streets"."""
    first = "The brothers settled into a trio of houses on Fremont and Fifth Streets."
    kept = "They tried, working each day from a group of houses they rented"
    blocks = _blocks(first, "", kept + " on the corner of Fremont and Fifth Streets "
                     "in the heart of town.")
    rd = Read().say(first).pause(1.0).say(kept + " in the heart of town.").pause(10.0)
    rows, words_of = _audit_cut(blocks, rd)
    found = monolog.audit(blocks, rows, words_of)
    assert len(found) == 1 and "corner of Fremont" in found[0]["text"]


def test_the_list_waits_for_the_cut_to_be_heard(tmp_path, monkeypatch):
    import pytest
    tk = pytest.importorskip("tkinter")
    import refine
    wav = tmp_path / "read.wav"
    wav.write_bytes(b"")
    blocks, rows, _w, rd, _c = _dropped()
    for r in rows:
        r["source_audio"] = str(wav)
    heard = []
    monkeypatch.setattr(refine.engines, "HAS_WHISPER", True)
    said = [" ".join([_S1, _S2, _P3])]

    def _listen(pieces, join_s=0.1, model_size=None):
        heard.append(pieces)
        return _as_heard(said[0])
    monkeypatch.setattr(refine.engines, "transcribe_pieces", _listen)

    class _App(refine.RefineMixin):
        _monolog = True
        _ui = lambda self, cb: cb()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip("Tk unavailable: {}".format(exc))
    try:
        root.withdraw()
        app = _App()
        app.vo_blocks, app.results = blocks, rows
        app._refine_words = lambda path: rd.words
        posted = []
        app._ui = posted.append                 # the main thread, when we say
        assert app._coverage() == [] and app._cov_left == 1     # in doubt, not missing
        assert "still to listen to" in app._coverage_headline([])
        app._cov_worker.join(10)
        posted.pop(0)()
        assert app._cov == [] and app._cov_left == 0
        assert app._coverage_headline(app._cov) == "every line of the script is in the cut"
        app._coverage()
        assert len(heard) == 1                  # the same cut isn't listened to twice
        # The next edit there is, and this time the line is gone.
        said[0] = _S1 + " " + _P3
        a, b = rows[0]["segments"][0]
        rows[0]["segments"] = [(a, b - 0.02)]
        app._coverage()
        app._cov_worker.join(10)
        posted.pop(0)()
        assert len(heard) == 2 and [d["kind"] for d in app._cov] == ["missing"]
    finally:
        root.destroy()
