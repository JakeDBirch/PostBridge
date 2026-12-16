"""Script coverage: is every line of a narrator's script in the cut, and where
does each one that isn't belong?

monolog.audit compares the script with the transcript of the tape the cut
plays.  A transcript's word times can be seconds out after a pause, so that
only says where to look: each place is then listened to -- the cut itself,
joined as it plays, through Whisper -- and a line that is heard there is in
the cut, whatever the transcript's times say.  Edit the cut and only the
places the edit touched are listened to again.

What is left is shown in its place: the script around the line, what the cut
says there instead, where the recording has a read of it, and both to play.
The same list is Step 5's, Step 4's SHOW window and the Assembly's.
"""
import os
import sys
import threading

import tkinter as tk
import tkinter.font as tkfont

import engines
import monolog
import playback
from config import BG, SURF, SURF3, TEXT, SUB, SUCCESS, WARN, BORDER, FB, FL
from gui_components import _SlimScrollbar
from utils import secs_tc

COVERAGE_MS = 600       # edits settle this long before the script is checked again
PLAY_S = 6.0            # of the cut played either side of a missing line
TAPE_PAD_S = 0.4        # and either side of its read in the recording
PLAY_SR = 44100
WAIT_MS = 5000          # until a listen held up by the transcription is tried again

_WHY = {"its pull is ignored": "its pull is ignored",
        "not found in the recording": "its pull has no audio",
        "no pull covers this": "no pull covers it"}


def _clock(t):
    h, m, s = int(t // 3600), int(t // 60 % 60), int(t % 60)
    return "{}:{:02d}:{:02d}".format(h, m, s) if h else "{}:{:02d}".format(m, s)


def _heard_key(d):
    return tuple((p, round(a, 2), round(b, 2)) for p, a, b, _o in d["listen"])


def _near(pieces, split, each):
    """The part of `pieces` within `each` seconds of `split` (seconds in)."""
    out, t = [], 0.0
    for path, a, b, order in pieces:
        a1, b1 = max(a, a + split - each - t), min(b, a + split + each - t)
        if b1 - a1 > 0.02:
            out.append((path, a1, b1, order))
        t += b - a
    return out


class CoverageList(object):
    """The lines that aren't in the cut, each in its place.  Fills `parent`."""

    def __init__(self, app, parent):
        self.app = app
        self.shown = None
        self.buttons = {}
        self.frame = tk.Frame(parent, bg=BG)
        self.head = tk.Label(self.frame, font=FL, bg=BG, fg=TEXT, anchor="w",
                             justify="left")
        self.head.pack(anchor="w", fill="x")
        self.note = tk.Label(self.frame, font=FB, bg=BG, fg=SUB, anchor="w",
                             justify="left")
        self.note.pack(anchor="w", fill="x", pady=(0, 6))
        self.note.bind("<Configure>", lambda e: self.note.config(
            wraplength=max(200, e.width - 8)))
        self.hold = tk.Frame(self.frame, bg=BG)
        self.box = tk.Text(self.hold, height=4, wrap="word", font=FB, bg=SURF,
                           fg=TEXT, relief="flat", padx=12, pady=8, cursor="arrow",
                           highlightthickness=1, highlightbackground=BORDER)
        bar = _SlimScrollbar(self.hold, command=self.box.yview)
        self.box.config(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.box.pack(side="left", fill="both", expand=True)
        col = tkfont.Font(root=parent, font=FL).measure("RECORDING   ")
        tag = self.box.tag_configure
        tag("head", font=FL, spacing1=10, spacing3=4)
        tag("row", tabs=(col,), lmargin2=col, spacing3=3)
        tag("label", font=FL, foreground=SUB)
        tag("quiet", foreground=SUB)
        tag("miss", font=FL, foreground=WARN)
        tag("said", font=FL, foreground=TEXT)
        tag("keys", lmargin1=col, spacing1=3, spacing3=12)
        tag("group", font=FL, foreground=SUB, spacing1=14, spacing3=2)
        self.box.bind("<Destroy>", lambda e: app._coverage_stop())

    def alive(self):
        try:
            return bool(self.frame.winfo_exists())
        except tk.TclError:
            return False

    def fill(self, found):
        app = self.app
        left = app.__dict__.get("_cov_left", 0)
        found = found or []
        missing = any(d["kind"] != "reworded" for d in found)
        self.head.config(text="SCRIPT COVERAGE  \u2014  " + app._coverage_headline(found),
                         fg=WARN if missing else SUB if left else SUCCESS)
        can_go = app._coverage_can_go()
        note = app._coverage_note(found)
        if found and not can_go:
            note += "  With the Assembly open, each has a button to its cut there."
        self.note.config(text=note)
        shown = (can_go, [(d["kind"], d["span"], d["cut"], d["at_s"],
                           d["tape"], d["why"]) for d in found])
        if shown == self.shown:
            return                      # nothing new: leave the scroll alone
        self.shown = shown
        if found:
            self.hold.pack(fill="both", expand=True)
        else:
            self.hold.pack_forget()
        box, top = self.box, self.box.yview()[0]
        box.config(state="normal")
        box.delete("1.0", "end")
        self.buttons = {}
        for d in found:
            if d["kind"] != "reworded":
                self._item(d, can_go)
        others = [d for d in found if d["kind"] == "reworded"]
        if others:
            box.insert("end", "READ IN OTHER WORDS\n", "group")
            for d in others:
                self._item(d, can_go)
        box.config(state="disabled")
        box.yview_moveto(top)

    def _row(self, label, *chunks):
        self.box.insert("end", label + "\t", ("row", "label"))
        for text, tag in chunks:
            if text:
                self.box.insert("end", text, ("row", tag))
        self.box.insert("end", "\n", "row")

    def _item(self, d, can_go):
        box = self.box
        where = []
        if d["order"] is not None:
            where.append("#{:03d}".format(d["order"]))
        if d["at_s"] is not None:
            where.append("at {} in the cut".format(_clock(d["at_s"])))
        if _WHY.get(d["why"]):
            where.append(_WHY[d["why"]])
        box.insert("end", "   ".join(where) + "\n", "head")
        line = lambda s: " ".join(s.split())
        self._row("SCRIPT", (line(d["before"]) + " ", "quiet"),
                  (line(d["text"]), "miss"), (" " + line(d["after"]), "quiet"))
        before, instead, after = d["cut"]
        if before or after:
            self._row("THE CUT", ("\u2026" + before + " " if before else "", "quiet"),
                      (instead or "\u25b8\u25c2", "said" if instead else "miss"),
                      (" " + after + "\u2026" if after else "", "quiet"))
        tape = d["tape"]
        if tape:
            self._row("RECORDING", (tape["text"], "said"),
                      ("   at " + secs_tc(tape["in"]).split(".")[0], "quiet"))
        elif d["kind"] != "reworded":
            self._row("RECORDING", ("no read of this line was found", "quiet"))
        box.insert("end", "\u200b", "keys")
        if playback.available():
            if d["listen"]:
                self._button((d["span"], "cut"), "Play the cut here",
                             lambda: self.app._coverage_play(
                                 (d["span"], "cut"), self.app._coverage_cut_audio(d)))
            if tape:
                self._button((d["span"], "tape"), "Play the line", lambda: self.app._coverage_play(
                    (d["span"], "tape"),
                    [(tape["path"], max(0.0, tape["in"] - TAPE_PAD_S),
                      tape["out"] + TAPE_PAD_S, 0.0)]))
        if can_go:
            self._button((d["span"], "go"), can_go, lambda: self.app._coverage_goto(d))
        box.insert("end", "\n", "keys")

    def _button(self, key, text, cmd):
        b = tk.Label(self.box, text=text, font=FB, bg=SURF3, fg=TEXT, padx=10, pady=3,
                     cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.rest = text
        self.buttons[key] = b
        self.box.window_create("end", window=b, padx=0)
        self.box.insert("end", "  ", "keys")
        if self.app.__dict__.get("_cov_playing") == key:
            b.config(text="Stop")

    def playing(self, key):
        for k, b in self.buttons.items():
            b.config(text="Stop" if k == key else b.rest)


class CoverageMixin(object):

    # ── The check ────────────────────────────────────────────────────────
    def _coverage(self):
        """A monolog's script against its cut: what is said nowhere in it, in
        place (monolog.place, settle).  None when there is nothing to check,
        or the check can't be made.  Places still to be listened to are not in
        it: _cov_left counts those."""
        self.__dict__["_cov_placed"] = None
        self.__dict__["_cov_left"] = 0
        rows = getattr(self, "results", None) or []
        if not getattr(self, "_monolog", False) or not rows:
            return None
        # What is ignored is Step 4's to say, as it stands now; the rows are
        # not marked with it here, or an un-ignored pull would stay ignored.
        cards = {id(e["res"]): bool(e["skip_var"].get())
                 for e in getattr(self, "_rv", None) or []}
        rows = [dict(r, _s4_ignored=cards.get(id(r), bool(r.get("_s4_ignored"))))
                for r in rows]
        saved = self.__dict__.setdefault("_cov_words", {})

        def _words(path):
            live = self._refine_words(path)
            if live:
                return live
            if path not in saved:
                saved[path] = (engines.cache_load(path)
                               or engines.pb_transcript_load(path)[0])
            return saved[path]
        blocks = list(self.vo_blocks)
        try:
            placed = monolog.place(blocks, rows, _words,
                                   monolog.audit(blocks, rows, _words))
        except Exception as exc:
            print("Coverage check failed: {}".format(exc), file=sys.stderr)
            return None
        tapes, paths = {}, sorted({r["source_audio"] for r in rows
                                   if r.get("source_audio")})

        def _tape(span):
            if span not in tapes:
                tapes[span] = monolog.on_tape(blocks, span, paths, _words)
            return tapes[span]
        self.__dict__["_cov_placed"] = (blocks, placed, _tape)
        self.__dict__["_cov_lay"] = self._coverage_layout()
        return self._coverage_sum()

    def _coverage_sum(self):
        """What the check comes to, with what has been listened to so far."""
        if self.__dict__.get("_cov_placed") is None:
            return None
        blocks, placed, tape = self.__dict__["_cov_placed"]
        heard = self.__dict__.setdefault("_cov_heard", {})
        out, jobs, seen = [], [], set()
        for d in placed:
            key = _heard_key(d)
            if key and key not in heard and self._coverage_can_listen(d):
                jobs.append((key, d["listen"]))
                continue
            left = [dict(d, listened=False)]
            if heard.get(key) is not None:
                left = monolog.settle(blocks, d, heard[key])
            for e in left:
                span = set(range(e["span"][0], e["span"][1] + 1))
                if span & seen:
                    continue
                seen |= span
                e["tape"] = tape(e["span"]) if e["kind"] != "reworded" else None
                e["at_s"] = self._coverage_time(e["spot"])
                out.append(e)
        self.__dict__["_cov_jobs"] = jobs
        self.__dict__["_cov_left"] = len({k for k, _p in jobs})
        self._coverage_listen()
        return out

    # ── Listening ────────────────────────────────────────────────────────
    @staticmethod
    def _coverage_can_listen(d):
        return engines.HAS_WHISPER and all(os.path.isfile(p[0]) for p in d["listen"])

    def _coverage_post(self, cb):
        """Worker: run cb on the main thread."""
        try:
            (getattr(self, "_ui", None) or (lambda c: self.after(0, c)))(cb)
        except (tk.TclError, RuntimeError, AttributeError):
            pass                        # the app has closed

    def _coverage_listen(self):
        """Main thread: start on what is still to be listened to."""
        if not self.__dict__.get("_cov_jobs"):
            return
        worker = self.__dict__.get("_cov_worker")
        if worker is not None and worker.is_alive():
            return                      # it takes the new jobs up itself
        if self._refine_running() or getattr(self, "_bg_reconcile_active", False):
            # The transcription has the machine, and its words are still
            # changing: after it.
            if not self.__dict__.get("_cov_wait"):
                def _again():
                    self.__dict__["_cov_wait"] = None
                    self._coverage_listen()
                try:
                    self.__dict__["_cov_wait"] = self.after(WAIT_MS, _again)
                except (tk.TclError, AttributeError):
                    pass
            return
        heard = self.__dict__.setdefault("_cov_heard", {})

        def _work():
            while True:
                job = next((j for j in list(self.__dict__.get("_cov_jobs") or ())
                            if j[0] not in heard), None)
                if job is None:
                    break
                try:
                    words = engines.transcribe_pieces(job[1], monolog.LISTEN_JOIN_S)
                except Exception as exc:
                    print("Coverage listen failed: {}".format(exc), file=sys.stderr)
                    words = None        # the transcript's word stands
                heard[job[0]] = words
                self._coverage_post(self._coverage_heard)
        worker = self.__dict__["_cov_worker"] = threading.Thread(
            target=_work, daemon=True, name="coverage-listen")
        worker.start()

    def _coverage_heard(self):
        """Main thread: another place has been listened to."""
        if self.__dict__.get("_cov_placed") is not None:
            self._coverage_tell(self._coverage_sum())

    # ── Where things are in the cut ──────────────────────────────────────
    def _coverage_layout(self):
        """{order: [(timeline start, length, source in)]} in seconds, as the
        export lays the cut out; {} when it can't be laid out yet."""
        try:
            edited, assets = self._collect_export_inputs()[:2]
            placed = engines.layout_timeline(
                edited, self.gap_var.get(), 48000, assets)[0]
            return {e["res"].get("order"): [tuple(v / 48000.0 for v in p)
                                            for p in e["pieces"]] for e in placed}
        except Exception:
            return {}

    def _coverage_time(self, spot):
        """Timeline seconds of {"order", "src"}, or None."""
        if not spot:
            return None
        for tl, du, si in self.__dict__.get("_cov_lay", {}).get(spot["order"]) or ():
            if si - 0.01 <= spot["src"] <= si + du + 0.01:
                return tl + min(max(0.0, spot["src"] - si), du)
        return None

    # ── What it says ─────────────────────────────────────────────────────
    def _coverage_headline(self, found):
        """One line for wherever the check is shown."""
        left = self.__dict__.get("_cov_left", 0)
        missing = [d for d in found or [] if d["kind"] != "reworded"]
        other = len(found or []) - len(missing)
        if missing:
            words = sum(d["span"][1] - d["span"][0] + 1 for d in missing)
            text = "{} line{} of the script ({} words) {} not in the cut".format(
                len(missing), "" if len(missing) == 1 else "s", words,
                "is" if len(missing) == 1 else "are")
        elif left:
            text = "nothing missing so far"
        else:
            text = "every line of the script is in the cut"
        if other:
            text += ", {} read in other words".format(other)
        if left:
            text += "   \u00b7   {} place{} still to listen to".format(
                left, "" if left == 1 else "s")
        return text

    def _coverage_note(self, found):
        if self.__dict__.get("_cov_left"):
            return ("The transcript can't say whether the cut has these lines, so the "
                    "cut is being listened to at each one." if not self._refine_running()
                    else "The cut is listened to where the transcript leaves it in "
                         "doubt, once the transcription has finished.")
        if any(not d.get("listened") for d in found or []):
            return ("Going by the transcript alone where the cut couldn't be listened "
                    "to: a line marked missing may turn out to be there.")
        return ("Every place the transcript left in doubt has been listened to, as the "
                "cut plays now.") if found else ""

    # Step 4 and the Assembly: checked again as the cut changes, so a line
    # that drops out is seen when it does, not at the mix.
    def _coverage_changed(self):
        """The cut or its transcript changed: check again once it settles."""
        if not getattr(self, "_monolog", False):
            return
        prev = self.__dict__.get("_cov_after")
        try:
            if prev is not None:
                self.after_cancel(prev)
            self.__dict__["_cov_after"] = self.after(COVERAGE_MS, self._coverage_refresh)
        except (tk.TclError, AttributeError):
            self.__dict__["_cov_after"] = None

    def _coverage_refresh(self):
        """Main thread: check now, and tell everywhere the check is shown."""
        self.__dict__["_cov_after"] = None
        return self._coverage_tell(self._coverage())

    def _coverage_tell(self, found):
        self.__dict__["_cov"] = found
        try:
            self._coverage_strip(found)
        except (tk.TclError, AttributeError):
            pass
        a = getattr(self, "_assembly", None)
        show = getattr(a, "show_coverage", None)
        if show is not None:
            show(found)
        views = self.__dict__["_cov_views"] = [
            v for v in self.__dict__.get("_cov_views") or () if v.alive()]
        for v in views:
            try:
                v.fill(found)
            except tk.TclError:
                pass
        return found

    def _coverage_strip(self, found):
        """A line under Step 4's title: the whole script is in, or what isn't."""
        strip = self.__dict__.get("_cov_strip")
        alive = strip is not None and strip[0].winfo_exists()
        if found is None or not self._s4_is_live():
            if alive:
                strip[0].destroy()
            return
        colour = (WARN if any(d["kind"] != "reworded" for d in found)
                  else BORDER if self.__dict__.get("_cov_left") else SUCCESS)
        if not alive:
            frame = tk.Frame(self.body, bg=SURF, highlightthickness=1,
                             highlightbackground=colour)
            label = tk.Label(frame, font=FB, bg=SURF, fg=TEXT, anchor="w",
                             justify="left", padx=10, pady=6)
            label.pack(side="left", fill="x", expand=True)
            show = tk.Label(frame, text="SHOW", font=FL, bg=SURF, fg=WARN,
                            cursor="hand2", padx=10)
            show.bind("<Button-1>", lambda e: self._coverage_show())
            under = self.body.pack_slaves()[1:2]         # below the title
            frame.pack(fill="x", pady=(0, 8),
                       **({"before": under[0]} if under else {}))
            strip = self.__dict__["_cov_strip"] = (frame, label, show)
        strip[0].config(highlightbackground=colour)
        strip[1].config(text="SCRIPT COVERAGE  \u2014  " + self._coverage_headline(found))
        if found:
            strip[2].pack(side="right")
        else:
            strip[2].pack_forget()

    def _coverage_show(self, parent=None):
        """The list in a window of its own."""
        win = self.__dict__.get("_cov_win")
        try:
            if win is not None and win[0].winfo_exists():
                win[0].lift()
                win[1].fill(self.__dict__.get("_cov"))
                return win[0]
        except tk.TclError:
            pass
        top = tk.Toplevel(parent if parent is not None else self)
        top.title("Script coverage")
        top.configure(bg=BG)
        top.geometry("980x620")
        view = CoverageList(self, top)
        view.frame.pack(fill="both", expand=True, padx=12, pady=12)
        self.__dict__["_cov_win"] = (top, view)
        self.__dict__.setdefault("_cov_views", []).append(view)
        if "_cov" in self.__dict__:
            view.fill(self.__dict__["_cov"])
        else:
            self._coverage_refresh()
        return top

    def _coverage_panel(self, parent):
        """Step 5: say whether every line of the script is in the cut, and
        show the ones that aren't, before anything is built."""
        found = self._coverage()
        if found is None:
            return None
        view = CoverageList(self, parent)
        # The list takes whatever of the page is left, and scrolls past that.
        view.frame.pack(fill="both", expand=True, pady=(0, 12))
        self.__dict__.setdefault("_cov_views", []).append(view)
        self._coverage_tell(found)
        return view.frame

    # ── Going there, and hearing it ──────────────────────────────────────
    def _coverage_can_go(self):
        """What going to a line is called from here, or None when neither the
        Assembly nor Step 4 is there to go to."""
        if getattr(self, "_assembly", None) is not None:
            return "Show in the Assembly"
        return "Go to its pull" if self._s4_is_live() else None

    def _coverage_goto(self, d):
        """To where the line belongs: the very cut, in the Assembly when it is
        open, else its pull's card."""
        spot = d.get("spot") or {"order": d["order"], "src": None}
        a = getattr(self, "_assembly", None)
        clip = a._clip(spot["order"]) if a is not None else None
        if clip is not None:
            t = a._timeline_time(spot["order"], spot["src"]) \
                if spot["src"] is not None else None
            a.select(spot["order"])
            a.seek(clip.start if t is None else t, center=True)
            try:
                a.win.lift()
            except tk.TclError:
                pass
            return
        want = d["order"] if d["order"] is not None else spot["order"]
        for e in getattr(self, "_rv", None) or []:
            if e["res"].get("order") == want:
                self._scroll_card_to_top(e["card"])
                return

    def _coverage_cut_audio(self, d):
        """The cut either side of a line, [(path, in, out, silence after)],
        with the silence the sequence has at its joins."""
        near = _near(d["listen"], d["split"], PLAY_S)
        out = []
        for k, (path, a, b, order) in enumerate(near):
            gap = 0.0
            if k + 1 < len(near):
                t0 = self._coverage_time({"order": order, "src": b})
                nxt = self._coverage_time({"order": near[k + 1][3], "src": near[k + 1][1]})
                # A piece starting where the last ends in the recording reads
                # as that same moment: no silence, either way.
                if t0 is not None and nxt is not None:
                    gap = min(5.0, max(0.0, nxt - t0))
            out.append((path, a, b, gap))
        return out

    def _coverage_play(self, key, pieces):
        """Play `pieces`, or stop if it is what is playing."""
        was = self.__dict__.get("_cov_playing")
        self._coverage_stop()
        if was == key:
            return
        a = getattr(self, "_assembly", None)
        if a is not None and getattr(a, "_playing", False):
            a.stop()
        self.__dict__["_cov_playing"] = key
        self._coverage_lit(key)

        def _read():
            import numpy as np
            try:
                pcm = []
                for path, t0, t1, gap in pieces:
                    pcm += [engines.extract_pcm_range(path, t0, t1 - t0, PLAY_SR),
                            np.zeros(int(gap * PLAY_SR), np.int16)]
                pcm = np.concatenate(pcm).astype(np.float32) / 32768.0
            except Exception as exc:
                print("Coverage playback failed: {}".format(exc), file=sys.stderr)
                pcm = None
            self._coverage_post(lambda: self._coverage_sound(key, pcm))
        threading.Thread(target=_read, daemon=True, name="coverage-play").start()

    def _coverage_sound(self, key, pcm):
        if self.__dict__.get("_cov_playing") != key:
            return                      # stopped, or on to another, meanwhile
        if pcm is None or not len(pcm):
            self._coverage_stop()
            return
        player = self.__dict__.get("_cov_player")
        if player is None:
            player = self.__dict__["_cov_player"] = playback.LivePlayer(samplerate=PLAY_SR)
        player.load(pcm)
        if not player.play(start_s=0.0, end_s=len(pcm) / float(PLAY_SR)):
            self._coverage_stop()
            return

        def _watch():
            if self.__dict__.get("_cov_playing") != key:
                return
            if player.is_playing():
                self.after(150, _watch)
            else:
                self._coverage_stop()
        self.after(150, _watch)

    def _coverage_stop(self):
        if self.__dict__.get("_cov_playing") is None:
            return
        self.__dict__["_cov_playing"] = None
        player = self.__dict__.get("_cov_player")
        if player is not None:
            player.stop()
        self._coverage_lit(None)

    def _coverage_lit(self, key):
        for v in self.__dict__.get("_cov_views") or ():
            try:
                v.playing(key)
            except tk.TclError:
                pass
