"""Read the edits made in Pro Tools back into the cut.

The cut went to Pro Tools as an AAF: every pull's segments as clips, with
the silences between them.  After editing there, the session's clips say
what each pull has become:

    pulls = pulls_from_layout(placed, sr)        # the cut as PostBridge has it
    back  = read_back(pulls, session)            # ...against the session

    back.edits       {order: (segments, seg_gaps)}   trimmed, split, cut down
    back.ignores     [order]                         deleted in Pro Tools
    back.gaps_after  {order: seconds}                the silence after a pull
    back.changes     [Change] one per thing found, for showing first
    back.notes       [str]    what was seen but can't be carried back

which is what main's _assembly_edit_many takes, as one undo step.

What is carried: a clip's trimmed ends, a clip cut in two (or more), a
deleted clip or pull, and the silence between clips where they still play
in the cut's order.  What is not: audio added in Pro Tools, pulls moved
out of order or laid over each other, fades, levels, and anything on a
pull's second microphone.

Read only: the session is never written.
"""

import os

import pt_check

TOL = pt_check.TOL

TRIM, SPLIT, REMOVED, GAP = "trimmed", "split", "removed", "gap"


class Pull(object):
    """One pull as the cut has it."""

    def __init__(self, order, label, segments, joins, gap_after, sources,
                 starts):
        self.order = order
        self.label = label
        self.segments = [(float(a), float(b)) for a, b in segments]
        self.joins = [float(g) for g in joins]      # silence at each join
        self.gap_after = float(gap_after)           # silence after the pull
        # [(source stem, seconds the pull's times sit into that file)]
        self.sources = list(sources)
        self.starts = [float(t) for t in starts]    # each segment's timeline
        # filled by read_back
        self.stem, self.shift = (self.sources[0] if self.sources
                                 else ("", 0.0))
        self.got = []                               # [(a, b, timeline)]

    @property
    def end(self):
        if not self.segments:
            return 0.0
        return self.starts[-1] + self.segments[-1][1] - self.segments[-1][0]


class Change(object):
    __slots__ = ("order", "label", "kind", "text")

    def __init__(self, order, label, kind, text):
        self.order, self.label, self.kind, self.text = order, label, kind, text

    def __repr__(self):
        return "{} {}: {}".format(self.label, self.kind, self.text)


class ReadBack(object):
    def __init__(self):
        self.edits = {}
        self.ignores = []
        self.gaps_after = {}
        self.changes = []
        self.notes = []
        self.matched = 0        # pulls with a clip in the session
        self.pulls = 0

    @property
    def empty(self):
        return not (self.edits or self.ignores or self.gaps_after)

    def summary(self):
        if self.empty:
            return "Pro Tools matches the cut: nothing to bring back."
        n = {k: sum(1 for c in self.changes if c.kind == k)
             for k in (TRIM, SPLIT, REMOVED, GAP)}
        parts = []
        if n[TRIM]:
            parts.append("{} trimmed".format(n[TRIM]))
        if n[SPLIT]:
            parts.append("{} cut into more regions".format(n[SPLIT]))
        if n[REMOVED]:
            parts.append("{} removed".format(n[REMOVED]))
        if n[GAP]:
            parts.append("{} gaps changed".format(n[GAP]))
        return "From Pro Tools: " + ", ".join(parts) + "."


# ── The cut's side ─────────────────────────────────────────────────────────
def pulls_from_layout(placed, sr):
    """[Pull] from engines.layout_timeline's placed entries."""
    out = []
    sr = float(sr)
    for e in placed:
        res = e["res"]
        segs = [tuple(s) for s in e.get("segments") or ()]
        pieces = e.get("pieces") or ()
        if not segs or len(pieces) != len(segs):
            continue
        paths = [p for p in e.get("paths") or () if p]
        shifts = list(e.get("starts") or ())
        sources = [(pt_check._stem(os.path.basename(p)),
                    (shifts[i] / sr) if i < len(shifts) else 0.0)
                   for i, p in enumerate(paths)]
        if not sources:
            continue
        label = "#{} {}".format(res.get("order"),
                                "VO" if res.get("is_vo") else
                                res.get("token", ""))
        out.append(Pull(res.get("order"), label.strip(), segs,
                        list(e.get("seg_gaps") or ())[:len(segs) - 1],
                        e.get("gap", 0) / sr, sources,
                        [p[0] / sr for p in pieces]))
    return out


def unsent(pulls, sent):
    """The orders of pulls that are not in the AAF as they now stand --
    changed in PostBridge since it was exported -- given the AAF's clips
    (pt_check.read_aaf_clips)."""
    have = {}
    for s in sent:
        have.setdefault(pt_check._stem(s.source), []).append(
            (s.src_start, s.src_start + s.length))
    out = []
    for p in pulls:
        stems = [st for st, _ in p.sources]
        ok = True
        for a, b in p.segments:
            hit = False
            for st, shift in p.sources:
                if any(abs(x - a - shift) <= TOL and abs(y - b - shift) <= TOL
                       for x, y in have.get(st, ())):
                    hit = True
                    break
            if not hit:
                ok = False
                break
        if not ok and stems:
            out.append(p.order)
    return out


# ── Against the session ────────────────────────────────────────────────────
def _snap(value, olds):
    """value, or the old edge it is within a hair of: an edge Pro Tools
    didn't move comes back as exactly what it was."""
    for o in olds:
        if abs(value - o) <= TOL:
            return o
    return round(value, 4)


def _fmt(secs):
    if abs(secs) < 0.01:
        return "{:+.0f} ms".format(secs * 1000)
    return "{:+.2f}s".format(secs)


def read_back(pulls, session, skip=()):
    """What the session's clips make of the pulls.  `skip`: orders to
    leave alone (see unsent)."""
    back = ReadBack()
    back.pulls = len(pulls)
    skip = set(skip)
    wanted = {st for p in pulls for st, _ in p.sources}
    clips = pt_check.placed_clips(session, wanted)
    by_stem = {}
    for stems, a, b, tl, name, track, _i in clips:
        for st in stems:
            by_stem.setdefault(st, []).append((a, b, tl, name, track))

    # Each pull's file in the session: the first of its recordings there.
    for p in pulls:
        p.got = []
        for st, shift in p.sources:
            if st in by_stem:
                p.stem, p.shift = st, shift
                break

    # Where the session's timeline starts relative to the cut's: from the
    # clips that came through untouched.
    pieces = {}
    for p in pulls:
        for k, (a, b) in enumerate(p.segments):
            pieces.setdefault(p.stem, []).append(
                (a + p.shift, b + p.shift, p.starts[k], p))
    deltas = []
    for st, ps in pieces.items():
        for a, b, tl, _n, _t in by_stem.get(st, ()):
            for pa, pb, ptl, _p in ps:
                if abs(pa - a) <= TOL and abs(pb - b) <= TOL:
                    deltas.append(tl - ptl)
                    break
    deltas.sort()
    offset = deltas[len(deltas) // 2] if deltas else 0.0

    # Every session clip goes to the pull whose tape it plays most of;
    # where two pulls use the same tape, to the nearer on the timeline.
    added = 0
    for st, cs in by_stem.items():
        ps = pieces.get(st)
        if not ps:
            continue
        for a, b, tl, name, track in cs:
            best = None
            for pa, pb, ptl, p in ps:
                over = min(b, pb) - max(a, pa)
                if over <= TOL:
                    continue
                key = (round(over, 3), -abs(tl - offset - ptl))
                if best is None or key > best[0]:
                    best = (key, p)
            if best is None:
                added += 1
            else:
                best[1].got.append((a, b, tl))
    if added:
        back.notes.append(
            "{} clip{} in Pro Tools play tape that isn't in the cut: "
            "not brought back.".format(added, "" if added == 1 else "s"))

    live = []           # pulls still in Pro Tools, in the cut's order
    for p in pulls:
        if p.order in skip:
            continue
        if not p.got:
            if p.stem in by_stem:
                back.ignores.append(p.order)
                back.changes.append(Change(p.order, p.label, REMOVED,
                                           "deleted in Pro Tools"))
            else:
                back.notes.append("{}: nothing from its recording is in "
                                  "the session.".format(p.label))
            continue
        back.matched += 1
        p.got.sort(key=lambda g: g[2])
        live.append(p)

    # Pulls moved out of the cut's order, or over each other, stay as
    # they are: the cut is one line of pulls.
    moved = set()
    for p, q in zip(live, live[1:]):
        if q.got[0][2] < p.got[-1][2] + (p.got[-1][1] - p.got[-1][0]) - TOL:
            moved.update((p.order, q.order))
    for p in live:
        if p.order in moved:
            back.notes.append("{} was moved over or past its neighbour in "
                              "Pro Tools: left as it is.".format(p.label))

    for p in live:
        if p.order in moved:
            continue
        olds = [x for s in p.segments for x in s]
        segs, joins = [], []
        for i, (a, b, tl) in enumerate(p.got):
            segs.append((_snap(a - p.shift, olds), _snap(b - p.shift, olds)))
            if i:
                pa, pb, ptl = p.got[i - 1]
                g = tl - (ptl + pb - pa)
                joins.append(0.0 if g <= TOL else round(g, 4))
        old_joins = (p.joins + [0.0] * len(p.segments))[:max(
            0, len(p.segments) - 1)]
        same = len(segs) == len(p.segments) and all(
            abs(n[0] - o[0]) <= TOL and abs(n[1] - o[1]) <= TOL
            for n, o in zip(segs, p.segments)) and all(
            abs(n - o) <= TOL for n, o in zip(joins, old_joins))
        if same:
            continue
        back.edits[p.order] = (segs, joins)
        if len(segs) != len(p.segments):
            back.changes.append(Change(
                p.order, p.label, SPLIT if len(segs) > len(p.segments)
                else TRIM, "{} region{} now {}".format(
                    len(p.segments), "" if len(p.segments) == 1 else "s",
                    len(segs))))
        else:
            d_in = segs[0][0] - p.segments[0][0]
            d_out = segs[-1][1] - p.segments[-1][1]
            bits = []
            if abs(d_in) > TOL:
                bits.append("in " + _fmt(d_in))
            if abs(d_out) > TOL:
                bits.append("out " + _fmt(d_out))
            if not bits:
                bits.append("inner edges moved")
            back.changes.append(Change(p.order, p.label, TRIM,
                                       ", ".join(bits)))

    # The silence after each pull, where both sides are still in line.
    for p, q in zip(live, live[1:]):
        if p.order in moved or q.order in moved:
            continue
        pa, pb, ptl = p.got[-1]
        g = q.got[0][2] - (ptl + pb - pa)
        g = 0.0 if g <= TOL else round(g, 4)
        # A pull removed between them takes its own gap with it, so the
        # pull in front's gap is all the silence there is.
        if abs(g - p.gap_after) > TOL:
            back.gaps_after[p.order] = g
            back.changes.append(Change(
                p.order, p.label, GAP, "gap after {:.2f}s → {:.2f}s"
                .format(p.gap_after, g)))
    return back
