"""Assembly view -- the reconciled episode as one continuous track, and
the recording behind any pull of it.

One track, two ways of looking at it.  Enter shows the SURROUNDING
audio on it: every cut inside a pull opened up to show the tape
it takes out, dimmed, and a handle of the recording either side of each
pull (_open_up).  What plays is still the finished cut, jumping the
dimmed audio, unless Skip edits (Shift+S) is off.  Every edit works the
same opened up; an edge drags into the dimmed audio, and double-clicking
a cut's brings it back.  The ruler and timecode read the finished cut's
time either way (_to_cut / _to_open).

Ctrl+F searches the script (find_text): a field over the text, every hit
tinted, Enter to walk them with the insertion point.

Ctrl+Shift+F shows the pull at the insertion point against its whole
recording -- the waveform editor (match_review.MatchReviewDialog), built
into this window -- for hunting a line far from where it was pulled, or
in another recording.  Edits there save as they are made, through the
same accept and undo, and the keys are the same: Space plays, B splits,
C takes half a second out, M / X / N drop marks, , and . nudge, arrows
step pulls, Ctrl+Z is Step 4's undo.

Step 4 reviews one pull at a time.  This is the other way of looking at the
same data: every placed pull laid end to end, exactly where build_aaf will
put it (engines.layout_timeline is the one source of placement for both),
played back as a single reference track, its text beside the controls
above it.  Every divider drags (narrow the text, size each control
panel), and the layout is kept in the app's prefs.  Ctrl+= goes back to
Step 4 and comes here again, like Pro Tools' Edit / Mix toggle; Ctrl+S
saves the session.

The track is the same "single reference" Step 4 already plays -- an
interview pull sounds from its transcription mix, a VO pull from its take --
so it is a listening and timing view, not a mix.  The AAF still breaks the
cut out by source.

The mouse works like Pro Tools' Smart Tool: on a pull, the top half is
the selector (click places the insertion point, drag highlights a span) and
the bottom half the grabber (click selects the region, drag moves it,
double-click opens the waveform editor); the edges trim.  Every action is
also a button with its key in the panels beside the text, which are the
window's key.

The track is also the editor.  Every edit is the same edit Step 4 makes, committed through the card's own
accept (segments, and seg_gaps -- the silence at their joins) or the
result's gap_after_s, so Step 4's undo, its saved state and the AAF all
see it.  Each of a pull's segments is a region, and its own clip in the
AAF:

  * B splits the region under the insertion point in two there (or at
    both ends of a highlighted span): the same audio, two regions;
  * drag a pull's edge, or either side of a cut or split inside it, to
    trim -- shuffle-style, so everything after it moves up or back.  An edge
    snaps to where speech starts and stops, and to the playhead, as in the
    waveform editor (the ticks on the track); Ctrl places it freely.  An
    edge is taken up to EDGE_PX inside its region, and the pointer says
    which side of a boundary that is.  A fade, or a crossfade, rides with
    its edge at the length it was (_riding_fades);
  * hold Shift and nothing after the edit moves.  Shift-drag a boundary
    where two regions butt -- either side of it -- or the silence between
    two, to roll it: the out before and the in after move together by the
    same amount, so the boundary slides and the audio either side stays
    where it is.  Shift-drag an edge with silence beside it to trim that
    edge alone, the silence taking up the difference (it goes as far as the
    silence does); Alt-drag does that at any edge;
  * drag a region, or the gap in front of it, to change that gap -- the
    gap after the pull before it, or inside a pull, the silence at that
    join;
  * , and . nudge the selected region (or pull) earlier or later the same
    way, by the nudge value chosen in the Edit panel; / nudges it later by
    the default gap, for pacing;
  * highlight part of a pull and press Delete to take it out (a whole
    pull, selected with the grabber: it is IGNOREd);
  * double-click a pull with the grabber (or Enter) to see it in the
    source view, for hunting the right edit in audio outside the pull;
    double-click with the selector takes the whole region.

It is also where the cut gets spotted.  M drops a music inflection (a moment
the music should answer), X an SFX spot and N a note, at the playhead -- while
it plays, too.  Music and SFX share a lane on the ruler, notes have their own.
Each mark lives on the pull it lands on (engines.place_markers), so it rides
with that audio through any retiming, and the AAF carries them as the MUSIC,
SFX and NOTES marker tracks beside PARTS.  Drag a flag to move it, double-click
to name it; Delete, Ctrl+click or its right-click menu removes it.  An SFX spot
or a note opens for naming as it lands.  Music in and out marks from earlier
sessions still show and still export.  The waveform editor shows the
same marks on its pull and edits them the same way, with the same keys.

The text beside the controls is the cut as words, and nothing else: the
script's own wording where it was said.  Only a difference gets a mark: script
wording that wasn't said is struck through, and words said that aren't in the
script are tinted.  It edits like the track.  Highlight words and they are the
selection, on the track too, for Delete, B, the spotting keys or the right-click
menu, across as many pulls as you like (one undo step).  A highlight doesn't
hold playback in: the two are separate.  Words from the tiny first pass read
faded while the chosen model works through them (refine.py), and differences
are only noted once a better model has heard them.

While the cut plays, the text lights each word as it is said.

Audio is pulled per pull, with a few seconds of handle either side, from a
small thread pool, nearest-the-view first, and composed on demand by
_AssemblyAudio as the player asks for it.  Nothing is rendered to disk.
"""
import bisect
import concurrent.futures
import difflib
import math
import os
import re
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox

import numpy as np

import engines
import keys
import match_review
import monolog
import playback
from config import FADE_MAX
from config import (BG, SURF, SURF2, SURF3, BORDER, ACCENT, TEXT, SUB,
                    WARN, ERR, FB, FBT, HOST_NAME)
from gui_components import _FlatProgressBar
from utils import secs_tc

PLAY_SR     = 32000   # playback / display rate -- the whole cut is held in
                      # memory as int16 at this rate (~4 MB a minute)
LAYOUT_SR   = 48000   # sample grid layout_timeline places on, as the AAF
HANDLE_S    = 3.0     # extra source audio loaded either side of each pull,
                      # so a trim can open a pull up without a reload
ENV_HZ      = 400     # waveform envelope resolution (bins per second)
MAX_PPS     = PLAY_SR * 4.0   # closest zoom: 4 px to a sample of that audio
RULER_STEPS = (0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1,
               2, 5, 10, 15, 30, 60, 120, 300, 600)   # seconds between ticks
MIN_CUT_S   = 0.001   # shortest span Delete will take out
LEAD_S      = 0.5     # silence ahead of 0:00 so playback can start at the top
LOAD_WORKERS = 3
MIN_SEG_S   = 0.04    # shortest segment a trim or cut may leave
DRAG_PX     = 4       # movement before a press on a pull becomes a drag
CUT_OUT_S   = 0.5     # C takes this much out from the insertion point
ALT_MASK    = keys.ALT_MASK  # Alt (Mac: Option)
MOD_MASK    = keys.MOD_MASK  # Ctrl (Mac: Command)
CUT_SHOW_S  = 1.0     # tape taken out at a joint before it gets a badge
WORD_HOLD_S = 0.3     # a script word stays lit this far into the pause after it
SCRIPT_PT     = 12    # the script's text size to start with, in points ...
SCRIPT_PT_MIN, SCRIPT_PT_MAX = 8, 36       # ... and how far it goes
SCRIPT_MARGIN = 0.2   # each margin to start with, as a share of the pane
VIEW_MARK_X = 8       # the bracket by the lines on the track, in from the text's edge
SCRIPT_MIN_PX = 240   # the margins never squeeze the text narrower than this
SCRIPT_HOLD_S = 4.0   # the script stops following this long after you scroll it
SCRIPT_BAND = (0.12, 0.7)   # the lit word may sit anywhere in this band of
SCRIPT_AT   = 0.3           # the pane; outside it, it is scrolled back to here
SCRIPT_ROW_PX = 2           # holding its row: the lit word's line is this near it
SEL_PAD     = 0.15    # a highlight's edge sits at most this far outside its word
                      # (halfway to the next word, if that is nearer)
TX_PARA_CHARS = 600   # a pull with no script starts a new paragraph after this much,
TX_PARA_PAUSE_S = 1.0 # at the next sentence end, or a pause this long without one
MAX_WORD_S  = 3.0     # how far ahead of a piece a word it keeps could start
NUDGES      = (0.01, 0.1, 0.5, 1.0)   # seconds
LAYOUT_V    = 3       # the controls became a palette: no panel dividers kept
# The palette's sections open to start with (the rest folded to their titles);
# after that, each stays as it was left (prefs "assembly_palette").
_PALETTE_OPEN = ("EDIT",)
PALETTE_MOST = 0.3    # the strip's share of the window at most; past it, it scrolls
PALETTE_NAME_CH = 18  # the column for a section's name at the left of its row
EXCISED_MAX_S = 30.0
CUT_EDGE_PX = 14
EDGE_PX     = 12      # this far inside a region, a press takes its edge ...
EDGE_SHARE  = 0.3     # ... but no more than this much of a narrow region
HEAL_CONTINUOUS_S = 0.02   # a pull boundary this close in the recording is one stretch
HEAL_PX     = 12
VZOOM_PER_PX = 1.01   # a pixel's drag up or down zooms this much      # H takes a join no further than this from the insertion point
TICK_PX     = 6       # a click this near a speech start / stop tick lands on it      # this near a cut's side, the boundary, not the cut
NORM_LEVEL  = 0.5     # Normalize: each pull's speech peaks brought to this
NORM_MAX_GAIN = 40.0  # ... by at most this much (+32 dB), so hiss stays hiss
NORM_MIN_GAIN = 0.25  # tape cut out of a pull shows, dimmed, up to this long

_SMALL      = (FB[0], 9)
_MONO       = ("Consolas", 10)
_TC_FONT    = ("Consolas", 15, "bold")

_C_VO       = "#9d8cf0"   # VO waveform
_C_HOST     = "#8a8a8a"   # host waveform
# Interview tokens, in alphabetical order of token -- clear of the amber
# review flag, the orange accent and the music / SFX marker colours.
_TOKEN_COLOURS = ("#20a080", "#4fc3f7", "#8bc34a", "#e57373", "#ba68c8",
                  "#4db6ac", "#dce775", "#90a4ae", "#a1887f", "#7986cb")
_C_FLAG     = WARN        # a pull Step 4 still flags for review
_C_PLAYHEAD = ERR
_C_PREROLL  = "#8a3232"   # where play will start, the pre-roll ahead: a faint red
_C_PART     = ACCENT
_C_CLIP_BG  = SURF
_C_MUSIC    = match_review.MARK_MUSIC   # the waveform editor draws marks
_C_SFX      = match_review.MARK_SFX     # in the same colours
_C_NOTE     = match_review.MARK_NOTE
_C_STRUCK   = "#8a8a8a"   # script wording that wasn't said
_C_SAID     = "#e8c98a"   # words said that aren't in the script
_C_TXSEL    = "#35597a"   # highlighted words
_C_FIND     = "#6b5a1e"   # every place the script search found
_C_FIND_CUR = "#d9a520"   # the one it is on
FIND_MAX    = 2000        # matches shown; past this, type more
_C_SNAP_TICK = "#556070"  # where an edge will snap, as in the waveform editor
_C_SNAPPED  = "#ffaa00"   # an edge that has snapped
_C_FADE     = "#c9ced6"   # a fade's line on the track; its own, brighter
FADE_HANDLE_PX = 7        # the square at a region's top corner
FADE_ZONE_PX   = 12       # how far down from the top it can be taken
_C_GHOST_BG = "#17191c"   # excised audio and handles on show
_C_GHOST_WORD = "#5d6168"  # their words
SNAP_TICKS_PPS = 10       # no ticks zoomed out past this: they cluster too closely



# Monitoring choices, kept for the run like the playback speed.
_MONITOR = {"follow": False, "preroll_on": True, "preroll_s": 2.0,
            "return_on": True, "script": True, "nudge_s": 0.1,
            "skip_cuts": True, "normalize": True, "snap": True,
            "script_only": False, "script_row": False}
_PREROLLS = (0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 8.0, 10.0)


class _Flow(tk.Frame):
    """Widgets laid out left to right, wrapping at the frame's width -- so
    a control panel can be made as narrow or as wide as you like.  Only a
    change of width re-flows it.  The width is the parent's less `pad`: a
    panel squeezed shut unmaps the flow, which then hears nothing."""

    def __init__(self, parent, pad=0, **kw):
        tk.Frame.__init__(self, parent, **kw)
        self._items = []                 # (widget, wraps to the width)
        self._width = 0
        self._pad = pad
        parent.bind("<Configure>", self._on_configure, add="+")

    def add(self, widget, fill=False):
        self._items.append((widget, fill))
        if self._width:
            self._reflow()
        return widget

    def remove(self, widget):
        self._items = [it for it in self._items if it[0] is not widget]

    def _on_configure(self, e):
        width = e.width - self._pad
        if width != self._width:
            self._width = width
            self._reflow()

    def _reflow(self):
        x = y = row_h = 0
        width = max(1, self._width)
        for w, fill in self._items:
            if fill:
                w.config(wraplength=max(60, width - 4))
            rw, rh = w.winfo_reqwidth(), w.winfo_reqheight()
            if x and x + rw > width:
                x, y, row_h = 0, y + row_h + 4, 0
            w.place(x=x, y=y)
            x += rw + 4
            row_h = max(row_h, rh)
        self.config(height=max(1, y + row_h))


class _KeyButton(object):
    """One entry of the command bar: what it does, and its key -- a button
    and the window's key at once.  A toggle shows its state."""

    def __init__(self, parent, text, key, command, toggle=False):
        self.toggle = toggle
        self.on = False
        key = keys.kbd(key)
        self.frame = tk.Frame(parent, bg=BORDER, padx=1, pady=1, cursor="hand2")
        self.lbl = tk.Label(self.frame, text=text, font=(FB[0], 10), bg=SURF3,
                            fg=TEXT, padx=7, pady=2)
        self.lbl.pack(side="left")
        parts = [self.lbl]
        if key:
            self.key = tk.Label(self.frame, text=key, font=("Consolas", 10, "bold"),
                                bg=SURF2, fg=ACCENT, padx=5, pady=2)
            self.key.pack(side="left")
            parts.append(self.key)
        for w in parts:
            w.bind("<Button-1>", lambda e: command())
            w.bind("<Enter>", lambda e: self.lbl.config(bg=BORDER))
            w.bind("<Leave>", lambda e: self._paint())

    def _paint(self):
        self.lbl.config(bg=ACCENT if self.on else SURF3,
                        fg=TEXT)

    def set_on(self, on):
        self.on = bool(on)
        self._paint()

    def set_text(self, text):
        self.lbl.config(text=text)

    def pack(self, **kw):
        self.frame.pack(**kw)
        return self


def _norm_gain(pcm):
    """The gain that brings a pull's speech to NORM_LEVEL: its loud peaks,
    not its one loudest transient (the 99.5th percentile of 2.5 ms
    peaks), within NORM_MIN_GAIN..NORM_MAX_GAIN.  1 for silence."""
    if pcm is None or not len(pcm):
        return 1.0
    blk = PLAY_SR // ENV_HZ
    n = len(pcm) // blk
    if not n:
        return 1.0
    env = np.abs(pcm[:n * blk].reshape(n, blk).astype(np.int32)).max(axis=1)
    p = float(np.percentile(env, 99.5)) / 32768.0
    if p < 1e-4:
        return 1.0
    return float(min(max(NORM_LEVEL / p, NORM_MIN_GAIN), NORM_MAX_GAIN))


_MONITOR_TYPES = {"follow": bool, "preroll_on": bool, "preroll_s": float,
                  "return_on": bool, "script": bool, "nudge_s": float,
                  "skip_cuts": bool, "normalize": bool, "snap": bool,
                  "script_only": bool, "script_row": bool}
VIEWS_KEPT = 40       # episodes whose Assembly place the prefs remember


def _load_monitor(prefs):
    """The listening settings as they were last left (prefs
    "assembly_monitor"): each one that is there and makes sense, and the
    playback speed."""
    saved = (prefs or {}).get("assembly_monitor")
    if not isinstance(saved, dict):
        return
    for k, kind in _MONITOR_TYPES.items():
        v = saved.get(k)
        if isinstance(v, bool) if kind is bool else isinstance(v, (int, float)) \
                and not isinstance(v, bool):
            _MONITOR[k] = kind(v)
    if _MONITOR["preroll_s"] not in _PREROLLS:
        _MONITOR["preroll_s"] = min(_PREROLLS, key=lambda x: abs(x - _MONITOR["preroll_s"]))
    if _MONITOR["nudge_s"] not in NUDGES:
        _MONITOR["nudge_s"] = 0.1
    rate = saved.get("rate")
    if rate in match_review._PLAY_RATES:
        match_review._LAST_PLAY_RATE = float(rate)


def _keep_monitor(prefs, rate):
    if isinstance(prefs, dict):
        prefs["assembly_monitor"] = dict(_MONITOR, rate=rate)


def _dim(col, k=0.35):
    """A colour faded k of the way from the ground to itself."""
    try:
        c = [int(col[i:i + 2], 16) for i in (1, 3, 5)]
        g = [int(_C_GHOST_BG[i:i + 2], 16) for i in (1, 3, 5)]
    except (ValueError, TypeError, IndexError):
        return col
    return "#{:02x}{:02x}{:02x}".format(
        *(int(round(b + (a - b) * k)) for a, b in zip(c, g)))


def _fmt_dur(s):
    """A length in whole seconds: 12s under a minute, 1:12 from there;
    under half a second, <1s."""
    n = int(round(max(0.0, s)))
    if n == 0:
        return "<1s"
    return "{}s".format(n) if n < 60 else "{}:{:02d}".format(*divmod(n, 60))


def _fmt_tc(t, places=1):
    """Timeline position as M:SS.s (H:MM:SS.s past the hour), to `places`
    decimals of a second."""
    t = max(0.0, t)
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    sec = "{:0{w}.{p}f}".format(s, w=places + 3 if places else 2, p=places)
    if h:
        return "{:d}:{:02d}:{}".format(int(h), int(m), sec)
    return "{:d}:{}".format(int(m), sec)


class _Clip(object):
    """One placed pull, in timeline seconds."""

    def __init__(self, entry, res, sr, kind, flagged, play_path):
        self.order     = res["order"]
        self.res       = res
        self.kind      = kind          # "vo" | "int" | "host"
        self.flagged   = flagged
        self.play_path = play_path
        self.start     = entry["start"] / float(sr)
        self.end       = entry["end"] / float(sr)
        self.gap       = entry["gap"] / float(sr)
        # (timeline start, duration, source in) per segment
        self.pieces    = [(st / float(sr), du / float(sr), si / float(sr))
                          for st, du, si in entry["pieces"]]
        # The exact source ranges behind the pieces -- what an edit
        # rewrites (the pieces are rounded to the layout's sample grid).
        self.segments  = [(float(a), float(b)) for a, b in entry["segments"]]
        # Seconds of silence at each join between them (engines.kept_segments).
        gaps = [float(g) for g in entry.get("seg_gaps") or ()]
        self.seg_gaps  = gaps if len(gaps) == len(self.segments) - 1 else \
            [0.0] * max(0, len(self.segments) - 1)
        # (fade in, fade out) per piece, seconds: what the AAF gives each
        # edge (engines.layout_timeline).
        fades = [(fi / float(sr), fo / float(sr))
                 for fi, fo in entry.get("fades") or ()]
        self.fades     = fades if len(fades) == len(self.pieces) else \
            [(0.0, 0.0)] * len(self.pieces)
        if self.pieces:
            self.src_lo = min(si for _, _, si in self.pieces)
            self.src_hi = max(si + du for _, du, si in self.pieces)
        else:
            self.src_lo = self.src_hi = 0.0
        # With the excised audio shown (_open_up): the tape the pull's cuts
        # take out, and a handle either side of it, dimmed on the track --
        # (timeline start, duration, source in, "cut" | "handle", k), k the
        # region a cut comes before.  Not in the cut, so not in the AAF.
        self.ghosts    = [(st / float(sr), du / float(sr), si / float(sr), kind, k)
                          for st, du, si, kind, k in entry.get("ghosts") or ()]
        self.vis_lo    = min([self.start] + [g[0] for g in self.ghosts])
        self.vis_hi    = max([self.end] + [g[0] + g[1] for g in self.ghosts])
        self.need_lo   = min([self.src_lo] + [g[2] for g in self.ghosts])
        self.need_hi   = max([self.src_hi] + [g[2] + g[1] for g in self.ghosts])
        self.words = None              # [(tl_start, tl_end, text)] once loaded
        self.load_error = None
        self.tint = _C_VO                # the token's colour (see _layout)

    @property
    def label(self):
        lbl = "#{:03d}  {}".format(self.order, self.res.get("token", "?"))
        n = len(self.res.get("takes_data") or [])
        if self.res.get("monolog") and n > 1:
            lbl += "  ·  reading {}/{}".format(
                (self.res.get("best_take_index") or 0) + 1, n)
        return lbl

    def colour(self):
        return self.tint

    def src_at(self, t):
        """Source time under timeline time t, or None in no segment."""
        k = self.piece_at(t)
        return None if k is None else self.pieces[k][2] + (t - self.pieces[k][0])

    def piece_at(self, t):
        """Index of the region (segment) under timeline time t, or None."""
        for k, (tl, du, _si) in enumerate(self.pieces):
            if tl <= t < tl + du:
                return k
        return None

    def ghost_at(self, t):
        """The excised audio or handle under timeline time t, or None."""
        return next((g for g in self.ghosts if g[0] <= t < g[0] + g[1]), None)


def _open_up(placed, part_starts, sr, handle_s=HANDLE_S, max_cut_s=EXCISED_MAX_S):
    """layout_timeline's placement with the excised audio shown: every cut
    inside a pull opened up to show the tape it takes out (up to max_cut_s
    of it), and a handle of the recording either side of each pull.  A
    longer jump, or one back in the recording (a retake, a double start),
    shows a handle of its own either side instead: what runs on after the
    out, and what leads into the in.  The finished cut
    keeps its order and its silences; only room is made.

    Returns (placed, part_starts, shifts).  Each entry gets "ghosts":
    [(start, dur, source in, "cut" | "handle", k)] in samples, k the region
    a cut comes before.  shifts: [(cut time, seconds of room, inclusive)]
    in seconds, where room was made, in order -- what _to_open / _to_cut
    turn finished-cut time and timeline time into each other with."""
    H = int(round(handle_s * sr))
    cap = max_cut_s * sr
    shift, shifts, out, moved = 0, [], [], {}
    for e in placed:
        pieces = e.get("pieces") or []
        start0 = e["start"]
        if not pieces:
            moved[start0] = start0 + shift
            out.append(dict(e, start=start0 + shift, end=e["end"] + shift,
                            ghosts=[]))
            continue
        ghosts, new = [], []
        h0 = min(H, int(pieces[0][2]))
        moved[start0] = start0 + shift          # where the pull's room begins
        if h0 > 0:
            ghosts.append((pieces[0][0] + shift, h0, pieces[0][2] - h0,
                           "handle", 0))
            shift += h0
            shifts.append((pieces[0][0] / float(sr), h0 / float(sr), True))
        for k, (st, du, si) in enumerate(pieces):
            if k:
                pst, pdu, psi = pieces[k - 1]
                ex = si - (psi + pdu)
                if 0 < ex <= cap:
                    ghosts.append((pst + pdu + shift, ex, psi + pdu, "cut", k))
                    shifts.append(((pst + pdu) / float(sr), ex / float(sr), False))
                    shift += ex
                elif ex != 0:
                    # Not one stretch of tape: the out's run-on, then the
                    # in's lead-in, each a handle long.
                    hi = min(H, int(si))
                    ghosts.append((pst + pdu + shift, H, psi + pdu, "handle", k))
                    if hi > 0:
                        ghosts.append((pst + pdu + shift + H, hi, si - hi,
                                       "handle", k))
                    shifts.append(((pst + pdu) / float(sr), (H + hi) / float(sr),
                                   False))
                    shift += H + hi
            new.append((st + shift, du, si))
        end = e["end"] + shift
        lst, ldu, lsi = pieces[-1]
        ghosts.append((end, H, lsi + ldu, "handle", len(pieces)))
        shifts.append((e["end"] / float(sr), H / float(sr), False))
        shift += H
        out.append(dict(e, start=new[0][0], end=end, pieces=new, ghosts=ghosts))
    parts = {pi: moved.get(sa, sa) for pi, sa in part_starts.items()}
    return out, parts, shifts


def _to_open(t, shifts):
    """Finished-cut time t on the opened-up timeline (see _open_up)."""
    add = 0.0
    for p, room, inclusive in shifts:
        if p < t or (inclusive and p <= t):
            add += room
        else:
            break
    return t + add


def _to_cut(d, shifts):
    """Timeline time d, opened up, as finished-cut time: in excised audio or
    a handle, the moment the cut moves on from it."""
    add = 0.0
    for p, room, _inc in shifts:
        at = p + add                     # where the room starts, opened up
        if d < at:
            break
        if d < at + room:
            return p
        add += room
    return d - add


def _kept_spans(ghosts, lo, hi):
    """[lo, hi] less the ghosts' spans: what plays when only the finished
    cut is heard."""
    out, cur = [], lo
    for a, du in sorted((g[0], g[1]) for g in ghosts):
        if a > cur:
            out.append((cur, a))
        cur = max(cur, a + du)
    if cur < hi:
        out.append((cur, hi))
    return out


def _tidy(segments, gaps=None):
    """Drop the slivers an edit has left, keeping the regions in timeline
    order.  `gaps` is the silence at each join; a sliver's passes to the
    region after it.  Regions that butt stay apart -- a split is two
    regions of continuous audio.  Returns (segments, gaps)."""
    gaps = list(gaps or ())
    out, out_g, carry = [], [], 0.0
    for k, (a, b) in enumerate(segments):
        if 0 < k <= len(gaps):
            carry += gaps[k - 1]
        if b - a < MIN_SEG_S:
            continue
        if out:
            out_g.append(carry)
        out.append((a, b))
        carry = 0.0
    return out, out_g


def _segments_without(clip, a, b):
    """The clip's segments, and the silence at their joins, with timeline
    span [a, b] taken out -- audio and silence alike, shuffle-style."""
    segs, before, pend = [], [], 0.0
    for k, ((s, e), (tl, du, _si)) in enumerate(zip(clip.segments, clip.pieces)):
        if k:
            g = clip.seg_gaps[k - 1]
            pend += max(0.0, g - max(0.0, min(b, tl) - max(a, tl - g)))
        ra, rb = max(a, tl), min(b, tl + du)
        for seg in ([(s, e)] if rb <= ra else
                    [(s, s + (ra - tl)), (s + (rb - tl), e)]):
            segs.append(seg)
            before.append(pend)
            pend = 0.0
    return _tidy(segs, before[1:])


def _silence_edges(pcm, t0):
    """Where speech starts and stops in a pull's loaded audio, in source time:
    the waveform editor's own snap points, on audio levelled as its is."""
    if not len(pcm):
        return []
    samples = pcm.astype(np.float32) / 32768.0
    peak = float(np.abs(samples).max())
    if peak > 1e-6:
        samples = samples / peak * 0.85
    return match_review.MatchReviewDialog._compute_silence_boundaries_arrays(
        samples, PLAY_SR, t0)[2]


_SENT_END_RE = re.compile(r"[.!?][\"'”’)\]]*$")
_WORD_INDEX = {}


def _indexed(words):
    """(words in time order, their start times), worked out once per list --
    a pull looks its words up by time, many times a second while they stream."""
    memo = _WORD_INDEX.get(id(words))
    if memo is not None and memo[0] is words:
        return memo[1], memo[2]
    if len(_WORD_INDEX) > 64:
        _WORD_INDEX.clear()
    ordered = sorted((w for w in words or ()
                      if isinstance(w, dict) and "start" in w
                      and not w.get("break") and not w.get("_deleted")),
                     key=lambda w: float(w["start"]))
    starts = [float(w["start"]) for w in ordered]
    _WORD_INDEX[id(words)] = (words, ordered, starts)
    return ordered, starts


def _word_point(s0, s1):
    """Where a word counts as being, for in or out of the cut: two thirds of
    the way through.  Whisper's starts run early, so the first word of a pull
    often "starts" ahead of the edit that has all of it."""
    return s0 + (s1 - s0) * 2.0 / 3.0


def _word_units(w):
    """A transcript word as it reads: [(start, end, text, glued, model)], the
    word and any figures riding on it (engines.transcribe_clip).  Glued: no
    space in front of it, where Whisper wrote it so."""
    s0 = float(w["start"])
    has_text = "text" in w
    raw = str(w.get("text", w.get("word", "")))
    src = w.get("_src")
    out = []
    if raw.strip():
        out.append((s0, float(w.get("end", s0)), raw.strip(),
                    has_text and not raw[:1].isspace(), src))
    for x in w.get("extras") or ():
        t = str(x.get("text", ""))
        if t.strip():
            xs = float(x.get("start", s0))
            out.append((xs, float(x.get("end", xs)), t.strip(),
                        not t[:1].isspace(), src))
    return out


class _Tok(object):
    """One word of a pull's line in the text.  cs..ce: where it sits in the
    line.  t0..t1: when it plays, if it is in the cut (kept); s0..s1: where it
    is in the source, for the transcript's words.  k: its region."""
    __slots__ = ("cs", "ce", "t0", "t1", "s0", "s1", "kept", "k")

    def __init__(self, cs, ce, t0, t1, s0, s1, kept, k):
        self.cs, self.ce, self.t0, self.t1 = cs, ce, t0, t1
        self.s0, self.s1, self.kept, self.k = s0, s1, kept, k


class _Line(object):
    """One pull's words in the text: the line, its words, and the runs of it
    that take a style (the whole pane is one insert per pull, no tag a word)."""

    def __init__(self, body, tokens, chunks=None):
        self.body = body
        self.tokens = tokens
        self.chunks = chunks if chunks is not None else [(body, None)]
        self.starts = [t.cs for t in tokens]
        self.kept = [t for t in tokens if t.kept]
        self.kept_t0 = [t.t0 for t in self.kept]


_WORD_RE = re.compile(r"\S+")


def _norm_word(w):
    return re.sub(r"[^0-9a-z]", "", w.lower())


def _kept_units(c, words):
    """The transcript words the pull's segments keep (_word_point), in the
    order they play: [(t0, t1, s0, s1, text, glued, model, region)].  Looked up
    by time: a whole file's words, many pulls."""
    ordered, starts = _indexed(words)
    out = []
    for k, (tl, du, si) in enumerate(c.pieces):
        i = bisect.bisect_left(starts, si - MAX_WORD_S)
        while i < len(ordered) and starts[i] < si + du:
            for s0, s1, text, glued, src in _word_units(ordered[i]):
                if si <= _word_point(s0, s1) < si + du:
                    t0 = max(tl, tl + s0 - si)
                    out.append((t0, max(t0, min(tl + du, tl + s1 - si)), s0, s1,
                                text, glued, src, k))
            i += 1
    out.sort(key=lambda u: u[0])
    return out


class _LineMaker(object):
    """Builds a _Line a piece at a time."""

    def __init__(self):
        self.chunks, self.tokens, self.pos = [], [], 0
        self.last = ""

    def text(self, text, style=None):
        if not text:
            return
        if self.chunks and self.chunks[-1][1] == style:
            self.chunks[-1][0] += text
        else:
            self.chunks.append([text, style])
        self.pos += len(text)
        self.last = text[-1]

    def gap(self, text, style=None):
        """What lies between two words.  A space adds nothing to a space."""
        if "\n" not in text and not text.strip() and (not self.pos or self.last.isspace()):
            return
        self.text(text, style)

    def said(self, text, unit, style=None):
        """A word in the cut, timed from a transcript word."""
        self.tokens.append(_Tok(self.pos, self.pos + len(text), unit[0], unit[1],
                                unit[2], unit[3], True, unit[7]))
        self.text(text, style)

    def struck(self, text, style="txstruck"):
        """Script wording that wasn't said: in the line, not in the cut."""
        self.tokens.append(_Tok(self.pos, self.pos + len(text), None, None, None,
                                None, False, None))
        self.text(text, style)

    def line(self):
        return _Line("".join(x[0] for x in self.chunks), self.tokens,
                     [tuple(x) for x in self.chunks])


def _plain_line(units, fade=False):
    """A pull with no script to compare: what was said, in paragraphs."""
    m, para, prev = _LineMaker(), 0, None
    for u in units:
        if prev is not None and not u[5]:
            if para >= TX_PARA_CHARS and (
                    u[2] - prev[3] >= TX_PARA_PAUSE_S or _SENT_END_RE.search(prev[4])):
                m.text("\n")
                para = 0
            else:
                m.text(" ")
        m.said(u[4], u, "txdraft" if fade and u[6] == engines.DRAFT_MODEL else None)
        para += len(u[4]) + 1
        prev = u
    return m.line()


def _script_words(script):
    """[(char start, char end, match form)] for the script's words; a dash on
    its own is not one."""
    out = []
    for w in _WORD_RE.finditer(script or ""):
        n = _norm_word(w.group())
        if n:
            out.append((w.start(), w.end(), n))
    return out


def _script_ops(script, said):
    """How a pull's script lines up with what its cut says (`said`: the match
    forms of its words): difflib's opcodes, with what is the same word left
    out of the differences.  "hyper-violent" / "hyper violent" is one word to
    the eye, and "Hardin" / "Harden" is Whisper's spelling of a name, not a
    change.  Only a name gets that much slack: "killings" / "killing" and
    "rode" / "ride" are differences worth noting."""
    found = _script_words(script)
    words = [w[2] for w in found]
    said = list(said)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, words, said, autojunk=False).get_opcodes():
        if tag != "replace":
            out.append((tag, i1, i2, j1, j2))
        elif "".join(words[i1:i2]) == "".join(said[j1:j2]):
            out.append(("equal", i1, i2, j1, j2))
        elif i2 - i1 == j2 - j1:
            for d in range(i2 - i1):
                a, b = words[i1 + d], said[j1 + d]
                same = (script[found[i1 + d][0]].isupper() and len(a) >= 4
                        and monolog._key(a) == monolog._key(b))
                out.append(("equal" if same else "replace",
                            i1 + d, i1 + d + 1, j1 + d, j1 + d + 1))
        else:
            out.append((tag, i1, i2, j1, j2))
    return out


def _text_line(script, units, ops, fade=False, script_only=False):
    """The pull as it reads in the text: the script's words where they were
    said, timed from the transcript, so it reads as written.  Script wording
    that wasn't said is struck through; words said that aren't in the script
    are tinted.  In what only the draft has heard (fade), a difference is
    likely the draft's own mishearing, so what it heard just reads faded.

    script_only: the script as written and nothing else -- what was said
    differently isn't shown, and the script's words keep their timing
    wherever they were said."""
    words = _script_words(script)
    m = _LineMaker()
    cursor = 0

    def faded(u):
        return "txdraft" if fade and not script_only \
            and u[6] == engines.DRAFT_MODEL else None

    def said(u, style):
        if m.pos and not m.last.isspace() and not u[5]:
            m.text(" ", style if m.chunks[-1][1] == style else None)
        m.said(u[4], u, style)

    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            n, k = i2 - i1, j2 - j1
            for d in range(n):
                a, b = words[i1 + d][:2]
                m.gap(script[cursor:a])
                first = units[j1 + d * k // n]
                last = units[j1 + ((d + 1) * k - 1) // n]
                m.said(script[a:b],
                       (first[0], last[1], first[2], last[3], "", False, None, first[7]),
                       faded(first))
                cursor = b
            continue
        if script_only:
            for i in range(i1, i2):
                a, b = words[i][:2]
                m.gap(script[cursor:a])
                m.struck(script[a:b], None)
                cursor = b
            continue
        near = units[max(0, j1 - 1):j2 + 1]
        if fade and any(u[6] == engines.DRAFT_MODEL for u in near):
            if i2 > i1:
                m.gap(script[cursor:words[i1][0]])
                cursor = words[i2 - 1][1]
            for u in units[j1:j2]:
                said(u, "txdraft")
            continue
        for i in range(i1, i2):
            a, b = words[i][:2]
            between = script[cursor:a]
            m.gap(between, "txstruck" if i > i1 and "\n" not in between else None)
            m.struck(script[a:b])
            cursor = b
        for u in units[j1:j2]:
            said(u, "txsaid")
    m.gap(script[cursor:])
    return m.line()


class _CutClip(object):
    """A pull as the finished cut places it, for _AssemblyAudio: no
    surrounding audio, nothing to draw."""

    def __init__(self, order, play_path, pieces, fades):
        self.order, self.play_path = order, play_path
        self.pieces = pieces
        self.fades = fades if len(fades) == len(pieces) else [(0.0, 0.0)] * len(pieces)
        self.ghosts = []


class _AssemblyAudio(object):
    """The cut as a playback.LivePlayer source: composes any window of the
    timeline from the per-pull buffers on demand.  Index 0 is LEAD_S
    before 0:00 (the player refuses to start inside its first window).

    Swapped wholesale rather than mutated, so the audio callback never sees
    a half-updated layout."""

    def __init__(self, sr):
        self.sr     = sr
        self._lead  = int(LEAD_S * sr)
        self._bufs  = {}                 # order -> (path, t0_s, int16 pcm)
        self._gains = {}                 # order -> playback gain (Normalize)
        self._index = ([], [])           # (starts, pieces)
        self._len   = self._lead

    def __len__(self):
        return self._len

    def set_clips(self, clips, total_s, ghosts=False):
        """The pieces to compose; with `ghosts`, the excised audio and
        handles on show too (heard, not skipped).

        The finished cut plays with its fades, joined exactly as the AAF
        joins them (engines.join_fades): a fade in and out around silence,
        a crossfade over a butt join that plays a little of each side's
        tape past the cut.  With the excised audio heard there is no cut
        to fade."""
        sr, raw = self.sr, []
        for c in clips:
            fades = getattr(c, "fades", None) or [(0.0, 0.0)] * len(c.pieces)
            path = getattr(c, "play_path", None)
            for (tl, du, si), (fi, fo) in zip(c.pieces, fades):
                raw.append((int(round(tl * sr)) + self._lead, int(round(du * sr)),
                            c.order, si, int(round(fi * sr)), int(round(fo * sr)),
                            path))
            if ghosts:
                for tl, du, si in (g[:3] for g in c.ghosts):
                    raw.append((int(round(tl * sr)) + self._lead,
                                int(round(du * sr)), c.order, si, 0, 0, path))
        raw.sort(key=lambda p: p[:6])
        # The layout is on its own sample grid (LAYOUT_SR).  Rounded to this
        # one, a start and a length can land a sample short of or past the
        # next piece's start -- and a butt join a sample apart is no butt
        # join to join_fades: it would play as a fade out, then a fade in
        # that starts at the cut, not the crossfade drawn over it.  Two
        # pieces within a sample of butting butt.
        for i in range(1, len(raw)):
            end = raw[i - 1][0] + raw[i - 1][1]
            st, du = raw[i][0], raw[i][1]
            if st != end and abs(st - end) <= 1 and du + (st - end) > 0:
                raw[i] = (end, du + (st - end)) + raw[i][2:]
        if ghosts:
            pieces = [p[:4] + (0, 0, False, False) for p in raw]
        else:
            joins = engines.join_fades(
                [(st, du, int(round(si * sr))) for st, du, _o, si, _i, _f, _p in raw],
                [(fi, fo) for _s, _d, _o, _si, fi, fo, _p in raw])

            def _one_stretch(a, b):
                """Two butting pieces that are one stretch of one recording:
                a split.  A crossfade over it is the same sound on both
                sides, so it ramps straight; over a real cut the two sides
                differ, and it holds its power instead."""
                return a[6] is not None and a[6] == b[6] and \
                    abs(b[3] - (a[3] + a[1] / float(sr))) < 2.0 / sr
            pieces = []
            for i, (st, du, order, si, _fi, _fo, _pth) in enumerate(raw):
                head, tail = joins[i], joins[i + 1]
                lead = head[1] if head[0] == "x" else 0
                trail = tail[2] if tail[0] == "x" else 0
                x_in = head[1] + head[2] if head[0] == "x" else 0
                x_out = tail[1] + tail[2] if tail[0] == "x" else 0
                pow_in = bool(x_in) and not _one_stretch(raw[i - 1], raw[i])
                pow_out = bool(x_out) and not _one_stretch(raw[i], raw[i + 1])
                pieces.append((st - lead, du + lead + trail, order,
                               si - lead / float(sr),
                               x_in or (head[2] if head[0] == "f" else 0),
                               x_out or (tail[1] if tail[0] == "f" else 0),
                               pow_in, pow_out))
        self._index = ([p[0] for p in pieces], pieces)
        # A second of tail so the stretcher can play the last word out.
        self._len = self._lead + int((total_s + 1.0) * self.sr)

    def buffer(self, order):
        return self._bufs.get(order)

    def put(self, order, path, t0, pcm):
        bufs = dict(self._bufs)
        bufs[order] = (path, t0, pcm)
        self._bufs = bufs

    def keep_only(self, orders):
        self._bufs = {o: b for o, b in self._bufs.items() if o in orders}

    def set_gains(self, gains):
        """{order: gain}, swapped whole; a pull not in it plays as it is."""
        self._gains = dict(gains)

    def read(self, i, n):
        starts, pieces = self._index
        bufs = self._bufs
        gains = self._gains
        out  = np.zeros(n, dtype=np.float32)
        end  = i + n
        # One piece back from the one under i: a crossfade's two overlap.
        j = max(0, bisect.bisect_right(starts, i) - 2)
        while j < len(pieces):
            st, du, order, si, f_in, f_out, pow_in, pow_out = pieces[j]
            j += 1
            if st >= end:
                break
            a, b = max(st, i), min(st + du, end)
            buf = bufs.get(order)
            if b <= a or buf is None:
                continue
            _, t0, pcm = buf
            off = int(round((si - t0) * self.sr)) + (a - st)
            k0, k1 = max(off, 0), min(off + (b - a), len(pcm))
            if k1 > k0:
                o = a - i + (k0 - off)
                seg = pcm[k0:k1] * (gains.get(order, 1.0) / 32768.0)
                if f_in or f_out:
                    n = np.arange(k1 - k0, dtype=np.float32) + \
                        ((a - st) + (k0 - off) + 0.5)
                    if f_in:
                        g = np.clip(n / f_in, 0.0, 1.0)
                        seg = seg * (np.sin(g * (np.pi / 2)) if pow_in else g)
                    if f_out:
                        g = np.clip((du - n) / f_out, 0.0, 1.0)
                        seg = seg * (np.sin(g * (np.pi / 2)) if pow_out else g)
                out[o:o + (k1 - k0)] += seg
        if gains:
            np.clip(out, -1.0, 1.0, out=out)
        return out


class AssemblyWindow(object):
    """The over-under editor: script on top, the cut as one track below."""

    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app)
        self.win.title("Assembly — {}".format(
            app.seq_name.get() if hasattr(app, "seq_name") else ""))
        self.win.configure(bg=BG)
        try:
            self.win.state("zoomed")
        except tk.TclError:
            self.win.geometry("1400x900")
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        self.clips      = []
        self._starts    = []             # clip start times, for bisect
        self.total_s    = 0.0
        self.part_marks = []             # [(t, name)]
        self.view0      = 0.0            # timeline time at the left edge
        self.pps        = 30.0           # pixels per second
        self.playhead   = 0.0
        self.insert     = 0.0            # insertion point: where play starts
        self._playing   = False
        self._play_origin = 0.0          # where the last play started
        self._token_tints = {}
        self.sel_order  = None
        self.sel_region = None           # (order, k): one region, by the grabber
        self._cur_order = None           # pull the playhead is in
        self._word_items = []            # [(tl_start, tl_end, item)] on screen
        self._lit_word  = None
        self._lit_script = None          # (order, char_start, char_end) lit
        self._lit_range = None           # its Text indices
        self._touched_at = 0.0           # when the script was last scrolled
        self._scroll_after = None        # a smooth script scroll under way
        self._env       = {}             # order -> (t0, envelope float32)
        self._env_scale = 0.25           # amplitude that fills the lane
        self._sil       = {}             # order -> its audio's snap points
        self._gain      = {}             # order -> its Normalize gain
        self._loading   = set()
        self._dirty     = False          # a buffer landed; redraw pending
        self._refresh_after = None
        self._tick_after = None
        self._closed    = False
        self._by_order  = {}
        self._words_memo = {}            # path -> the file's saved transcript
        self._words_lock = threading.Lock()
        self._words_queued = set()
        self._tx_lines  = {}             # order -> its _Line in the text
        self._tx_shape  = None           # the text's rows, headings and all
        self._line_memo = {}             # order -> what its _Line was built from
        self._sel_marked = None          # the pull sel_pull is on
        self._words_moved = False        # words on the track changed under the view
        self._redraw_idle = None         # a redraw waiting for the input to settle
        self._ov_key    = None           # what the overview's strip was drawn from
        self._align_memo = {}            # order -> (script, said, _script_ops)
        self._tx_order  = []             # the orders down the text
        self._tx_seq    = {}             # order -> its place in that
        self._tx_anchor = None           # highlighted words: (order, word) where
        self._tx_head   = None           # it started, and where it reaches
        self._tx_range  = None           # the _range they made
        self._tx_click  = None           # where the last click landed (Shift extends)
        self._tx_painted = None
        self._tx_fading = False          # draft words shown faded
        self._tdrag     = None           # a highlight being dragged
        self._tx_render_after = None
        self._tx_scroll_after = None
        self._file_end  = {}             # path -> length, once a read ran short
        self._inputs    = None           # export inputs, held while dragging
        self._drag      = None           # the gesture in progress
        self._range     = None           # (order, a, b) highlighted span
        self.markers    = []             # place_markers' list, plus "t" (s)
        self.sel_marker = None           # (order, index) of the chosen mark
        self._rename    = None           # (entry widget, (order, index))
        self.view       = "cut"          # "cut" | "source" (see toggle_view)
        self.excised    = False          # the cut audio shown on the track
        self._shifts    = []             # where it made room (_open_up)
        self._gwords    = {}             # order -> (key, excised words)
        self.src        = None           # the source view: the waveform editor
        self._src_order = None           # the pull it shows
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=LOAD_WORKERS, thread_name_prefix="pb_assembly")

        saved = (self._layout_prefs() or {}).get("assembly_nudge")
        if saved in NUDGES:
            _MONITOR["nudge_s"] = saved
        _load_monitor(self._layout_prefs())

        self.audio  = _AssemblyAudio(PLAY_SR)
        # The finished cut, on its own time: what plays with the surrounding
        # audio shown and Skip edits on, crossfades and all (_set_play_spans).
        self.cut_audio = _AssemblyAudio(PLAY_SR)
        self._cut_src = False            # the player is on cut_audio
        self.player = None
        if playback.available():
            self.player = playback.LivePlayer(samplerate=PLAY_SR)
            self.player.load_source(self.audio, t0=-LEAD_S)
        self._rate  = match_review._LAST_PLAY_RATE

        # Every vertical measure on the track derives from the small font's
        # line height, so the layout holds at any display scaling.
        self._font = tkfont.Font(family=_SMALL[0], size=_SMALL[1])
        self._widths = {}                # text -> its width in that font
        self._ls   = self._font.metrics("linespace")
        # Ruler rows: timecodes, Part flags, music / SFX marks, notes.
        self._ruler_h = 4 * self._ls + 10
        self._gap_h   = self._ls + 6           # gap lengths under the track

        self._build_ui()
        self.show_refine_status()
        self.refresh()
        self._restored = False           # a kept place, not the first fit
        self.win.after(60, self._fit_initial)
        self.win.after(80, self.restore_kept_view)

    # ── Construction ─────────────────────────────────────────────────────
    def _build_ui(self):
        """The menu bar over the transport, the script over the track, and
        the palette of controls in a strip between them when it's asked for.
        Every divider drags, and the layout is kept in the app's prefs for
        next time."""
        # The transport: always there, a strip across the top.
        self._bar = tk.Frame(self.win, bg=SURF)
        self._bar.pack(side="top", fill="x")
        self._outer = tk.PanedWindow(self.win, orient="vertical", bg=BORDER,
                                     sashwidth=6, bd=0, sashrelief="flat")
        self._outer.pack(fill="both", expand=True)

        # Script pane
        script = tk.Frame(self._outer, bg=BG)
        self._script_frame = script
        self._find_bar = None            # the search field, while it is open
        self._find_hits = []             # [(start, end)] in the text
        self._find_at = -1               # the hit it is on
        self._find_placed = False        # the insertion point is on that hit
        self._find_more = False          # more hits than FIND_MAX
        sb = tk.Scrollbar(script, orient="vertical")
        sb.pack(side="right", fill="y")
        # The text sits in `page` between two margins, each dragged by the
        # line at its edge (_place_script); its fonts are named ones, so a
        # new size (set_script_size) needs no re-rendering.
        kept = (self._layout_prefs() or {}).get("assembly_script_text")
        kept = kept if isinstance(kept, dict) else {}

        def _kept(name, default, lo, hi):
            try:
                return min(max(type(default)(kept[name]), lo), hi)
            except (KeyError, TypeError, ValueError):
                return default
        self._script_pt = _kept("size", SCRIPT_PT, SCRIPT_PT_MIN, SCRIPT_PT_MAX)
        # One margin, the same on both sides; sides once set apart meet halfway.
        self._script_margin = _kept("margin", sum(
            _kept(s, SCRIPT_MARGIN, 0.0, 0.5) for s in ("left", "right")) / 2,
            0.0, 0.5)
        self._script_fonts = {
            "text": tkfont.Font(family=FB[0]),
            "part": tkfont.Font(family=FBT[0], weight="bold"),
            "tok":  tkfont.Font(family=_MONO[0])}
        self._size_script_fonts()
        page = tk.Frame(script, bg=BG, width=400, height=300)
        self._page = page
        self.text = tk.Text(page, bg=BG, fg=TEXT, font=self._script_fonts["text"],
                            wrap="word", bd=0, highlightthickness=0, padx=24,
                            pady=14, spacing1=2, spacing3=8, cursor="xterm",
                            insertwidth=0, width=40)
        # The bracket beside the lines the track is showing (_mark_view):
        # its upright and its two ends, in the text's own left padding.
        self._view_mark = [tk.Frame(self.text, bg=SUB) for _ in range(3)]
        self._view_mark_idle = None

        def _scrolled(a, b):
            sb.set(a, b)
            self._mark_view_soon()
        self.text.config(yscrollcommand=_scrolled)
        for w in self._view_mark:
            w.bind("<MouseWheel>", self._wheel_to_script)
        page.pack(side="left", fill="both", expand=True)
        self._margin_lines = {}
        for side in ("left", "right"):
            grip = tk.Frame(page, bg=BG, width=9, cursor="sb_h_double_arrow")
            line = tk.Frame(grip, bg=BORDER, width=1,
                            cursor="sb_h_double_arrow")
            line.place(relx=0.5, rely=0, relheight=1, anchor="n")
            self._margin_lines[side] = (grip, line)
            for w in (grip, line):
                w.bind("<Enter>", lambda _e, ln=line: ln.config(bg=ACCENT))
                w.bind("<Leave>", lambda _e, ln=line: ln.config(bg=BORDER))
                w.bind("<Button-1>", lambda _e: setattr(
                    self, "_margin_top", self.text.index("@0,0")))
                w.bind("<B1-Motion>", lambda e, s=side: self._drag_margin(
                    s, e.x_root - self._page.winfo_rootx()))
                w.bind("<ButtonRelease-1>",
                       lambda _e: self._keep_script_text())
                w.bind("<Double-Button-1>",
                       lambda _e: self.reset_script_margins())
                w.bind("<MouseWheel>", self._wheel_to_script)
        page.bind("<MouseWheel>", self._wheel_to_script)
        page.bind("<Configure>", lambda _e: self._place_script())
        self.text.bind(keys.seq("<Control-MouseWheel>"), self._script_size_wheel)
        sb.config(command=self.text.yview)
        self._build_script_key(script, before=sb)
        # Scrolling the script yourself holds its follow off a while.
        for w in (self.text, sb):
            w.bind("<MouseWheel>", self._script_touched, add="+")
        sb.bind("<Button-1>", self._script_touched, add="+")
        sb.bind("<B1-Motion>", self._script_touched, add="+")
        self.text.tag_config("part", font=self._script_fonts["part"], foreground=_C_PART,
                             spacing1=16, spacing3=6)
        self.text.tag_config("tok", font=self._script_fonts["tok"], foreground=SUB)
        self.text.tag_config("cur", background=SURF3)
        self.text.tag_config("sel_pull", background=SURF2)
        self.text.tag_config("txdraft", foreground=SUB)
        self.text.tag_config("txstruck", foreground=_C_STRUCK, overstrike=True)
        self.text.tag_config("txsaid", foreground=_C_SAID)
        self.text.tag_config("txsel", background=_C_TXSEL)
        self.text.tag_config("word", background=ACCENT, foreground=TEXT)
        self.text.tag_config("find", background=_C_FIND)
        self.text.tag_config("findcur", background=_C_FIND_CUR,
                             foreground="#101010")
        self.text.tag_raise("cur")
        self.text.tag_raise("txsel")
        self.text.tag_raise("find")
        self.text.tag_raise("findcur")
        self.text.tag_raise("word")
        self.text.bind("<Button-1>", self._on_text_press)
        self.text.bind("<B1-Motion>", self._on_text_drag)
        self.text.bind("<ButtonRelease-1>", self._on_text_release)
        self.text.bind("<Double-Button-1>", self._on_text_double)
        self.text.bind("<Triple-Button-1>", self._on_text_triple)
        keys.bind_menu(self.text, self._on_text_menu)
        # Tk's own auto-scan would run the native selection over ours.
        for seq in ("<B1-Leave>", "<B1-Enter>",
                    keys.seq("<Control-Button-1>")):
            self.text.bind(seq, lambda e: "break")
        self._script_pane = script

        # The palette: every control as a button with its key, in a strip
        # across the window between the script and the track, only when
        # it's shown (View > Palette).  Its sections' titles are a row
        # along its top; each one opened is a row of buttons under them.
        # The strip is as tall as what is open (_fit_palette), and scrolls
        # past PALETTE_MOST of the window.
        self._side = tk.Frame(self._outer, bg=BORDER)
        self._fixed = self._bar
        pal = tk.Frame(self._side, bg=BORDER)
        pal.pack(side="top", fill="both", expand=True)
        self._pal_cv = tk.Canvas(pal, bg=SURF, highlightthickness=0, bd=0,
                                 height=1)
        self._pal_sb = tk.Scrollbar(pal, orient="vertical",
                                    command=self._pal_cv.yview)
        self._pal_cv.configure(yscrollcommand=self._pal_sb.set)
        self._pal_cv.pack(side="left", fill="both", expand=True)
        self._palette = tk.Frame(self._pal_cv, bg=SURF)
        self._pal_tabs = tk.Frame(self._palette, bg=SURF)
        self._pal_tabs.pack(side="top", fill="x", padx=4, pady=(3, 2))
        self._pal_win = self._pal_cv.create_window(0, 0, window=self._palette,
                                                   anchor="nw")
        self._pal_cv.bind("<Configure>", lambda e: self._pal_cv.itemconfigure(
            self._pal_win, width=e.width))
        self._pal_fit_h = None           # the height the strip was last fitted to

        def _pal_sized(e):
            self._pal_cv.configure(scrollregion=(0, 0, e.width, e.height))
            self._fit_palette()
        self._palette.bind("<Configure>", _pal_sized)
        self._sections = {}              # title -> (frame, header, flow)
        self._build_panels()
        self._bind_palette_wheel(self._pal_cv)
        self._build_menus()

        # Track pane: the cut view's track, or the source view, over the
        # status line (_show_view packs one or the other).
        bottom = tk.Frame(self._outer, bg=BG)
        self._track_frame = tk.Frame(bottom, bg=BG)
        self._track_frame.pack(fill="both", expand=True)
        self._src_frame = tk.Frame(bottom, bg=BG)
        self.ov = tk.Canvas(self._track_frame, height=24, bg=SURF2,
                            highlightthickness=0, cursor="hand2")
        self.ov.pack(fill="x", pady=(6, 0))
        self.cv = tk.Canvas(self._track_frame, bg=BG, highlightthickness=0,
                            cursor="arrow")
        self.cv.pack(fill="both", expand=True, pady=(2, 0))
        foot = tk.Frame(bottom, bg=BG)
        foot.pack(fill="x", pady=(0, 4))
        self._foot = foot
        self.load_lbl = tk.Label(foot, text="", font=(FB[0], 10), bg=BG,
                                 fg=SUB, padx=10)
        self.load_lbl.pack(side="right")
        self.status = tk.Label(foot, text="", font=(FB[0], 10), bg=BG,
                               fg=SUB, anchor="w", padx=10)
        self.status.pack(side="left", fill="x", expand=True)

        self._outer.add(script, minsize=160, stretch="always")
        if self._palette_kept():
            self._outer.add(self._side, minsize=24, stretch="never")
        self._outer.add(bottom, minsize=240, stretch="always")
        self._track_pane = bottom
        self.win.update_idletasks()
        self._restore_layout()

        self.cv.bind("<Configure>", lambda e: self.redraw())
        self.ov.bind("<Configure>", lambda e: self._draw_overview())
        self.cv.bind("<Button-1>", self._on_track_press)
        self.cv.bind("<Shift-Button-1>", self._on_track_press)
        for key_ in ("Shift_L", "Shift_R"):
            self.cv.bind("<KeyPress-{}>".format(key_),
                         lambda _e: self._on_shift(True))
            self.cv.bind("<KeyRelease-{}>".format(key_),
                         lambda _e: self._on_shift(False))
        # A cursor per side of a boundary, where this Tk has them.
        self._cur_in = self._cur_out = "sb_h_double_arrow"
        was = self.cv.cget("cursor")
        try:
            self.cv.config(cursor="left_side")
            self.cv.config(cursor="right_side")
            self._cur_in, self._cur_out = "left_side", "right_side"
        except tk.TclError:
            pass
        self.cv.config(cursor=was)
        self.cv.bind("<B1-Motion>", self._on_track_drag)
        self.cv.bind("<ButtonRelease-1>", self._on_track_release)
        self.cv.bind("<Motion>", self._on_motion)
        self.cv.bind("<Double-Button-1>", self._on_track_double)
        keys.bind_menu(self.cv, self._on_track_menu)
        self.cv.bind("<MouseWheel>", self._on_wheel)
        self.ov.bind("<Button-1>", self._on_overview)
        self.ov.bind("<B1-Motion>", self._on_overview)
        # Every key is handled (or swallowed) here: Step 4 binds x and
        # Ctrl+Z with bind_all, and those must not fire against a card
        # nobody is looking at while this window has focus.
        self.win.bind("<Key>", self._on_key)
        # Pro Tools' Zoom to Session.
        for seq in ("<Alt-a>", "<Alt-A>"):
            self.win.bind(keys.seq(seq), lambda e: (self.fit(), "break")[1])
        # The script keeping up with the words: Alt+F, beside Shift+F for
        # the track keeping up with the playhead.  With Shift as well, it
        # holds its row (by the Shift key: Caps Lock sends a capital too).
        for seq in ("<Alt-f>", "<Alt-F>"):
            self.win.bind(keys.seq(seq), lambda e: ((
                self.toggle_script_row if e.state & 0x0001
                else self.toggle_script_follow)(), "break")[1])
        # The script as written, or set against what was said.
        for seq in ("<Alt-s>", "<Alt-S>"):
            self.win.bind(keys.seq(seq), lambda e: (self.toggle_script_only(),
                                          "break")[1])
        # The palette, between the script and the track, or away.
        for seq in ("<Alt-p>", "<Alt-P>"):
            self.win.bind(keys.seq(seq), lambda e: (self.toggle_palette(),
                                          "break")[1])

    # What the script's colours and styles mean: (sample, its look, meaning).
    _SCRIPT_KEY = (
        ("Part title",  dict(font="part", fg=_C_PART), "a part's title"),
        ("SCOTT",       dict(font="mono", fg=SUB), "who speaks from here"),
        ("words",       dict(fg=TEXT), "the script, as it was said"),
        ("struck",      dict(font="struck", fg=_C_STRUCK),
         "in the script, not said (a whole line: not in the cut)"),
        ("tinted",      dict(fg=_C_SAID), "said, but not in the script"),
        ("faded",       dict(fg=SUB),
         "heard by the quick first pass, not yet checked"),
        ("  line  ",    dict(bg=SURF3), "the pull at the playhead"),
        ("  line  ",    dict(bg=SURF2), "the pull selected"),
        ("word",        dict(bg=ACCENT), "the word being heard"),
        ("words",       dict(bg=_C_TXSEL), "your highlight"),
        ("[",           dict(fg=SUB), "the lines on the track now"),
    )

    # ── The script's text size and margins ───────────────────────────────
    def _size_script_fonts(self):
        n = self._script_pt
        for name, size in (("text", n), ("part", n + 1), ("tok", max(7, n - 2))):
            self._script_fonts[name].configure(size=size)

    def set_script_size(self, pt):
        """The script's text at `pt` points, its headings and speaker names
        in step, with the line at the top of the pane kept there."""
        pt = min(max(int(pt), SCRIPT_PT_MIN), SCRIPT_PT_MAX)
        if pt != self._script_pt:
            top = self.text.index("@0,0")
            self._script_pt = pt
            self._size_script_fonts()
            self.text.yview(top)
            self._keep_script_text()
        self.status.config(fg=SUB, text="Script text {} pt".format(pt))

    def _script_size_wheel(self, e):
        self.set_script_size(self._script_pt + (1 if e.delta > 0 else -1))
        return "break"

    def _place_script(self):
        """The text between its margins, each a share of the pane; in a pane
        too narrow for them they give way, so the text stays readable."""
        w = self._page.winfo_width()
        if w < 2:
            return                           # not on screen yet
        lo = hi = min(int(w * self._script_margin), max(0, w - SCRIPT_MIN_PX) // 2)
        self.text.place(x=lo, y=0, width=w - lo - hi, relheight=1)
        for side, x in (("left", max(0, lo - 4)), ("right", min(w - 9, w - hi - 5))):
            self._margin_lines[side][0].place(x=x, y=0, relheight=1)
            self._margin_lines[side][0].lift()

    def _drag_margin(self, side, x):
        """The line at one side of the script dragged to pixel x of its
        pane; the other side mirrors it."""
        w = max(1, self._page.winfo_width())
        share = (x if side == "left" else w - x) / float(w)
        most = max(0.0, (1.0 - SCRIPT_MIN_PX / float(w)) / 2)
        self._script_margin = min(max(share, 0.0), most)
        self._place_script()
        self.text.yview(getattr(self, "_margin_top", "@0,0"))

    def reset_script_margins(self):
        top = self.text.index("@0,0")
        self._script_margin = SCRIPT_MARGIN
        self._place_script()
        self.text.yview(top)
        self._keep_script_text()

    def _wheel_to_script(self, e):
        """The wheel over a margin works the script, as over its text."""
        self.text.event_generate("<MouseWheel>", delta=e.delta, state=e.state,
                                 rootx=e.x_root, rooty=e.y_root)
        return "break"

    # ── Where the track is, in the script ────────────────────────────────
    def _mark_view_soon(self):
        """A scroll, a zoom and new words each move the bracket, often
        several at once: place it once they have settled."""
        if self._view_mark_idle is None and not self._closed:
            self._view_mark_idle = self.win.after_idle(self._mark_view)

    def _view_words(self):
        """The script's text from the first word the track is showing to the
        last, as two indexes; None with no line of the script on it.  In a
        silence it is the word before it, or the pull's first."""
        a, b = self.view0, self.view0 + self._span()
        clips = self._clips_in(a, b)
        if not clips:                    # the gap after a pull fills the view
            c = self._clip(self._order_at(a))
            clips = [c] if c is not None else []

        def at(c, first):
            rng = self.text.tag_ranges("b{}".format(c.order))
            line = self._line(c.order)
            if not rng or line is None:
                return None              # no line for it in the script
            if not line.kept:            # no word timings: all of it
                return rng[0] if first else "{} - 1 chars".format(rng[-1])
            if first:
                j = max(0, bisect.bisect_right(line.kept_t0, a) - 1)
                if line.kept[j].t1 <= a and j + 1 < len(line.kept) \
                        and line.kept_t0[j + 1] < b:
                    j += 1               # that one is over: the next is on show
                return "{} + {} chars".format(rng[0], line.kept[j].cs)
            j = max(0, bisect.bisect_left(line.kept_t0, b) - 1)
            return "{} + {} chars".format(rng[0], max(line.kept[j].cs,
                                                      line.kept[j].ce - 1))
        lo = next(filter(None, (at(c, True) for c in clips)), None)
        hi = next(filter(None, (at(c, False) for c in reversed(clips))), None)
        return None if lo is None or hi is None else (lo, hi)

    def _mark_view(self):
        """The bracket in the script's left margin, beside the lines the
        track is showing.  Where they run on past the top or bottom of the
        pane it runs to the edge, with no end to it there."""
        self._view_mark_idle = None
        if self._closed:
            return
        t = self.text
        ends = self._view_words() if self.view == "cut" else None
        h = t.winfo_height()
        box = None
        if ends is not None and h > 1:
            try:
                top, bot = "@0,0", "@{},{}".format(t.winfo_width(), h)
                if t.compare(ends[1], ">=", top) and t.compare(ends[0], "<=", bot):
                    a, b = t.bbox(ends[0]), t.bbox(ends[1])
                    box = (a[1] if a else 0, b[1] + b[3] if b else h,
                           a is not None, b is not None)
            except tk.TclError:
                pass
        bar, cap_a, cap_b = self._view_mark
        if box is None:
            for w in self._view_mark:
                w.place_forget()
            return
        y0, y1 = max(0, box[0]), min(h, box[1])
        bar.place(x=VIEW_MARK_X, y=y0, width=2, height=max(2, y1 - y0),
                  bordermode="outside")    # from the edge, not its padding
        for cap, y, shown in ((cap_a, y0, box[2]), (cap_b, y1 - 2, box[3])):
            if shown:
                cap.place(x=VIEW_MARK_X, y=y, width=7, height=2,
                          bordermode="outside")
            else:
                cap.place_forget()

    def _keep_script_text(self):
        prefs = self._layout_prefs()
        if prefs is None:
            return
        prefs["assembly_script_text"] = dict(margin=round(self._script_margin, 4),
                                             size=self._script_pt)
        save = getattr(self.app, "_save_prefs", None)
        if callable(save):
            save()

    def _build_script_key(self, parent, before=None):
        """The script's key, under it: a sample of each colour and style and
        what it means.  Its title folds it away (kept in prefs)."""
        box = tk.Frame(parent, bg=SURF)
        box.pack(side="bottom", fill="x", before=before)
        head = tk.Label(box, font=(FB[0], 9, "bold"), bg=SURF, fg=SUB,
                        anchor="w", cursor="hand2")
        head.pack(fill="x", padx=8, pady=(4, 2))
        flow = _Flow(box, pad=16, bg=SURF)
        fonts = {"part": FBT, "mono": _MONO,
                 "struck": tkfont.Font(family=FB[0], size=11, overstrike=1)}
        self._key_font = fonts["struck"]             # kept alive
        for sample, look, meaning in self._SCRIPT_KEY:
            f = tk.Frame(flow, bg=SURF)
            look = dict(look)
            font = fonts.get(look.pop("font", None), (FB[0], 11))
            tk.Label(f, text=sample, font=font, bg=look.pop("bg", SURF),
                     fg=look.pop("fg", TEXT), padx=2).pack(side="left")
            tk.Label(f, text=meaning, font=(FB[0], 9), bg=SURF,
                     fg=SUB).pack(side="left", padx=(4, 10))
            flow.add(f)
        self._script_key = (box, head, flow)

        def show(on):
            head.config(text=("\u25BE  " if on else "\u25B8  ") + "SCRIPT KEY")
            if on and not flow.winfo_manager():
                flow.pack(fill="x", padx=8, pady=(0, 6))
            elif not on and flow.winfo_manager():
                flow.pack_forget()

        def toggle(_e=None):
            on = not flow.winfo_manager()
            show(on)
            prefs = self._layout_prefs()
            if prefs is not None:
                kept = prefs.get("assembly_palette")
                kept = dict(kept) if isinstance(kept, dict) else {}
                kept["SCRIPT KEY"] = on
                prefs["assembly_palette"] = kept
                save = getattr(self.app, "_save_prefs", None)
                if callable(save):
                    save()
        self.toggle_script_key = toggle
        head.bind("<Button-1>", toggle)
        kept = (self._layout_prefs() or {}).get("assembly_palette")
        show(kept.get("SCRIPT KEY", True) if isinstance(kept, dict) else True)

    def _panel(self, title, fixed=False):
        """One section of controls: a title and its buttons, wrapping to the
        width.  In the palette its title, in the row along the top, folds it
        away and opens it again (kept in prefs); open, it is a row across
        the strip, its name at the left.  `fixed`, the transport, is always
        open."""
        if fixed:                        # the transport strip: no title
            flow = _Flow(self._bar, pad=16, bg=SURF)
            flow.pack(fill="x", padx=8, pady=4)
            return flow
        f = tk.Frame(self._palette, bg=SURF)
        head = tk.Label(self._pal_tabs, text=title, font=(FB[0], 9, "bold"),
                        bg=SURF, fg=SUB, anchor="w", padx=8)
        head.pack(side="left")
        name = tk.Label(f, text=title, font=(FB[0], 8, "bold"), bg=SURF,
                        fg=SUB, anchor="nw", width=PALETTE_NAME_CH)
        name.pack(side="left", anchor="n", padx=(12, 0), pady=(4, 0))
        flow = _Flow(f, pad=name.winfo_reqwidth() + 28, bg=SURF)
        self._sections[title] = (f, head, flow)
        head.config(cursor="hand2")
        head.bind("<Button-1>", lambda _e, t=title: self.toggle_section(t))
        self._show_section(title, self._section_open(title))
        return flow

    def _section_open(self, title):
        kept = (self._layout_prefs() or {}).get("assembly_palette")
        if isinstance(kept, dict) and title in kept:
            return bool(kept[title])
        return title in _PALETTE_OPEN

    def _show_section(self, title, on):
        f, head, flow = self._sections[title]
        head.config(text=("\u25BE  " if on else "\u25B8  ") + title,
                    pady=0, fg=TEXT if on else SUB)
        if on and not flow.winfo_manager():
            flow.pack(side="left", fill="x", expand=True, padx=8, pady=(2, 4))
        elif not on and flow.winfo_manager():
            flow.pack_forget()
        # The open ones under the titles, in the titles' order.
        for sec, _head, fl in self._sections.values():
            sec.pack_forget()
        for sec, _head, fl in self._sections.values():
            if fl.winfo_manager():
                sec.pack(side="top", fill="x")

    def _fit_palette(self):
        """The strip as tall as what is open in it, and no taller than
        PALETTE_MOST of the window (past that it scrolls); the room comes
        from the script, the track staying where it is.  Only when what is
        open changes height: dragged taller or shorter, it stays."""
        if self._closed or not self.palette_shown():
            return
        want = self._palette.winfo_reqheight()
        if want == self._pal_fit_h or want < 2:
            return
        try:
            h = self._outer.winfo_height()
            if h < 300:
                return                   # not laid out yet: the next one
            tall = min(want, int(h * PALETTE_MOST))
            if want > tall and not self._pal_sb.winfo_manager():
                self._pal_sb.pack(side="right", fill="y", before=self._pal_cv)
            elif want <= tall and self._pal_sb.winfo_manager():
                self._pal_sb.pack_forget()
            track = self._outer.sash_coord(1)[1]
            self._outer.sash_place(0, 0, max(160, track - tall - 6))
            self._pal_fit_h = want
        except tk.TclError:
            pass

    def toggle_section(self, title):
        """Open a section of the palette, or fold it to its title."""
        if title not in self._sections:
            return
        on = not self._sections[title][2].winfo_manager()
        self._show_section(title, on)
        prefs = self._layout_prefs()
        if prefs is not None:
            kept = prefs.get("assembly_palette")
            kept = dict(kept) if isinstance(kept, dict) else {}
            kept[title] = on
            prefs["assembly_palette"] = kept
            save = getattr(self.app, "_save_prefs", None)
            if callable(save):
                save()

    def _bind_palette_wheel(self, w):
        """The wheel anywhere over the palette scrolls it."""
        w.bind("<MouseWheel>", self._on_palette_wheel, add="+")
        for c in w.winfo_children():
            self._bind_palette_wheel(c)

    def _on_palette_wheel(self, e):
        top, bottom = self._pal_cv.yview()
        if (top <= 0.0 and bottom >= 1.0) or not self._pal_sb.winfo_manager():
            return "break"
        self._pal_cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
        return "break"

    def _build_panels(self):
        """The window's key: every action as a button labelled with its
        key, in panels the way the work goes -- session, play and monitor,
        edit, spot, look -- then the mouse zones and the speakers'
        colours."""
        def key(flow, text, k, cmd, toggle=False):
            b = _KeyButton(flow, text, k, cmd, toggle)
            flow.add(b.frame)
            return b

        p = self._panel("TRANSPORT", fixed=True)
        # A transcription pass, at the strip's right end while one runs: the
        # palette, with its own bar, is usually away.  A click opens it there.
        self._transport = p
        self.tx_strip = tk.Frame(self._bar, bg=SURF, cursor="hand2")
        self.tx_strip_lbl = tk.Label(self.tx_strip, text="", font=(FB[0], 10),
                                     bg=SURF, fg=ACCENT, cursor="hand2")
        self.tx_strip_lbl.pack(side="left", padx=(0, 8))
        self.tx_strip_bar = _FlatProgressBar(self.tx_strip, height=6, bg=SURF2,
                                             width=140)
        self.tx_strip_bar.pack(side="left")
        for w in (self.tx_strip, self.tx_strip_lbl, self.tx_strip_bar,
                  self.tx_strip_bar._cv):
            w.bind("<Button-1>",
                   lambda _e: self.show_palette_at("TRANSCRIPT"))
        self.tc_lbl = tk.Label(p, text=_fmt_tc(0), font=_TC_FONT, bg=SURF,
                               fg=TEXT, width=10, anchor="w")
        p.add(self.tc_lbl)
        key(p, "|◂  Return to zero", "Home", self.return_to_zero)
        self.play_key = key(p, "▶  Play", "Space", self.toggle_play)
        key(p, "■  Stop  (again: back to start)", "0",
            lambda: self.stop(key=True))
        key(p, "Slower", "[", lambda: self.step_rate(-1))
        self.rate_lbl = tk.Label(p, text="", font=("Consolas", 12, "bold"),
                                 bg=SURF, fg=TEXT, width=5)
        p.add(self.rate_lbl)
        key(p, "Faster", "]", lambda: self.step_rate(1))
        self.preroll_key = key(p, "", "Ctrl+K", self.toggle_preroll, toggle=True)
        key(p, "−", "", lambda: self.step_preroll(-1))
        key(p, "+", "", lambda: self.step_preroll(1))

        p = self._panel("SESSION")
        key(p, "◂  Step 4", "Ctrl+=", self.to_step4)
        self.save_key = key(p, "Save", "Ctrl+S", self.save)

        p = self._panel("MONITOR")
        self.norm_key = key(p, "Normalize", "", self.toggle_normalize,
                            toggle=True)
        self.return_key = key(p, "Insertion follows playback", "Shift+N",
                              self.toggle_return, toggle=True)
        self.follow_key = key(p, "Follow playhead", "Shift+F",
                              self.toggle_follow, toggle=True)
        self.script_key = key(p, "Script follows words", "Alt+F",
                              self.toggle_script_follow, toggle=True)
        self.script_row_key = key(p, "Script holds its row", "Shift+Alt+F",
                                  self.toggle_script_row, toggle=True)
        self.skip_key = key(p, "Skip edits", "Shift+S",
                            self.toggle_skip_cuts, toggle=True)

        p = self._panel("EDIT")
        self.edit_flow = p
        self.reading_key = None
        key(p, "Delete selection", "Del", self._delete_key)
        key(p, "Delete, leave the time", "Shift+Del",
            lambda: self.delete_range(lift=True))
        key(p, "Split", "B", self.split)
        key(p, "Cut ½ s out", "C", self.cut_out)
        key(p, "Heal cut", "H", self.heal)
        self.snap_key = key(p, "Snap", "Shift+G", self.toggle_snap, toggle=True)
        key(p, "Start to insertion point", "A", lambda: self.set_point("in"))
        key(p, "End to insertion point", "S", lambda: self.set_point("out"))
        key(p, "Fade in to insertion point", "D", lambda: self.fade_to_playhead("in"))
        key(p, "Fade out from insertion point", "G",
            lambda: self.fade_to_playhead("out"))
        key(p, "Nudge earlier", ",", lambda: self.nudge(-1))
        key(p, "Nudge later", ".", lambda: self.nudge(1))
        key(p, "Nudge later by default gap", "/", self.nudge_gap)
        amount = tk.Frame(p, bg=SURF)
        tk.Label(amount, text="Nudge by", font=(FB[0], 10), bg=SURF,
                 fg=TEXT).pack(side="left", padx=(0, 4))
        self.nudge_keys = {}
        for v in NUDGES:
            b = _KeyButton(amount, "{:g} s".format(v) if v >= 1 else
                           "{:g} ms".format(v * 1000), "",
                           lambda v=v: self.set_nudge(v), toggle=True)
            b.pack(side="left", padx=(0, 2))
            self.nudge_keys[v] = b
        p.add(amount)
        key(p, "Accept & next", "Ctrl+Enter", self.accept_next)
        key(p, "Undo", "Ctrl+Z", self.app._s4_undo)
        key(p, "Redo", "Ctrl+Shift+Z", self.app._s4_redo)
        self.view_key = key(p, "Show surrounding audio", "Enter",
                            self.toggle_view, toggle=True)
        key(p, "Find in script", "Ctrl+F", self.find_text)
        key(p, "Find in recording", "Ctrl+Shift+F", self.find_in_recording)
        key(p, "Read Pro Tools edits", "", self.read_pro_tools_back)
        gap = tk.Frame(p, bg=SURF)
        tk.Label(gap, text="Default gap", font=(FB[0], 10), bg=SURF,
                 fg=TEXT).pack(side="left", padx=(0, 4))
        self._gap_box = tk.Spinbox(
            gap, from_=0.0, to=60.0, increment=0.05, format="%.2f", width=5,
            font=(FB[0], 10), bg=SURF2, fg=TEXT, buttonbackground=SURF3,
            insertbackground=TEXT, relief="flat", command=self._gap_from_box)
        self._gap_box.pack(side="left")
        tk.Label(gap, text="s  (every gap you haven't set)", font=(FB[0], 9),
                 bg=SURF, fg=SUB).pack(side="left", padx=(4, 0))
        self._gap_box.bind("<Return>", self._gap_from_box)
        self._gap_box.bind("<KP_Enter>", self._gap_from_box)
        self._gap_box.bind("<FocusOut>", self._gap_from_box)
        p.add(gap)
        key(p, "Fade", "F", self.apply_fade)
        fade = tk.Frame(p, bg=SURF)
        tk.Label(fade, text="Default fades", font=(FB[0], 10), bg=SURF,
                 fg=TEXT).pack(side="left", padx=(0, 6))
        for label, kind in (("in", "in"), ("out", "out"), ("cross", "x")):
            tk.Label(fade, text=label, font=(FB[0], 9), bg=SURF,
                     fg=SUB).pack(side="left", padx=(0, 2))
            box = self._ms_box(fade, lambda _e=None, k=kind:
                               self._fade_from_box(_e, k))
            box.pack_configure(padx=(0, 6))
            setattr(self, {"in": "_fade_in_box", "out": "_fade_out_box",
                           "x": "_fade_box"}[kind], box)
        tk.Label(fade, text="ms  (every cut you haven't set)", font=(FB[0], 9),
                 bg=SURF, fg=SUB).pack(side="left", padx=(0, 0))
        p.add(fade)
        cut = tk.Frame(p, bg=SURF)
        tk.Label(cut, text="Fade at this cut", font=(FB[0], 10), bg=SURF,
                 fg=TEXT).pack(side="left", padx=(0, 4))
        self._cut_fade_box = self._ms_box(cut, self._cut_fade_from_box)
        self._cut_fade_lbl = tk.Label(cut, text="ms", font=(FB[0], 9),
                                      bg=SURF, fg=SUB)
        self._cut_fade_lbl.pack(side="left", padx=(4, 6))
        self._cut_fade_reset = tk.Label(
            cut, text="use default", font=(FB[0], 9, "underline"), bg=SURF,
            fg=SUB, cursor="hand2")
        self._cut_fade_reset.pack(side="left")
        self._cut_fade_reset.bind("<Button-1>",
                                  lambda _e: self._cut_fade_set(None))
        p.add(cut)
        self._show_default_gap()
        self._show_default_fade()
        self._show_cut_fade()
        self._show_other_reading()

        p = self._panel("TRANSCRIPT")
        self.tx_flow = p
        picker = getattr(self.app, "_build_model_picker", None)
        if picker is not None:
            p.add(picker(p, bg=SURF))
        self.refine_key = key(p, "", "", self._refine_again)
        self.recut_key = None
        self.cov_key = None
        # On the panel's title row: it still shows in a panel squeezed thin,
        # and the panel doesn't change height when a pass starts.
        title = p.master.winfo_children()[0]         # its name, at the left
        self.refine_bar = _FlatProgressBar(p.master, height=6, bg=SURF)
        self.refine_bar.place(in_=title, x=0, rely=1.0, y=4, anchor="nw",
                              relwidth=1.0, height=6)
        self.tx_status = tk.Label(p, font=(FB[0], 10), bg=SURF, fg=SUB,
                                  justify="left", anchor="w")
        p.add(self.tx_status, fill=True)

        p = self._panel("SPOT")
        key(p, "Music inflection", "M", lambda: self.drop_marker("music_inflection"))
        key(p, "SFX", "X", lambda: self.drop_marker("sfx"))
        key(p, "Note", "N", lambda: self.drop_marker("note"))

        p = self._panel("VIEW")
        self.script_only_key = key(p, "Script only", "Alt+S",
                                   self.toggle_script_only, toggle=True)
        key(p, "Zoom out", "R  −", lambda: self.zoom(1 / 1.5))
        key(p, "Zoom in", "T  +", lambda: self.zoom(1.5))
        key(p, "Zoom out full", "Alt+A", self.fit)
        key(p, "Prev pull", "←", lambda: self._neighbour(-1))
        key(p, "Next pull", "→", lambda: self._neighbour(1))

        p = self._panel("MOUSE  ·  SPEAKERS")
        p.add(tk.Label(p, font=(FB[0], 10), bg=SURF, fg=TEXT, justify="left",
                       anchor="w", text=keys.kbd(
            "Top half of a region: select (click = insertion point, drag = "
            "highlight).  Bottom half: grab (click = region, drag = move, "
            "double-click = show the surrounding audio).  Edge: trim, into "
            "the dimmed audio too -- the pointer shows which side of a "
            "boundary it has, and Shift takes both (the double arrow).  "
            "A fade or crossfade goes with its edge at the length it is; "
            "drag its handle along the top to change that.  "
            "Dimmed: click to listen from there, "
            "drag a cut to move both its edges, double-click it to bring "
            "it back.  Gap: drag to "
            "retime.  Flag: drag, double-click to name, Ctrl+click or "
            "right-click to delete.  "
            "Shift+drag the bottom half of a region: slip its boundaries "
            "over the audio, which stays where it is.  "
            "Edges and highlights snap to speech starts and stops (Shift+G "
            "turns it off); hold Ctrl to place one freely.  Click a tick along "
            "the top or bottom of the waveform to put the insertion point "
            "on it.  Ctrl+wheel: zoom; over the script, its text size.  "
            "Drag the line either side of the script to set both margins, "
            "double-click it to reset them.  In the text: drag to "
            "highlight, double-click "
            "a word, triple-click its pull, right-click for everything.")),
            fill=True)
        self.legend = p
        self._legend_items = []
        self._show_rate()
        self._show_monitor()

    # ── The palette, shown or away ──────────────────────────────────────
    def _palette_kept(self):
        return bool((self._layout_prefs() or {}).get("assembly_palette_shown",
                                                     False))

    def palette_shown(self):
        try:
            return str(self._side) in [str(w) for w in self._outer.panes()]
        except tk.TclError:
            return False

    def toggle_palette(self, on=None):
        """Alt+P: the palette of controls in a strip between the script
        and the track, or away -- every command is in the menus either way.
        The track keeps its height; the script gives the strip its room.
        Kept in prefs."""
        shown = self.palette_shown()
        on = (not shown) if on is None else bool(on)
        try:
            track = self._outer.sash_coord(1 if shown else 0)[1]
        except tk.TclError:
            track = None
        if on and not shown:
            self._outer.add(self._side, minsize=24, stretch="never",
                            before=self._track_pane)
            self.win.update_idletasks()
            self._pal_fit_h = None
            try:
                if track is not None:
                    self._outer.sash_place(1, 0, track)
            except tk.TclError:
                pass
            self._fit_palette()
        elif not on and shown:
            self._outer.forget(self._side)
            self.win.update_idletasks()
            try:
                if track is not None:
                    self._outer.sash_place(0, 0, track)
            except tk.TclError:
                pass
        prefs = self._layout_prefs()
        if prefs is not None and on != shown:
            prefs["assembly_palette_shown"] = on
            save = getattr(self.app, "_save_prefs", None)
            if callable(save):
                save()

    def show_palette_at(self, title):
        """The palette, open at one section, scrolled to it."""
        self.toggle_palette(True)
        if title in self._sections and not self._sections[title][2].winfo_manager():
            self.toggle_section(title)
        self.win.update_idletasks()
        try:
            f = self._sections[title][0]
            self._pal_cv.yview_moveto(
                f.winfo_y() / float(max(1, self._palette.winfo_height())))
        except (KeyError, tk.TclError):
            pass

    def _build_menus(self):
        """The window's menu bar: every command, with its key, where you'd
        look for it.  Toggles carry a tick, read afresh each time a menu
        opens."""
        bar = tk.Menu(self.win, tearoff=0)
        self._menus = {}
        self._menu_checks = []           # [(var, its state now)]
        self._menu_labels = []           # [(menu, index, its label now)]

        def menu(title, parent=bar):
            m = tk.Menu(parent, tearoff=0, postcommand=self._sync_menus)
            parent.add_cascade(label=title, menu=m)
            self._menus[title] = m
            return m

        def cmd(m, label, k, fn, live=None):
            m.add_command(label=label, accelerator=keys.kbd(k), command=fn)
            if live is not None:
                self._menu_labels.append((m, m.index("end"), live))

        def check(m, label, k, fn, get, live=None):
            v = tk.BooleanVar(self.win, value=bool(get()))
            m.add_checkbutton(label=label, accelerator=keys.kbd(k),
                              variable=v, command=fn)
            self._menu_checks.append((v, get))
            if live is not None:
                self._menu_labels.append((m, m.index("end"), live))

        m = menu("Session")
        cmd(m, "Back to Step 4", "Ctrl+=", self.to_step4)
        cmd(m, "Save", "Ctrl+S", self.save)
        m.add_separator()
        cmd(m, "Read Pro Tools edits…", "", self.read_pro_tools_back)
        m.add_separator()
        cmd(m, "Close", "", self.close)

        m = menu("Edit")
        cmd(m, "Undo", "Ctrl+Z", self.app._s4_undo)
        cmd(m, "Redo", "Ctrl+Shift+Z", self.app._s4_redo)
        m.add_separator()
        cmd(m, "Delete selection", "Del", self._delete_key)
        cmd(m, "Delete, leave the time", "Shift+Del",
            lambda: self.delete_range(lift=True))
        cmd(m, "Split", "B", self.split)
        cmd(m, "Cut ½ s out", "C", self.cut_out)
        cmd(m, "Heal cut", "H", self.heal)
        m.add_separator()
        cmd(m, "Start to insertion point", "A", lambda: self.set_point("in"))
        cmd(m, "End to insertion point", "S", lambda: self.set_point("out"))
        cmd(m, "Fade in to insertion point", "D",
            lambda: self.fade_to_playhead("in"))
        cmd(m, "Fade out from insertion point", "G",
            lambda: self.fade_to_playhead("out"))
        cmd(m, "Fade", "F", self.apply_fade)
        m.add_separator()
        cmd(m, "Nudge earlier", ",", lambda: self.nudge(-1))
        cmd(m, "Nudge later", ".", lambda: self.nudge(1))
        cmd(m, "Nudge later by default gap", "/", self.nudge_gap)
        sub = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Nudge by", menu=sub)
        self._nudge_var = tk.DoubleVar(self.win, value=_MONITOR["nudge_s"])
        for v in NUDGES:
            sub.add_radiobutton(
                label="{:g} s".format(v) if v >= 1 else "{:g} ms".format(v * 1000),
                variable=self._nudge_var, value=v,
                command=lambda v=v: self._nudge_from_menu(v))
        m.add_separator()
        check(m, "Snap", "Shift+G", self.toggle_snap, lambda: self.snap_key.on)
        m.add_separator()
        cmd(m, "Accept & next", "Ctrl+Enter", self.accept_next)
        m.add_separator()
        cmd(m, "Find in script", "Ctrl+F", self.find_text)
        cmd(m, "Find in recording", "Ctrl+Shift+F", self.find_in_recording)
        m.add_separator()
        cmd(m, "Default gap and fades…", "",
            lambda: self.show_palette_at("EDIT"))

        m = menu("Transport")
        cmd(m, "Play / Stop", "Space", self.toggle_play)
        cmd(m, "Stop  (again: back to start)", "0", lambda: self.stop(key=True))
        cmd(m, "Return to zero", "Home", self.return_to_zero)
        m.add_separator()
        cmd(m, "Slower", "[", lambda: self.step_rate(-1))
        cmd(m, "Faster", "]", lambda: self.step_rate(1))
        m.add_separator()
        check(m, "Pre-roll", "Ctrl+K", self.toggle_preroll,
              lambda: self.preroll_key.on,
              live=lambda: self.preroll_key.lbl.cget("text") or "Pre-roll")
        cmd(m, "Longer pre-roll", "", lambda: self.step_preroll(1))
        cmd(m, "Shorter pre-roll", "", lambda: self.step_preroll(-1))

        m = menu("Monitor")
        check(m, "Normalize", "", self.toggle_normalize, lambda: self.norm_key.on)
        check(m, "Insertion follows playback", "Shift+N", self.toggle_return,
              lambda: self.return_key.on)
        check(m, "Follow playhead", "Shift+F", self.toggle_follow,
              lambda: self.follow_key.on)
        check(m, "Script follows words", "Alt+F", self.toggle_script_follow,
              lambda: self.script_key.on)
        check(m, "Script holds its row", "Shift+Alt+F", self.toggle_script_row,
              lambda: self.script_row_key.on)
        check(m, "Skip edits", "Shift+S", self.toggle_skip_cuts,
              lambda: self.skip_key.on)

        m = menu("Spot")
        cmd(m, "Music inflection", "M",
            lambda: self.drop_marker("music_inflection"))
        cmd(m, "SFX", "X", lambda: self.drop_marker("sfx"))
        cmd(m, "Note", "N", lambda: self.drop_marker("note"))

        m = menu("View")
        check(m, "Show surrounding audio", "Enter", self.toggle_view,
              lambda: self.view_key.on)
        check(m, "Script only", "Alt+S", self.toggle_script_only,
              lambda: self.script_only_key.on)
        check(m, "Script key", "", self.toggle_script_key,
              lambda: bool(self._script_key[2].winfo_manager()))
        check(m, "Palette", "Alt+P", self.toggle_palette, self.palette_shown)
        m.add_separator()
        cmd(m, "Larger script text", "Ctrl+Shift+.",
            lambda: self.set_script_size(self._script_pt + 1))
        cmd(m, "Smaller script text", "Ctrl+Shift+,",
            lambda: self.set_script_size(self._script_pt - 1))
        cmd(m, "Reset script text size", "",
            lambda: self.set_script_size(SCRIPT_PT))
        cmd(m, "Reset script margins", "", self.reset_script_margins)
        m.add_separator()
        cmd(m, "Zoom in", "T", lambda: self.zoom(1.5))
        cmd(m, "Zoom out", "R", lambda: self.zoom(1 / 1.5))
        cmd(m, "Zoom out full", "Alt+A", self.fit)
        m.add_separator()
        cmd(m, "Previous pull", "←", lambda: self._neighbour(-1))
        cmd(m, "Next pull", "→", lambda: self._neighbour(1))

        m = menu("Transcript")
        cmd(m, "Transcribe again", "", self._refine_again,
            live=lambda: self.refine_key.lbl.cget("text"))
        cmd(m, "Model and progress…", "",
            lambda: self.show_palette_at("TRANSCRIPT"))
        m.add_separator()
        # For a cut made before the matcher was put right, or left on a draft.
        cmd(m, "Match the script again…", "", self.match_again)

        m = menu("Help")
        cmd(m, "Mouse and speakers…", "",
            lambda: self.show_palette_at("MOUSE  ·  SPEAKERS"))

        self.win.config(menu=bar)
        self.menubar = bar

    def _nudge_from_menu(self, v):
        self.set_nudge(v)
        for k, b in self.nudge_keys.items():
            b.set_on(k == v)

    def _sync_menus(self):
        """Each tick and changing label as things are now, as a menu opens."""
        for v, get in self._menu_checks:
            try:
                v.set(bool(get()))
            except tk.TclError:
                pass
        for m, i, live in self._menu_labels:
            text = live()
            try:
                m.entryconfigure(i, label=text or "Transcribe again",
                                 state="normal" if text else "disabled")
            except tk.TclError:
                pass
        try:
            self._nudge_var.set(_MONITOR["nudge_s"])
        except tk.TclError:
            pass

    def _show_legend(self):
        """Swatches for the speakers on the track, refreshed as they change."""
        for w in self._legend_items:
            self.legend.remove(w)
            w.destroy()
        self._legend_items = []
        for name, col in self._token_tints.items():
            f = tk.Frame(self.legend, bg=SURF)
            tk.Label(f, bg=col, width=2, height=1, bd=0).pack(
                side="left", padx=(0, 3), pady=3)
            tk.Label(f, text=name, font=(FB[0], 10), bg=SURF,
                     fg=TEXT).pack(side="left", padx=(0, 8))
            self.legend.add(f)
            self._legend_items.append(f)
        self._bind_palette_wheel(self.legend)

    def _layout_prefs(self):
        prefs = getattr(self.app, "_prefs", None)
        return prefs if isinstance(prefs, dict) else None

    def _restore_layout(self, tries=40):
        """Put the dividers where they were last time (fractions of the
        window), or at the defaults -- once the window has its size (a
        zoomed window is a sliver until it is mapped)."""
        if self._closed:
            return
        self.win.update_idletasks()
        if self._outer.winfo_height() < 300 and tries > 0:
            self.win.after(50, lambda: self._restore_layout(tries - 1))
            return
        lay = (self._layout_prefs() or {}).get("assembly_layout") or {}
        try:
            h = max(1, self._outer.winfo_height())
            shown = self.palette_shown()
            self._outer.sash_place(1 if shown else 0, 0,
                                   int(h * lay.get("track", 0.42)))
            if shown:
                self._pal_fit_h = None
                self._fit_palette()
        except (tk.TclError, TypeError, ValueError, AttributeError):
            pass

    def _save_layout(self):
        prefs = self._layout_prefs()
        if prefs is None:
            return
        try:
            h = max(1, self._outer.winfo_height())
            prefs["assembly_layout"] = {
                "v":      LAYOUT_V,
                "track":  self._outer.sash_coord(
                    1 if self.palette_shown() else 0)[1] / float(h)}
        except tk.TclError:
            return
        save = getattr(self.app, "_save_prefs", None)
        if callable(save):
            save()

    def to_step4(self):
        """Back to Step 4's cards; Ctrl+= there comes back here, like Pro
        Tools' Edit / Mix toggle."""
        self.stop()
        try:
            self.app.deiconify()
            self.app.lift()
            self.app.focus_force()
        except tk.TclError:
            pass

    def save(self):
        """Save the session, exactly as the header's SAVE (Ctrl+S) does."""
        self.app._quick_save([self.save_key.lbl])

    # ── Model ────────────────────────────────────────────────────────────
    def schedule_refresh(self):
        """Step 4 changed; rebuild once the burst of edits settles."""
        if self._closed:
            return
        if self._refresh_after is not None:
            try:
                self.win.after_cancel(self._refresh_after)
            except tk.TclError:
                pass
        self._refresh_after = self.win.after(250, self.refresh)

    def refresh(self):
        """Re-lay the cut from Step 4's current state, keeping every
        loaded buffer that still covers its pull."""
        if self._refresh_after is not None:
            try:
                self.win.after_cancel(self._refresh_after)
            except tk.TclError:
                pass
        self._refresh_after = None
        self._layout()
        self._sync_source()
        clips = self.clips
        self.audio.keep_only({c.order for c in clips})
        self.cut_audio.keep_only({c.order for c in clips})
        self._env = {o: v for o, v in self._env.items() if o in self._by_order}
        self._gain = {o: v for o, v in self._gain.items() if o in self._by_order}
        self._sil = {o: v for o, v in self._sil.items() if o in self._by_order}
        if self.sel_order is not None and \
                not any(c.order == self.sel_order for c in clips):
            self.sel_order = None
        if self._range is not None and self._clip(self._range[0]) is None:
            self._range = None
        self._sync_region_range()
        self._show_default_gap()
        self._show_other_reading()
        self._render_script()
        self._queue_loads()
        self.redraw()
        self._update_status()
        changed = getattr(self.app, "_coverage_changed", None)
        if changed is not None:
            changed()

    def _layout(self, overrides=None):
        """Lay the cut out from Step 4's state, with an edit that is still
        being dragged (`overrides`: order -> result fields) laid over it.
        A drag reuses the export inputs it started with; layout itself is
        a millisecond, so the track follows the mouse."""
        app = self.app
        if overrides is None or self._inputs is None:
            self._inputs = app._collect_export_inputs()[:2]
        edited, int_assets = self._inputs
        if overrides:
            edited = [dict(r, **overrides[r.get("order")])
                      if r.get("order") in overrides else r for r in edited]
        placed, _skipped, part_starts = engines.layout_timeline(
            edited, app.gap_var.get(), LAYOUT_SR, int_assets,
            fade_secs=self._default_fades())
        # Spotting marks ride on the finished cut's placement.
        marks = engines.place_markers(placed, LAYOUT_SR)
        cut_placed = placed              # the finished cut, before opening up
        self._shifts = []
        if self.excised:
            placed, part_starts, self._shifts = _open_up(
                placed, part_starts, LAYOUT_SR)
        by_order = {r.get("order"): r for r in app.results}
        review   = set(app.REVIEW_STATUSES) | {"provisional"}
        host_lc  = HOST_NAME.lower()

        # What each edge gets on the one track, joined as the AAF joins
        # them: per piece ((kind, seconds), (kind, seconds)) -- "x" half a
        # crossfade's length, "f" a fade in or out.
        # From the finished cut, in both views: a cut is the same crossfade
        # with the surrounding audio shown, its two sides reaching into the
        # dimmed audio by the tape each borrows.
        flat = [(p, f) for e in cut_placed
                for p, f in zip(e["pieces"], e.get("fades") or
                                [(0, 0)] * len(e["pieces"]))]
        flat_order = sorted(range(len(flat)), key=lambda n: flat[n][0][0])
        joins = engines.join_fades([flat[n][0] for n in flat_order],
                                   [flat[n][1] for n in flat_order])
        shape_of = {}
        for pos, n in enumerate(flat_order):
            head, tail = joins[pos], joins[pos + 1]
            shape_of[n] = (
                ("x", head[1] / float(LAYOUT_SR), head[2] / float(LAYOUT_SR))
                if head[0] == "x" else ("f", head[2] / float(LAYOUT_SR)),
                ("x", tail[1] / float(LAYOUT_SR), tail[2] / float(LAYOUT_SR))
                if tail[0] == "x" else ("f", tail[1] / float(LAYOUT_SR)))
        flat_n = 0

        old_by = {o.order: o for o in self.clips}
        clips = []
        for e in placed:
            res = by_order.get(e["res"].get("order"), e["res"])
            if res.get("is_vo"):
                kind, path = "vo", (e["paths"][0] if e["paths"] else None)
            else:
                kind = "host" if res.get("token", "").lower() == host_lc else "int"
                # The same reference Step 4 plays: the transcription mix
                # for a multi-file token, else the token's own file.
                # A recording shared with another token is on its own
                # file's clock, so the fallback is one that is not.
                _own = next((p for p, s in zip(e["paths"], e.get("starts") or ())
                             if not s), e["paths"][0])
                path = next((p for p in (res.get("source_audio"),
                                         res.get("source_video"),
                                         _own)
                             if p and os.path.isfile(p)), None)
            c = _Clip(e, res, LAYOUT_SR, kind,
                      res.get("status", "") in review, path)
            c.shapes = [shape_of[flat_n + k] for k in range(len(e["pieces"]))]
            flat_n += len(e["pieces"])
            old = old_by.get(c.order)
            if old is not None:
                c.load_error = old.load_error
                if old.words is not None:
                    c.words = old.words if old.pieces == c.pieces \
                        else self._map_words(c, load=False)
            clips.append(c)

        # A colour per speaker: VO and the host keep theirs; interview
        # tokens take the palette in alphabetical order.
        toks = sorted({c.res.get("token", "?") for c in clips
                       if c.kind == "int"})
        tints = {"VO": _C_VO} if any(c.kind == "vo" for c in clips) else {}
        tints.update((t, _TOKEN_COLOURS[i % len(_TOKEN_COLOURS)])
                     for i, t in enumerate(toks))
        if any(c.kind == "host" for c in clips):
            tints[HOST_NAME.upper()] = _C_HOST
        for c in clips:
            c.tint = tints["VO"] if c.kind == "vo" else (
                _C_HOST if c.kind == "host" else tints[c.res.get("token", "?")])
        if tints != self._token_tints:
            self._token_tints = tints
            if hasattr(self, "legend"):
                self._show_legend()

        self.clips   = clips
        self._by_order = {c.order: c for c in clips}
        self._starts = [c.start for c in clips]
        self.joints  = self._find_joints(clips)
        self.total_s = clips[-1].end if clips else 0.0
        names = {p.get("index"): p.get("name", "") for p in (app.parts or [])}
        # A plain (monolog) script has no parts, so nothing to flag.
        self.part_marks = [] if app._monolog else sorted(
            (sa / float(LAYOUT_SR), names.get(pi, ""))
            for pi, sa in part_starts.items())
        if clips:
            self.total_s = max(c.vis_hi for c in clips)
        self._cut_clips(cut_placed, clips)
        self._set_play_spans()
        self.markers = [dict(m, t=_to_open(m["pos"] / float(LAYOUT_SR),
                                           self._shifts))
                        for m in marks]
        if self.sel_marker is not None and not any(
                (m["order"], m["index"]) == self.sel_marker for m in self.markers):
            self.sel_marker = None

    @staticmethod
    def _find_joints(clips):
        """Where a monolog's cut skips over tape: every join, inside a pull
        or between two, whose two sides are not continuous in the one
        recording -- the false starts and talk taken out, or a pickup
        brought in from elsewhere in the read."""
        joints, prev = [], None          # prev: (path, source end)
        for c in clips:
            if c.kind != "vo" or not c.res.get("monolog"):
                prev = None
                continue
            for tl, du, si in c.pieces:
                if prev is not None and (prev[0] != c.play_path
                                         or abs(si - prev[1]) >= CUT_SHOW_S):
                    joints.append({"t": tl, "order": c.order, "path": c.play_path,
                                   "a": prev[1], "b": si,
                                   "same": prev[0] == c.play_path})
                prev = (c.play_path, si + du)
        return joints

    def _joint_text(self, j):
        if not j["same"]:
            return "⇄ other file"
        if j["b"] < j["a"]:
            return "↶ pickup"
        return "✂ {}".format(_fmt_tc(j["b"] - j["a"]).split(".")[0]
                                   if j["b"] - j["a"] >= 60
                                   else "{:.1f}s".format(j["b"] - j["a"]))

    def _joint_at(self, x, y):
        y0, y1 = self._track_box()
        if not (y1 <= y <= y1 + self._gap_h + 2):
            return None
        near = min(getattr(self, "joints", ()), default=None,
                   key=lambda j: abs(x - self._x(j["t"])))
        if near is None:
            return None
        half = self._measure(self._joint_text(near)) / 2.0 + 4
        return near if abs(x - self._x(near["t"])) <= half else None

    def _show_joint(self, j):
        """The status line for a hovered cut: how much tape went and what
        was said on it."""
        c = self._clip(j["order"])
        if not j["same"]:
            self.status.config(fg=TEXT, text="Joins two recordings here  ·  "
                               "now from {}".format(os.path.basename(j["path"] or "")))
            return
        a, b = sorted((j["a"], j["b"]))
        words = self._raw_words(c) if c is not None else []
        said = " ".join(str(w.get("text", w.get("word", ""))).strip()
                        for w in words or ()
                        if isinstance(w, dict) and a <= float(w.get("start", -1)) < b)
        head = ("Pickup from later in the read ({} → {})".format(
                    secs_tc(b), secs_tc(a)) if j["b"] < j["a"] else
                "Cut here: {:.1f}s of the read ({} → {})".format(
                    b - a, secs_tc(a), secs_tc(b)))
        if j["b"] < j["a"]:
            said = ""
        self.status.config(fg=TEXT, text=head + (
            "  ·  “{}”".format(said[:220] + ("…" if len(said) > 220 else ""))
            if said else ""))

    def _queue_loads(self):
        """Fetch every pull whose loaded audio no longer covers it,
        nearest the middle of the view first."""
        self._queue_words()
        mid = self.view0 + self._span() / 2.0
        todo = []
        for c in self.clips:
            if not c.play_path or c.order in self._loading:
                continue
            buf = self.audio.buffer(c.order)
            if buf is not None:
                path, t0, pcm = buf
                end = t0 + len(pcm) / float(PLAY_SR)
                if path == c.play_path and \
                        t0 <= max(0.0, c.need_lo) + 1e-6 and \
                        (end >= c.need_hi - 1e-6 or
                         self._file_end.get(path, float("inf")) <= end + 1e-3):
                    if c.words is None:
                        todo.append(c)
                    continue
            todo.append(c)
        todo.sort(key=lambda c: abs((c.start + c.end) / 2.0 - mid))
        for c in todo:
            self._loading.add(c.order)
            self._pool.submit(self._load_clip, c)
        self._show_loading()

    def _load_clip(self, c):
        """Worker thread: audio, envelope and words for one pull."""
        if self._closed:
            return
        try:
            buf = self.audio.buffer(c.order)
            if buf is not None and buf[0] == c.play_path and \
                    buf[1] <= max(0.0, c.need_lo) and \
                    buf[1] + len(buf[2]) / float(PLAY_SR) >= c.need_hi:
                path, t0, pcm = buf
            else:
                path = c.play_path
                t0   = max(0.0, c.need_lo - HANDLE_S)
                want = (c.need_hi + HANDLE_S) - t0
                pcm  = engines.extract_pcm_range(path, t0, want, PLAY_SR)
                if len(pcm) < (want - 0.05) * PLAY_SR:
                    # Ran off the end of the file: a trim stops there.
                    self._file_end[path] = t0 + len(pcm) / float(PLAY_SR)
            blk = PLAY_SR // ENV_HZ
            n   = len(pcm) // blk
            env = (np.abs(pcm[:n * blk].reshape(n, blk)).max(axis=1)
                   .astype(np.float32) / 32768.0) if n else \
                np.zeros(1, np.float32)
            words = self._map_words(c)
            sil = _silence_edges(pcm, t0)
        except Exception as exc:
            msg = str(exc).splitlines()[0] if str(exc) else repr(exc)
            self.app._ui(lambda: self._on_load_failed(c, msg))
            return
        self.app._ui(lambda: self._on_loaded(c, path, t0, pcm, env, words, sil))

    def _file_words(self, path, load=True):
        """A whole file's transcript: the second pass's as it comes in, else
        what is saved.  None when that is not parsed yet and `load` is False
        (the UI thread never waits on a parse)."""
        live = getattr(self.app, "_refine_words", None)
        words = live(path) if live is not None else None
        if words:
            return words
        words = self._words_memo.get(path)
        if words is None and load:
            with self._words_lock:
                words = self._words_memo.get(path)
                if words is None:
                    try:
                        words = (engines.cache_load(path)
                                 or engines.pb_transcript_load(path)[0] or [])
                    except Exception:
                        words = []
                    self._words_memo[path] = words
        return words

    def _raw_words(self, c, load=True):
        """The transcript behind a pull: its file's whole transcript when
        there is one (the text shows the tape around the pull as well), else
        the pull's own windowed words, else a Pull Quotes session's.  None
        when none of that is to hand yet and `load` is False."""
        words = self._file_words(c.play_path, load) if c.play_path else []
        if words:
            return words
        own = c.res.get("words")
        if own:
            return own
        if words is None:
            return None
        pq = (getattr(self.app, "_pq_session_data", None) or {}).get(
            c.res.get("token"))
        return (pq or {}).get("transcript") or []

    def _map_words(self, c, load=True):
        """The transcript words the pull keeps, on the timeline."""
        words = self._raw_words(c, load)
        if words is None:
            return None
        return [(u[0], u[1], u[4]) for u in _kept_units(c, words)]

    def _queue_words(self):
        """Parse each file's transcript ahead of the audio, so the text is
        there at once; the audio takes a while longer."""
        for path in {c.play_path for c in self.clips if c.play_path}:
            if path not in self._words_memo and path not in self._words_queued:
                self._words_queued.add(path)
                self._pool.submit(self._load_words, path)

    def _load_words(self, path):
        """Worker thread."""
        if self._closed:
            return
        self._file_words(path)
        self.app._ui(lambda: self._on_words_parsed(path))

    def _on_words_parsed(self, path):
        if self._closed:
            return
        self._words_queued.discard(path)
        self._remap_words(path)

    def _remap_words(self, path):
        t0, t1 = self.view0, self.view0 + self._span()
        for c in self.clips:
            if c.play_path == path:
                words = self._map_words(c, load=False)
                if words is not None:
                    if c.start <= t1 and c.end >= t0 and words != c.words:
                        self._words_moved = True
                    c.words = words
        self._schedule_tx_render()

    def transcript_changed(self, path):
        """The second pass brought more words for this file (refine.py)."""
        if self._closed:
            return
        self._words_memo.pop(path, None)     # what is saved has changed too
        self._words_queued.discard(path)
        self._remap_words(path)
        self._queue_words()

    def show_refine_status(self):
        """The TRANSCRIPT panel, as the second pass stands: the button, a bar
        while it runs, and the line under the track that is always in view."""
        if self._closed:
            return
        app = self.app
        fn = getattr(app, "_refine_status", None)
        text = fn() if fn is not None else ""
        held = getattr(app, "_refine_held", None)
        held = held() if held is not None else False
        running = getattr(app, "_refine_running", None)
        running = running() if running is not None else False
        fn = getattr(app, "_refine_progress", None)
        frac = fn() if fn is not None else None
        changed = False
        try:
            label = "Cancel refining" if running else \
                "Refine with {}".format(engines.get_active_model_size())
            if label != self.refine_key.lbl.cget("text"):
                self.refine_key.set_text(label)
                changed = True
            self.refine_key.set_on(running)
            self.refine_bar.set(frac or 0.0 if running else 0.0, 1.0)
            self.tx_status.config(fg=TEXT if running or held else SUB)
            if text != self.tx_status.cget("text"):
                self.tx_status.config(text=text)
                changed = True
            if held and self.recut_key is None:
                self.recut_key = _KeyButton(self.tx_flow, "Update the cut", "",
                                            self.update_the_cut)
                self.tx_flow.add(self.recut_key.frame)
                changed = True
            elif not held and self.recut_key is not None:
                self.tx_flow.remove(self.recut_key.frame)
                self.recut_key.frame.destroy()
                self.recut_key = None
                changed = True
            if changed:
                self.tx_flow._reflow()
            self._show_loading()
        except tk.TclError:
            return
        if running != self._tx_fading:
            self._schedule_tx_render()

    def show_coverage(self, found):
        """The TRANSCRIPT panel's word on whether the whole script is in the
        cut (a narrator's read; `found` is None for anything else).  Lit when
        lines are missing; a click lists them."""
        if self._closed:
            return
        try:
            if found is None:
                if self.cov_key is not None:
                    self.tx_flow.remove(self.cov_key.frame)
                    self.cov_key.frame.destroy()
                    self.cov_key = None
                    self.tx_flow._reflow()
                return
            missing = sum(1 for d in found if d.get("kind") != "reworded")
            left = getattr(self.app, "_cov_left", 0)
            text = ("Script: {} line{} missing".format(
                        missing, "" if missing == 1 else "s") if missing else
                    "Script: listening to the cut" if left else
                    "Script: all in the cut")
            if self.cov_key is None:
                self.cov_key = _KeyButton(
                    self.tx_flow, text, "",
                    lambda: self.app._coverage_show(self.win))
                self.tx_flow.add(self.cov_key.frame)
            elif text != self.cov_key.lbl.cget("text"):
                self.cov_key.set_text(text)
                self.tx_flow._reflow()
            self.cov_key.set_on(bool(missing))
        except tk.TclError:
            pass

    def match_again(self):
        """Match every pull against the transcripts as they stand now and
        offer the ones that come out differently."""
        fn = getattr(self.app, "_refine_match_again", None)
        if fn is not None:
            fn()

    def _refine_again(self):
        """The TRANSCRIPT panel's button: start a pass, or cancel the one running."""
        running = getattr(self.app, "_refine_running", None)
        fn = getattr(self.app, "_refine_cancel" if running and running()
                     else "_refine_again", None)
        if fn is not None:
            fn()

    def update_the_cut(self):
        """Take the monolog's new cut, from the refined transcript."""
        kept, rest = self.app._refine_cut_counts()
        what = ("All {} pulls have been worked on, so they all stay as they "
                "are.  This only adds any lines of the script not in the cut "
                "yet.".format(kept) if not rest else
                "The {} you have edited, accepted, marked or ignored stay exactly "
                "as they are, and the other {} take the new cut.".format(kept, rest))
        if not messagebox.askyesno(
                "Update the cut",
                "Cut the read again from the refined transcript?\n\n{}\n\n"
                "The undo history starts over.".format(what),
                parent=self.win):
            return
        self.app._refine_update_the_cut()

    def busy(self):
        """Mid-gesture or listening: not the moment for the cut to shift."""
        return bool(self._playing or self._drag is not None
                    or self._tdrag is not None or self._rename is not None)

    def capture_place(self):
        """Where the insertion point, the playhead and the highlight are in
        the audio, for a background change to the cut to keep them on it."""
        def at(t):
            c = self._clip_at(t)
            src = c.src_at(t) if c is not None else None
            return (c.order, src) if src is not None else None
        r = self._range
        return {"insert": (at(self.insert), self.insert),
                "playhead": (at(self.playhead), self.playhead),
                "range": None if r is None else (r[0], (at(r[1]), r[1]), (at(r[2]), r[2])),
                "text": r is not None and r == self._tx_range,
                "view": self.view0 - self.playhead}

    def restore_place(self, place):
        if place is None or self._closed:
            return

        def back(entry):
            anchor, fallback = entry
            if anchor is not None:
                c = self._clip(anchor[0])
                for tl, du, si in (c.pieces if c is not None else ()):
                    if si <= anchor[1] < si + du:
                        return tl + anchor[1] - si
            return max(0.0, min(fallback, self.total_s))
        self.insert = back(place["insert"])
        self.playhead = back(place["playhead"])
        r = place["range"]
        if r is not None and self._clip(r[0]) is not None:
            self._range = (r[0], back(r[1]), back(r[2]))
            if place["text"]:
                self._tx_range = self._range
            self._sync_region_range()
        self.view0 = self.playhead + place["view"]
        self.redraw()

    # ── The place kept between sessions ──────────────────────────────────
    def view_state(self, open_=False):
        """Where the window is, to come back to: the insertion point (as a
        moment of a pull's audio, so an edit elsewhere doesn't move it, and
        as time in the finished cut), how far across the screen it sits,
        the zoom, the selected pull, the surrounding audio shown or not, the
        script's scroll, and whether the window was open."""
        c = self._clip_at(self.insert)
        src = c.src_at(self.insert) if c is not None else None
        try:
            script = float(self.text.yview()[0])
        except (tk.TclError, AttributeError):
            script = 0.0
        return {"open": bool(open_), "excised": bool(self.excised),
                "pps": float(self.pps),
                "insert": [c.order, src] if src is not None else None,
                "insert_cut": float(self._to_cut_t(self.insert)),
                "x": float((self.insert - self.view0) * self.pps),
                "sel": self.sel_order, "script": script}

    def apply_view_state(self, st):
        """Come back to a view_state()."""
        if self._closed or not isinstance(st, dict):
            return
        self._restored = True
        if bool(st.get("excised")) != self.excised:
            self.excised = bool(st.get("excised"))
            self.refresh()
        try:
            self.pps = min(max(float(st.get("pps") or self.pps), self._min_pps()),
                           MAX_PPS)
        except (TypeError, ValueError):
            pass
        t = None
        anchor = st.get("insert")
        if isinstance(anchor, (list, tuple)) and len(anchor) == 2:
            c = self._clip(anchor[0])
            for tl, du, si in (c.pieces if c is not None else ()):
                if si <= anchor[1] < si + du:
                    t = tl + anchor[1] - si
                    break
        if t is None:
            try:
                t = self._to_open_t(float(st.get("insert_cut") or 0.0))
            except (TypeError, ValueError):
                t = 0.0
        self.insert = self.playhead = max(0.0, min(t, self.total_s))
        try:
            x = float(st.get("x", self._span() * 0.1 * self.pps))
        except (TypeError, ValueError):
            x = 0.0
        self.view0 = self.insert - x / self.pps
        if st.get("sel") is not None and self._clip(st["sel"]) is not None:
            self.select(st["sel"])
        self.redraw()
        self._show_monitor()
        self._update_status()
        frac = st.get("script")
        if isinstance(frac, (int, float)):
            # The text is laid out a moment after the track.
            self._touched_at = time.monotonic()
            self.win.after(250, lambda: self._closed or
                           self.text.yview_moveto(float(frac)))

    def _view_key(self):
        key = getattr(self.app, "_assembly_view_key", None)
        return key() if callable(key) else None

    def keep_view(self, open_=False):
        """The place into the prefs, for this episode."""
        prefs, key = self._layout_prefs(), self._view_key()
        if prefs is None or not key or self._closed:
            return
        views = prefs.get("assembly_views")
        if not isinstance(views, dict):
            views = prefs["assembly_views"] = {}
        views.pop(key, None)
        views[key] = self.view_state(open_)        # newest last
        while len(views) > VIEWS_KEPT:
            views.pop(next(iter(views)))
        _keep_monitor(prefs, self._rate)

    def restore_kept_view(self):
        """At open: this episode's place as it was left, if there is one."""
        prefs, key = self._layout_prefs(), self._view_key()
        st = ((prefs or {}).get("assembly_views") or {}).get(key) if key else None
        if st:
            self.apply_view_state(st)

    def restore_view(self, pps, view0, playhead):
        """After the window is opened afresh over a new cut."""
        if self._closed:
            return
        self.pps, self.view0 = pps, view0
        self.playhead = self.insert = max(0.0, min(playhead, self.total_s))
        self.redraw()

    def _on_loaded(self, c, path, t0, pcm, env, words, sil=()):
        self._loading.discard(c.order)
        if self._closed:
            return
        live = next((x for x in self.clips if x.order == c.order), None)
        if live is None or live.play_path != path:
            self._show_loading()
            return
        self.audio.put(c.order, path, t0, pcm)
        self.cut_audio.put(c.order, path, t0, pcm)
        self._gain[c.order] = _norm_gain(pcm)
        self._apply_gains()
        self._env[c.order] = (t0, env)
        self._sil[c.order] = list(sil)
        live.words = words if live.pieces == c.pieces else None
        if live.words is None:
            live.words = self._map_words(live)
        # Fill the lane with typical speech, not the loudest transient.
        if len(env):
            p = float(np.percentile(env, 99.5))
            if p > self._env_scale:
                self._env_scale = p
        self._show_loading()
        if not self._dirty:
            self._dirty = True
            self.win.after(120, self._redraw_if_dirty)

    def _on_load_failed(self, c, msg):
        self._loading.discard(c.order)
        live = self._clip(c.order)
        if live is not None:
            live.load_error = msg
        self._show_loading()
        self._dirty = True
        self.win.after(120, self._redraw_if_dirty)

    def _redraw_if_dirty(self):
        if self._dirty and not self._closed:
            self._dirty = False
            self.redraw()

    def _show_loading(self):
        n = len(self._loading)
        fn = getattr(self.app, "_refine_short", None)
        refine = fn() if fn is not None else ""
        self.load_lbl.config(
            text="Loading audio … {} pulls to go".format(n) if n else "")
        self._show_tx_strip(refine)

    def _show_tx_strip(self, text):
        """The transport strip's readout of a transcription pass: its few
        words and a bar; away when none runs."""
        if not text:
            if self.tx_strip.winfo_manager():
                self.tx_strip.pack_forget()
            return
        app = self.app
        fn = getattr(app, "_refine_progress", None)
        frac = fn() if fn is not None else None
        if frac is None:
            fn = getattr(app, "_refine_draft_progress", None)
            frac = fn() if fn is not None else None
        if text != self.tx_strip_lbl.cget("text"):
            self.tx_strip_lbl.config(text=text)
        self.tx_strip_bar.set(frac or 0.0, 1.0)
        if not self.tx_strip.winfo_manager():
            self.tx_strip.pack(side="right", padx=(0, 12), before=self._transport)

    # ── Script pane ──────────────────────────────────────────────────────
    def _build_line(self, r, c, fade):
        script = (r.get("quote_text") or "").strip()
        only = _MONITOR["script_only"] and bool(script)
        if c is None:                    # in the script, not in the cut
            if r.get("status") in ("not_run", "provisional"):
                return _Line(script, [])  # the first pass hasn't got to it
            tok = _Tok(0, len(script), None, None, None, None, False, None)
            return _Line(script, [tok] if script else [],
                         [(script, None if only else "txstruck")])
        words = self._raw_words(c, load=False)
        # Most pulls are as they were: words coming in or an edit changes a few.
        # A file's words are a new list whenever they change.
        kept = self._line_memo.get(c.order)
        if kept is not None and kept[0] is words and kept[1] == script \
                and kept[2] == c.pieces and kept[3] == (fade, only):
            return kept[4]
        units = _kept_units(c, words) if words else []
        if not units:
            line = _Line(script, [])     # nothing heard yet to set it against
        elif not script:
            line = _plain_line(units, fade)
        else:
            # Lining them up is the dearest part, and a shifted pull says what
            # it said before.
            said = tuple(_norm_word(u[4]) for u in units)
            memo = self._align_memo.get(c.order)
            if memo is None or memo[0] != script or memo[1] != said:
                memo = self._align_memo[c.order] = (script, said, _script_ops(script, said))
            line = _text_line(script, units, memo[2], fade, script_only=only)
        self._line_memo[c.order] = (words, script, c.pieces, (fade, only), line)
        return line

    def _line(self, order):
        return self._tx_lines.get(order)

    def _text_top(self):
        """(pull, characters into it) at the top of the pane."""
        t = self.text
        try:
            idx = t.index("@0,0")
            o = next((g for g in t.tag_names(idx)
                      if g[0] == "o" and g[1:].isdigit()), None)
            if o is None:
                return None
            return o, self._chars(t.tag_ranges(o)[0], idx)
        except (tk.TclError, IndexError):
            return None

    def _chars(self, a, b):
        n = self.text.count(a, b, "chars")
        return (n[0] if isinstance(n, tuple) else n) or 0

    @staticmethod
    def _chunk_args(o, line):
        """A line's runs as Text.insert takes them.  b<order>: where the line
        starts, for finding its words."""
        tag = "o{}".format(o)
        args = []
        for text, style in line.chunks:
            if text:
                args += [text, (tag, "b{}".format(o))
                         + ((style,) if style else ())]
        return args

    def _render_script(self):
        """Bring the text up to date, touching only the pulls whose words
        changed: Tk measures again every line it is handed, and this runs each
        time words come in or an edit lands.  True if any text changed."""
        keep = self._tx_capture()
        was = self._tx_lines
        placed = {c.order: c for c in self.clips}
        names  = {p.get("index"): p.get("name", "") for p in (self.app.parts or [])}
        running = getattr(self.app, "_refine_running", None)
        self._tx_fading = fade = bool(running()) if running is not None else False
        self._tx_lines, self._tx_order, self._tx_seq = {}, [], {}
        solo = bool(self.app._monolog)   # one narrator: nobody to name
        cur_part, speaker = object(), None
        rows, shape = [], []
        for r in sorted(self.app.results, key=lambda r: r.get("order", 0)):
            pi, part = r.get("part_index"), None
            if pi != cur_part and not solo:
                cur_part, speaker = pi, None
                part = names.get(pi) or "Part {}".format(pi)
            o = r.get("order")
            line = self._build_line(r, placed.get(o), fade)
            self._tx_seq[o] = len(self._tx_order)
            self._tx_order.append(o)
            self._tx_lines[o] = line
            who = None
            if line.body:
                who = "VO" if r.get("is_vo") else r.get("token", "")
                if solo or not who or who == speaker:
                    who = None
                else:
                    speaker = who
            rows.append((o, part, who, line))
            shape.append((o, part, who, bool(line.body)))
        if shape == self._tx_shape:
            changed = [(o, line) for o, _p, _w, line in rows if line.body
                       and line.chunks != was[o].chunks]
            if not changed:
                self._tx_restore(keep)
                self._highlight_script(self._order_at(self.playhead), see=False)
                self._mark_selected_in_script()
                return False
            self._patch_lines(changed)
        else:
            self._tx_shape = shape
            self._insert_rows(rows)
        self._cur_order = None
        self._lit_script = self._lit_range = None
        self._tx_restore(keep)
        self._tx_painted = None
        self._highlight_script(self._order_at(self.playhead), see=False)
        self._sel_marked = None
        self._mark_selected_in_script()
        if self._find_bar is not None:
            self._find_run(keep=True)    # the text under the search changed
        return True

    def _insert_rows(self, rows):
        """The whole text, from nothing."""
        t = self.text
        y0 = t.yview()[0]
        top = self._text_top()
        t.config(state="normal")
        t.delete("1.0", "end")
        for o, part, who, line in rows:
            if part is not None:
                t.insert("end", part + "\n", ("part",))
            if not line.body:
                continue
            tag = "o{}".format(o)
            if who is not None:
                t.insert("end", who + "\n", ("tok", tag))
            t.insert("end", *self._chunk_args(o, line))
            t.insert("end", "\n", (tag,))
        t.config(state="disabled")
        t.yview_moveto(y0)
        self._back_to_top(top)

    def _patch_lines(self, changed):
        """New words for these pulls, the rest of the text left alone.  Only a
        pull above the top of the pane can move what is in view."""
        t = self.text
        top = self._text_top()
        t.config(state="normal")
        t.tag_remove("word", "1.0", "end")   # lit by range: those may have moved
        for o, line in changed:
            ends = t.tag_ranges("b{}".format(o))
            t.delete(ends[0], ends[-1])
            t.insert(ends[0], *self._chunk_args(o, line))
        t.config(state="disabled")
        if top is not None and any(
                self._tx_seq[o] <= self._tx_seq.get(int(top[0][1:]), -1)
                for o, _line in changed):
            self._back_to_top(top)

    def _back_to_top(self, top):
        if top is not None:
            try:
                self.text.yview("{}.first + {} chars".format(*top))
            except tk.TclError:
                pass

    def _schedule_tx_render(self):
        """More words: draw them once this burst settles, and not under a
        highlight being dragged."""
        if self._closed or self._tx_render_after is not None:
            return
        self._tx_render_after = self.win.after(100, self._tx_render_now)

    def _tx_render_now(self):
        self._tx_render_after = None
        if self._closed:
            return
        self._mark_view_soon()
        if self._tdrag is not None:
            self._tx_render_after = self.win.after(300, self._tx_render_now)
            return
        changed = self._render_script()
        if self._words_moved:            # the track shows them too
            self.redraw()
        elif changed:
            self._paint_tx_sel()
            self._light_script_word()

    # ── Highlighting the text ────────────────────────────────────────────
    def _tx_capture(self):
        """The highlight's two ends by the audio under them, to survive a
        new drawing of the text (the words may have changed)."""
        if self._tx_anchor is None:
            return None
        out = []
        for o, i in (self._tx_anchor, self._tx_head):
            line = self._tx_lines.get(o)
            if line is None or not line.tokens:
                return None
            i = min(i, len(line.tokens) - 1)
            near = [t for t in line.tokens[i:] + line.tokens[:i][::-1]
                    if t.s0 is not None]
            out.append((o, near[0].s0 if near else None))
        return out

    def _tx_restore(self, kept):
        if kept is None:
            self._tx_anchor = self._tx_head = None
            return
        ends = []
        for o, at in kept:
            line = self._line(o)
            if line is None or not line.tokens:
                self._tx_anchor = self._tx_head = None
                return
            timed = [n for n, t in enumerate(line.tokens) if t.s0 is not None]
            ends.append((o, min(timed, key=lambda n: abs(line.tokens[n].s0 - at))
                         if timed and at is not None else 0))
        self._tx_anchor, self._tx_head = ends

    def _tx_clear(self):
        self._tx_anchor = self._tx_head = self._tx_range = None

    # ── Find in the script (Ctrl+F) ──────────────────────────────────────
    def find_text(self):
        """Ctrl+F: a search field over the script.  Every place the words
        are found is tinted as you type; Enter goes to the next one and
        puts the insertion point on it, Shift+Enter to the one before, Esc
        closes the field."""
        if self._find_bar is not None:
            e = self._find_bar["entry"]
            e.focus_set()
            e.select_range(0, "end")
            return
        self._end_rename(commit=True)
        bar = tk.Frame(self._script_frame, bg=SURF2)
        slaves = self._script_frame.pack_slaves()
        bar.pack(side="top", fill="x", before=slaves[0])
        tk.Label(bar, text="Find", font=(FB[0], 10), bg=SURF2, fg=SUB,
                 padx=8).pack(side="left")
        var = tk.StringVar()
        entry = tk.Entry(bar, textvariable=var, font=(FB[0], 11), bg=BG,
                         fg=TEXT, insertbackground=TEXT, relief="flat",
                         highlightthickness=1, highlightbackground=BORDER,
                         highlightcolor=ACCENT)
        entry.pack(side="left", fill="x", expand=True, pady=4)
        count = tk.Label(bar, text="", font=(FB[0], 10), bg=SURF2, fg=SUB,
                         padx=8)
        count.pack(side="left")
        for sym, fn in (("◂", lambda: self.find_step(-1)),
                        ("▸", lambda: self.find_step(1)),
                        ("✕", self.close_find)):
            b = tk.Label(bar, text=sym, font=(FB[0], 11), bg=SURF3, fg=TEXT,
                         padx=7, pady=1, cursor="hand2")
            b.pack(side="left", padx=(0, 4))
            b.bind("<Button-1>", lambda e, f=fn: f())
        self._find_bar = {"frame": bar, "entry": entry, "var": var,
                          "count": count}

        def step(d):
            self.find_step(d)
            return "break"

        def again(_e):
            entry.select_range(0, "end")
            return "break"
        entry.bind("<Return>", lambda e: step(1))
        entry.bind("<KP_Enter>", lambda e: step(1))
        entry.bind("<Shift-Return>", lambda e: step(-1))
        entry.bind("<Shift-KP_Enter>", lambda e: step(-1))
        entry.bind("<Down>", lambda e: step(1))
        entry.bind("<Up>", lambda e: step(-1))
        entry.bind("<Escape>", lambda e: (self.close_find(), "break")[1])
        for q in ("<Control-f>", "<Control-F>"):
            entry.bind(keys.seq(q), again)
        var.trace_add("write", lambda *_a: self._find_run())
        entry.focus_set()

    def close_find(self):
        bar, self._find_bar = self._find_bar, None
        if bar is None:
            return
        self._find_hits, self._find_at = [], -1
        for tag in ("find", "findcur"):
            self.text.tag_remove(tag, "1.0", "end")
        bar["frame"].destroy()
        (self.src._cv if self.view == "source" and self.src is not None
         else self.cv).focus_set()

    @staticmethod
    def _find_pattern(query):
        """The words typed, as a pattern: any run of spaces or line ends
        between them, and a straight quote for a curly one."""
        out = []
        for part in query.split():
            p = ""
            for ch in part:
                if ch in "'’‘":
                    p += "['’‘]"
                elif ch in '"“”':
                    p += '["“”]'
                elif ch.isalnum():
                    p += ch
                else:
                    p += "\\" + ch if ord(ch) < 128 else ch
            out.append(p)
        return r"\s+".join(out)

    def _find_run(self, keep=False):
        """Tint every place the field's words are in the script.  `keep`:
        the text was redrawn under the search; stay on the hit it was on."""
        bar = self._find_bar
        if bar is None:
            return
        t = self.text
        was = self._find_at if keep else -1
        for tag in ("find", "findcur"):
            t.tag_remove(tag, "1.0", "end")
        self._find_hits, self._find_at = [], -1
        if not keep:
            self._find_placed = False
        pat = self._find_pattern(bar["var"].get())
        if not pat:
            bar["count"].config(text="", fg=SUB)
            return
        n = tk.IntVar(master=t)
        at, more = "1.0", False
        while True:
            try:
                at = t.search(pat, at, stopindex="end", nocase=True,
                              regexp=True, count=n)
            except tk.TclError:
                at = ""
            if not at or n.get() <= 0:
                break
            if len(self._find_hits) >= FIND_MAX:
                more = True
                break
            end = "{}+{}c".format(at, n.get())
            self._find_hits.append((at, t.index(end)))
            t.tag_add("find", at, end)
            at = end
        self._find_more = more
        if not self._find_hits:
            bar["count"].config(text="Not found", fg=ERR)
            return
        if 0 <= was < len(self._find_hits):
            first = was
        else:
            # The first one on show, or the next one down from there.
            top = t.index("@0,0")
            first = next((i for i, (a, _b) in enumerate(self._find_hits)
                          if t.compare(a, ">=", top)), 0)
        self._find_show(first, see=not keep)

    def _find_show(self, i, see=True):
        t = self.text
        self._find_at = i
        a, b = self._find_hits[i]
        t.tag_remove("findcur", "1.0", "end")
        t.tag_add("findcur", a, b)
        if see:
            self._script_touched()       # hold the follow off: this is ours
            t.see(a)
        self._find_bar["count"].config(fg=SUB, text="{} of {}{}".format(
            i + 1, len(self._find_hits), "+" if self._find_more else ""))

    def find_step(self, d):
        """Enter in the field: put the insertion point on the hit shown;
        again, on to the next (d = 1) or the one before (-1), round the
        ends."""
        if self._find_bar is None or not self._find_hits:
            return
        i = self._find_at
        if self._find_placed or d < 0:
            i = (i + d) % len(self._find_hits)
        self._find_show(i)
        self._find_placed = True
        hit = self._tx_at(self._find_hits[i][0])
        if hit is None:
            return                       # a part's title: only shown
        if hit[1] is not None and not hit[2]:
            self._tx_place(hit[0], hit[1])
            return
        # A speaker's name, or a pull with no word timings: the pull.
        c = self._clip(hit[0])
        if c is not None:
            self._range = None
            self._tx_clear()
            self.select(c.order)
            self.seek(c.start, center=True)

    def _tx_selected(self):
        """[(order, clip or None, line, first word, last word)] for the
        highlighted words, down the text."""
        if self._tx_anchor is None:
            return []
        a, b = self._tx_anchor, self._tx_head
        seq = self._tx_seq
        if a[0] not in seq or b[0] not in seq:
            return []
        if (seq[a[0]], a[1]) > (seq[b[0]], b[1]):
            a, b = b, a
        out = []
        for o in self._tx_order[seq[a[0]]:seq[b[0]] + 1]:
            line = self._line(o)
            if line is None or not line.tokens:
                continue
            last = len(line.tokens) - 1
            out.append((o, self._clip(o), line,
                        min(a[1], last) if o == a[0] else 0,
                        min(b[1], last) if o == b[0] else last))
        return out

    def _word_in(self, c, line, i):
        """Where a highlight starting on this word starts on the timeline:
        halfway back to the word before (SEL_PAD at most), or the region's
        own edge when nothing is said between."""
        tok = line.tokens[i]
        k = tok.k if tok.k is not None else c.piece_at(tok.t0)
        if k is None:
            return tok.t0
        for j in range(i - 1, -1, -1):
            p = line.tokens[j]
            if p.kept:
                if p.k == k:
                    return max((p.t1 + tok.t0) / 2.0, tok.t0 - SEL_PAD)
                break
        return c.pieces[k][0]

    def _word_out(self, c, line, i):
        tok = line.tokens[i]
        k = tok.k if tok.k is not None else c.piece_at(tok.t0)
        if k is None:
            return tok.t1
        for j in range(i + 1, len(line.tokens)):
            n = line.tokens[j]
            if n.kept:
                if n.k == k:
                    return min((tok.t1 + n.t0) / 2.0, tok.t1 + SEL_PAD)
                break
        return c.pieces[k][0] + c.pieces[k][1]

    def _tx_apply(self):
        """The highlighted words become the track's selection."""
        first = last = None
        for _o, c, line, i0, i1 in self._tx_selected():
            if c is None:
                continue
            for i in range(i0, i1 + 1):
                if line.tokens[i].kept:
                    if first is None:
                        first = (c, line, i)
                    last = (c, line, i)
        self.sel_region = self.sel_marker = None
        if first is None:
            self._range = None
        else:
            self._range = (first[0].order, self._word_in(*first), self._word_out(*last))
            if first[0].order != self.sel_order:
                self.sel_order = first[0].order
                self._mark_selected_in_script()
        self._tx_range = self._range
        self.redraw()
        self._status_text_sel()

    def _status_text_sel(self):
        if self._range is not None:
            self._status_range()
            return
        sel = self._tx_selected()
        if any(c is None for _o, c, _l, _a, _b in sel):
            self.status.config(fg=TEXT, text="Not in the cut   ·   "
                               "right-click to bring it back")
        elif sel:
            self.status.config(fg=TEXT, text="In the script, but not said in the "
                               "cut: there is no audio here to edit")

    def _tx_sel_ends(self):
        """The highlight as ((order, first char), (order, end char)) -- the
        words picked in the text, or those under the track's selection."""
        if self._tx_anchor is not None:
            sel = self._tx_selected()
            if not sel:
                return None
            f, l = sel[0], sel[-1]
            return (f[0], f[2].tokens[f[3]].cs), (l[0], l[2].tokens[l[4]].ce)
        if self._range is None:
            return None
        a, b = sorted(self._range[1:])
        first = last = None
        for c in self._clips_in(a, b):
            line = self._line(c.order)
            for tok in (line.kept if line is not None else ()):
                if a <= (tok.t0 + tok.t1) / 2.0 <= b:
                    if first is None:
                        first = (c.order, tok.cs)
                    last = (c.order, tok.ce)
        return None if first is None else (first, last)

    def _paint_tx_sel(self):
        if self._tx_anchor is not None and self._range != self._tx_range:
            self._tx_anchor = self._tx_head = None   # the track has moved on
        key = (self._tx_anchor, self._tx_head, self._range)
        if key == self._tx_painted:
            return
        self._tx_painted = key
        t = self.text
        t.tag_remove("txsel", "1.0", "end")
        ends = self._tx_sel_ends()
        if ends is not None:
            try:
                t.tag_add("txsel", "b{}.first + {} chars".format(*ends[0]),
                          "b{}.first + {} chars".format(*ends[1]))
            except tk.TclError:
                pass

    def _tx_hit(self, x, y):
        """(order, word, on its #number) under the mouse, or None off any pull."""
        return self._tx_at(self.text.index("@{},{}".format(x, y)))

    def _tx_at(self, idx):
        """(order, word, on its #number) at a text index, or None off any
        pull."""
        t = self.text
        tags = t.tag_names(idx)
        o = next((int(g[1:]) for g in tags if g[0] == "o" and g[1:].isdigit()), None)
        if o is None:
            return None
        line = self._line(o)
        if line is None or not line.tokens:
            return o, None, "tok" in tags
        if "b{}".format(o) in tags:
            off = self._chars("b{}.first".format(o), idx)
        else:
            off = 0 if "tok" in tags else len(line.body)
        return o, max(0, bisect.bisect_right(line.starts, off) - 1), "tok" in tags

    def _on_text_press(self, e):
        t = self.text
        t.focus_set()
        self._end_rename(commit=True)
        self._script_touched()
        self._tdrag = None
        hit = self._tx_hit(e.x, e.y)
        if hit is None:
            return "break"
        o, i, head = hit
        if head or i is None:
            # The speaker's name: the whole pull, for the track and the keys.
            self._range = None
            self._tx_clear()
            c = self._clip(o)
            if c is not None:
                self.select(c.order)
                self.seek(c.start, center=True)
            return "break"
        if e.state & 0x0001 and self._tx_click is not None:
            self._tx_anchor, self._tx_head = self._tx_click, (o, i)
            self._tx_apply()
            self._tdrag = {"from": self._tx_click, "moved": True, "x": e.x, "y": e.y}
            return "break"
        self._tx_click = (o, i)
        self._tdrag = {"from": (o, i), "moved": False, "x": e.x, "y": e.y,
                       "x0": e.x, "y0": e.y}
        return "break"

    def _on_text_drag(self, e):
        d = self._tdrag
        if d is None:
            return "break"
        d["x"], d["y"] = e.x, e.y
        self._tx_extend()
        self._tx_autoscroll()
        return "break"

    def _tx_extend(self):
        d = self._tdrag
        if d is None:
            return
        hit = self._tx_hit(d["x"], d["y"])
        if hit is None or hit[1] is None:
            return
        at = hit[:2]
        if not d["moved"]:
            if at == d["from"] and \
                    abs(d["x"] - d["x0"]) + abs(d["y"] - d["y0"]) < DRAG_PX:
                return
            d["moved"] = True
            self._tx_anchor, self._tx_head = d["from"], None
            self._script_touched()
        if at != self._tx_head:
            self._tx_head = at
            self._tx_apply()

    def _tx_autoscroll(self):
        """Dragged off the top or bottom of the pane: it scrolls under you."""
        d = self._tdrag
        if d is None or self._tx_scroll_after is not None:
            return
        step = -1 if d["y"] < 0 else (1 if d["y"] > self.text.winfo_height() else 0)
        if step:
            self.text.yview_scroll(step, "units")
            self._script_touched()
            self._tx_extend()
            self._tx_scroll_after = self.win.after(60, self._tx_scroll_tick)

    def _tx_scroll_tick(self):
        self._tx_scroll_after = None
        self._tx_autoscroll()

    def _on_text_release(self, _e):
        d, self._tdrag = self._tdrag, None
        if self._tx_scroll_after is not None:
            try:
                self.win.after_cancel(self._tx_scroll_after)
            except tk.TclError:
                pass
            self._tx_scroll_after = None
        if d is None:
            return "break"
        if d["moved"]:
            self._tx_settle()
        else:
            self._tx_place(*d["from"])
        return "break"

    def _tx_settle(self):
        """A highlight finished: the insertion point goes to its start."""
        if self._range is not None:
            self.set_insert(min(self._range[1:]))
        self._status_text_sel()

    def _tx_place(self, o, i):
        """A click on a word: the insertion point, just ahead of it."""
        self._range = self.sel_region = None
        self._tx_clear()
        c = self._clip(o)
        if c is None:
            self.sel_order = o
            self._mark_selected_in_script()
            self.status.config(fg=SUB, text=(
                "Not in the cut   ·   right-click to bring it back"
                if self._is_ignored(o) else
                "No audio was found for these lines   ·   Enter shows the "
                "recording to look in"))
            self.redraw()
            return
        line = self._line(o)
        j = i
        while j < len(line.tokens) and not line.tokens[j].kept:
            j += 1                       # a cut word: where the audio resumes
        t = self._word_in(c, line, j) if j < len(line.tokens) else c.end
        self.sel_order = o
        self._mark_selected_in_script()
        self.set_insert(t)
        if not self._playing and not self.view0 <= t <= self.view0 + self._span():
            self.view0 = t - self._span() * 0.1
        self.redraw()

    def _on_text_double(self, e):
        """Double-click: the word."""
        self._tdrag = None
        hit = self._tx_hit(e.x, e.y)
        if hit is None or hit[1] is None:
            return "break"
        o, i, head = hit
        if head:
            return self._on_text_triple(e)
        self._tx_click = (o, i)
        self._tx_anchor = self._tx_head = (o, i)
        self._tx_apply()
        self._tx_settle()
        return "break"

    def _on_text_triple(self, e):
        """Triple-click: every word of the pull."""
        self._tdrag = None
        hit = self._tx_hit(e.x, e.y)
        if hit is None or hit[1] is None:
            return "break"
        o = hit[0]
        self._tx_click = (o, 0)
        self._tx_anchor = (o, 0)
        self._tx_head = (o, len(self._line(o).tokens) - 1)
        self._tx_apply()
        self._tx_settle()
        return "break"

    def _tx_in_selection(self, o, i):
        for so, _c, _line, i0, i1 in self._tx_selected():
            if so == o and i0 <= i <= i1:
                return True
        if self._tx_anchor is None and self._range is not None:
            line = self._line(o)
            tok = line.tokens[i] if line is not None else None
            if tok is not None and tok.kept:
                a, b = sorted(self._range[1:])
                return a <= (tok.t0 + tok.t1) / 2.0 <= b
        return False

    def _on_text_menu(self, e):
        """Everything that can be done to the highlighted words."""
        self.text.focus_set()
        self._end_rename(commit=True)
        hit = self._tx_hit(e.x, e.y)
        if hit is not None and hit[1] is not None and not hit[2] \
                and not self._tx_in_selection(hit[0], hit[1]):
            self._tx_click = hit[:2]
            self._tx_anchor = self._tx_head = hit[:2]
            self._tx_apply()
            self._tx_settle()
        order = hit[0] if hit is not None else None
        if order is not None and self._clip(order) is None:
            self.sel_order = order
        has = self._range is not None
        on = lambda ok: "normal" if ok else "disabled"
        m = tk.Menu(self.text, tearoff=0, bg=SURF2, fg=TEXT,
                    activebackground=ACCENT, activeforeground=TEXT, bd=0)
        if order is not None and self._is_ignored(order):
            m.add_command(label="Bring back into the cut",
                          command=lambda: self.bring_back(order))
            m.add_separator()
        m.add_command(label="Play from here (Space)", command=self.toggle_play)
        m.add_command(label="Delete (Del)", command=self.delete_range, state=on(has))
        m.add_command(label="Split (B)", command=self.split)
        m.add_separator()
        m.add_command(label="Music inflection (M)",
                      command=lambda: self.drop_marker("music_inflection"))
        m.add_command(label="SFX (X)", command=lambda: self.drop_marker("sfx"))
        m.add_command(label="Note (N)", command=lambda: self.drop_marker("note"))
        m.add_separator()
        m.add_command(label=keys.kbd("Copy (Ctrl+C)"), command=self.copy_words, state=on(has))
        m.add_command(label="Source view (Enter)", command=self.open_selected)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()
        return "break"

    def _selected_text(self):
        """The highlighted words that are in the cut, a line per pull."""
        groups = []
        if self._tx_anchor is not None:
            for _o, _c, line, i0, i1 in self._tx_selected():
                groups.append((line, [t for t in line.tokens[i0:i1 + 1] if t.kept]))
        elif self._range is not None:
            a, b = sorted(self._range[1:])
            for c in self._clips_in(a, b):
                line = self._line(c.order)
                if line is not None:
                    groups.append((line, [t for t in line.kept
                                          if a <= (t.t0 + t.t1) / 2.0 <= b]))
        out = []
        for line, toks in groups:
            text, prev = "", None
            for tok in toks:
                if prev is not None:
                    text += "" if prev.ce == tok.cs else " "
                text += line.body[tok.cs:tok.ce]
                prev = tok
            if text:
                out.append(text)
        return "\n".join(out)

    def copy_words(self):
        text = self._selected_text()
        if text:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            self.status.config(fg=SUB, text="Copied {} word{}".format(
                len(text.split()), "" if len(text.split()) == 1 else "s"))

    def _is_ignored(self, order):
        return any(e["res"].get("order") == order and e["skip_var"].get()
                   for e in getattr(self.app, "_rv", ()))

    def bring_back(self, order):
        """A pull IGNOREd out of the cut goes back in, whole."""
        self._range = self.sel_region = None
        self._tx_clear()
        self.app._assembly_edit_many({}, (), [order])
        self.refresh()

    def _highlight_script(self, order, see=True):
        if order == self._cur_order:
            return
        self._cur_order = order
        t = self.text
        t.tag_remove("cur", "1.0", "end")
        if order is None:
            return
        rng = t.tag_ranges("o{}".format(order))
        if rng:
            t.tag_add("cur", rng[0], rng[-1])
            if see:
                self._follow_script(rng[0])

    def _script_touched(self, _e=None):
        self._touched_at = time.monotonic()
        if self._scroll_after is not None:
            try:
                self.win.after_cancel(self._scroll_after)
            except tk.TclError:
                pass
            self._scroll_after = None

    def _follow_script(self, index):
        """Keep the script on the words being said: when `index` leaves
        the middle band of the pane, glide it back to a third of the way
        down -- unless the script was scrolled by hand a moment ago.
        Holding its row (toggle_script_row) the band is that one row: the
        script moves up a line each time the words go on to the next.
        Costs one bbox while the word is in the band."""
        if not _MONITOR["script"] or \
                time.monotonic() - self._touched_at < SCRIPT_HOLD_S:
            return
        t = self.text
        h = t.winfo_height()
        if h < 40:
            return
        box = t.bbox(index)
        row = _MONITOR["script_row"]
        at = int(SCRIPT_AT * h)
        if box is not None and (
                abs(box[1] - at) <= SCRIPT_ROW_PX if row else
                SCRIPT_BAND[0] * h <= box[1] <= SCRIPT_BAND[1] * h):
            return
        if row and box is not None:
            shift = box[1] - at          # to the pixel: it must come to rest
        else:
            try:
                dy = t.count("@0,0", index, "ypixels")
            except tk.TclError:
                return
            dy = (dy[0] if isinstance(dy, tuple) else dy) or 0
            shift = int(dy - at)
        if self._scroll_after is not None:
            try:
                self.win.after_cancel(self._scroll_after)
            except tk.TclError:
                pass
            self._scroll_after = None
        if abs(shift) > 1.5 * h:         # a jump (a seek): no glide
            t.yview_scroll(shift, "pixels")
            return
        steps = 6

        def _step(n=steps, left=shift):
            self._scroll_after = None
            d = int(round(left / float(n)))
            if d:
                t.yview_scroll(d, "pixels")
            if n > 1 and left - d:
                self._scroll_after = self.win.after(
                    25, lambda: _step(n - 1, left - d))
        _step()

    def _show_other_reading(self):
        """The button is there only while some pull has another reading to
        swap to: a monolog usually has a few, and a re-cut can change that."""
        has = any(len(r.get("takes_data") or []) > 1
                  for r in self.app.results or ())
        if has and self.reading_key is None:
            self.reading_key = _KeyButton(self.edit_flow, "Other reading", "↑ ↓",
                                          lambda: self.cycle_reading(1))
            self.edit_flow.add(self.reading_key.frame)
        elif not has and self.reading_key is not None:
            self.edit_flow.remove(self.reading_key.frame)
            self.reading_key.frame.destroy()
            self.reading_key = None
            self.edit_flow._reflow()

    def _gap_from_box(self, _e=None):
        try:
            value = float(self._gap_box.get())
        except (ValueError, tk.TclError):
            self._show_default_gap()
            return "break"
        self.app._assembly_set_default_gap(value)
        self.refresh()
        self._show_default_gap()
        return "break"

    # ── Fades ────────────────────────────────────────────────────────────
    def _ms_box(self, parent, command):
        box = tk.Spinbox(
            parent, from_=0, to=int(FADE_MAX * 1000), increment=5, width=5,
            font=(FB[0], 10), bg=SURF2, fg=TEXT, buttonbackground=SURF3,
            insertbackground=TEXT, relief="flat", command=command)
        box.pack(side="left")
        for ev in ("<Return>", "<KP_Enter>", "<FocusOut>"):
            box.bind(ev, command)
        return box

    def _default_fade(self, kind="x"):
        """A default fade, seconds: "x" the crossfade, "in" / "out" the
        fades beside silence (the crossfade's, where an app has only it)."""
        var = getattr(self.app, {"in": "fade_in_var", "out": "fade_out_var"}
                      .get(kind, "fade_var"), None) or getattr(self.app, "fade_var", None)
        try:
            return max(0.0, float(var.get()))
        except (AttributeError, ValueError, tk.TclError):
            return 0.0

    def _default_fades(self):
        return (self._default_fade("in"), self._default_fade("out"),
                self._default_fade("x"))

    def _box_ms(self, box):
        try:
            return max(0.0, float(box.get())) / 1000.0
        except (ValueError, tk.TclError):
            return None

    def _put_ms(self, box, secs):
        try:
            if self.win.focus_get() is box:
                return                   # being typed in
        except (KeyError, tk.TclError):
            pass
        try:
            v = "{:g}".format(round(secs * 1000.0, 1))
            if box.get() != v:
                box.delete(0, "end")
                box.insert(0, v)
        except (tk.TclError, AttributeError, ValueError):
            pass

    def _fade_from_box(self, _e=None, kind="x"):
        box = {"in": getattr(self, "_fade_in_box", None),
               "out": getattr(self, "_fade_out_box", None)}.get(kind) or self._fade_box
        value = self._box_ms(box)
        if value is not None:
            try:
                self.app._assembly_set_default_fade(value, kind)
            except TypeError:            # an app with the one default
                self.app._assembly_set_default_fade(value)
            self.refresh()
        self._show_default_fade()
        self._show_cut_fade()
        return "break"

    def _show_default_fade(self):
        """The default fades as the app holds them (an undo can change them)."""
        if hasattr(self, "_fade_box"):
            self._put_ms(self._fade_box, self._default_fade("x"))
        if hasattr(self, "_fade_in_box"):
            self._put_ms(self._fade_in_box, self._default_fade("in"))
            self._put_ms(self._fade_out_box, self._default_fade("out"))

    def _cut_edges(self, t=None):
        """The cut nearest the insertion point: (timeline time, [(order,
        "in" | "out", source time)]) -- one edge beside silence, both sides
        of a cut where two pieces butt.  (None, []) with nothing placed."""
        t = self.insert if t is None else t
        edges = []
        for c in self.clips:
            exact = c.segments if len(c.segments) == len(c.pieces) else None
            for k, (tl, du, si) in enumerate(c.pieces):
                a, b = exact[k] if exact else (si, si + du)
                edges.append((tl, c.order, "in", a))
                edges.append((tl + du, c.order, "out", b))
        if not edges:
            return None, []
        at = min(edges, key=lambda e: abs(e[0] - t))[0]
        return at, [e[1:] for e in edges if abs(e[0] - at) < 1e-4]

    def _cut_fade_now(self, edges):
        """(seconds, set by hand?) for a cut's edges as they stand."""
        rows = {r.get("order"): r for r in self.app.results or ()}
        # Both sides of a butt cut: the crossfade's default; one edge
        # beside silence, its own side's.
        best, own = 0.0, False
        for order, side, src in edges:
            base = self._default_fade("x" if len(edges) > 1 else side)
            r = rows.get(order) or {}
            best = max(best, engines.edge_fade(r, side, src, base))
            own = own or engines._edge_fade_entry(r, side, src) is not None
        return best, own

    def _cut_fade_from_box(self, _e=None):
        value = self._box_ms(self._cut_fade_box)
        if value is not None:
            _at, edges = self._cut_edges()
            if edges and abs(value - self._cut_fade_now(edges)[0]) > 1e-6:
                self._cut_fade_set(value)
                return "break"
        self._show_cut_fade()
        return "break"

    def _cut_fade_set(self, secs):
        """This cut's own fade; None hands it back to the default."""
        _at, edges = self._cut_edges()
        if not edges:
            return
        self.app._assembly_set_edge_fades(edges, secs)
        self.refresh()
        try:
            self.win.focus_set()
        except tk.TclError:
            pass
        self._show_cut_fade()

    def _show_cut_fade(self):
        """The fade at the cut nearest the insertion point, and whose it is."""
        if not hasattr(self, "_cut_fade_box"):
            return
        at, edges = self._cut_edges()
        if not edges:
            return
        secs, own = self._cut_fade_now(edges)
        self._put_ms(self._cut_fade_box, secs)
        try:
            self._cut_fade_lbl.config(text="ms  at {}  ({})".format(
                _fmt_tc(at), "its own" if own else "default"))
            self._cut_fade_reset.config(fg=TEXT if own else SURF3)
        except tk.TclError:
            pass

    def _show_default_gap(self):
        """The default gap as the app holds it (an undo can change it)."""
        try:
            if self.win.focus_get() is self._gap_box:
                return                   # being typed in
        except (KeyError, tk.TclError):
            pass
        try:
            v = "{:.2f}".format(float(self.app.gap_var.get()))
            if self._gap_box.get() != v:
                self._gap_box.delete(0, "end")
                self._gap_box.insert(0, v)
        except (tk.TclError, AttributeError, ValueError):
            pass

    def _mark_selected_in_script(self):
        if self.sel_order == self._sel_marked:
            return
        self._sel_marked = self.sel_order
        t = self.text
        t.tag_remove("sel_pull", "1.0", "end")
        if self.sel_order is None:
            return
        rng = t.tag_ranges("o{}".format(self.sel_order))
        if rng:
            t.tag_add("sel_pull", rng[0], rng[-1])

    def _light_script_word(self, at=None):
        """Karaoke: light the script word being said at the playhead -- or
        at timeline time `at` (the source view's playhead; None there: no
        word).  A lookup per tick, and two tag calls only when the word
        changes, so it keeps up at playback rate."""
        hit = None
        t = self.playhead if at is None else at
        i = bisect.bisect_right(self._starts, t) - 1 if t is not False else -1
        c = self.clips[i] if 0 <= i < len(self.clips) else None
        line = self._line(c.order) if c is not None else None
        if line is not None and line.kept:
            j = bisect.bisect_right(line.kept_t0, t) - 1
            if j >= 0:
                tok = line.kept[j]
                nxt = line.kept_t0[j + 1] if j + 1 < len(line.kept) else c.end
                if t < max(tok.t1, min(nxt, tok.t1 + WORD_HOLD_S)):
                    hit = (c.order, tok.cs, tok.ce)
        if hit == self._lit_script:
            return
        t = self.text
        if self._lit_range is not None:
            t.tag_remove("word", *self._lit_range)
        self._lit_script, self._lit_range = hit, None
        if hit is None:
            return
        try:
            a = t.index("b{}.first + {} chars".format(hit[0], hit[1]))
            b = t.index("b{}.first + {} chars".format(hit[0], hit[2]))
        except tk.TclError:              # no line for it in the script
            return
        t.tag_add("word", a, b)
        self._lit_range = (a, b)
        self._follow_script(a)

    # ── Geometry ─────────────────────────────────────────────────────────
    def _span(self):
        return max(1, self.cv.winfo_width()) / self.pps

    def _x(self, t):
        return (t - self.view0) * self.pps

    def _t(self, x):
        return self.view0 + x / self.pps

    def _clip(self, order):
        return self._by_order.get(order)

    def _clips_in(self, a, b):
        """The pulls a timeline span touches."""
        i = max(0, bisect.bisect_right(self._starts, a) - 1)
        out = []
        for c in self.clips[i:]:
            if c.start >= b:
                break
            if c.end > a:
                out.append(c)
        return out

    def _clip_at(self, t):
        i = bisect.bisect_right(self._starts, t) - 1
        if 0 <= i < len(self.clips) and t < self.clips[i].end:
            return self.clips[i]
        return None

    def _order_at(self, t):
        """The pull at t, or the one whose gap t sits in."""
        i = bisect.bisect_right(self._starts, t) - 1
        return self.clips[i].order if 0 <= i < len(self.clips) else None

    def _clamp_view(self):
        span = self._span()
        hi = max(0.0, self.total_s - span * 0.9)
        self.view0 = min(max(-span * 0.02, self.view0), hi)

    def _track_box(self):
        h = self.cv.winfo_height()
        return self._ruler_h + 4, h - self._gap_h

    def _measure(self, text):
        """The small font's width of `text`.  Each measure is a call into Tk,
        and a redraw asks about the same few hundred words every time."""
        w = self._widths.get(text)
        if w is None:
            w = self._widths[text] = self._font.measure(text)
        return w

    def _fits(self, text, room):
        return self._measure(text) <= room

    # ── Drawing ──────────────────────────────────────────────────────────
    def _redraw_soon(self):
        """Wheel notches and key repeats come faster than a redraw, and queue
        up behind it: draw once the input waiting has been taken in."""
        if self._redraw_idle is None and not self._closed:
            self._redraw_idle = self.win.after_idle(self._redraw_settled)

    def _redraw_settled(self):
        self._redraw_idle = None
        self.redraw()

    def redraw(self):
        if self._closed:
            return
        self._words_moved = False
        self._paint_tx_sel()
        cv = self.cv
        cv.delete("all")
        self._word_items = []
        self._lit_word = None
        w = max(1, cv.winfo_width())
        y0, y1 = self._track_box()
        if y1 - y0 < 40:
            return
        self._clamp_view()
        span = self._span()
        t0, t1 = self.view0, self.view0 + span

        # Ruler: timecodes on the top row, Part flags on the second.
        ls, rh = self._ls, self._ruler_h
        cv.create_rectangle(0, 0, w, rh, fill=SURF, outline="")
        cv.create_line(0, rh, w, rh, fill=BORDER)
        # As many decimals as the ticks are apart: 0:01.25 at 10 ms.
        def _places(s):
            return next((n for n, u in enumerate((1, 0.1, 0.01, 0.001)) if s >= u), 4)
        step = next((s for s in RULER_STEPS
                     if self._measure(_fmt_tc(t1, _places(s))) + 24 <= s * self.pps),
                    1200)
        # The ruler reads the finished cut's time, the excised audio on
        # show or not: room made for it has no time of its own.
        c0, c1 = self._to_cut_t(t0), self._to_cut_t(t1)
        n = math.floor(c0 / step)
        while n * step <= c1:
            k = n * step                 # not a running sum: it drifts at small steps
            x = self._x(self._to_open_t(k))
            cv.create_line(x, 2, x, ls + 2, fill=BORDER)
            if k >= 0:
                cv.create_text(x + 4, 2, text=_fmt_tc(k, _places(step)),
                               anchor="nw", font=self._font, fill=SUB)
            n += 1
        marks = self.part_marks
        lead = self._music_to_parts()
        for n, (pt, name) in enumerate(marks):
            x = self._x(pt)
            nxt = self._x(marks[n + 1][0]) if n + 1 < len(marks) else w + 400
            if nxt < 0 or x > w:
                continue
            cv.create_line(x, ls + 4, x, y1, fill=_C_PART, dash=(2, 4))
            cv.create_rectangle(x, ls + 5, x + 6, rh - 3, fill=_C_PART,
                                outline="")
            d = lead.get(n)
            if d is not None and self._measure(d[1]) + 12 <= x - self._x(d[0]):
                # From the last music marker to this part, just ahead of
                # its flag.
                cv.create_text(x - 4, ls + 4, text=d[1], anchor="ne",
                               font=self._font, fill=_C_MUSIC,
                               tags=("partdur",))
            room = nxt - x - 16
            d = lead.get(n + 1)
            if d is not None:            # the next part's time wins over this name
                room = min(room, nxt - x - 24 - self._measure(d[1]))
            if self._fits(name, room):
                cv.create_text(x + 10, ls + 4, text=name, anchor="nw",
                               font=self._font, fill=TEXT)
        self._draw_marks(w, y1)

        # Clips
        i0 = max(0, bisect.bisect_right(self._starts, t0) - 1)
        ls = self._ls
        lane_top, lane_bot = y0 + ls + 8, y1 - ls - 8
        lane_mid = (lane_top + lane_bot) / 2.0
        lane_h   = (lane_bot - lane_top) / 2.0
        show_words = self.pps >= 20
        if self.excised:
            i0 = max(0, i0 - 1)          # a handle reaches back into view
        faded = []                       # fades go on top of every pull
        for c in self.clips[i0:]:
            if c.vis_lo > t1:
                break
            if c.vis_hi < t0:
                continue
            xs, xe = self._x(c.start), self._x(c.end)
            col = c.colour()
            cv.create_rectangle(xs, y0, xe, y1, fill=_C_CLIP_BG, outline=BORDER)
            if c.ghosts:
                self._draw_ghosts(c, y0, y1, lane_mid, lane_h, col, w,
                                  show_words)
            cv.create_rectangle(xs, y0, xe, y0 + (5 if c.flagged else 3),
                                fill=_C_FLAG if c.flagged else col, outline="")
            for k, (tl, du, si) in enumerate(c.pieces[1:], 1):
                xc = self._x(tl)       # a cut or split inside the pull
                g = c.seg_gaps[k - 1] if k - 1 < len(c.seg_gaps) else 0.0
                if g > 0:              # a region moved later: open track
                    xg = self._x(tl - g)
                    # Bare track, top to bottom: the pull's bar and edge too.
                    cv.create_rectangle(xg, y0 - 1, xc, y1 + 1, fill=BG,
                                        outline="")
                    txt = "{:.2f}s".format(g)
                    if self._fits(txt, xc - xg + 20):
                        cv.create_text((xg + xc) / 2.0, y1 + self._gap_h / 2.0,
                                       text=txt, font=self._font, fill=SUB)
                cv.create_line(xc, y0 + 4, xc, y1, fill=BORDER, dash=(1, 3))
            lbl = c.label
            if c.flagged:
                lbl += "  ·  " + c.res.get("status", "")
            lx = max(xs, 0) + 6
            if self._fits(lbl, xe - lx - 4):
                cv.create_text(lx, y0 + 6, text=lbl, anchor="nw",
                               font=self._font, fill=_C_FLAG if c.flagged else SUB)
            self._draw_wave(c, xs, xe, lane_mid, lane_h, col, w)
            faded.append(c)
            self._draw_snap_ticks(c, lane_top, lane_bot, w)
            if c.load_error and xe - xs > 80:
                cv.create_text(max(xs, 0) + 6, lane_mid, text=c.load_error[:120],
                               anchor="w", font=self._font, fill=ERR)
            if show_words and c.words:
                self._draw_words(c, xs, xe, y1 - 4, w)
            if c.order == self.sel_order:
                cv.create_rectangle(xs + 1, y0 + 1, xe - 1, y1 - 1,
                                    outline=TEXT, width=2)
            # Gap after the pull
            if c.gap > 0:
                gx0, gx1 = xe, self._x(c.end + c.gap)
                txt = "{:.2f}s".format(c.gap)
                if self._fits(txt, gx1 - gx0 + 20):
                    # A gap set by hand reads bright; the default, dim.
                    cv.create_text((gx0 + gx1) / 2.0, y1 + self._gap_h / 2.0,
                                   text=txt, font=self._font,
                                   fill=TEXT if "gap_after_s" in c.res else SUB)

        # Fades last: a crossfade between two pulls crosses into the next
        # one, whose ground would otherwise paint over half of it.
        for c in faded:
            self._draw_fades(c, y0, y1, w)

        # Where the cut skips tape: a tick on the track, and a badge under
        # it when there is room (hover one for what was taken out).
        free_x = -1e9
        for j in getattr(self, "joints", ()):
            if not t0 <= j["t"] <= t1:
                continue
            jx = self._x(j["t"])
            cv.create_line(jx, y1 - 6, jx, y1 + 3, fill=WARN)
            txt = self._joint_text(j)
            half = self._measure(txt) / 2.0
            if jx - half > free_x + 6:
                cv.create_text(jx, y1 + self._gap_h / 2.0, text=txt,
                               font=self._font, fill=WARN if j is getattr(
                                   self, "_hover_joint", None) else SUB)
                free_x = jx + half

        if self._range is not None:
            _o, a, b = self._range
            cv.create_rectangle(self._x(min(a, b)), y0, self._x(max(a, b)), y1,
                                fill=TEXT, stipple="gray25", outline=TEXT)
        if self._playing:
            xi = self._x(self.insert)
            cv.create_line(xi, 0, xi, y1, fill=TEXT, dash=(3, 3), tags=("ins",))
        cv.create_line(0, 0, 0, y1, fill=_C_PREROLL, dash=(2, 4), tags=("pre",))
        self._place_preroll()
        x = self._x(self.playhead)
        cv.create_line(x, 0, x, y1, fill=_C_PLAYHEAD, width=2, tags=("ph",))
        self._place_marker_gap()
        self.tc_lbl.config(text=self._tc_text())
        self._light_word()
        self._light_script_word()
        self._draw_overview()
        self._mark_view_soon()

    # ── Fades on the track ───────────────────────────────────────────────
    def _fade_marks(self, c):
        """Where a pull's fades are drawn and taken hold of:
        [(k, side, edge time, handle time, seconds, crossfade?, own?)] --
        side "in" or "out" of piece k; the handle sits at the far end of
        the fade from its edge, or on the corner when there is none."""
        rows = {}
        out = []
        shapes = getattr(c, "shapes", None) or ()
        exact = c.segments if len(c.segments) == len(c.pieces) else None
        for k, (tl, du, si) in enumerate(c.pieces):
            if k >= len(shapes):
                break
            a, b = exact[k] if exact else (si, si + du)
            for side, edge, src, shape in (
                    ("in", tl, a, shapes[k][0]), ("out", tl + du, b, shapes[k][1])):
                kind, secs = shape[0], shape[1]
                own = engines._edge_fade_entry(c.res, side, src) is not None
                if kind == "x":
                    # From pre before the cut to post after it; the handle
                    # on this side is at that side's end.
                    pre, post = shape[1], shape[2]
                    ht = edge + post if side == "in" else edge - pre
                    out.append((k, side, edge, ht, pre + post, True, own))
                else:
                    ht = edge + secs if side == "in" else edge - secs
                    out.append((k, side, edge, ht, secs, False, own))
        return out

    def _draw_fades(self, c, y0, y1, w):
        """Each fade as its slope across the region -- a crossfade as an X,
        the two slopes crossing over the cut -- with a dashed line top to
        bottom where it ends (both ends of a crossfade; a fade's other end is
        the region's own edge).  Its handle, at the fade's far end along the
        top (or the region's top corner), isn't drawn: the pointer changes
        over it."""
        cv = self.cv
        top, hp = y0 + 4, FADE_HANDLE_PX
        for k, side, edge, ht, secs, cross, own in self._fade_marks(c):
            xe_, xh = self._x(edge), self._x(ht)
            if max(xe_, xh) < -20 or min(xe_, xh) > w + 20:
                continue
            tl, du, _si = c.pieces[k]
            if secs > 0 and not (cross and (side == "in" or self.excised)):
                # The waveform as it plays here: faded, a crossfade's two
                # sides mixed.  (A crossfade once, from its outgoing side.)
                if cross:
                    far = self._x(edge - (secs - (ht - edge))) if side == "in" \
                        else self._x(edge + (secs - (edge - ht)))
                    lo, hi = min(xh, far), max(xh, far)
                else:
                    lo, hi = min(xe_, xh), max(xe_, xh)
                self._draw_heard(c, lo, hi, y0, y1, w)
            if du * self.pps < 3 * hp:
                continue                     # too narrow to take hold of
            col = TEXT if own else _C_FADE
            if secs > 0:
                if cross:
                    # This side's slope runs the whole crossfade: from
                    # silence past the cut on the other side, up to full.
                    other = self._x(edge - (secs - (ht - edge))) if side == "in" \
                        else self._x(edge + (secs - (edge - ht)))
                    xa, xb = (other, xh) if side == "in" else (xh, other)
                    cv.create_line(xa, y1 if side == "in" else top,
                                   xb, top if side == "in" else y1,
                                   fill=col, tags=("fade",))
                else:
                    cv.create_polygon(xe_, top, xh, top, xe_, y1, fill=BG,
                                      stipple="gray50", outline="",
                                      tags=("fade",))
                    cv.create_line(xe_, y1, xh, top, fill=col, tags=("fade",))
                # Where the fade ends: for a crossfade, this side's end.
                cv.create_line(xh, top, xh, y1, fill=col, dash=(2, 3),
                               tags=("fade", "fade_end"))

    def _draw_heard(self, c, xa, xb, y0, y1, w):
        """Pixels xa..xb of the lane drawn from what the cut plays there
        (_AssemblyAudio.read, fades and all), over the waveform as recorded:
        how a fade or crossfade really sounds.  Nothing until the audio
        either side is loaded."""
        xa, xb = max(0, int(math.floor(xa))), min(w, int(math.ceil(xb)))
        if xb - xa < 2 or self.audio.buffer(c.order) is None:
            return
        ls = self._ls
        top, bot = y0 + ls + 8, y1 - ls - 8
        mid, half = (top + bot) / 2.0, (bot - top) / 2.0
        src = self.cut_audio if self.excised else self.audio
        sr = src.sr
        lead = int(round(LEAD_S * sr))
        ta, tb = self._t(xa), self._t(xb)
        if self.excised:
            ta, tb = self._to_cut_t(ta), self._to_cut_t(tb)
        i0 = int(round(ta * sr)) + lead
        i1 = int(round(tb * sr)) + lead
        if i1 - i0 < 2:
            return
        pcm = src.read(i0, i1 - i0)
        # The lane's scale: Normalize's gain is in what is read already.
        g = self._gain.get(c.order) if _MONITOR["normalize"] else None
        k = (1.0 / NORM_LEVEL) if g is not None else \
            1.0 / max(self._env_scale, 1e-4)
        edges = np.linspace(0, len(pcm), xb - xa + 1).astype(np.int64)
        edges[-1] = len(pcm)
        hi = np.maximum.reduceat(pcm, edges[:-1])
        lo = np.minimum.reduceat(pcm, edges[:-1])
        hi = np.clip(hi * k, -1.0, 1.0) * half * 0.95
        lo = np.clip(lo * k, -1.0, 1.0) * half * 0.95
        xs = np.arange(xa, xb, dtype=np.float64)
        cv = self.cv
        cv.create_rectangle(xa, top, xb, bot, fill=_C_CLIP_BG, outline="",
                            tags=("fade_heard",))
        poly = np.concatenate((np.column_stack((xs, mid - hi - 0.5)).ravel(),
                               np.column_stack((xs[::-1], (mid - lo + 0.5)[::-1])).ravel()))
        cv.create_polygon(poly.tolist(), fill=c.colour(), outline="",
                          tags=("fade", "fade_heard"))

    def _fade_handle_at(self, x, y):
        """(clip, k, side) of the fade handle under the pointer, or None.
        A fade takes hold anywhere along its dotted end line, top to bottom
        -- unless that line is so near the region's edge that the edge's
        own trim needs the room, when only its top does.  No fade yet: the
        region's top corner."""
        y0, y1 = self._track_box()
        if not (y0 <= y <= y1):
            return None
        in_top = y <= y0 + FADE_ZONE_PX + 4
        reach = max(6, self._ls // 2)
        t = self._t(x)
        i = bisect.bisect_right(self._starts, t) - 1
        best = None
        for c in self.clips[max(0, i - 1):i + 2]:
            for k, side, edge, ht, secs, _cross, _own in self._fade_marks(c):
                tl, du, _si = c.pieces[k]
                if du * self.pps < 3 * FADE_HANDLE_PX or \
                        not self._x(tl) - 2 <= x <= self._x(tl + du) + 2:
                    continue                 # only from inside its region
                hx = min(max(self._x(ht), self._x(tl) + 1), self._x(tl + du) - 1)
                if secs <= 0:                # on the corner: reaches inward
                    hx += FADE_HANDLE_PX / 2.0 if side == "in" else -FADE_HANDLE_PX / 2.0
                d = abs(x - hx)
                if not in_top:
                    # Down the line: a fade there, clear of the edge's trim.
                    xe_ = self._x(tl if side == "in" else tl + du)
                    if secs <= 0 or abs(hx - xe_) <= reach + FADE_HANDLE_PX                             or d > FADE_HANDLE_PX / 2.0 + 1:
                        continue
                if d <= FADE_HANDLE_PX and (best is None or d < best[0]):
                    best = (d, (c, k, side))
        return best[1] if best else None

    def _fade_edges(self, c, k, side):
        """The edge one fade handle sets -- [(order, side, source time)]:
        its own; at a crossfade, the edge whose fade sets that handle's end
        of it (the one after the cut is the outgoing edge's, the one before
        it the incoming edge's)."""
        tl, du, _si = c.pieces[k]
        at = tl if side == "in" else tl + du
        _t, edges = self._cut_edges(at)
        mine = [e for e in edges if e[0] == c.order and e[1] == side]
        crossing = len(c.shapes) > k and c.shapes[k][0 if side == "in" else 1][0] == "x"
        if not crossing:
            return mine
        want = "out" if side == "in" else "in"
        return [e for e in edges if e[1] == want] or mine

    def _fade_overrides(self, edges, secs):
        """Rows with these edges' fades set, for laying out a drag."""
        rows = {r.get("order"): r for r in self.app.results or ()}
        out = {}
        for order, side, src in edges:
            r = rows.get(order)
            if r is None:
                continue
            tmp = {"fades": [dict(m) for m in out.get(order, {}).get(
                "fades", r.get("fades") or ())]}
            engines.set_edge_fade(tmp, side, src, secs)
            out[order] = {"fades": tmp.get("fades", [])}
        return out

    def _fade_dragged(self, d, x):
        """The length a fade handle at x asks for."""
        xe_ = self._x(d["edge"])
        # Only towards its own side: dragged back to the edge it is gone,
        # and past the edge it stays gone -- it doesn't come back the other
        # way round.
        reach = max(0.0, (x - xe_ if d["side"] == "in" else xe_ - x) / self.pps)
        # A crossfade's end is half its edge's fade (join_fades); a fade or
        # a crossfade's side takes at most its region.
        reach = min(reach, d["room"])
        secs = 2 * reach if d["cross"] else reach
        return round(max(0.0, min(secs, FADE_MAX)), 4)

    def _fade_to_nearest_edge(self):
        """The span F with nothing highlighted fades over, as a highlight:
        (order, a, b) from the insertion point to the nearer edge of its
        region -- across a butt cut to as far beyond it -- or None."""
        t = self.insert
        c = self._clip_at(t)
        k = c.piece_at(t) if c is not None else None
        if k is None:
            return None
        tl, du, _si = c.pieces[k]
        to_in, to_out = t - tl, tl + du - t
        if min(to_in, to_out) < 1e-3:
            return None                      # on the edge: nothing to fade
        edge, d = (tl, to_in) if to_in <= to_out else (tl + du, to_out)
        _at, edges = self._cut_edges(edge)
        if len(edges) > 1:                   # two regions butt: a crossfade
            return (c.order, edge - d, edge + d)
        # A hair past the edge: F fades an edge that lies inside the span.
        return (c.order, edge - 1e-3, t) if edge < t else (c.order, t, edge + 1e-3)

    def apply_fade(self):
        """F: fade what is highlighted.  A highlight across a cut where
        two regions butt makes a crossfade its length; over a region's
        start or end beside silence, a fade in or out as long as the part
        of the region it covers.  Several cuts in one highlight each get
        theirs.  One undo step.

        With nothing highlighted, from the insertion point to the nearer
        edge of the region it's in: a fade in or out to an edge beside
        silence, a crossfade as far either side of a butt cut."""
        if self._range is None:
            span = self._fade_to_nearest_edge()
            if span is None:
                self.status.config(fg=SUB, text="Put the insertion point in a "
                                   "region, or highlight across a cut, then F.")
                return
            self._range = span
            try:
                self.apply_fade()
            finally:
                self._range = None
                self.redraw()
            return
        _o, a, b = self._range
        a, b = min(a, b), max(a, b)
        eps = 1e-4
        plan = {}                            # (order, side, src) -> seconds
        made = []
        for c in self._clips_in(a - eps, b + eps):
            exact = c.segments if len(c.segments) == len(c.pieces) else None
            for k, (tl, du, si) in enumerate(c.pieces):
                sa, sb = exact[k] if exact else (si, si + du)
                if a + eps < tl < b - eps:             # its start is inside
                    plan[(c.order, "in", sa)] = (tl, min(b, tl + du) - tl)
                if a + eps < tl + du < b - eps:        # its end is inside
                    plan[(c.order, "out", sb)] = (tl + du, tl + du - max(a, tl))
        if not plan:
            self.status.config(fg=SUB, text="Nothing to fade there: the "
                               "highlight has to cross a cut, or a region's "
                               "start or end.")
            return
        # Two edges on one moment are one cut: a crossfade both sides long.
        by_time = {}
        for edge, (at, secs) in plan.items():
            by_time.setdefault(round(at, 4), []).append((edge, secs))
        groups = []
        for at, items in sorted(by_time.items()):
            sides = {e[1] for e, _s in items}
            if sides == {"in", "out"}:
                # As highlighted: from where it starts before the cut to
                # where it ends after.  The incoming edge's fade is twice
                # the part before the cut, the outgoing's twice the part
                # after (join_fades).
                before = max(s for e, s in items if e[1] == "out")
                after = max(s for e, s in items if e[1] == "in")
                for e, _s in items:
                    groups.append(([e], 2 * (before if e[1] == "in" else after)))
                made.append("crossfade {:.0f} ms".format((before + after) * 1000))
            else:
                for e, s in items:
                    groups.append(([e], s))
                    made.append("fade {} {:.0f} ms".format(e[1], s * 1000))
        self.app._assembly_set_edge_fades_many(
            [(edges, round(min(secs, FADE_MAX), 4)) for edges, secs in groups])
        self.refresh()
        self.status.config(fg=TEXT, text="   ·   ".join(made[:4]) + (
            "   ·   …" if len(made) > 4 else "") +
            "   ·   drag a handle to change it")

    def _marker_row(self, lane=0):
        """Top and bottom of a marker lane on the ruler: 0 for music and
        SFX, 1 for notes."""
        top = 2 * self._ls + 6 + lane * (self._ls + 2)
        return top, top + self._ls

    @staticmethod
    def _lane(m):
        return 1 if m["kind"] == "note" else 0

    @staticmethod
    def _mark_colour(m):
        return {"sfx": _C_SFX, "note": _C_NOTE}.get(m["kind"], _C_MUSIC)

    def _music_to_parts(self):
        """{n: (t, "8s")} -- for part n, the time from the last music
        marker before it (after the part in front) to its start."""
        music = sorted(m["t"] for m in self.markers
                       if m["kind"].startswith("music"))
        out = {}
        prev = None
        for n, (pt, _name) in enumerate(self.part_marks):
            i = bisect.bisect_left(music, pt) - 1
            if i >= 0 and (prev is None or music[i] > prev) and pt - music[i] > 1e-3:
                out[n] = (music[i], _fmt_dur(pt - music[i]))
            prev = pt
        return out

    def _music_durations(self):
        """{id(marker): "12s"} -- for each music marker (in, out or
        inflection), the time since the music marker before it."""
        music = sorted((m for m in self.markers
                        if m["kind"].startswith("music")), key=lambda m: m["t"])
        return {id(b): _fmt_dur(b["t"] - a["t"])
                for a, b in zip(music, music[1:])}

    def _nearest_music_marker(self, t):
        """The music marker (in, out or inflection) closest to t, or None."""
        music = [m for m in self.markers if m["kind"].startswith("music")]
        return min(music, key=lambda m: abs(m["t"] - t)) if music else None

    def _place_marker_gap(self):
        """From the playhead to the nearest music marker: a line along the
        lower marker row and how long it is, beside the playhead on the
        marker's side.  Moves with the playhead."""
        cv = self.cv
        cv.delete("phgap")
        m = self._nearest_music_marker(self.playhead)
        if m is None or abs(m["t"] - self.playhead) < 1e-3:
            return
        top, bot = self._marker_row(1)
        xp, xm = self._x(self.playhead), self._x(m["t"])
        cv.create_line(xp, bot - 1, xm + 3, bot - 1, fill=_C_MUSIC,
                       dash=(2, 2), tags=("phgap",))
        after = m["t"] > self.playhead
        cv.create_text(xp + 5 if after else xp - 5, top,
                       text=_fmt_dur(abs(m["t"] - self.playhead)),
                       anchor="nw" if after else "ne", font=self._font,
                       fill=_C_MUSIC, tags=("phgap", "phgap_text"))

    def _draw_marks(self, w, y1):
        cv = self.cv
        top, bot = self._marker_row()
        # Cue spans: a bar from each in to the out that closes it.  A cue
        # left open runs to the next one, or to the end of the cut.
        spans, open_t = [], None
        for m in self.markers:
            if m["kind"] == "music_in":
                if open_t is not None:
                    spans.append((open_t, m["t"]))
                open_t = m["t"]
            elif m["kind"] == "music_out" and open_t is not None:
                spans.append((open_t, m["t"]))
                open_t = None
        if open_t is not None:
            spans.append((open_t, self.total_s))
        for ta, tb in spans:
            xa, xb = self._x(ta), self._x(tb)
            if xb > 0 and xa < w:
                cv.create_rectangle(xa, bot, xb, bot + 2, fill=_C_MUSIC,
                                    outline="")
        since = self._music_durations()
        for lane in (0, 1):
            top, bot = self._marker_row(lane)
            marks = [m for m in self.markers if self._lane(m) == lane]
            for n, m in enumerate(marks):
                x = self._x(m["t"])
                if x < -300 or x > w:
                    continue
                col = self._mark_colour(m)
                on = (m["order"], m["index"]) == self.sel_marker
                cv.create_line(x, bot, x, y1, fill=col, dash=(2, 4))
                edge = dict(outline=TEXT if on else "", width=2 if on else 1)
                if m["kind"] == "music_inflection":
                    # A diamond: a music moment, not yet an in or an out.
                    mid = (top + bot) / 2.0
                    r = (bot - top) / 2.0 - 1
                    cv.create_polygon(x + 3, mid - r, x + 3 + r, mid,
                                      x + 3, mid + r, x + 3 - r, mid,
                                      fill=col, **edge)
                else:
                    cv.create_rectangle(x, top + 1, x + 6, bot - 1, fill=col,
                                        **edge)
                nxt = self._x(marks[n + 1]["t"]) if n + 1 < len(marks) \
                    else w + 400
                room = nxt - x - 16
                d = since.get(id(marks[n + 1])) if n + 1 < len(marks) else None
                if d is not None and self._measure(d) + 14 <= nxt - x:
                    # The time since the music marker before, just ahead of
                    # the next one -- it wins over this one's label.
                    cv.create_text(nxt - 4, top, text=d, anchor="ne",
                                   font=self._font, fill=_C_MUSIC,
                                   tags=("mdur",))
                    room -= self._measure(d) + 8
                if self._fits(m["label"], room):
                    cv.create_text(x + 10, top, text=m["label"], anchor="nw",
                                   font=self._font, fill=TEXT if on else SUB)
        if self._rename is not None:
            entry, key = self._rename
            m = next((m for m in self.markers
                      if (m["order"], m["index"]) == key), None)
            if m is not None:
                cv.create_window(self._x(m["t"]) + 10,
                                 self._marker_row(self._lane(m))[0] - 2,
                                 anchor="nw", window=entry)

    def _draw_ghosts(self, c, y0, y1, mid, half, col, w, show_words):
        """The excised audio and handles of a pull, dimmed: a darker
        ground, the waveform faint, its words faint -- in view to trim
        into, double-click a cut's to bring it back."""
        cv = self.cv
        buf = self.audio.buffer(c.order)
        have = (buf[1], buf[1] + len(buf[2]) / float(PLAY_SR)) \
            if buf is not None and buf[0] == c.play_path else None
        dim = _dim(col)
        for tl, du, si, kind, _k in c.ghosts:
            xa, xb = self._x(tl), self._x(tl + du)
            if xb < 0 or xa > w:
                continue
            cv.create_rectangle(xa, y0 + 4, xb, y1, fill=_C_GHOST_BG,
                                outline="")
            if have is not None:
                a, b = max(si, have[0]), min(si + du, have[1])
                if b > a:
                    self._draw_wave(c, self._x(tl + a - si), self._x(tl + b - si),
                                    mid, half, dim, w,
                                    pieces=[(tl + a - si, b - a, a)])
            if kind == "cut" and self._fits("cut", xb - xa - 8):
                cv.create_text((xa + xb) / 2.0, y0 + 6, text="cut",
                               anchor="n", font=self._font, fill=SUB)
        if show_words:
            last = -1e9
            for ws, word in self._ghost_words(c):
                x = self._x(ws)
                if x < last or x < -200 or x > w:
                    continue
                cv.create_text(x + 2, y1 - 4, text=word, anchor="sw",
                               font=self._font, fill=_C_GHOST_WORD)
                last = x + 2 + self._measure(word) + self._measure(" ")

    def _ghost_words(self, c):
        """The transcript's words in a pull's excised audio and handles:
        [(timeline start, word)]."""
        words = self._raw_words(c, load=False) or []
        key = (id(words), tuple(g[:3] for g in c.ghosts))
        memo = self._gwords.get(c.order)
        if memo is not None and memo[0] == key:
            return memo[1]
        ordered, starts = _indexed(words)
        out = []
        for tl, du, si, _kind, _k in c.ghosts:
            i = bisect.bisect_left(starts, si)
            while i < len(ordered) and starts[i] < si + du:
                for s0, s1, text, _g, _src in _word_units(ordered[i]):
                    if si <= _word_point(s0, s1) < si + du:
                        out.append((tl + s0 - si, text))
                i += 1
        self._gwords[c.order] = (key, out)
        return out

    def _draw_wave(self, c, xs, xe, mid, half, col, w, pieces=None):
        pieces = c.pieces if pieces is None else pieces
        cv = self.cv
        env = self._env.get(c.order)
        a, b = max(0, int(xs)), min(w, int(xe))
        if b - a < 2:
            return
        if env is None:
            cv.create_line(a, mid, b, mid, fill=BORDER)
            return
        e_t0, e = env
        if not len(e):
            return
        if self.pps >= ENV_HZ and self._draw_samples(c, a, b, mid, half, col,
                                                     pieces):
            return
        # A region at a time: one shape across them all would bridge the
        # silence between them, and the peak of a join's pixel would reach
        # into the tape cut there.
        per = max(1, int(math.ceil(ENV_HZ / self.pps)))
        for tl, du, si in pieces:
            pa = max(a, int(math.ceil(self._x(tl))))
            pb = min(b, int(math.ceil(self._x(tl + du))))
            if pb <= pa:
                continue
            px  = np.arange(pa, pb, dtype=np.float64)
            src = si + (self.view0 + px / self.pps - tl)
            idx = np.clip(((src - e_t0) * ENV_HZ).astype(np.int64), 0, len(e) - 1)
            if per > 1:
                # Peak of every bin under each pixel, not one sample of it.
                amp = np.maximum.reduceat(e, idx)
                # reduceat runs each pixel up to the next pixel's bin; the
                # last one would run to the end of the envelope -- trim it.
                amp[-1] = e[idx[-1]:idx[-1] + per].max()
            else:
                amp = e[idx]
            amp = np.minimum(amp * self._amp(c), 1.0) * half * 0.95
            if pb - pa < 2:              # a sliver: a shape needs some width
                cv.create_line(pa, mid - amp[0] - 0.5, pa, mid + amp[0] + 0.5, fill=col)
                continue
            top = np.column_stack((px, mid - amp - 0.5)).ravel()
            bot = np.column_stack((px[::-1], (mid + amp + 0.5)[::-1])).ravel()
            cv.create_polygon(np.concatenate((top, bot)).tolist(), fill=col, outline="")

    def _draw_samples(self, c, a, b, mid, half, col, pieces=None):
        """Up close the envelope has no more detail to give: draw the audio
        itself, a region at a time so nothing cut shows through.  Each pixel
        spans its lowest and highest sample; with less than a sample to a
        pixel, a line runs through the samples.  False when the pull's audio
        isn't loaded yet."""
        buf = self.audio.buffer(c.order)
        if buf is None or buf[0] != c.play_path or not len(buf[2]):
            return False
        _path, t0, pcm = buf
        cv = self.cv
        per_px = PLAY_SR / self.pps
        k = half * 0.95 * self._amp(c) / 32768.0
        last = len(pcm) - 1
        for tl, du, si in (c.pieces if pieces is None else pieces):
            pa = max(a, int(math.ceil(self._x(tl))))
            pb = min(b, int(math.ceil(self._x(tl + du))))
            if pb - pa < 2:
                continue
            # The sample under this region's first pixel.
            first = (si + self.view0 + pa / self.pps - tl - t0) * PLAY_SR
            if per_px >= 1.0:
                edges = (first + np.arange(pb - pa + 1) * per_px).astype(np.int64)
                edges = np.clip(edges, 0, last)
                run = pcm[edges[0]:edges[-1] + 1]
                off = edges[:-1] - edges[0]
                hi = np.maximum.reduceat(run, off) * k
                lo = np.minimum.reduceat(run, off) * k
                xs = np.arange(pa, pb, dtype=np.float64)
                top = np.column_stack((xs, np.maximum(mid - hi - 0.5, mid - half))).ravel()
                bot = np.column_stack((xs[::-1], np.minimum(mid - lo + 0.5,
                                                            mid + half)[::-1])).ravel()
                cv.create_polygon(np.concatenate((top, bot)).tolist(),
                                  fill=col, outline="")
                continue
            i0 = max(0, int(math.ceil(first)))
            i1 = min(last, int(first + (pb - pa) * per_px))
            if i1 - i0 < 1:
                continue
            idx = np.arange(i0, i1 + 1)
            xs = pa + (idx - first) / per_px
            ys = np.clip(mid - pcm[idx] * k, mid - half, mid + half)
            cv.create_line(np.column_stack((xs, ys)).ravel().tolist(), fill=col)
        return True

    def _draw_snap_ticks(self, c, top, bot, w):
        """Where an edge will snap: short ticks top and bottom of the lane, as
        the waveform editor draws them."""
        sil = self._sil.get(c.order)
        if not sil or self.pps < SNAP_TICKS_PPS:
            return
        h = self._ls
        for tl, du, si in c.pieces:
            lo, hi = bisect.bisect_left(sil, si), bisect.bisect_right(sil, si + du)
            for b in sil[lo:hi]:
                x = self._x(tl + b - si)
                if 0 <= x < w:
                    self.cv.create_line(x, top, x, top + h, fill=_C_SNAP_TICK)
                    self.cv.create_line(x, bot - h, x, bot, fill=_C_SNAP_TICK)

    def _tick_at(self, x, y):
        """The speech start or stop a click at (x, y) is on -- in the tick
        rows along the top and bottom of the lane, within TICK_PX of a
        tick -- as timeline time, or None."""
        if self.pps < SNAP_TICKS_PPS:
            return None
        y0, y1 = self._track_box()
        ls = self._ls
        top, bot = y0 + ls + 8, y1 - ls - 8
        if not (top - 2 <= y <= top + ls + 2 or bot - ls - 2 <= y <= bot + 2):
            return None
        t = self._t(x)
        best = None
        for c in self._clips_in(t - TICK_PX / self.pps, t + TICK_PX / self.pps):
            sil = self._sil.get(c.order) or ()
            for tl, du, si in c.pieces:
                lo = bisect.bisect_left(sil, si + (t - tl) - TICK_PX / self.pps)
                hi = bisect.bisect_right(sil, si + (t - tl) + TICK_PX / self.pps)
                for b in sil[lo:hi]:
                    if not si <= b <= si + du:
                        continue
                    bt = tl + b - si
                    d = abs(self._x(bt) - x)
                    if d <= TICK_PX and (best is None or d < best[0]):
                        best = (d, bt)
        return None if best is None else best[1]

    def _draw_words(self, c, xs, xe, y, w):
        """Transcript words along the bottom of the lane, each at its own
        start time; one that would run into the last is left out."""
        cv = self.cv
        last = -1e9
        space = self._measure(" ")
        for ws, we, word in c.words:
            x = self._x(ws)
            if x > w:
                break
            if x < last or x < xs or x < -200:
                continue
            ww = self._measure(word)
            if x + 2 + ww > xe - 2:
                continue
            item = cv.create_text(x + 2, y, text=word, anchor="sw",
                                  font=self._font, fill=SUB)
            self._word_items.append((ws, we, item))
            last = x + 2 + ww + space

    def _light_word(self):
        """Light the word under the playhead."""
        hit = None
        for ws, we, item in self._word_items:
            if ws <= self.playhead < we:
                hit = item
                break
        if hit == self._lit_word:
            return
        if self._lit_word is not None:
            self.cv.itemconfig(self._lit_word, fill=SUB)
        if hit is not None:
            self.cv.itemconfig(hit, fill=ACCENT)
        self._lit_word = hit

    def _draw_overview(self):
        ov = self.ov
        w = max(1, ov.winfo_width()); h = max(1, ov.winfo_height())
        if self.total_s <= 0:
            ov.delete("all")
            self._ov_key = None
            return
        k = w / self.total_s
        # The strip only changes with the cut; a redraw mostly just moves the
        # view box.
        key = (w, h, self.total_s, [(c.start, c.end, c.colour()) for c in self.clips],
               self.part_marks, [(m["t"], m["kind"]) for m in self.markers])
        if key != self._ov_key:
            self._ov_key = key
            ov.delete("all")
            for c in self.clips:
                ov.create_rectangle(c.start * k, 7, max(c.start * k + 1, c.end * k),
                                    h - 7, fill=c.colour(), outline="")
            for pt, _ in self.part_marks:
                ov.create_line(pt * k, 0, pt * k, h, fill=_C_PART)
            for m in self.markers:
                ov.create_line(m["t"] * k, 0, m["t"] * k, 6,
                               fill=self._mark_colour(m))
            ov.create_rectangle(0, 1, 0, h - 1, outline=TEXT, tags=("view",))
            ov.create_line(0, 0, 0, h, fill=_C_PLAYHEAD, width=2, tags=("ph",))
        ov.coords("view", self.view0 * k, 1, (self.view0 + self._span()) * k, h - 1)
        ov.coords("ph", self.playhead * k, 0, self.playhead * k, h)

    def _tc_text(self):
        """The playhead's time, to the millisecond once zoomed in that far."""
        return _fmt_tc(self._to_cut_t(self.playhead),
                       3 if self.pps >= ENV_HZ else 1)

    def _place_preroll(self):
        """The dotted line where play will start, stopped with pre-roll on:
        the pre-roll ahead of the insertion point, as play() counts it
        (_preroll_start -- in the finished cut, with the surrounding audio
        shown and skipped).  None while playing, or with no pre-roll."""
        y1 = self._track_box()[1]
        at = None
        if not self._playing and _MONITOR["preroll_on"]:
            at = self._preroll_start(self.insert)
            if at >= self.insert - 1e-6:
                at = None
        if at is None:
            self.cv.itemconfigure("pre", state="hidden")
            return
        x = self._x(at)
        self.cv.coords("pre", x, 0, x, y1)
        self.cv.itemconfigure("pre", state="normal")

    def _move_playhead(self):
        x = self._x(self.playhead)
        y1 = self._track_box()[1]
        self.cv.coords("ph", x, 0, x, y1)
        self._place_preroll()
        self._place_marker_gap()
        if self.total_s > 0:
            k = max(1, self.ov.winfo_width()) / self.total_s
            self.ov.coords("ph", self.playhead * k, 0, self.playhead * k,
                           self.ov.winfo_height())
        self.tc_lbl.config(text=self._tc_text())
        self._light_word()
        self._light_script_word()

    # ── Status ───────────────────────────────────────────────────────────
    def _update_status(self):
        self._show_default_fade()
        self._show_cut_fade()
        m = self._marker(self.sel_marker)
        if m is not None:
            c = self._clip(m["order"])
            kind = {"music_in": "music in", "music_out": "music out",
                    "music_inflection": "music inflection",
                    "sfx": "SFX spot", "note": "note"}.get(m["kind"], "mark")
            self.status.config(fg=SUB, text="   ·   ".join((
                m["label"], kind, _fmt_tc(m["t"]),
                "on " + (c.label if c else "?"),
                keys.kbd("drag to move, double-click to name, Ctrl+click or Delete to remove"))))
            return
        c = self._clip(self.sel_order) or self._clip(self._order_at(self.playhead))
        if c is None:
            self.status.config(text="{} pulls  ·  {}".format(
                len(self.clips), _fmt_tc(self.total_s)), fg=SUB)
            return
        reg = self.sel_region
        if reg is not None and reg[0] == c.order and reg[1] < len(c.segments):
            s, e = c.segments[reg[1]]
            sp = self._space(*reg)
            self.status.config(fg=SUB, text="   ·   ".join(p for p in (
                c.label, "region {} of {}".format(reg[1] + 1, len(c.segments)),
                "{} → {}".format(secs_tc(s), secs_tc(e)),
                "{:.1f}s".format(e - s),
                "{:.2f}s in front".format(sp["value"]) if sp else "",
                ", . nudge it   ·   B splits") if p))
            return
        segs = len(c.pieces)
        parts = ["{}".format(c.label),
                 "{} → {}".format(secs_tc(c.src_lo), secs_tc(c.src_hi)),
                 "{:.1f}s".format(c.end - c.start),
                 "{} segment{}".format(segs, "" if segs == 1 else "s"),
                 "gap after {:.2f}s".format(c.gap),
                 c.res.get("status", "")]
        self.status.config(text="   ·   ".join(p for p in parts if p),
                           fg=SUB)

    # ── Selection / navigation ───────────────────────────────────────────
    def select(self, order):
        self.sel_order = order
        if self.sel_region is not None:
            self._range = None           # the pull replaces the region
        self.sel_region = None
        self.sel_marker = None
        self._mark_selected_in_script()
        self.redraw()
        self._update_status()

    def _select_region(self, order, k):
        """One region of a pull, as the grabber takes it: highlighted, so
        Delete takes it out and Space plays it, and the one , . nudge."""
        self.sel_order  = order
        self.sel_region = (order, k)
        self.sel_marker = None
        self._mark_selected_in_script()
        self._sync_region_range()

    def _sync_region_range(self):
        """Keep the selected region's highlight on it as edits move it."""
        if self.sel_region is None:
            return
        o, k = self.sel_region
        c = self._clip(o)
        if c is None or k >= len(c.pieces):
            self.sel_region = self._range = None
            return
        tl, du, _si = c.pieces[k]
        self._range = (o, tl, tl + du)

    def seek(self, t, center=False):
        """Go to t -- the playhead and the insertion point, and the
        playback too if it is running (the ruler, the script, Home)."""
        self.playhead = self.insert = max(0.0, min(t, self.total_s))
        if self.player is not None and self._playing:
            self.player.seek(self._to_player(self.playhead))
        span = self._span()
        if center or not (self.view0 <= self.playhead <= self.view0 + span):
            self.view0 = self.playhead - span * (0.3 if center else 0.1)
            self.redraw()
        else:
            self._move_playhead()
        self._highlight_script(self._order_at(self.playhead))
        self._update_status()

    def set_insert(self, t):
        """Place the insertion point.  While the cut plays this leaves the
        playback (and the view) alone -- it is where the next play starts,
        and where a stop returns to."""
        self.insert = max(0.0, min(t, self.total_s))
        if self._playing:
            self.redraw()
            return
        self.playhead = self.insert
        self._move_playhead()
        self._highlight_script(self._order_at(self.playhead))
        self._update_status()

    # ── Editing on the track ─────────────────────────────────────────────
    def _hit(self, x, y):
        """What a press at (x, y) would take: ("in" | "out", clip, segment)
        on an edge, ("select", clip, segment) in a region's top half,
        ("grab", clip, segment) in its bottom half, ("gap", clip, segment)
        in the silence in front of a region -- between two pulls, or
        inside one -- ("marker", mark) on a flag, ("ruler",) above the
        track, or ("none",)."""
        y0, y1 = self._track_box()
        reach = max(6, self._ls // 2)
        if y < y0:
            lane = next((ln for ln in (0, 1) if self._marker_row(ln)[0] - 2
                         <= y <= self._marker_row(ln)[1] + 1), None)
            if lane is not None:
                near = min((m for m in self.markers if self._lane(m) == lane),
                           default=None,
                           key=lambda m: abs(x - self._x(m["t"]) - 3))
                if near is not None and \
                        abs(x - self._x(near["t"]) - 3) <= reach:
                    return ("marker", near, None)
            return ("ruler", None, None)
        if y > y1:
            return ("none", None, None)
        fh = self._fade_handle_at(x, y)
        if fh is not None:
            return ("fade", fh[0], (fh[1], fh[2]))
        t = self._t(x)
        i = bisect.bisect_right(self._starts, t) - 1
        best = None
        for c in self.clips[max(0, i - 1):i + 2]:
            last = len(c.pieces) - 1
            for k, (tl, du, _si) in enumerate(c.pieces):
                xi, xo = self._x(tl), self._x(tl + du)
                # Inside the segment only, so the two sides of a cut stay
                # separate; a pull's outer edges also take a little slack.
                # A wide target, but the middle of a narrow region is still
                # the region's.
                reach = min(EDGE_PX, max(4.0, (xo - xi) * EDGE_SHARE))
                if xi - (3 if k == 0 else 0) <= x <= xi + reach:
                    d = abs(x - xi)
                    if best is None or d < best[0]:
                        best = (d, ("in", c, k))
                if xo - reach <= x <= xo + (3 if k == last else 0):
                    d = abs(x - xo)
                    if best is None or d < best[0]:
                        best = (d, ("out", c, k))
        if best is not None:
            return best[1]
        tick = self._tick_at(x, y)
        if tick is not None:
            return ("tick", self._clip_at(tick), tick)
        if self.excised:
            for c in self.clips[max(0, i - 1):i + 2]:
                g = c.ghost_at(t)
                if g is None:
                    continue
                if g[3] == "cut" and 0 < g[4] < len(c.pieces):
                    # A cut's outer quarters (at least CUT_EDGE_PX) take
                    # the boundary on that side alone; only its middle
                    # drags the whole cut.
                    xa, xb = self._x(g[0]), self._x(g[0] + g[1])
                    zone = max(CUT_EDGE_PX, (xb - xa) * 0.25)
                    if x - xa <= zone or xb - x <= zone:
                        if x - xa <= xb - x:
                            return ("out", c, g[4] - 1)
                        return ("in", c, g[4])
                return ("ghost", c, g)
        c = self._clip_at(t)
        if c is not None:
            k = c.piece_at(t)
            if k is None:
                # Silence inside the pull, where a region was moved later.
                k = next((n for n, (tl, _du, _si) in enumerate(c.pieces)
                          if tl > t), None)
                return ("gap", c, k) if k else ("none", None, None)
            # Pro Tools' Smart Tool split: selector above, grabber below.
            return ("select" if y < (y0 + y1) / 2.0 else "grab", c, k)
        if 0 <= i < len(self.clips) - 1:
            return ("gap", self.clips[i + 1], 0)
        return ("none", None, None)

    def _prev_clip(self, c):
        i = next((n for n, x in enumerate(self.clips) if x.order == c.order), 0)
        return self.clips[i - 1] if i > 0 else None

    def _on_motion(self, e):
        if self._drag is not None:
            return
        j = self._joint_at(e.x, e.y)
        if j is not getattr(self, "_hover_joint", None):
            self._hover_joint = j
            self.redraw()
            if j is not None:
                self._show_joint(j)
            else:
                self._update_status()
        self._pointer = (e.x, e.y)
        kind, c, k = self._hit(e.x, e.y)
        # An edge shows which side of the boundary it is: the right side of
        # the region before it, or the left side of the one after.  Shift
        # over two that butt takes both (the roll): the double arrow.
        cur = {"in": self._cur_in, "out": self._cur_out,
               "gap": "sb_h_double_arrow", "marker": "sb_h_double_arrow",
               "select": "xterm", "grab": "fleur",
               "ruler": "hand2", "ghost": "xterm",
               "tick": "hand2"}.get(kind, "arrow")
        if kind == "fade":
            # A fade handle: the diagonal of its slope (up for a fade in,
            # down for a fade out).
            cur = "size_ne_sw" if k[1] == "in" else "size_nw_se"
        if kind == "ghost" and k[3] == "cut":
            cur = "sb_h_double_arrow"        # a cut drags
        seam = self._roll_at(e, kind, c, k)
        if seam is not None:
            cur = "sb_h_double_arrow"
        if self.cv.cget("cursor") != cur:
            self.cv.config(cursor=cur)
        self.cv.delete("hover")
        if seam is not None:
            # Shift on a seam: both sides light, as both will move.
            y0, y1 = self._track_box()
            (cl, kl), (cr, kr) = seam
            for hx in (self._x(cl.pieces[kl][0] + cl.pieces[kl][1]),
                       self._x(cr.pieces[kr][0])):
                self.cv.create_line(hx, y0, hx, y1, fill=WARN, width=2,
                                    tags=("hover",))
        elif kind in ("in", "out"):
            tl, du, _si = c.pieces[k]
            hx = self._x(tl if kind == "in" else tl + du)
            y0, y1 = self._track_box()
            self.cv.create_line(hx, y0, hx, y1, fill=ACCENT, width=2,
                                tags=("hover",))

    def _on_shift(self, down):
        """Shift went down or up with the pointer over the track: the
        cursor and the lit edges are what a press would take now."""
        at = getattr(self, "_pointer", None)
        if at is None or self._drag is not None:
            return

        class _At(object):
            x, y = at
            state = 0x0001 if down else 0
        self._on_motion(_At())

    def _on_track_press(self, e):
        self.cv.focus_set()
        t = self._t(e.x)
        kind, c, k = self._hit(e.x, e.y)
        self._end_rename(commit=True)
        self._tx_anchor = self._tx_head = None
        if kind == "marker":
            self._range = None
            self.select_marker((c["order"], c["index"]))
            if e.state & MOD_MASK:           # Ctrl+click deletes it
                self.delete_marker()
                return
            self._drag = {"mode": "marker", "x0": e.x, "t0": c["t"],
                          "key": (c["order"], c["index"]), "moved": False}
            return
        self.sel_marker = None
        if kind == "ruler":
            self._drag = {"mode": "scrub", "y": e.y}
            self.seek(t)
            return
        if kind == "tick":
            # A speech start or stop: the insertion point goes right there.
            self._range = None
            self.sel_region = None
            self.set_insert(k)
            self.redraw()
            return
        if kind == "ghost":
            # Surrounding audio: a click is a place to listen from; a cut
            # dragged moves both its edges together -- the out before it
            # and the in after it -- so the same length of tape comes out
            # from a little earlier or later.
            self._range = None
            self.sel_region = None
            g = k
            if g[3] == "cut" and 0 < g[4] < len(c.pieces):
                self._drag = self._roll_drag(((c, g[4] - 1), (c, g[4])), e.x)
                self._drag["t"] = t
                self.select(c.order)
                return
            self.set_insert(t)
            self.redraw()
            return
        if kind == "fade":
            # A fade handle: drag it along the top of the region.
            pk, side = k
            tl, du, _si = c.pieces[pk]
            mark = next((m for m in self._fade_marks(c)
                         if m[0] == pk and m[1] == side), None)
            edges = self._fade_edges(c, pk, side)
            cross = bool(mark and mark[5])
            # Its end goes no further than its own region (a crossfade's
            # end on this side lies over this region too).
            room = du
            self._range = None
            self.sel_region = None
            self._drag = {"mode": "fade", "x0": e.x, "moved": False,
                          "side": side, "edge": tl if side == "in" else tl + du,
                          "cross": cross, "edges": edges, "room": room,
                          "secs0": mark[4] if mark else 0.0}
            self.select(c.order)
            return
        seam = self._roll_at(e, kind, c, k)
        if seam is not None:
            self._range = None
            self.sel_region = None
            self._drag = self._roll_drag(seam, e.x)
            self.select(c.order)
            return
        if kind in ("in", "out"):
            self._range = None
            # The insertion point pulls the edge to it -- unless it is parked on
            # this edge already (it is, after a trim), or the edge could never
            # leave.  Not the playhead: that is a moving target during playback.
            tl, du, _si = c.pieces[k]
            edge = tl if kind == "in" else tl + du
            near = abs(self.insert - edge) * self.pps <= match_review.SNAP_PLAYHEAD_PX
            self._drag = {"mode": kind, "order": c.order, "k": k, "x0": e.x,
                          "segs0": list(c.segments), "gaps0": list(c.seg_gaps),
                          "moved": False,
                          "ph": None if near else c.src_at(self.insert)}
            if e.state & (ALT_MASK | 0x0001):
                # Alt, or Shift beside silence: the silence on the far side
                # of this edge takes up the trim, so nothing after it moves
                # and the audio on the other side isn't touched.
                across = self._region_across(c, k, kind)
                if across is not None:
                    rc, rk = (across if kind == "out" else (c, k))
                    self._drag["hold"] = self._space(rc.order, rk)
            self.select(c.order)
            return
        if kind == "select":
            # Selector: highlight from here; Shift extends the span.
            a = min(max(t, c.start), c.end)
            if e.state & 0x0001 and self._range:
                o, ra, rb = self._range
                anchor = ra if abs(a - rb) < abs(a - ra) else rb
                self._range = (o, anchor, a)
                placed = True
            else:
                self._range = (c.order, a, a)
                placed = False
            self.sel_region = None
            self._drag = {"mode": "range", "x0": e.x, "y0": e.y, "y": e.y,
                          "t": a, "placed": placed}
            if c.order != self.sel_order:
                self.sel_order = c.order
                self._mark_selected_in_script()
            self.redraw()
            self._status_range()
            return
        if kind == "grab" and e.state & 0x0001 and not e.state & ALT_MASK:
            # Shift+grab: slip the region's boundaries over its audio --
            # both edges move together, the audio stays where it is.
            self._select_region(c.order, k)
            self._drag = self._slip_drag(c, k, e.x)
            self.redraw()
            if self._drag is None:
                self.status.config(fg=SUB, text="Nothing in front of the first "
                                   "region to slip into.")
            return
        if kind == "grab":
            # Grabber: the region is selected; dragging moves it (and
            # everything after) by changing the silence in front of it.
            self._select_region(c.order, k)
            self._drag = {"mode": "gap", "x0": e.x, "moved": False,
                          "grabbed": (c.order, k),
                          "space": self._space(c.order, k)}
            self.redraw()
            self._status_range()
            return
        self._range = None
        self.sel_region = None
        if kind == "gap":
            self._drag = {"mode": "gap", "x0": e.x, "moved": False,
                          "space": self._space(c.order, k), "t": t}
            return
        self.set_insert(t)
        self.redraw()

    def _on_track_drag(self, e):
        d = self._drag
        if d is None:
            return
        mode = d["mode"]
        if mode == "scrub":
            # Up and down zoom about the moment under the pointer; across
            # moves the playhead, as ever.
            t = self._t(e.x)
            self._vzoom(d, e, t, e.x)
            self.seek(t)
            return
        if mode == "vzoom":
            self._vzoom(d, e, d["t"], self._x(d["t"]))
            return
        if mode == "range":
            if self._range is None:
                return
            if not d["placed"] and abs(e.y - d["y0"]) > DRAG_PX and \
                    abs(e.y - d["y0"]) > abs(e.x - d["x0"]):
                # A click that goes up or down, not across: the insertion
                # point at the click, and the drag zooms about it.
                d["mode"] = "vzoom"
                self._range = None
                self.set_insert(d["t"])
                self._vzoom(d, e, d["t"], self._x(d["t"]))
                return
            o, a, _b = self._range
            free = bool(e.state & MOD_MASK)
            b = min(max(self._t(e.x), 0.0), self.total_s)
            if abs(self._x(b) - self._x(a)) >= DRAG_PX and not d["placed"]:
                d["placed"] = True           # a drag, not a click: snap its start
                a = self._snap_timeline(a, free)
            self._range = (o, a, self._snap_timeline(b, free))
            self.redraw()
            self._status_range()
            return
        d["free"] = bool(e.state & MOD_MASK)
        dx = e.x - d["x0"]
        if not d["moved"]:
            if abs(dx) < DRAG_PX:
                return
            d["moved"] = True
            self.cv.delete("hover")
        dt = dx / self.pps
        if mode == "marker":
            d["value"] = min(max(d["t0"] + dt, 0.0), self.total_s)
            m = self._marker(d["key"])
            if m is not None:
                m["t"] = d["value"]          # just the flag, until release
            self.redraw()
            self.status.config(fg=TEXT, text="{}   {}".format(
                m["label"] if m else "", _fmt_tc(d["value"])))
            return
        if mode == "fade":
            d["value"] = self._fade_dragged(d, e.x)
            self._layout(self._fade_overrides(d["edges"], d["value"]))
            self.redraw()
            self.status.config(fg=TEXT, text="{} {:.0f} ms".format(
                "Crossfade" if d["cross"] else "Fade " + d["side"],
                d["value"] * 1000))
            return
        if mode == "slip":
            d["value"] = self._slipped(d, dt)
            self._layout(self._slip_overrides(d))
            self._sync_region_range()
            self.redraw()
            self._status_slip(d)
            return
        if mode == "gap":
            sp = d["space"]
            if sp is None:
                return
            d["value"] = max(0.0, sp["value"] + dt)
            self._layout(self._space_override(sp, d["value"]))
            self._sync_region_range()
        elif mode == "roll":
            d["value"] = self._rolled(d, dt)
            self._layout(self._with_riding_fades(
                d, {o: {"segments": s} for o, s in d["value"].items()}))
        else:
            d["value"] = self._trimmed(d, dt)
            self._layout(self._trim_overrides(d))
        self.redraw()
        self._show_snapped(d)
        self._status_drag(d)

    # ── Shift: edits that move nothing after them ────────────────────────
    def _next_clip(self, c):
        i = next((n for n, x in enumerate(self.clips) if x.order == c.order), None)
        return self.clips[i + 1] if i is not None and i + 1 < len(self.clips) \
            else None

    def _region_across(self, c, k, side):
        """The region across region k's in or out edge, as (clip, index) --
        inside the pull or in the pull next to it -- or None."""
        if side == "out":
            if k + 1 < len(c.pieces):
                return c, k + 1
            n = self._next_clip(c)
            return (n, 0) if n is not None and n.pieces else None
        if k > 0:
            return c, k - 1
        p = self._prev_clip(c)
        return (p, len(p.pieces) - 1) if p is not None and p.pieces else None

    def _roll_at(self, e, kind, c, k):
        """The seam a Shift-press at e would roll, as ((left clip, index),
        (right clip, index)), or None: either side of a boundary where the
        two regions butt -- inside a pull or between two, the cut opened up
        or not -- or anywhere in the silence between two regions.  An edge
        with silence beside it isn't rolled: Shift there trims that edge
        alone into the silence (the press's "hold"), as Alt does anywhere."""
        if not e.state & 0x0001 or e.state & ALT_MASK or c is None:
            return None
        if kind == "gap":
            if k is None or not 0 <= k < len(c.pieces):
                return None
            left = self._region_across(c, k, "in")
            return (left, (c, k)) if left is not None else None
        if kind not in ("in", "out"):
            return None
        across = self._region_across(c, k, kind)
        if across is None:
            return None
        rc, rk = (across if kind == "out" else (c, k))
        sp = self._space(rc.order, rk)
        if sp is not None and sp["value"] > 1e-4:
            return None                  # silence beside it: trim into that
        return ((c, k), across) if kind == "out" else (across, (c, k))

    def _slip_drag(self, c, k, x):
        """A Shift-drag on a region's grabber: both its edges, and the
        silence either side, so the audio holds its place on the track.
        None for the first region of the cut -- nothing in front of it."""
        before = self._space(c.order, k)
        if before is None:
            return None
        if k + 1 < len(c.pieces):
            after = self._space(c.order, k + 1)
        else:
            n = self._next_clip(c)
            after = self._space(n.order, 0) if n is not None and n.pieces else None
        segs = (list(c.segments) if len(c.segments) == len(c.pieces)
                else [(si, si + du) for _tl, du, si in c.pieces])
        return {"mode": "slip", "order": c.order, "k": k, "x0": x,
                "moved": False, "segs0": [tuple(sg) for sg in segs],
                "gaps0": list(c.seg_gaps), "before": before, "after": after,
                "end": self._file_end.get(c.play_path, float("inf"))}

    def _slipped(self, d, dt):
        """dt held to what there is: the silence in front (moving earlier)
        and behind (later), and the recording between the pull's own
        neighbouring regions.  Returns (dt, segments)."""
        segs, k = d["segs0"], d["k"]
        a, b = segs[k]
        lo = -d["before"]["value"]
        hi = d["after"]["value"] if d["after"] is not None else float("inf")
        lo = max(lo, (segs[k - 1][1] if k > 0 else 0.0) - a)
        hi = min(hi, (segs[k + 1][0] if k + 1 < len(segs) else d["end"]) - b)
        dt = max(lo, min(hi, dt)) if lo <= hi else 0.0
        out = list(segs)
        out[k] = (a + dt, b + dt)
        return dt, out

    def _slip_spaces(self, d):
        """The silence either side after the slip: {owner: gap_after_s}
        for the gaps after pulls, and the pull's own join silences."""
        dt, _segs = d["value"]
        gaps = list(d["gaps0"])
        after_pulls = {}
        for sp, v in ((d["before"], d["before"]["value"] + dt),
                      (d["after"], (d["after"] or {}).get("value", 0.0) - dt)):
            if sp is None:
                continue
            v = max(0.0, v)
            if sp["k"] == 0:
                after_pulls[sp["owner"]] = v
            elif sp["k"] - 1 < len(gaps):
                gaps[sp["k"] - 1] = v
        return gaps, after_pulls

    def _slip_overrides(self, d):
        _dt, segs = d["value"]
        gaps, after_pulls = self._slip_spaces(d)
        over = {d["order"]: {"segments": segs, "seg_gaps": gaps}}
        for o, v in after_pulls.items():
            over.setdefault(o, {}).update({"gap_after_s": v, "gap_after": True})
        return self._with_riding_fades(d, over)

    def _commit_slip(self, d):
        dt, segs = d["value"]
        if abs(dt) < 1e-6:
            return
        gaps, after_pulls = self._slip_spaces(d)
        segs, gaps = _tidy(segs, gaps)
        self.app._assembly_edit_many({d["order"]: (segs, gaps)},
                                     gaps_after=after_pulls,
                                     fades=self._riding_fades(d))

    def _status_slip(self, d):
        dt, segs = d["value"]
        c = self._clip(d["order"])
        a, b = segs[d["k"]]
        self.status.config(fg=TEXT, text="Slip   {} region {}   {} → {}   "
                           "({:+.3f}s)   ·   the audio stays where it is".format(
                               c.label if c else "", d["k"] + 1,
                               secs_tc(a), secs_tc(b), dt))

    def _roll_drag(self, seam, x):
        (cl, kl), (cr, kr) = seam
        seam_t = cr.pieces[kr][0]
        return {"mode": "roll", "x0": x, "moved": False,
                "left": (cl.order, kl), "right": (cr.order, kr),
                "segsL": list(cl.segments), "gapsL": list(cl.seg_gaps),
                "segsR": list(cr.segments), "gapsR": list(cr.seg_gaps),
                "end": self._file_end.get(cl.play_path, float("inf")),
                "seam": seam_t,
                "near": abs(self.insert - seam_t) * self.pps
                <= match_review.SNAP_PLAYHEAD_PX}

    def _rolled(self, d, dt):
        """Both sides of a seam moved by dt: the out before it and the in
        after it, each held inside its own region and its file.  Snaps to
        speech on either side, or the seam to the insertion point.
        Returns {order: segments} for the one or two pulls it touches."""
        (ol, kl), (orr, kr) = d["left"], d["right"]
        aL, bL = d["segsL"][kl]
        aR, bR = d["segsR"][kr]
        d["snapped"] = False
        if not d.get("free") and _MONITOR["snap"]:
            cands = []
            for o, edge in ((orr, aR), (ol, bL)):
                s = match_review.snap_to_boundary(
                    edge + dt, self._sil.get(o) or (),
                    match_review.SNAP_PX / self.pps)
                if s != edge + dt:
                    cands.append(s - edge)
            if not d["near"] and abs(d["seam"] + dt - self.insert) * self.pps \
                    <= match_review.SNAP_PLAYHEAD_PX:
                cands.append(self.insert - d["seam"])
            if cands:
                dt = min(cands, key=lambda c: abs(c - dt))
                d["snapped"] = True
        lo = max(aL + MIN_SEG_S - bL, -aR)
        hi = min(bR - MIN_SEG_S - aR, d["end"] - bL)
        dt = min(max(dt, lo), hi)
        d["dt"] = dt
        left = [tuple(s) for s in d["segsL"]]
        right = left if ol == orr else [tuple(s) for s in d["segsR"]]
        left[kl] = (aL, bL + dt)
        right[kr] = (aR + dt, bR)
        return {ol: left, orr: right}

    def _held_silence(self, d):
        """The silence across a Shift-trimmed edge, after the trim."""
        hold, k = d["hold"], d["k"]
        a0, b0 = d["segs0"][k]
        a, b = d["value"][k]
        return max(0.0, hold["value"] + (a - a0 if d["mode"] == "in" else b0 - b))

    def _trim_overrides(self, d):
        over = {d["order"]: {"segments": d["value"]}}
        if d.get("hold") is not None:
            for o, f in self._space_override(d["hold"],
                                             self._held_silence(d)).items():
                over.setdefault(o, {}).update(f)
        return self._with_riding_fades(d, over)

    # An edge's own fade rides with it, the length it was, however far the
    # edge is dragged.  It is kept by the edge's source time, and only found
    # again within FADE_PIN_S of it (engines.edge_fade), so a drag moves it.
    def _riding_fades(self, d):
        """The fades the edges this drag has moved take with them, as
        [(order, side, source time, seconds or None)] to set in that order
        (engines.set_edge_fade).  An edge on the default needs nothing."""
        if "value" not in d:
            return []
        if d["mode"] == "roll":
            moved = [(o, d[was], d["value"][o]) for o, was in
                     {d["right"][0]: "segsR", d["left"][0]: "segsL"}.items()]
        else:
            moved = [(d["order"], d["segs0"],
                      d["value"][1] if d["mode"] == "slip" else d["value"])]
        rows = {r.get("order"): r for r in self.app.results or ()}
        off, on = [], []
        for order, old, new in moved:
            r = rows.get(order)
            if r is None or len(old) != len(new):
                continue
            for was, now in zip(old, new):
                for side, a, b in (("in", was[0], now[0]),
                                   ("out", was[1], now[1])):
                    m = engines._edge_fade_entry(r, side, a)
                    if m is not None and abs(a - b) > 1e-6:
                        off.append((order, side, a, None))
                        on.append((order, side, b, float(m.get("len") or 0.0)))
        return off + on

    def _with_riding_fades(self, d, over):
        """`over`, a drag's _layout overrides, with its riding fades."""
        rows = {r.get("order"): r for r in self.app.results or ()}
        for order, side, src, secs in self._riding_fades(d):
            f = over.setdefault(order, {})
            tmp = {"fades": [dict(m) for m in f.get(
                "fades", rows[order].get("fades") or ())]}
            engines.set_edge_fade(tmp, side, src, secs)
            f["fades"] = tmp.get("fades", [])
        return over

    # A "space" is the silence in front of one region, which is what
    # moving that region changes: {"order", "k", "owner", "value"}, and for
    # a join inside a pull the pull's "segments" and "gaps" too.
    def _space(self, order, k):
        """The space in front of region k of a pull: the gap after the
        pull before it (k == 0), else the pull's own silence at that join.
        None in front of the first pull -- nothing there to give or take."""
        c = self._clip(order)
        if c is None or k is None or not 0 <= k < max(1, len(c.pieces)):
            return None
        if k == 0:
            prev = self._prev_clip(c)
            if prev is None:
                return None
            return {"order": order, "k": 0, "owner": prev.order,
                    "value": prev.gap}
        return {"order": order, "k": k, "owner": order,
                "value": c.seg_gaps[k - 1], "gaps": list(c.seg_gaps),
                "segments": list(c.segments)}

    def _space_override(self, sp, value):
        """The space set to `value`, as _layout overrides (a drag)."""
        if sp["k"] == 0:
            return {sp["owner"]: {"gap_after_s": value, "gap_after": True}}
        gaps = list(sp["gaps"])
        gaps[sp["k"] - 1] = value
        return {sp["owner"]: {"seg_gaps": gaps}}

    def _commit_space(self, sp, value):
        """The space set to `value` in Step 4: the gap after the pull in
        front, or the pull's own joins through its card's accept."""
        if sp["k"] == 0:
            self.app._assembly_set_gap(sp["owner"], value)
            return
        gaps = list(sp["gaps"])
        gaps[sp["k"] - 1] = value
        self.app._assembly_set_segments(sp["owner"], sp["segments"], gaps)

    def _space_name(self, sp):
        c = self._clip(sp["order"])
        if sp["k"] == 0:
            o = self._clip(sp["owner"])
            return "gap after {}".format(o.label if o else "")
        return "silence before region {} of {}".format(
            sp["k"] + 1, c.label if c else "")

    def _trimmed(self, d, dt):
        """The pull's segments with one edge moved by dt seconds and snapped,
        held inside the neighbouring segments and the file."""
        segs = [list(s) for s in d["segs0"]]
        k = d["k"]
        a, b = segs[k]
        if d["mode"] == "in":
            lo = segs[k - 1][1] if k > 0 else 0.0
            segs[k][0] = max(min(self._snap_edge(d, a + dt), b - MIN_SEG_S), lo)
        else:
            c = self._clip(d["order"])
            hi = segs[k + 1][0] if k + 1 < len(segs) else \
                self._file_end.get(c.play_path if c else None, float("inf"))
            segs[k][1] = min(max(self._snap_edge(d, b + dt), a + MIN_SEG_S), hi)
        hold = d.get("hold")
        if hold is not None:
            # Shift: it opens out only as far as the silence there goes.
            if d["mode"] == "in":
                segs[k][0] = max(segs[k][0], a - hold["value"])
            else:
                segs[k][1] = min(segs[k][1], b + hold["value"])
        return [tuple(s) for s in segs]

    def _snap_edge(self, d, src):
        """Where a dragged edge lands, at source time src: on a speech start
        or stop, or the playhead, if it is near one -- the waveform editor's
        snap, at the same distances on screen."""
        if d.get("free") or not _MONITOR["snap"]:
            d["snapped"] = False
            return src
        best = match_review.snap_to_boundary(
            src, self._sil.get(d["order"]) or (),
            match_review.SNAP_PX / self.pps, d.get("ph"),
            match_review.SNAP_PLAYHEAD_PX / self.pps)
        d["snapped"] = best != src
        return best

    def _snap_timeline(self, t, free=False):
        """A highlight's edge at timeline time t, snapped the same way."""
        c = self._clip_at(t)
        k = c.piece_at(t) if c is not None else None
        if free or k is None or not _MONITOR["snap"]:
            return t
        tl, du, si = c.pieces[k]
        best = match_review.snap_to_boundary(
            si + t - tl, self._sil.get(c.order) or (),
            match_review.SNAP_PX / self.pps)
        return min(max(tl + best - si, tl), tl + du)

    def _show_snapped(self, d):
        """The edge lights while it is held by a snap, as the editor's does."""
        if not d.get("snapped"):
            return
        if d["mode"] == "roll":
            o, k = d["right"]
            c = self._clip(o)
            if c is not None and k < len(c.pieces):
                x = self._x(c.pieces[k][0])
                y0, y1 = self._track_box()
                self.cv.create_line(x, y0, x, y1, fill=_C_SNAPPED, width=2)
            return
        c = self._clip(d["order"])
        if c is None or d["k"] >= len(c.pieces):
            return
        tl, du, _si = c.pieces[d["k"]]
        x = self._x(tl if d["mode"] == "in" else tl + du)
        y0, y1 = self._track_box()
        self.cv.create_line(x, y0, x, y1, fill=_C_SNAPPED, width=2)

    def _on_track_release(self, e):
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["mode"] in ("scrub", "vzoom"):
            self.redraw()
            return
        if d["mode"] == "range":
            o, a, b = self._range
            if abs(self._x(b) - self._x(a)) < DRAG_PX:
                self._range = None           # a click: the insertion point
                self.set_insert(d["t"])
            else:
                self.set_insert(min(a, b))   # a span starts where it starts
                self._status_range()
            self.redraw()
            return
        if not d.get("moved") or "value" not in d:
            if d["mode"] == "gap" and d.get("grabbed") is not None:
                o, k = d["grabbed"]
                c = self._clip(o)
                if c is not None and k < len(c.pieces):
                    self.set_insert(c.pieces[k][0])
            elif d["mode"] in ("gap", "roll") and "t" in d:
                self.set_insert(d["t"])
                self.redraw()
            return
        if d["mode"] == "marker":
            self._move_marker(d["key"], d["value"])
            return
        if d["mode"] == "fade":
            if abs(d["value"] - d["secs0"]) > 1e-6:
                self.app._assembly_set_edge_fades(d["edges"], d["value"])
            self.refresh()
            self._show_cut_fade()
            return
        if d.get("grabbed") is None:
            self._range = None           # a moved region stays selected
        if d["mode"] == "slip":
            self._commit_slip(d)
            self.refresh()
            self._select_region(d["order"], d["k"])
            c = self._clip(d["order"])
            if c is not None and d["k"] < len(c.pieces):
                self.set_insert(c.pieces[d["k"]][0])
            self.redraw()
            return
        if d["mode"] == "gap":
            self._commit_space(d["space"], d["value"])
        elif d["mode"] == "roll":
            self._commit_roll(d)
        elif d.get("hold") is not None:
            self._commit_held_trim(d)
        else:
            segs, gaps = _tidy(d["value"], d["gaps0"])
            if segs and (segs, gaps) != _tidy(d["segs0"], d["gaps0"]):
                fades = self._riding_fades(d)
                if fades:
                    self.app._assembly_edit_many({d["order"]: (segs, gaps)},
                                                 fades=fades)
                else:
                    self.app._assembly_set_segments(d["order"], segs, gaps)
        self.refresh()
        self._park_at_edit(d)

    def _commit_roll(self, d):
        if not d.get("dt"):
            return
        (ol, _kl), (orr, _kr) = d["left"], d["right"]
        self.app._assembly_edit_many({ol: (d["value"][ol], d["gapsL"]),
                                      orr: (d["value"][orr], d["gapsR"])},
                                     fades=self._riding_fades(d))

    def _commit_held_trim(self, d):
        """A Shift-trim: the pull's segments, and the silence across the
        edge -- a join inside the pull, or the gap after the pull before
        or this one -- as one undo step."""
        if d["value"] == [tuple(s) for s in d["segs0"]]:
            return
        hold, sil = d["hold"], self._held_silence(d)
        fades = self._riding_fades(d)
        if hold["k"] == 0:
            self.app._assembly_edit_many(
                {d["order"]: _tidy(d["value"], d["gaps0"])},
                gaps_after={hold["owner"]: sil}, fades=fades)
            return
        gaps = list(hold["gaps"])
        gaps[hold["k"] - 1] = sil
        segs, gaps = _tidy(d["value"], gaps)
        if fades:
            self.app._assembly_edit_many({d["order"]: (segs, gaps)},
                                         fades=fades)
        else:
            self.app._assembly_set_segments(d["order"], segs, gaps)

    def _park_at_edit(self, d):
        """After an edit the insertion point sits on the new seam, so
        play (with pre-roll) runs straight into it."""
        if d["mode"] == "gap":
            sp = d["space"]
            c = self._clip(sp["order"]) if sp else None
            if c is not None and sp["k"] < len(c.pieces):
                self.set_insert(c.pieces[sp["k"]][0])
            return
        if d["mode"] == "roll":
            o, k = d["right"]
            c = self._clip(o)
            if c is not None and k < len(c.pieces):
                self.set_insert(c.pieces[k][0])
            return
        c = self._clip(d["order"])
        if c is None or not c.pieces:
            return
        tl, du, _si = c.pieces[min(d["k"], len(c.pieces) - 1)]
        self.set_insert(tl if d["mode"] == "in" else tl + du)

    def _status_drag(self, d):
        if d["mode"] == "roll":
            (ol, kl), (orr, kr) = d["left"], d["right"]
            cl, cr = self._clip(ol), self._clip(orr)
            self.status.config(fg=TEXT, text="Roll   {} out {}   ·   {} in {}"
                               "   ({:+.3f}s)   ·   nothing after it moves{}".format(
                                   cl.label if cl else "",
                                   secs_tc(d["value"][ol][kl][1]),
                                   cr.label if cr else "",
                                   secs_tc(d["value"][orr][kr][0]),
                                   d.get("dt", 0.0),
                                   keys.kbd("   ·   snapped  (Ctrl places it freely)")
                                   if d.get("snapped") else ""))
            return
        if d["mode"] == "gap":
            sp = d["space"]
            self.status.config(fg=TEXT, text="{}:  {:.3f}s   ({:+.3f}s)".format(
                self._space_name(sp), d["value"], d["value"] - sp["value"]))
            return
        seg0, seg = d["segs0"][d["k"]], d["value"][d["k"]]
        i = 0 if d["mode"] == "in" else 1
        c = self._clip(d["order"])
        self.status.config(fg=TEXT, text="{}   {} {}   ({:+.3f}s){}{}".format(
            c.label if c else "", "in " if i == 0 else "out",
            secs_tc(seg[i]), seg[i] - seg0[i],
            "   ·   silence {:.3f}s, nothing after it moves".format(
                self._held_silence(d)) if d.get("hold") is not None else "",
            keys.kbd("   ·   snapped  (Ctrl places it freely)") if d.get("snapped") else ""))

    def _status_range(self):
        o, a, b = self._range
        hit = self._clips_in(*sorted((a, b)))
        if len(hit) > 1:
            self.status.config(fg=TEXT, text="{} pulls   {:.2f}s selected   ·   "
                               "Delete takes it out   ·   "
                               "B splits at both ends".format(len(hit), abs(b - a)))
            return
        c = self._clip(o)
        whole = c is not None and abs(b - a) >= c.end - c.start - MIN_SEG_S
        reg = self.sel_region
        self.status.config(fg=TEXT, text="{}{}   {:.2f}s selected   ·   "
                           "Delete takes it out{}{}".format(
                               c.label if c else "",
                               "  region {} of {}".format(reg[1] + 1, len(c.pieces))
                               if reg and c and len(c.pieces) > 1 else "",
                               abs(b - a),
                               " (the whole pull: IGNOREs it)" if whole else "",
                               "   ·   , . nudge it" if reg else
                               "   ·   B splits at both ends"))

    def delete_range(self, lift=False):
        """Take the highlighted span out, from every pull it touches: one
        undo step, and a pull with nothing left is IGNOREd.  With `lift`
        (Shift+Delete) the time stays: what is taken out becomes silence,
        and nothing after it moves."""
        if self._range is None:
            return
        _o, a, b = self._range
        a, b = min(a, b), max(a, b)
        self._range = self.sel_region = None
        self._tx_clear()
        if b - a < MIN_CUT_S:
            self.redraw()
            return
        if lift:
            self._lift(a, b)
            self.refresh()
            self.set_insert(a)
            return
        edits, gone = {}, []
        for c in self._clips_in(a, b):
            segs, gaps = _segments_without(c, a, b)
            if segs:
                edits[c.order] = (segs, gaps)
            else:
                gone.append(c.order)
        if edits or gone:
            self.app._assembly_edit_many(edits, gone)
        self.refresh()
        self.set_insert(a)

    def _lift(self, a, b):
        """Shift+Delete: the audio in timeline span a..b taken out and its
        time left as silence -- between the regions either side of it in a
        pull (the join's silence), in the gap in front of a pull that loses
        its start, or the gap after one that loses its end.  A pull with
        nothing left goes (IGNOREd) and its time joins the gap in front of
        it.  Every kept region stays exactly where it was.  One undo step."""
        clips = self._clips_in(a, b)
        if not clips:
            return
        edits, gone, gaps_after = {}, [], {}
        keeper = self._prev_clip(clips[0])        # whose gap is in front

        def _grow(c, secs):
            if c is not None and secs > 1e-6:
                gaps_after[c.order] = gaps_after.get(c.order, c.gap) + secs
        for c in clips:
            segs, _gaps = _segments_without(c, a, b)
            if not segs:
                gone.append(c.order)
                _grow(keeper, (c.end - c.start) + gaps_after.pop(c.order, c.gap))
                continue

            def _tl(src, c=c):
                for tl, du, si in c.pieces:
                    if si - 1e-6 <= src <= si + du + 1e-6:
                        return tl + (src - si)
                return None
            starts = [_tl(sa) for sa, _sb in segs]
            if any(st is None for st in starts):
                continue                          # can't place it: leave it
            ends = [st + (sb - sa) for st, (sa, sb) in zip(starts, segs)]
            gaps = [round(max(0.0, starts[i + 1] - ends[i]), 4)
                    for i in range(len(segs) - 1)]
            edits[c.order] = (segs, gaps)
            _grow(keeper, starts[0] - c.start)    # its start went: room in front
            _grow(c, c.end - ends[-1])            # its end went: room after
            keeper = c
        if edits or gone:
            self.app._assembly_edit_many(edits, gone, gaps_after=gaps_after)

    def split(self):
        """Split the region under the insertion point in two there -- or at
        both ends of a highlighted span, which becomes a region of its own.
        The same audio, butted: two regions that trim and move on their own,
        two clips in the AAF.  The region after the split is selected, ready
        to nudge.  Edits work from the insertion point, which stays where it
        was put while the cut plays, never from the moving playhead."""
        r = self._range
        if r is not None and self.sel_region is None and \
                abs(r[2] - r[1]) >= MIN_SEG_S:
            points = sorted(r[1:])
        else:
            points = [self.insert]
        by_clip = {}
        for t in points:
            c = self._clip_at(t)
            if c is not None:
                by_clip.setdefault(c.order, []).append(t)
        if not by_clip:
            self.status.config(fg=SUB, text="Nothing to split here: put the "
                               "insertion point inside a pull.")
            return
        edits, first = {}, None
        for order, pts in by_clip.items():
            c = self._clip(order)
            segs, gaps, low = list(c.segments), list(c.seg_gaps), None
            for t in sorted(pts, reverse=True):   # later first: indices hold
                k = c.piece_at(t)
                if k is None:
                    continue
                tl, du, _si = c.pieces[k]
                if t - tl < MIN_SEG_S or tl + du - t < MIN_SEG_S:
                    continue                       # already a region edge
                s, e = segs[k]
                cut = s + (t - tl)
                segs[k:k + 1] = [(s, cut), (cut, e)]
                gaps.insert(k, 0.0)
                low = k
            if low is not None:
                edits[order] = (segs, gaps)
                first = (order, low + 1)
        if not edits:
            c = self._clip(next(iter(by_clip)))
            self.status.config(fg=SUB, text="{}   ·   already a region edge "
                               "here".format(c.label))
            return
        self._range = None
        self._tx_clear()
        self.app._assembly_edit_many(edits)
        self.refresh()
        if len(edits) == 1:
            self._select_region(*first)
        self.redraw()
        self._update_status()

    def set_nudge(self, seconds):
        """The nudge value, kept for next time."""
        _MONITOR["nudge_s"] = seconds
        prefs = self._layout_prefs()
        if prefs is not None:
            prefs["assembly_nudge"] = seconds
            save = getattr(self.app, "_save_prefs", None)
            if callable(save):
                save()
        self._show_monitor()

    def nudge_gap(self):
        """Nudge later by the default gap, for opening up a pause."""
        step = float(self.app.gap_var.get())
        if step <= 0:
            self.status.config(fg=SUB, text="The default gap is 0: nothing to "
                               "nudge by")
            return
        self.nudge(1, step)

    def nudge(self, direction, step=None):
        """Move the selected region -- or the selected pull -- and everything
        after it earlier (-1) or later (1), by `step` or else the nudge value:
        the silence in front of it shrinks or grows.  It stops once it butts
        against what plays before it."""
        key = self.sel_region or (
            (self.sel_order, 0) if self.sel_order is not None else None)
        if key is None:
            self.status.config(fg=SUB, text="Select a region to nudge: click "
                               "the bottom half of it.")
            return
        sp = self._space(*key)
        c = self._clip(key[0])
        if sp is None:
            self.status.config(fg=SUB, text="{}   ·   the start of the cut: "
                               "nothing in front of it to move".format(
                                   c.label if c else ""))
            return
        step = _MONITOR["nudge_s"] if step is None else step
        value = round(max(0.0, sp["value"] + direction * step), 4)   # as stored
        if abs(value - sp["value"]) < 1e-6:
            self.status.config(fg=SUB, text="{}   ·   already butted against "
                               "what plays before it -- trim to tighten "
                               "further".format(c.label if c else ""))
            return
        self._commit_space(sp, value)
        self.refresh()
        c = self._clip(key[0])
        if c is not None and key[1] < len(c.pieces):
            self.set_insert(c.pieces[key[1]][0])
        self.status.config(fg=TEXT, text="{}:  {:.3f}s   ({:+.3f}s)".format(
            self._space_name(sp), value, value - sp["value"]))

    def _delete_key(self):
        if self.sel_marker is not None:
            self.delete_marker()
        else:
            self.delete_range()

    def cycle_reading(self, d):
        """Swap the selected pull to the next (or previous) reading of its
        lines: a monolog keeps every delivery it found as takes_data."""
        o = self.sel_order if self.sel_order is not None else self._order_at(self.insert)
        c = self._clip(o)
        if c is None:
            return
        n = len(c.res.get("takes_data") or [])
        if n < 2:
            self.status.config(fg=SUB, text="{}   ·   no other reading of "
                               "these lines was found".format(c.label))
            return
        self.app._assembly_set_reading(
            o, ((c.res.get("best_take_index") or 0) + d) % n)
        self.sel_order = o
        if self.sel_region is not None:
            self.sel_region = self._range = None   # the reading's own regions
        self.refresh()

    def open_selected(self):
        self.open_card(self.sel_order if self.sel_order is not None
                       else self._order_at(self.insert))

    # ── Spotting marks ───────────────────────────────────────────────────
    def _marker(self, key):
        return next((m for m in self.markers
                     if (m["order"], m["index"]) == key), None) if key else None

    def _anchor_at(self, t):
        """(pull, anchor) for a mark at timeline time t: a moment of the
        pull's source audio inside a pull, a point in the gap after it
        between two."""
        if not self.clips:
            return None, None
        c = self._clip_at(t)
        if c is not None:
            src = c.src_at(t)
            if src is None:              # silence inside it: where audio resumes
                src = next((si for tl, _du, si in c.pieces if tl > t), None)
            if src is not None:
                return c.order, {"src": round(src, 4)}
        i = bisect.bisect_right(self._starts, t) - 1
        if i < 0:
            c = self.clips[0]
            return c.order, {"src": round(c.pieces[0][2] if c.pieces else 0.0, 4)}
        c = self.clips[i]
        return c.order, {"tail": round(max(0.0, t - c.end), 4)}

    def _pull_marks(self, order):
        r = next((r for r in self.app.results if r.get("order") == order), None)
        return list((r or {}).get("markers") or [])

    def drop_marker(self, kind):
        """A mark at the playhead -- the spotting keys, so it works while
        the cut plays.  An SFX spot opens straight into naming it: Enter
        keeps the name, Esc leaves it as its count (SFX 7).  With words or
        audio highlighted it goes at the start of the highlight."""
        at = self.playhead
        if self._range is not None and not self._playing \
                and abs(self._range[2] - self._range[1]) > 1e-3:
            at = min(self._range[1:])
        order, anchor = self._anchor_at(at)
        if order is None:
            return
        marks = self._pull_marks(order)
        marks.append(dict(anchor, kind=kind, name=""))
        self.app._assembly_set_markers({order: marks})
        self.sel_marker = (order, len(marks) - 1)
        self.refresh()
        if kind in ("sfx", "note"):
            self._begin_rename(self.sel_marker)

    def select_marker(self, key):
        self.sel_marker = key
        self.sel_order = self.sel_region = None
        self._mark_selected_in_script()
        self.redraw()
        self._update_status()

    def _move_marker(self, key, t):
        """Re-anchor a dragged mark where it was dropped; it may change
        pulls, which is one undo step across both."""
        order, idx = key
        marks = self._pull_marks(order)
        if not 0 <= idx < len(marks):
            self.refresh()
            return
        new_order, anchor = self._anchor_at(t)
        m = marks[idx]
        moved = dict(anchor, kind=m.get("kind"), name=m.get("name", ""))
        if new_order == order:
            marks[idx] = moved
            changes = {order: marks}
            self.sel_marker = (order, idx)
        else:
            del marks[idx]
            dest = self._pull_marks(new_order) + [moved]
            changes = {order: marks, new_order: dest}
            self.sel_marker = (new_order, len(dest) - 1)
        self.app._assembly_set_markers(changes)
        self.refresh()

    def delete_marker(self):
        if self.sel_marker is None:
            return
        order, idx = self.sel_marker
        marks = self._pull_marks(order)
        self.sel_marker = None
        if 0 <= idx < len(marks):
            del marks[idx]
            self.app._assembly_set_markers({order: marks})
        self.refresh()

    def _on_track_menu(self, e):
        """Right-click on a flag: what can be done to it."""
        kind, hit, _k = self._hit(e.x, e.y)
        if kind != "marker":
            return
        key = (hit["order"], hit["index"])
        self.select_marker(key)
        m = tk.Menu(self.cv, tearoff=0, bg=SURF2, fg=TEXT,
                    activebackground=ACCENT, activeforeground=TEXT, bd=0)
        m.add_command(label="Name…", command=lambda: self._begin_rename(key))
        m.add_command(label="Delete marker", command=self.delete_marker)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _on_track_double(self, e):
        kind, hit, _k = self._hit(e.x, e.y)
        if kind == "marker":
            self._begin_rename((hit["order"], hit["index"]))
        elif kind == "ghost":
            if _k[3] == "cut":
                self.restore_cut(hit.order, _k[4])
        elif kind in ("grab", "in", "out"):
            self.open_card(hit.order)         # the grabber steps into the editor
        elif kind == "select":
            # The selector takes the whole region, as in Pro Tools.
            self._select_region(hit.order, _k)
            self.redraw()
            self._status_range()

    def open_card(self, order):
        """A pull, to work on: on the track with the excised audio shown,
        the view on it.  A line not in the cut (never found) has nowhere
        on the track to be: the source view, on its recording."""
        if order is None:
            return
        if self._clip(order) is None:
            self.show_source(order)
            return
        if self.view == "source":
            self._leave_source()
        if not self.excised:
            self.toggle_excised()
        c = self._clip(order)
        if c is None:
            return
        self.select(order)
        self.seek(c.start, center=True)

    # ── The source view ──────────────────────────────────────────────────
    def toggle_view(self):
        """Enter: the surrounding audio shown on the track, or hidden
        (toggle_excised); from the source view, back to the track."""
        if self.view == "source":
            self._leave_source()
            return
        self.toggle_excised()

    def find_in_recording(self):
        """Ctrl+Shift+F: the recording behind the pull at the insertion
        point, whole -- to hunt a line far from where it was pulled, or in
        another recording ("all pulls").  Again comes back to the track."""
        if self.view == "source":
            self._leave_source()
            return
        o = self.sel_order
        if o is None:
            o = self._order_at(self.insert)
        if o is None:
            self.status.config(fg=SUB, text="Nothing here to show the "
                               "recording of: put the insertion point on a pull.")
            return
        self.show_source(o)

    def show_source(self, order, at=None):
        """The pull in the source view, with the playhead at source time
        `at` -- else at the insertion point's moment of it.  The editor is
        built once and reloaded for each pull; the same pull again only
        moves the playhead."""
        c = self._clip(order)
        r = c.res if c is not None else next(
            (r for r in self.app.results if r.get("order") == order), None)
        if r is None:
            return
        sa = self.app._s4_editor_source(r)[0] or (c.play_path if c else None)
        if not sa:
            self.status.config(fg=ERR, text="#{:03d}  {}   ·   no recording to "
                               "show".format(order, r.get("token", "?")))
            return
        self.stop()
        # A background match for this pull waits until the view leaves it
        # (_bg_flush_deferred), instead of changing it under the edit.
        prev = getattr(self.app, "_s4_editing_row", None)
        self.app._s4_editing_row = r
        flush = getattr(self.app, "_bg_flush_deferred", None)
        if prev is not None and prev is not r and flush is not None:
            flush(prev)
        if c is not None and c.segments:
            # The result's own segments: what the last edit wrote, ahead of
            # the track's re-layout (which follows a save by a moment).
            segs = [list(sg) for sg in (r.get("segments") or c.segments)]
            if at is None:
                at = c.src_at(self.insert)
                if at is None:           # in a gap: where its audio resumes
                    at = next((si for tl, _du, si in c.pieces
                               if tl > self.insert), segs[0][0])
        else:
            # A line never found (or not in the cut): the start of the
            # recording, to look for it in.  Nothing is saved until an
            # edit point is moved.
            segs = [list(sg) for sg in (r.get("segments") or [(0.0, 30.0)])]
            if at is None:
                at = segs[0][0]
        kw = dict(self.app._s4_editor_clip(r, sa), auto_snap=False,
                  on_edit=lambda s, o=order, **k: self._src_edited(o, s, **k))
        if self.src is None:
            self.src = match_review.MatchReviewDialog(
                self.app, sa, segs, fps=getattr(self.app, "_seq_fps", 24.0),
                host=self._src_frame, **kw)
            # A click on the waveform takes the keys back from a field.
            self.src._cv.bind("<Button-1>",
                              lambda e: self.src._cv.focus_set(), add="+")
            self.src.on_playhead = self._src_playhead
        elif self._src_order != order or self.src._audio_path != sa:
            self.src.load_clip(sa, segs, **kw)
        self.src.skip_cuts = _MONITOR["skip_cuts"]
        self.src.snap = _MONITOR["snap"]
        self._src_order = order
        self.src._playhead_s = at
        self.src._play_rate = self._rate
        if self.sel_order != order:
            self.select(order)
        self._show_view("source")
        self.src._draw()

    def _release_row(self):
        """The pull the source view had: a match that waited for it lands."""
        row = getattr(self.app, "_s4_editing_row", None)
        flush = getattr(self.app, "_bg_flush_deferred", None)
        if row is not None and flush is not None:
            flush(row)
        elif row is not None:
            self.app._s4_editing_row = None

    def _edit_point(self):
        """Where an edit key (A S D G) acts: the insertion point -- where a
        click puts it, the dotted white line while the cut plays.  Playback
        goes on: click where the edit goes as you listen, then the key."""
        return max(0.0, min(self.insert, self.total_s))

    def fade_to_playhead(self, side):
        """D / G: a fade in from the start of the region under the insertion
        point to it, or a fade out from it to the region's end.  One undo
        step."""
        t = self._edit_point()
        c = self._clip_at(t)
        k = c.piece_at(t) if c is not None else None
        if k is None:
            self.status.config(fg=SUB, text="Fade {}: put the insertion point in a "
                               "region first.".format(side))
            return
        tl, du, si = c.pieces[k]
        sa, sb = (c.segments[k] if len(c.segments) == len(c.pieces)
                  else (si, si + du))
        secs = (t - tl) if side == "in" else (tl + du - t)
        if secs <= 1e-3:
            self.status.config(fg=SUB, text="Fade {}: the insertion point is on the "
                               "region's {}.".format(
                                   side, "start" if side == "in" else "end"))
            return
        secs = round(min(secs, FADE_MAX), 4)
        self.app._assembly_set_edge_fades_many(
            [([(c.order, side, sa if side == "in" else sb)], secs)])
        self.refresh()
        self.status.config(fg=TEXT, text="Fade {} {:.0f} ms   ·   drag a "
                           "handle to change it".format(side, secs * 1000))

    def set_point(self, side):
        """A / S: an IN or OUT at the insertion point.  On the track, the
        region under it starts (I) or stops (O) there -- in the surrounding
        audio shown, the region after it (I) or before it (O) reaches out
        to it.  In Find in recording, the pull's, at its playhead."""
        if self.view == "source" and self.src is not None:
            self.src._set_point_from_cursor(side)
            return
        t = self._edit_point()
        c = self._clip_at(t)
        if c is None:
            c = next((x for x in self.clips if x.ghost_at(t) is not None), None)
        if c is None or not c.pieces:
            self.status.config(fg=SUB, text="Set {}: put the insertion point "
                               "in a region first.".format(side.upper()))
            return
        k = c.piece_at(t)
        if k is not None:
            tl, _du, si = c.pieces[k]
            s = si + (t - tl)
        else:
            g = c.ghost_at(t)
            if g is None:
                self.status.config(fg=SUB, text="Set {}: the insertion point "
                                   "is in a gap, not on audio.".format(side.upper()))
                return
            s = g[2] + (t - g[0])
            k = g[4] if side == "in" else g[4] - 1
            if not 0 <= k < len(c.pieces):
                return
            # A handle belongs to the region its tape runs on from (an out)
            # or leads into (an in); a cut's tape to both.
            _tl, du, si = c.pieces[k]
            if g[3] != "cut" and abs((g[2] + g[1] if side == "in" else g[2])
                                     - (si if side == "in" else si + du)) > 1e-3:
                self.status.config(fg=SUB, text="Set {}: that tape leads to the "
                                   "region on the other side -- use {}.".format(
                                       side.upper(), "S" if side == "in" else "A"))
                return
            if not 0 <= k < len(c.pieces):
                return
        segs = ([list(x) for x in c.segments] if len(c.segments) == len(c.pieces)
                else [[si, si + du] for _tl, du, si in c.pieces])
        a, b = segs[k]
        if side == "in":
            lo = segs[k - 1][1] if k > 0 else 0.0
            segs[k][0] = max(min(s, b - MIN_SEG_S), lo)
        else:
            hi = segs[k + 1][0] if k + 1 < len(segs) else \
                self._file_end.get(c.play_path, float("inf"))
            segs[k][1] = min(max(s, a + MIN_SEG_S), hi)
        if [tuple(x) for x in segs] == [tuple(x) for x in c.segments]:
            return
        segs, gaps = _tidy([tuple(x) for x in segs], list(c.seg_gaps))
        if not segs:
            return
        order = c.order
        if order != self.sel_order:
            self.select(order)
        self._range = None
        self.app._assembly_set_segments(order, segs, gaps)
        self.refresh()
        self._park_at_edit({"mode": side, "order": order, "k": k})
        self.status.config(fg=TEXT, text="{} of {} region {} set at {}".format(
            side.upper(), c.label, k + 1, secs_tc(s)))

    def _leave_source(self):
        src = self.src
        src._stop()
        self._light_script_word(False)
        self._release_row()
        t = self._timeline_time(self._src_order, src._playhead_s)
        self._show_view("cut")
        if t is not None:
            self.seek(t)

    def _src_playhead(self, s):
        """The source view's playhead, at source time s of its pull (None:
        stopped): the script lights the word being heard there and keeps
        it in view, as it does for the cut.  Audio the pull leaves out
        has no word of the script."""
        if self._closed or self.view != "source":
            return
        t = None
        c = self._clip(self._src_order) if s is not None else None
        if c is not None:
            for tl, du, si in c.pieces:
                if si <= s < si + du:
                    t = tl + (s - si)
                    break
        self._light_script_word(False if t is None else t)

    def toggle_snap(self):
        """G: edges and highlights snap to speech starts and stops and to
        the insertion point -- or go exactly where they are dragged, as
        holding Ctrl does.  In Find in recording too."""
        _MONITOR["snap"] = not _MONITOR["snap"]
        if self.src is not None:
            self.src.snap = _MONITOR["snap"]
        self._show_monitor()
        self.redraw()
        self.status.config(fg=SUB, text="Snapping {}".format(
            "on: edges snap to speech and the insertion point"
            if _MONITOR["snap"] else "off: edges go where you drag them"))

    def _apply_gains(self):
        gains = self._gain if _MONITOR["normalize"] else {}
        self.audio.set_gains(gains)
        self.cut_audio.set_gains(gains)

    def toggle_normalize(self):
        """Normalize: every pull plays (and draws) at the one level, a quiet
        recording brought up and a hot one down -- for hearing an edit.
        Listening only: nothing in the AAF changes."""
        _MONITOR["normalize"] = not _MONITOR["normalize"]
        self._apply_gains()
        self._show_monitor()
        self.redraw()

    def _amp(self, c):
        """What a pull's envelope (0..1 of full scale) is multiplied by to
        fill the lane: its own Normalize gain, or the loudest pull's level."""
        g = self._gain.get(c.order) if _MONITOR["normalize"] else None
        if g is not None:
            return g / NORM_LEVEL
        return 1.0 / max(self._env_scale, 1e-4)

    def toggle_skip_cuts(self):
        """Shift+S, Skip edits: play only the finished cut, skipping the excised audio on
        show -- or hear it as well.  The same in the source view."""
        playing = self._playing and self.player is not None
        at = self._from_player(self.player.position()) if playing else None
        _MONITOR["skip_cuts"] = not _MONITOR["skip_cuts"]
        if self.src is not None:
            self.src.skip_cuts = _MONITOR["skip_cuts"]
        self._set_play_spans()
        if at is not None:
            self.player.seek(self._to_player(at))
        self._show_monitor()

    def _cut_clips(self, cut_placed, clips):
        """cut_audio's pieces: the finished cut's own placement (with the
        surrounding audio shown, the track's is opened up)."""
        if not self.excised:
            self.cut_audio.set_clips(clips, self.total_s)
            return
        paths = {c.order: c.play_path for c in clips}
        stubs, end = [], 0.0
        for e in cut_placed:
            order = e["res"].get("order")
            st = _CutClip(order, paths.get(order),
                          [(a / float(LAYOUT_SR), b / float(LAYOUT_SR), c / float(LAYOUT_SR))
                           for a, b, c in e["pieces"]],
                          [(fi / float(LAYOUT_SR), fo / float(LAYOUT_SR))
                           for fi, fo in e.get("fades") or ()])
            stubs.append(st)
            end = max(end, e["end"] / float(LAYOUT_SR))
        self.cut_audio.set_clips(stubs, end)

    def _set_play_spans(self):
        """What the track's player plays.  With the surrounding audio shown
        and Skip edits on: the finished cut itself (cut_audio, on the cut's
        own time), so a cut plays as the crossfade it is, not a fade out
        and a jump.  Otherwise the track as it is laid out -- with the
        surrounding audio shown and heard, that audio too."""
        hear = self.excised and not _MONITOR["skip_cuts"]
        self.audio.set_clips(self.clips, self.total_s, ghosts=hear)
        if self.player is None:
            return
        use_cut = self.excised and not hear
        if use_cut != self._cut_src:
            self.player.load_source(self.cut_audio if use_cut else self.audio,
                                    t0=-LEAD_S)
            self._cut_src = use_cut
        self.player.set_segments(None)

    def _to_player(self, t):
        """Track time t as the player's: the cut's own time on cut_audio."""
        return self._to_cut_t(t) if self._cut_src else t

    def _from_player(self, p):
        return self._to_open_t(p) if self._cut_src else p

    def toggle_excised(self):
        """Enter: show the surrounding audio -- every cut opened up
        to show its tape, dimmed, with a handle of the recording either
        side of each pull -- or hide it again.  The one track either way:
        the same edits, the playhead on the same moment of the cut."""
        if self.view == "source":
            self._leave_source()
        # Playback carries on through it: the same moment of the cut, at
        # its place on the new layout.  Only a moment of surrounding audio
        # being heard has none once it is hidden: the cut picks up there.
        playing = self._playing and self.player is not None
        now = self._from_player(self.player.position()) if playing else self.playhead
        ph, ins = self._to_cut_t(now), self._to_cut_t(self.insert)
        origin = self._to_cut_t(self._play_origin)
        x = self._x(now)
        self.excised = not self.excised
        self._layout()
        new = self._to_open_t(ph)
        if playing:
            self.player.seek(self._to_player(new))   # before the rest of the refresh
        self.refresh()
        self.playhead = new
        self.insert = self._to_open_t(ins)
        self._play_origin = self._to_open_t(origin)
        self.view0 = self.playhead - x / self.pps
        self.redraw()
        self._show_monitor()
        self._update_status()

    def _to_cut_t(self, t):
        return _to_cut(t, self._shifts)

    def _to_open_t(self, t):
        return _to_open(t, self._shifts)

    def restore_cut(self, order, k):
        """Bring back the tape cut out before region k of a pull: the two
        regions either side of it become one again (one undo step)."""
        self._heal(order, [k])

    def _heal(self, order, ks):
        """Join region k-1 and region k of a pull into one, for each k in
        ks: whatever was cut out between them comes back, and the silence
        at the join goes.  A join that jumps back in the recording (a
        pickup from earlier in the read) can't be one region, and is left.
        One undo step.  Returns how many were joined."""
        c = self._clip(order)
        if c is None:
            return 0
        segs = list(c.segments)
        gaps = list(c.seg_gaps)
        done = 0
        gone = []                        # the healed joins' edges: (out, in)
        for k in sorted(set(ks), reverse=True):
            if not 0 < k < len(segs) or segs[k][1] <= segs[k - 1][0] or \
                    segs[k][0] < segs[k - 1][1] - 1e-6:
                continue
            gone.append((segs[k - 1][1], segs[k][0]))
            segs[k - 1:k + 1] = [(segs[k - 1][0], segs[k][1])]
            if k - 1 < len(gaps):
                del gaps[k - 1]
            done += 1
        if not done:
            self.status.config(fg=SUB, text="{}   ·   nothing to heal there: "
                               "that join goes back in the recording".format(
                                   c.label))
            return 0
        self.app._assembly_set_segments(order, segs, gaps)
        # Its fades go with the join (in the same undo step: the accept
        # took the snapshot before this).  Left, they would come back on
        # a later split at the same place.
        for out_src, in_src in gone:
            engines.set_edge_fade(c.res, "out", out_src, None)
            engines.set_edge_fade(c.res, "in", in_src, None)
        if gone:
            self.app._s4_save()
        self.refresh()
        self.status.config(fg=TEXT, text="{}   ·   {} join{} healed: one region "
                           "of continuous audio".format(
                               c.label, done, "" if done == 1 else "s"))
        return done

    def _joins(self):
        """Every join on the track, as (left x-time, right x-time, what):
        what is ("cut", order, k) for region k of a pull and the one
        before it, or ("pulls", order before, order) where one pull ends
        and the next begins."""
        out = []
        prev = None
        for c in self.clips:
            for k in range(1, len(c.pieces)):
                a = c.pieces[k - 1][0] + c.pieces[k - 1][1]
                out.append((a, c.pieces[k][0], ("cut", c.order, k)))
            if prev is not None and prev.pieces and c.pieces:
                out.append((prev.end, c.start, ("pulls", prev.order, c.order)))
            prev = c
        return out

    def _join_cross(self, w):
        """Half the crossfade over a join, in seconds (0 for none)."""
        c = self._clip(w[1])
        shapes = getattr(c, "shapes", None) or ()
        if w[0] == "cut":
            sh = shapes[w[2] - 1][1] if len(shapes) >= w[2] else None
        else:
            sh = shapes[-1][1] if shapes else None
        return float(max(sh[1], sh[2])) if sh and sh[0] == "x" else 0.0

    def heal(self):
        """H: heal the join at the insertion point -- a cut or split inside
        a pull, or where one pull meets the next -- so the audio either side
        runs on as one.  With a highlight, every join inside it.  Only a
        join right there: nothing else on the track changes."""
        joins = self._joins()
        if self._range is not None:
            _o, a, b = self._range
            lo, hi = min(a, b), max(a, b)
            hits = [j for j in joins if lo - 1e-6 <= j[1] and j[0] <= hi + 1e-6]
            if not hits:
                self.status.config(fg=SUB, text="Nothing to heal in the "
                                   "highlight: it has no cut or join between "
                                   "pulls in it.")
                return
        else:
            t = self.insert
            reach = HEAL_PX / self.pps
            near = []
            for a, b, w in joins:
                x = self._join_cross(w)      # a crossfade over it is the join too
                d = 0.0 if a - x - 1e-6 <= t <= b + x + 1e-6 else \
                    min(abs(t - (a - x)), abs(t - (b + x)))
                near.append((d, (a, b, w)))
            near = [n for n in near if n[0] <= reach]
            if not near:
                self.status.config(fg=SUB, text="Nothing to heal here: put the "
                                   "insertion point on a cut, or where one pull "
                                   "meets the next.")
                return
            hits = [min(near, key=lambda n: n[0])[1]]
        cuts, pulls = {}, []
        for _a, _b, w in hits:
            if w[0] == "cut":
                cuts.setdefault(w[1], []).append(w[2])
            else:
                pulls.append((w[1], w[2]))
        done = 0
        for order, ks in cuts.items():
            done += self._heal(order, ks)
        done += self._heal_pulls(pulls)

    def _heal_pulls(self, pairs):
        """Where one pull meets the next: if the audio runs straight on
        there -- the same recording, the next coming in where the first goes
        out (within HEAL_CONTINUOUS_S) -- the boundary goes: the two are
        made one pull (App._assembly_merge_pulls).  Otherwise nothing
        changes.  Returns how many were healed."""
        done, why = 0, None
        for po, no in pairs:
            p, n = self._clip(po), self._clip(no)
            if p is None or n is None or not p.segments or not n.segments:
                continue
            a_out, b_in = p.segments[-1][1], n.segments[0][0]
            if p.play_path != n.play_path:
                why = "those two pulls come from different recordings"
                continue
            if abs(b_in - a_out) > HEAL_CONTINUOUS_S:
                why = ("the audio doesn't run on from one to the next there "
                       "({:+.2f} s in the recording)".format(b_in - a_out))
                continue
            merge = getattr(self.app, "_assembly_merge_pulls", None)
            if merge is not None and merge(po, no):
                done += 1
        if not done:
            if why:
                self.status.config(fg=SUB, text="Nothing to heal there: " + why)
            return 0
        self.refresh()
        self.status.config(fg=TEXT, text="{} boundar{} between pulls healed: "
                           "one pull, running on".format(
                               done, "y" if done == 1 else "ies"))
        return done

    def accept_next(self):
        """Ctrl+Enter: accept the pull on show as it is, and on to the next
        one -- in the source view, its recording.  An edit is accepted as
        it is made; this is for a pull that needed none."""
        order = self._src_order if self.view == "source" else self.sel_order
        if order is None:
            order = self._order_at(self.insert)
        c = self._clip(order)
        if c is None:
            self.status.config(fg=SUB, text="Nothing to accept here: put the "
                               "insertion point on a pull.")
            return
        if not c.res.get("_s4_accepted"):
            segs = [tuple(sg) for sg in (c.res.get("segments") or c.segments)]
            self.app._assembly_set_segments(order, segs)
        i = next((n for n, k in enumerate(self.clips) if k.order == order), None)
        if i is None or i + 1 >= len(self.clips):
            self.status.config(fg=SUB, text="#{:03d} accepted   ·   that was "
                               "the last pull".format(order))
            return
        nxt = self.clips[i + 1]
        self.select(nxt.order)
        self.seek(nxt.start, center=self.excised)
        if self.view == "source":
            self.show_source(nxt.order)

    def _timeline_time(self, order, s):
        """Where source time s of a pull falls on the timeline: in a piece,
        or where its kept audio resumes; past the last, the pull's end."""
        c = self._clip(order)
        if c is None or not c.pieces:
            return None
        for tl, du, si in c.pieces:
            if s < si:
                return tl
            if s < si + du:
                return tl + (s - si)
        return c.end

    def _show_view(self, view):
        self.view = view
        if view == "source":
            self._track_frame.pack_forget()
            self._src_frame.pack(fill="both", expand=True, before=self._foot)
            self.src._cv.focus_set()
            c = self._clip(self._src_order)
            self.status.config(fg=SUB, text=keys.kbd(
                "RECORDING   {}   ·   the whole "
                "recording, the pull's edit points on it   ·   "
                "Ctrl+Shift+F or Enter back to the track").format(
                    c.label if c else ""))
        else:
            self._src_frame.pack_forget()
            self._track_frame.pack(fill="both", expand=True, before=self._foot)
            self.cv.focus_set()
            self.redraw()
            self._update_status()
        self._mark_view_soon()
        self._show_monitor()

    def _src_edited(self, order, segs, **accept_kw):
        """An edit in the source view: the pull's new segments, saved as
        the track's edits are (one undo step; the join silences carried
        over).  With `accept_kw`, a cross-token ADOPT: the pull moves to
        another token and recording.  The track follows on Step 4's
        refresh, and so does the view."""
        if self._closed:
            return
        segs = [(float(a), float(b)) for a, b in segs]
        c = self._clip(order)
        if c is not None and segs == c.segments and not accept_kw:
            return
        self.app._assembly_set_segments(order, segs, **accept_kw)

    def _sync_source(self):
        """After a re-layout: the source view shows its pull as it is now
        (an undo, a track edit), or gives way to the cut if the pull left it."""
        if self.src is None or self._src_order is None:
            return
        c = self._clip(self._src_order)
        if c is None:
            # Not in the cut.  Gone or IGNOREd: the view gives way.  Still
            # there with no audio found: it is being looked for.
            r = next((r for r in self.app.results
                      if r.get("order") == self._src_order), None)
            if r is None or r.get("_s4_ignored"):
                self._src_order = None
                self._release_row()
                if self.view == "source":
                    self._show_view("cut")
            return
        sa = self.app._s4_editor_source(c.res)[0] or c.play_path
        if sa and sa != self.src._audio_path:
            # Another recording now (an ADOPT): the view on that.
            self.show_source(self._src_order)
            return
        self.src.set_segments(c.segments)
        self.src.markers_changed()

    def cut_out(self):
        """C: take half a second out from the insertion point -- two edit
        points with a cut between them, as the editor's C."""
        c = self._clip_at(self.insert)
        if c is None:
            self.status.config(fg=SUB, text="Nothing to cut here: put the "
                               "insertion point inside a pull.")
            return
        self._range = (c.order, self.insert, min(self.insert + CUT_OUT_S, c.end))
        self.delete_range()

    def _begin_rename(self, key):
        """Name a mark in place: a field over its flag, Enter to keep,
        Esc to leave it as it was.  An empty name goes back to the count."""
        self._end_rename(commit=False)
        m = self._marker(key)
        if m is None:
            return
        entry = tk.Entry(self.cv, font=self._font, bg=SURF2, fg=TEXT,
                         insertbackground=TEXT, relief="flat", width=28,
                         highlightthickness=1, highlightbackground=ACCENT)
        entry.insert(0, m["name"])

        # "break": the key is the field's alone.  Without it the same
        # Enter reaches the window's own Enter (open in the editor) once
        # the field has closed itself.
        def _done(commit):
            self._end_rename(commit=commit)
            return "break"
        entry.bind("<Return>", lambda e: _done(True))
        entry.bind("<KP_Enter>", lambda e: _done(True))
        entry.bind("<Escape>", lambda e: _done(False))
        self._rename = (entry, key)
        x = self._x(m["t"])
        if not 0 <= x <= max(1, self.cv.winfo_width()) - 220:
            self.view0 = m["t"] - self._span() * 0.3   # bring the field into view
        self.redraw()
        entry.focus_set()
        entry.select_range(0, "end")

    def _end_rename(self, commit):
        if self._rename is None:
            return
        entry, (order, idx) = self._rename
        self._rename = None
        name = entry.get().strip()
        entry.destroy()
        marks = self._pull_marks(order)
        if commit and 0 <= idx < len(marks) and \
                name != (marks[idx].get("name") or ""):
            marks[idx] = dict(marks[idx], name=name)
            self.app._assembly_set_markers({order: marks})
            self.refresh()
        else:
            self.redraw()
        self.cv.focus_set()

    def _on_wheel(self, e):
        notches = e.delta / 120.0
        if e.state & MOD_MASK:                     # Ctrl: zoom at the mouse
            t = self._t(e.x)
            self.pps = min(max(self.pps * (1.25 ** notches), self._min_pps()), MAX_PPS)
            self.view0 = t - e.x / self.pps
        else:
            self.view0 -= notches * self._span() * 0.15
        self._redraw_soon()

    def _on_overview(self, e):
        if self.total_s <= 0:
            return
        t = e.x / max(1, self.ov.winfo_width()) * self.total_s
        self.view0 = t - self._span() / 2.0
        self.redraw()

    def _vzoom(self, d, e, t, x):
        """Zoom by the drag's movement up or down since last time: down in,
        up out (VZOOM_PER_PX a pixel), with time t held at x on screen."""
        dy = e.y - d.get("y", e.y)
        d["y"] = e.y
        if not dy:
            return
        pps = min(max(self.pps * VZOOM_PER_PX ** dy, self._min_pps()), MAX_PPS)
        if pps == self.pps:
            return
        self.pps = pps
        self.view0 = t - x / self.pps
        self._redraw_soon()

    def _min_pps(self):
        return max(1, self.cv.winfo_width()) / max(10.0, self.total_s * 1.02)

    def zoom(self, factor):
        """Zoom on the insertion point, which holds still while the cut plays
        (the middle of the view, when it is out of sight)."""
        anchor = self.insert if self.view0 <= self.insert <= \
            self.view0 + self._span() else self.view0 + self._span() / 2.0
        frac = (anchor - self.view0) / self._span()
        self.pps = min(max(self.pps * factor, self._min_pps()), MAX_PPS)
        self.view0 = anchor - frac * self._span()
        self._redraw_soon()

    def return_to_zero(self):
        """Back to the top of the cut, as Pro Tools' Return to Zero: the
        playhead, the insertion point, the track and the text.  Playing, it
        carries on from there."""
        self._range = self.sel_region = None
        self._tx_clear()
        self.seek(0.0)
        self.view0 = 0.0
        self._script_touched()               # stops a glide under way...
        self._touched_at = 0.0               # ...and doesn't hold the follow off
        self.text.yview_moveto(0.0)
        self.redraw()
        self._update_status()

    def fit(self):
        """Zoom out full: the whole cut across the track."""
        self.pps = self._min_pps()
        self.view0 = 0.0
        self.redraw()

    def _fit_initial(self):
        # A minute across the screen: close enough to read the timing,
        # wide enough to hear a scene play out.
        if self._closed or self._restored:
            return
        self.pps = max(self._min_pps(), max(1, self.cv.winfo_width()) / 60.0)
        self.redraw()

    def next_region(self, direction):
        """Tab / Shift+Tab: the insertion point to the start of the next (or
        previous) edit boundary on the track: a region's start or end, in
        this pull or the next, or a pull's start.  The view follows it."""
        if self.view == "source":
            self._neighbour(direction)
            return
        starts = sorted({round(tl, 6) for c in self.clips for tl, _du, _si in c.pieces}
                        | {round(tl + du, 6) for c in self.clips
                           for tl, du, _si in c.pieces}
                        | {round(c.start, 6) for c in self.clips})
        if not starts:
            return
        t = self.insert
        if direction > 0:
            nxt = next((s for s in starts if s > t + 1e-4), None)
        else:
            nxt = next((s for s in reversed(starts) if s < t - 1e-4), None)
        if nxt is None:
            return
        c = self._clip_at(nxt + 1e-6) or self._clip_at(nxt - 1e-6)
        if c is not None and c.order != self.sel_order:
            self.select(c.order)
        self.seek(nxt)

    def _neighbour(self, direction):
        """Start of the next / previous pull from the playhead -- in the
        source view, from the pull on show."""
        if self.view == "source" and self._src_order is not None:
            i = next((n for n, c in enumerate(self.clips)
                      if c.order == self._src_order), None)
            if i is None:
                return
            j = i + direction
        else:
            i = bisect.bisect_right(self._starts, self.playhead + 1e-3) - 1
            j = i + 1 if direction > 0 else (
                i if (0 <= i < len(self.clips) and
                      self.playhead - self.clips[i].start > 0.25) else i - 1)
        if 0 <= j < len(self.clips):
            c = self.clips[j]
            self.select(c.order)
            self.seek(c.start)
            if self.view == "source":
                self.show_source(c.order)

    # ── Playback ─────────────────────────────────────────────────────────
    def _preroll_start(self, origin):
        """Where play starts for the insertion point `origin`: the pre-roll
        ahead of it, as heard.  With the surrounding audio shown and Skip
        edits on, the dimmed audio isn't heard, so the pre-roll is that
        much of the finished cut -- counted back in it, not across the
        track, where it would land in a handle and be skipped straight
        back to the insertion point."""
        pre = _MONITOR["preroll_s"] if _MONITOR["preroll_on"] else 0.0
        if not pre:
            return max(0.0, origin)
        if self.excised and _MONITOR["skip_cuts"] and self._shifts:
            return max(0.0, self._to_open_t(
                max(0.0, self._to_cut_t(origin) - pre)))
        return max(0.0, origin - pre)

    def toggle_play(self):
        if self._playing:
            self.stop()
        else:
            self.play()

    def play(self):
        """Play from the insertion point, with the pre-roll in front of it,
        and on from there.  A highlight leaves the insertion point at its
        start, but doesn't hold playback in: the two are separate."""
        if self.player is None:
            self.status.config(text="Playback needs the sounddevice package "
                                    "(pip install sounddevice).", fg=ERR)
            return
        origin = self.insert
        if origin >= self.total_s - 0.05:
            origin = self.insert = 0.0
        self._play_origin = origin
        start = self._preroll_start(origin)
        self.player.set_rate(self._rate)
        if not self.player.play(start_s=max(0.0, self._to_player(start))):
            self.status.config(text="Couldn't open the audio device.", fg=ERR)
            return
        self._playing = True
        self.play_key.set_text("\u275A\u275A  Stop")
        self.play_key.set_on(True)
        self._tick()

    def stop(self, key=False):
        """Stop.  With Return to start on, the playhead goes back to the
        insertion point; otherwise it stays, and pressing stop again (the
        0 key) takes it back to where play started."""
        was = self._playing
        self._playing = False
        if self.player is not None:
            self.player.stop()
            if was:
                # Where the sound stopped, not where the last tick saw it.
                self.playhead = max(0.0, min(self._from_player(self.player.position()),
                                             self.total_s))
        if self._tick_after is not None:
            try:
                self.win.after_cancel(self._tick_after)
            except tk.TclError:
                pass
            self._tick_after = None
        try:
            self.play_key.set_text("\u25B6  Play")
            self.play_key.set_on(False)
        except tk.TclError:
            return
        if was:
            if _MONITOR["return_on"]:
                self.playhead = self.insert
            else:
                self.insert = self.playhead
        elif key:
            self.playhead = self.insert = self._play_origin
        else:
            return
        if not (self.view0 <= self.playhead <= self.view0 + self._span()):
            self.view0 = self.playhead - self._span() * 0.1
        self.redraw()
        self._highlight_script(self._order_at(self.playhead))
        self._update_status()

    def _tick(self):
        self._tick_after = None
        if self._closed or self.player is None:
            return
        playing = self.player.is_playing()
        self.playhead = max(0.0, min(self._from_player(self.player.position()),
                                     self.total_s))
        span = self._span()
        # Follow: page the view along -- never while an edit is in hand.
        if _MONITOR["follow"] and self._drag is None and self._rename is None \
                and (self.playhead > self.view0 + span * 0.92
                     or self.playhead < self.view0):
            self.view0 = self.playhead - span * 0.08
            self.redraw()
        else:
            self._move_playhead()
        order = self._order_at(self.playhead)
        if order != self._cur_order:
            self._highlight_script(order, see=_MONITOR["follow"])
            self._update_status()
        if playing:
            self._tick_after = self.win.after(30, self._tick)
        else:
            self.stop()

    def toggle_follow(self):
        _MONITOR["follow"] = not _MONITOR["follow"]
        self._show_monitor()

    def toggle_script_only(self):
        """Alt+S: the script as written, and nothing else -- or the script
        set against what was said (struck, tinted, faded)."""
        _MONITOR["script_only"] = not _MONITOR["script_only"]
        self._show_monitor()
        self._tx_shape = None            # every line, drawn afresh
        self._render_script()
        self._mark_view_soon()
        self._paint_tx_sel()
        self._light_script_word()
        self.status.config(fg=SUB, text=(
            "Script only: the script as written" if _MONITOR["script_only"]
            else "Script and transcript: what was said, set against the script"))

    def toggle_script_follow(self):
        _MONITOR["script"] = not _MONITOR["script"]
        self._show_monitor()
        if _MONITOR["script"]:
            self._touched_at = 0.0
            if self._lit_range is not None:
                self._follow_script(self._lit_range[0])

    def toggle_script_row(self):
        """The script moving a line at a time, so the words being said are
        always on the same row of the pane -- or only when they leave the
        middle of it.  On, it turns the following on with it."""
        _MONITOR["script_row"] = not _MONITOR["script_row"]
        if _MONITOR["script_row"]:
            _MONITOR["script"] = True
        self._show_monitor()
        self._touched_at = 0.0
        if self._lit_range is not None:
            self._follow_script(self._lit_range[0])
        self.status.config(fg=SUB, text=(
            "Script holds its row: it moves up a line as each line is said"
            if _MONITOR["script_row"] else
            "Script moves when the words leave the middle of the pane"))

    def toggle_preroll(self):
        _MONITOR["preroll_on"] = not _MONITOR["preroll_on"]
        self._show_monitor()
        self._place_preroll()

    def step_preroll(self, d):
        cur = _MONITOR["preroll_s"]
        i = min(range(len(_PREROLLS)), key=lambda k: abs(_PREROLLS[k] - cur))
        _MONITOR["preroll_s"] = _PREROLLS[max(0, min(len(_PREROLLS) - 1, i + d))]
        _MONITOR["preroll_on"] = True
        self._show_monitor()
        self._place_preroll()

    def toggle_return(self):
        _MONITOR["return_on"] = not _MONITOR["return_on"]
        self._show_monitor()

    def _show_monitor(self):
        _keep_monitor(self._layout_prefs(), self._rate)
        self.preroll_key.set_text("Pre-roll  {:g} s".format(_MONITOR["preroll_s"]))
        self.preroll_key.set_on(_MONITOR["preroll_on"])
        # Pro Tools' Insertion Follows Playback: on, a stop leaves the
        # insertion point where playback stopped; off, it stays where play
        # began and the playhead goes back to it (return_on).
        self.return_key.set_on(not _MONITOR["return_on"])
        self.follow_key.set_on(_MONITOR["follow"])
        self.script_key.set_on(_MONITOR["script"])
        self.script_row_key.set_on(_MONITOR["script_row"])
        self.skip_key.set_on(_MONITOR["skip_cuts"])
        self.norm_key.set_on(_MONITOR["normalize"])
        self.snap_key.set_on(_MONITOR["snap"])
        self.script_only_key.set_on(_MONITOR["script_only"])
        self.view_key.set_on(self.excised)
        for v, b in self.nudge_keys.items():
            b.set_on(v == _MONITOR["nudge_s"])

    def step_rate(self, d):
        rates = match_review._PLAY_RATES
        i = min(range(len(rates)), key=lambda k: abs(rates[k] - self._rate))
        i = max(0, min(len(rates) - 1, i + d))
        self._rate = rates[i]
        # Shared with the per-pull editor, so a speed picked here is the
        # speed the next card opens at, and the other way round.
        match_review._LAST_PLAY_RATE = self._rate
        _keep_monitor(self._layout_prefs(), self._rate)
        if self.player is not None:
            self.player.set_rate(self._rate)
        if self.src is not None:         # one speed for both views
            self.src._play_rate = self._rate
            if self.src._player is not None:
                self.src._player.set_rate(self._rate)
        self._show_rate()

    def _show_rate(self):
        self.rate_lbl.config(text="{:g}×".format(self._rate))

    # ── Pro Tools' edits, back into the cut ──────────────────────────────
    def read_pro_tools_back(self, ptx=None):
        """Read the Pro Tools session this cut was exported to and offer
        the edits made there -- trims, cuts, deletions, the silences -- as
        one undo step (see pt_roundtrip).  `ptx`: the session file; found
        beside the last AAF export, or asked for, when not given."""
        import pt_check
        import pt_roundtrip
        import ptx_reader
        from tkinter import filedialog
        if self._closed:
            return
        app = self.app
        var = getattr(app, "out_path", None)
        aaf = (var.get() if var is not None else "").strip()
        if aaf.lower().endswith(".aaf") and not os.path.isfile(aaf):
            # Its folder was renamed since the export: follow it.
            aaf = pt_check.relocate(aaf)
            if aaf:
                var.set(aaf)
        if not (aaf.lower().endswith(".aaf") and os.path.isfile(aaf)):
            aaf = ""
        if ptx is None and not aaf:
            ptx = filedialog.askopenfilename(
                parent=self.win,
                title="The Pro Tools session this cut was exported to",
                filetypes=[("Pro Tools session", "*.ptx")])
            if not ptx:
                return
        edited, int_assets = app._collect_export_inputs()[:2]
        placed = engines.layout_timeline(
            edited, app.gap_var.get(), LAYOUT_SR, int_assets,
            fade_secs=self._default_fades())[0]
        pulls = pt_roundtrip.pulls_from_layout(placed, LAYOUT_SR)
        ui = getattr(app, "_ui", None) or (lambda cb: self.win.after(0, cb))

        def _worker():
            path, err, back = ptx, "", None
            try:
                if path is None:
                    path = pt_check.find_session_near(aaf, latest=True)
                if path:
                    session = ptx_reader.read_session(path)
                    skip = ()
                    if aaf:
                        skip = pt_roundtrip.unsent(
                            pulls, pt_check.read_aaf_clips(aaf))
                    back = pt_roundtrip.read_back(pulls, session, skip=skip)
                    for o in skip:
                        lab = next((p.label for p in pulls if p.order == o),
                                   "#{}".format(o))
                        back.notes.append(
                            "{} has changed here since the AAF was exported: "
                            "left as it is.".format(lab))
            except ptx_reader.PtxError as exc:
                err = "That session couldn't be read: {}".format(exc)
            except Exception as exc:
                err = "Reading Pro Tools back failed: {}".format(exc)
            ui(lambda: self._pt_back_done(path, err, back))

        threading.Thread(target=_worker, daemon=True).start()

    def _pt_back_done(self, path, err, back):
        from tkinter import filedialog
        if self._closed:
            return
        if err:
            messagebox.showerror("Read Pro Tools edits", err, parent=self.win)
            return
        if not path:
            # No session beside the export names it: ask for the session.
            ptx = filedialog.askopenfilename(
                parent=self.win,
                title="No session found that imported the AAF: choose it",
                filetypes=[("Pro Tools session", "*.ptx")])
            if ptx:
                self.read_pro_tools_back(ptx)
            return
        self._pt_back_show(path, back)

    def _pt_back_show(self, path, back):
        """What was found, to look over before it is applied."""
        old = getattr(self, "_pt_back_win", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        w = tk.Toplevel(self.win)
        self._pt_back_win = w
        w.title("Read Pro Tools edits")
        w.configure(bg=BG)
        w.transient(self.win)
        # Fewer than half the pulls in the session: not this cut's session.
        strange = back.pulls and back.matched * 2 < back.pulls
        head = ("This session holds {} of the cut's {} pulls: it doesn't "
                "look like this cut's session. Nothing can be applied."
                .format(back.matched, back.pulls)) if strange \
            else back.summary()
        tk.Label(w, text=head, font=FBT, bg=BG, fg=WARN if strange else TEXT,
                 wraplength=640, justify="left").pack(
                     anchor="w", padx=18, pady=(16, 6))
        try:
            saved = time.strftime("%b %d %H:%M",
                                  time.localtime(os.path.getmtime(path)))
        except OSError:
            saved = "?"
        tk.Label(w, text="Read {} (saved {}).".format(
            os.path.basename(path), saved), font=(FB[0], 10), bg=BG,
            fg=SUB).pack(anchor="w", padx=18)
        rows = [repr(c) for c in back.changes] if not strange else []
        rows += back.notes
        if rows:
            box = tk.Text(w, width=78, height=min(18, max(4, len(rows))),
                          font=(FB[0], 10), bg=SURF, fg=TEXT, relief="flat",
                          wrap="word", padx=10, pady=8)
            box.insert("1.0", "\n".join(rows))
            box.config(state="disabled")
            box.pack(fill="both", expand=True, padx=18, pady=(10, 0))
        bar = tk.Frame(w, bg=BG)
        bar.pack(fill="x", padx=18, pady=14)

        def _apply():
            w.destroy()
            self.app._assembly_edit_many(
                back.edits, ignores=back.ignores,
                gaps_after=back.gaps_after)
            self.schedule_refresh()

        self._pt_back_apply = _apply if not (strange or back.empty) else None
        if self._pt_back_apply:
            tk.Button(bar, text="APPLY TO THE CUT", command=_apply,
                      font=FB, bg=ACCENT, fg=TEXT, relief="flat", bd=0,
                      padx=14, pady=6, activebackground=ACCENT).pack(
                          side="left", padx=(0, 8))
        tk.Button(bar, text="CLOSE", command=w.destroy, font=FB, bg=SURF3,
                  fg=TEXT, relief="flat", bd=0, padx=14, pady=6).pack(
                      side="left")
        if self._pt_back_apply:
            tk.Label(bar, text="One undo step.", font=(FB[0], 10), bg=BG,
                     fg=SUB).pack(side="left", padx=10)

    # ── Keys ─────────────────────────────────────────────────────────────
    def _on_key(self, e):
        if e.state & MOD_MASK and e.keysym in ("q", "Q"):
            # Quit the app, even from a text field.  This handler ends
            # every key here, so the app-wide Ctrl+Q never sees it.
            return self.app._quit_key()
        if isinstance(e.widget, (tk.Entry, tk.Spinbox)) or \
                not isinstance(e.widget, tk.Misc):
            # Typing a mark's name -- or the key that just closed the
            # field, which can still arrive here once it is gone (e.widget
            # is then only its name).  Never a shortcut.
            return "break"
        k = e.keysym
        ctrl = bool(e.state & MOD_MASK)       # Command on a Mac
        shift = bool(e.state & 0x0001)
        if keys.IS_MAC and e.state & ALT_MASK:
            # Option changes the character a key types (Option+A is å), so
            # the <Option-a> bindings may not see these.
            fn = {"a": self.fit, "f": (self.toggle_script_row if shift
                                       else self.toggle_script_follow),
                  "s": self.toggle_script_only}.get(keys.option_letter(e))
            if fn is not None:
                fn()
                return "break"
        if len(k) == 1 and k.isalpha():
            # Caps Lock doesn't count: a letter is a capital only with Shift.
            k = k.upper() if shift else k.lower()
        # The window's keys, the same in both views; then the view's own.
        if ctrl and k in ("equal", "plus"):
            self.to_step4()                  # Pro Tools' Edit / Mix toggle
        elif ctrl and k.lower() == "s":
            self.save()
        elif ctrl and k.lower() == "z":
            # Step 4's own history: edits in both views and on the cards
            # share it.
            (self.app._s4_redo if shift else self.app._s4_undo)()
        elif ctrl and k.lower() == "y":
            self.app._s4_redo()
        elif ctrl and shift and k in ("greater", "period"):
            self.set_script_size(self._script_pt + 1)
        elif ctrl and shift and k in ("less", "comma"):
            self.set_script_size(self._script_pt - 1)
        elif ctrl and k.lower() == "c":
            self.copy_words()
        elif ctrl and k in ("Return", "KP_Enter"):
            self.accept_next()
        elif shift and not ctrl and k in ("Delete", "BackSpace") and \
                self.view == "cut":
            self.delete_range(lift=True)
        elif k == "S" and not ctrl:
            self.toggle_skip_cuts()
        elif k == "G" and not ctrl:
            self.toggle_snap()               # Shift+G; plain G fades out
        elif k in ("Return", "KP_Enter"):
            self.toggle_view()
        elif ctrl and k == "F":
            self.find_in_recording()         # Ctrl+Shift+F
        elif ctrl and k == "f":
            self.find_text()
        elif k == "F" and not ctrl:
            self.toggle_follow()             # Shift+F; the script's is Alt+F
        elif k == "N" and not ctrl:
            self.toggle_return()
        elif k == "bracketleft":
            self.step_rate(-1)
        elif k == "bracketright":
            self.step_rate(1)
        elif ctrl and k.lower() == "k":
            self.toggle_preroll()
        elif k in ("Tab", "ISO_Left_Tab") and not ctrl:
            self.next_region(-1 if shift or k == "ISO_Left_Tab" else 1)
        elif k == "Right":
            self._neighbour(1)
        elif k == "Left":
            self._neighbour(-1)
        elif k in ("Up", "Down"):
            self.cycle_reading(-1 if k == "Up" else 1)
        elif self.view == "source" and self.src is not None:
            self._on_key_source(self.src, k, ctrl)
        else:
            self._on_key_cut(k, ctrl)
        return "break"

    def _on_key_cut(self, k, ctrl):
        if k == "space":
            self.toggle_play()
        elif k in ("plus", "equal", "KP_Add"):
            self.zoom(1.5)
        elif k in ("minus", "underscore", "KP_Subtract"):
            self.zoom(1 / 1.5)
        elif k == "Home":
            self.return_to_zero()
        elif k == "End":
            self.seek(self.total_s)
        elif k in ("Delete", "BackSpace"):
            self._delete_key()
        elif k in ("0", "KP_0", "KP_Insert"):
            self.stop(key=True)
        elif not ctrl and k == "n":
            self.drop_marker("note")
        elif not ctrl and k.lower() == "r":
            self.zoom(1 / 1.5)               # Pro Tools: R out, T in
        elif not ctrl and k.lower() == "t":
            self.zoom(1.5)
        elif not ctrl and k.lower() == "m":
            self.drop_marker("music_inflection")
        elif not ctrl and k.lower() == "x":
            self.drop_marker("sfx")
        elif k.lower() == "b" and not ctrl or k.lower() == "e" and ctrl:
            self.split()                     # Pro Tools: B, or Ctrl+E
        elif k.lower() == "c" and not ctrl:
            self.cut_out()
        elif k.lower() == "h":
            self.heal()                      # Pro Tools: Heal Separation
        elif not ctrl and k in ("a", "s"):
            # Pro Tools: A trims the start to the playhead, S the end.
            self.set_point("in" if k == "a" else "out")
        elif not ctrl and k in ("d", "g"):
            # Pro Tools: D fades in to the playhead, G out from it.
            self.fade_to_playhead("in" if k == "d" else "out")
        elif k in ("comma", "period"):
            self.nudge(-1 if k == "comma" else 1)
        elif k == "slash":
            self.nudge_gap()
        elif k.lower() == "f" and not ctrl:
            self.apply_fade()                # Pro Tools: F fades the selection
        elif k == "Escape":
            self._range = self.sel_region = None
            self._tx_clear()
            self.sel_marker = None
            self.redraw()
            self._update_status()

    def _on_key_source(self, src, k, ctrl):
        """The same keys on the source view: the recording and the pull's
        edit points, where the cut view has the track."""
        if k == "space":
            src._toggle_play()
        elif k in ("plus", "equal", "KP_Add"):
            src._zoom_by(1 / 1.5)
        elif k in ("minus", "underscore", "KP_Subtract"):
            src._zoom_by(1.5)
        elif k == "Home":
            src._playhead_s = 0.0
            src._draw()
        elif k == "End":
            src._playhead_s = src._ctx_start + src._ctx_dur
            src._draw()
        elif k in ("Delete", "BackSpace"):
            src.delete_mark()
        elif k in ("0", "KP_0", "KP_Insert"):
            src._stop()
        elif not ctrl and k == "n":
            src.drop_mark("note")
        elif not ctrl and k.lower() == "r":
            src._zoom_by(1.5)
        elif not ctrl and k.lower() == "t":
            src._zoom_by(1 / 1.5)
        elif not ctrl and k.lower() == "m":
            src.drop_mark("music_inflection")
        elif not ctrl and k.lower() == "x":
            src.drop_mark("sfx")
        elif not ctrl and k in ("a", "s"):
            self.set_point("in" if k == "a" else "out")
        elif k.lower() == "b" and not ctrl or k.lower() == "e" and ctrl:
            src.split_at_playhead()
        elif k.lower() == "c" and not ctrl:
            src._add_cut()
        elif k in ("comma", "period"):
            src.nudge_edge(-1 if k == "comma" else 1)
        elif k.lower() == "f" and not ctrl:
            src._zoom_fit()
        elif k == "Escape":
            src._sel_mark = None
            src._draw()

    # ── Lifetime ─────────────────────────────────────────────────────────
    def lift(self):
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _cancel_timers(self):
        """Every timer of this window's.  Tk would keep them after it is gone
        and run them by a name a new widget's handler can since have been given:
        that handler then gets called with no event, and the TypeError is all
        anyone sees of it."""
        win = self.win
        try:
            mine = set(win._tclCommands or ())
            for job in win.tk.splitlist(win.tk.call("after", "info")):
                try:
                    script = win.tk.splitlist(win.tk.call("after", "info", job))[0]
                except tk.TclError:
                    continue             # ran or went while looking
                if script in mine:
                    win.after_cancel(job)
        except tk.TclError:
            pass

    def close(self, keep_open=False):
        """Close the window.  `keep_open`: PostBridge itself is closing, so
        it opens again on this episode next time."""
        if self._closed:
            return
        self.keep_view(open_=keep_open)
        self._save_layout()
        self._closed = True
        self.stop()
        if self.player is not None:
            self.player.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._cancel_timers()
        if self.src is not None:
            self._release_row()
            try:
                self.src.destroy()
            except Exception:
                pass
            self.src = None
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if getattr(self.app, "_assembly", None) is self:
            self.app._assembly = None
