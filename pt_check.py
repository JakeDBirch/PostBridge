"""Did Pro Tools make what the AAF asked for?

    report = check_import(aaf_path, ptx_path)

reads the clips the AAF carries and the clips in the Pro Tools session and
says, for each AAF clip, what became of it:

    OK       a clip of the same source, same start and length, is in the
             session
    EDITED   the same source is there over part of that stretch: trimmed
             or split since the import
    WRONG    nothing of that source is there, but a clip of ANOTHER source
             sits on exactly that stretch -- Pro Tools linked the wrong file.
             Not when the AAF itself sent that other source over the same
             stretch: two microphones of one conversation are cut alike,
             and one of them deleted since is GONE, not WRONG
    LONGER   the clip that plays that stretch runs on well past it: a
             second or more of its file the AAF never sent, and everything
             after it on the track that much later.  A 0.9 s clip came in
             138 s long this way, and was counted as trimmed
    GONE     nothing of it is there: deleted since, or never came in

WRONG, LONGER, and a source with nothing in the session at all, are
trouble; the others are what editing looks like.  Everything is compared in
seconds, so an AAF at 44.1 kHz and a session at 48 kHz agree.

    find_session_near(aaf_path) -> the session file to check, or None

Read only: neither file is written.
"""

import os
import re

import ptx_reader

OK, EDITED, WRONG, GONE, LONGER = "ok", "edited", "wrong", "gone", "longer"

TOL = 0.002             # seconds: two edges this close are the same edge
STRETCH = 1.0           # seconds past what was sent before a clip is LONGER


class Sent(object):
    """One clip the AAF carries."""
    __slots__ = ("track", "source", "src_start", "length", "pos",
                 "status", "found", "extra")

    def __init__(self, track, source, src_start, length, pos):
        self.track = track
        self.source = source        # the AAF's name for the media
        self.src_start = src_start  # seconds into the source
        self.length = length        # seconds
        self.pos = pos              # seconds on the AAF's timeline
        self.status = GONE
        self.found = ""             # WRONG: the source Pro Tools used
        self.extra = 0.0            # LONGER: seconds more than was sent


class Report(object):
    def __init__(self, aaf_path, ptx_path):
        self.aaf_path = aaf_path
        self.ptx_path = ptx_path
        self.sent = []              # [Sent], media clips only
        self.absent_sources = []    # sources with nothing in the session
        self.names_aaf = False      # the session names this AAF as imported

    def count(self, status):
        return sum(1 for s in self.sent if s.status == status)

    @property
    def wrong(self):
        return [s for s in self.sent if s.status == WRONG]

    @property
    def longer(self):
        return [s for s in self.sent if s.status == LONGER]

    @property
    def ok(self):
        """Nothing came in wrong or longer than sent, and no source is
        missing outright."""
        return bool(self.sent) and not (self.wrong or self.longer
                                        or self.absent_sources)

    def summary(self):
        """One line for the screen."""
        n = len(self.sent)
        if not n:
            return "The AAF carries no audio clips to check."
        if self.wrong:
            w = self.wrong
            return ("{} of {} clips came in from the wrong file "
                    "(first: {} at {}, from {}).".format(
                        len(w), n, w[0].source, _tc(w[0].pos), w[0].found))
        if self.longer:
            g = self.longer
            return ("{} of {} clips play{} more of the recording than the "
                    "AAF sent (first: {} at {}, {} too long). Everything "
                    "after it on the track sits that much later.".format(
                        len(g), n, "s" if len(g) == 1 else "",
                        g[0].source, _tc(g[0].pos), _dur(g[0].extra)))
        if self.absent_sources:
            return "Nothing from {} is on a track in the session.".format(
                ", ".join(self.absent_sources[:3]) +
                ("…" if len(self.absent_sources) > 3 else ""))
        parts = ["{} as sent".format(self.count(OK))]
        if self.count(EDITED):
            parts.append("{} trimmed since".format(self.count(EDITED)))
        if self.count(GONE):
            parts.append("{} no longer there".format(self.count(GONE)))
        return "All {} clips came in from the right files: {}.".format(
            n, ", ".join(parts))


def _tc(secs):
    secs = int(round(secs))
    return "{:d}:{:02d}:{:02d}".format(secs // 3600, secs // 60 % 60,
                                       secs % 60)


def _dur(secs):
    secs = int(round(secs))
    if secs >= 60:
        return "{}:{:02d}".format(secs // 60, secs % 60)
    return "{} s".format(secs)


# ── The AAF's side ─────────────────────────────────────────────────────────
def read_aaf_clips(aaf_path):
    """Every audio clip in the AAF that plays media: [Sent].  The marker
    tracks' clips (silent, named for the marker) are left out."""
    import aaf2
    out = []
    with aaf2.open(aaf_path, "r") as f:
        comps = [m for m in f.content.mobs
                 if type(m).__name__ == "CompositionMob"]
        if not comps:
            return out
        # The sequence itself: the composition no other one plays.
        top = max(comps, key=lambda m: len(list(m.slots)))
        for slot in top.slots:
            seg = slot.segment
            try:
                rate = float(slot.edit_rate)
            except Exception:
                continue
            if rate <= 0 or getattr(seg, "media_kind", "") != "Sound":
                continue
            parts = [_bare(c) for c in seg.components] \
                if hasattr(seg, "components") else [_bare(seg)]
            kinds = [type(c).__name__ for c in parts]

            def _cross(i, other):
                """The Transition at i if it joins two clips (a crossfade),
                else None: a fade against silence moves no edge."""
                if 0 <= i < len(parts) and kinds[i] == "Transition" and                         0 <= other < len(parts) and                         kinds[other] == "SourceClip":
                    return parts[i]
                return None

            pos = 0
            for i, c in enumerate(parts):
                if kinds[i] == "Transition":
                    pos -= c.length
                    continue
                if kinds[i] == "SourceClip" and c.mob is not None and                         _is_media(c.mob):
                    # Pro Tools cuts both clips of a crossfade at its cut
                    # point and lays the fade over the join.
                    head = tail = 0
                    t = _cross(i - 1, i - 2)
                    if t is not None:
                        head = _cut_point(t)
                    t = _cross(i + 1, i + 2)
                    if t is not None:
                        tail = t.length - _cut_point(t)
                    out.append(Sent(slot.name or "", c.mob.name or "",
                                    (c.start + head) / rate,
                                    (c.length - head - tail) / rate,
                                    (pos + head) / rate))
                pos += c.length
    return out


def _bare(component):
    """The clip inside a one-clip effect (a clip gain), else the component:
    the effect changes how the clip sounds, not where it is."""
    if type(component).__name__ == "OperationGroup":
        inner = list(component.segments)
        if len(inner) == 1 and type(inner[0]).__name__ == "SourceClip" \
                and inner[0].length == component.length:
            return inner[0]
    return component


def _cut_point(transition):
    try:
        return int(transition["CutPoint"].value)
    except Exception:
        return transition.length // 2


MARKER_FILE = "_part_markers"       # the silent file marker clips play


def _media_file(master):
    """The base name of the file a master mob's media is linked to, or ""
    when it has none."""
    from urllib.parse import unquote
    try:
        for slot in master.slots:
            mob = getattr(slot.segment, "mob", None)
            desc = getattr(mob, "descriptor", None) if mob is not None                 else None
            if desc is None:
                continue
            try:
                locs = list(desc["Locator"].value)
            except Exception:
                continue
            for loc in locs:
                try:
                    url = unquote(loc["URLString"].value or "")
                except Exception:
                    continue
                if url:
                    return url.replace("\\", "/").rsplit("/", 1)[-1]
    except Exception:
        pass
    return ""


def _is_media(master):
    """True for a clip that plays a recording; False for a marker clip."""
    fn = _media_file(master)
    return bool(fn) and os.path.splitext(fn)[0].lower() != MARKER_FILE


# ── Matching ───────────────────────────────────────────────────────────────
_SUFFIX = re.compile(r"([-.](\d+|[LR]|dup\d+|new\.\d+)|_[LR])+$", re.I)


def _stem(name):
    """What a clip or file name says its source is: lower case, without
    the extension or Pro Tools' -01 / .L endings."""
    n = (name or "").strip().lower()
    n = _SUFFIX.sub("", n)
    n = re.sub(r"\.(wav|aif|aiff|mp3|m4a|mov|mp4|mxf|bwf|flac)$", "", n)
    return _SUFFIX.sub("", n)


def _placed(session, wanted):
    """{source stem: [(start, end, shown name)]} in seconds, for every
    clip on a track.  A clip belongs to a source by its name or its file's
    name; and, for the stems in wanted, by playing the same file as a clip
    that does -- so one renamed in Pro Tools is still recognised."""
    sr = float(session.sample_rate)
    file_stem = {}
    for c in session.clips:
        st = _stem(c.name)
        if st in wanted and c.file_name:
            file_stem.setdefault(c.file_index, st)
    by = {}
    seen = set()
    for stems, a, b, _tl, name, _track, index in placed_clips(
            session, wanted, file_stem):
        if index in seen:
            continue
        seen.add(index)
        for st in stems:
            by.setdefault(st, []).append((a, b, name))
    return by


def placed_clips(session, wanted, file_stem=None):
    """Every clip on a track, as (source stems, source start, source end,
    timeline start, shown name, track name, clip index), in seconds.  The
    stems are what the clip could be a piece of: see _placed."""
    sr = float(session.sample_rate)
    if file_stem is None:
        file_stem = {}
        for c in session.clips:
            st = _stem(c.name)
            if st in wanted and c.file_name:
                file_stem.setdefault(c.file_index, st)
    out = []
    for t, p in session.placements():
        c = p.clip
        if not c.length or ".grp" in c.name:
            continue
        a = c.src_start / sr
        stems = {_stem(c.name)}
        if c.file_name:
            stems.add(_stem(c.file_name))
            if c.file_index in file_stem:
                stems.add(file_stem[c.file_index])
        if stems & wanted:
            stems &= wanted             # it is that source, whatever else
        out.append((stems, a, a + c.length / sr, p.start / sr, c.name,
                    t.name, c.index))
    return out


def check_import(aaf_path, ptx_path):
    """Compare the AAF with the session.  Raises ptx_reader.PtxError if the
    session can't be read."""
    rep = Report(aaf_path, ptx_path)
    session = ptx_reader.read_session(ptx_path)
    rep.sent = read_aaf_clips(aaf_path)
    with open(ptx_path, "rb") as fh:
        plain = ptx_reader.decode(fh.read())
    rep.names_aaf = os.path.basename(aaf_path).lower().encode(
        "utf-8", "replace") in plain.lower()
    by = _placed(session, {_stem(s.source) for s in rep.sent})
    every = [(a, b, name, st) for st, rs in by.items() for a, b, name in rs]
    # What the AAF asked for, by source: a clip of another source on a
    # stretch is the wrong file only if the AAF did not send it there.
    asked = {}
    for s in rep.sent:
        asked.setdefault(_stem(s.source), []).append(
            (s.src_start, s.src_start + s.length))

    def _sent_there(stem, a, b):
        return any(abs(x - a) <= TOL and abs(y - b) <= TOL
                   for x, y in asked.get(stem, ()))
    seen_sources = {}
    for s in rep.sent:
        st = _stem(s.source)
        a, b = s.src_start, s.src_start + s.length
        mine = by.get(st, ())
        seen_sources.setdefault(s.source, bool(mine))
        over = max([(y - x) - (b - a) for x, y, _ in mine
                    if x <= a + TOL and y >= b - TOL] or [0.0])
        if any(abs(x - a) <= TOL and abs(y - b) <= TOL for x, y, _ in mine):
            s.status = OK
        elif over >= STRETCH:
            s.status, s.extra = LONGER, over
        elif any(x < b - TOL and y > a + TOL for x, y, _ in mine):
            s.status = EDITED
        else:
            other = next((name for x, y, name, o in every
                          if o != st and abs(x - a) <= TOL
                          and abs(y - b) <= TOL
                          and not _sent_there(o, a, b)), "")
            if other:
                s.status, s.found = WRONG, other
            else:
                s.status = GONE
    rep.absent_sources = sorted(k for k, v in seen_sources.items() if not v)
    return rep


# ── Which session ──────────────────────────────────────────────────────────
def find_session(aaf_path, folders, max_files=80, latest=False):
    """The session file that best shows what importing this AAF made: the
    OLDEST .ptx under the folders (their Session File Backups included),
    saved after the AAF was written, that names the AAF as imported --
    the nearest to the import itself, before much editing.  With `latest`,
    the NEWEST such file instead: the session as it stands now.  None if
    no session names it."""
    try:
        made = os.path.getmtime(aaf_path)
    except OSError:
        return None
    name = os.path.basename(aaf_path).lower().encode("utf-8", "replace")
    cands = []
    for folder in folders:
        for root, dirs, files in os.walk(folder):
            depth = root[len(folder):].count(os.sep)
            if depth >= 4:
                dirs[:] = []
            for fn in files:
                if fn.lower().endswith(".ptx"):
                    p = os.path.join(root, fn)
                    try:
                        mt = os.path.getmtime(p)
                    except OSError:
                        continue
                    if mt >= made:
                        cands.append((mt, p))
    cands.sort(reverse=latest)
    for _mt, p in cands[:max_files]:
        try:
            with open(p, "rb") as fh:
                plain = ptx_reader.decode(fh.read())
        except (OSError, ptx_reader.PtxError):
            continue
        if name in plain.lower():
            return p
    return None


def find_session_near(aaf_path, levels=3, latest=False):
    """find_session, looking in the AAF's folder and then the folders
    above it, nearest first -- far enough to reach an episode folder's
    PRO TOOLS from its AAF folder.  A drive's top folder is never
    searched."""
    folder = os.path.dirname(os.path.abspath(aaf_path))
    tried = set()
    for _ in range(levels + 1):
        parent = os.path.dirname(folder)
        if parent == folder:
            break                           # the drive itself
        if folder not in tried:
            tried.add(folder)
            hit = find_session(aaf_path, [folder], latest=latest)
            if hit:
                return hit
        folder = parent
    return None


def relocate(path):
    """Where a file is now, if a folder on its way was renamed by adding
    to its name (261215_GF_14_ -> 261215_GF_14_JesseJames): the path
    itself if it is still there, the one place it can be found if not,
    else "" -- nothing found, or more than one."""
    path = os.path.abspath(path)
    if os.path.exists(path):
        return path
    parts = []
    head = path
    while not os.path.isdir(head):
        head, tail = os.path.split(head)
        if not tail:
            return ""
        parts.insert(0, tail)

    def _under(folder, rest):
        want = os.path.join(folder, rest[0])
        if os.path.exists(want):
            hits = [want]
        else:
            low = rest[0].lower()
            try:
                names = os.listdir(folder)
            except OSError:
                return []
            hits = [os.path.join(folder, n) for n in names
                    if n.lower().startswith(low)]
            if len(rest) > 1:
                hits = [h for h in hits if os.path.isdir(h)]
        if len(rest) == 1:
            return hits
        return [f for h in hits for f in _under(h, rest[1:])]

    found = _under(head, parts)
    return found[0] if len(found) == 1 else ""


def lines(report, limit=6):
    """The report as short lines for the screen: the summary, then the
    clips that came in wrong."""
    out = [report.summary()]
    for s in report.wrong[:limit]:
        out.append("{}  {}: sent {}, Pro Tools has {}".format(
            _tc(s.pos), s.track, s.source, s.found))
    if len(report.wrong) > limit:
        out.append("… and {} more".format(len(report.wrong) - limit))
    for s in report.longer[:limit]:
        out.append("{}  {}: sent {} of {}, Pro Tools plays {} more".format(
            _tc(s.pos), s.track, _dur(s.length), s.source, _dur(s.extra)))
    return out


if __name__ == "__main__":
    import sys
    _aaf = sys.argv[1]
    _ptx = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2].lower().endswith(
        ".ptx") else find_session(_aaf, sys.argv[2:])
    print("session:", _ptx)
    _r = check_import(_aaf, _ptx)
    print(_r.summary())
    print("names the AAF:", _r.names_aaf)
    for _s in _r.sent:
        if _s.status in (WRONG, GONE, LONGER):
            print("  {:6} {} {} {:.3f}+{:.3f} {}".format(
                _s.status, _tc(_s.pos), _s.source, _s.src_start, _s.length,
                _s.found))
