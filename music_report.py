"""The APM music report for an episode, read from its Pro Tools session or
its Premiere project.

APM's reporting sheet takes one row per library track used:

    Production Title | Production Type | Length of Production | Track I.D. | Production Date

The Track I.D. is the track's file name without its extension
(KPM_KPM_2160_00401_Drum_n_Grass__a__APM).  This reads the session (.ptx)
or the project (.prproj), finds every clip ON A TRACK whose name or file
carries an APM catalogue code, and folds stems and split clips into one
row per track:

    read(path, sequence=None) -> Report
        .cues           one Cue per APM track, in order of first use
        .others         names on the music tracks that are not APM's
        .muted          Track I.D.s left out because every clip is muted
        .length         the programme's length in seconds
        .length_from    where that came from: a mix file's name, or ""
                        when it is the span of the clips (always, for a
                        Premiere sequence)
        .title, .date   guesses from the file's name, to be corrected
        .kind           "Pro Tools" | "Premiere"
        .sequence       Premiere: the sequence read
        .sequences      Premiere: every sequence with sound, to choose from
    rows(report, title, kind, length, date) -> the sheet's rows
    as_tsv(rows)        the rows as text that pastes into the sheet's cells
    write_csv(path, rows)

Only what is heard counts: a clip on a track, and not muted.  Music
auditioned and left in the clip list or the bin is not reported.

Pro Tools: a clip on an alternate playlist is not reported.  A track's own
mute button is not read, so music on a muted track is reported as used.

Premiere: a clip switched off and a clip on a muted track are not
reported.  The sequence read is the one with the most sound unless another
is asked for.  Music inside a nested sequence is found where the nest
plays.  A track's solo is not read.

    python music_report.py session.ptx | project.prproj [sequence]
"""

import csv
import datetime
import os
import re
import struct
import sys

import premiere_reader
import ptx_reader

__all__ = ["Cue", "Report", "ReadError", "track_id", "read", "rows",
           "as_tsv", "write_csv", "find_session", "find_mix", "fmt_length",
           "DEFAULT_KIND", "HEADER", "FILE_TYPES"]

# What a report can be read from, as a file dialog lists them.
FILE_TYPES = [("Pro Tools session or Premiere project", "*.ptx *.prproj"),
              ("Pro Tools session", "*.ptx"),
              ("Premiere project", "*.prproj")]


class ReadError(Exception):
    """The session or project couldn't be read; the message says why."""


HEADER = ("Production Title", "Production Type", "Length of Production",
          "Track I.D.", "Production Date")
DEFAULT_KIND = "Podcast + Youtube"

# An APM catalogue code: library, album prefix, album number, track number
# (CEZ_CEZ_4163_01701, KAPT_KFC_0064_00501, 2FM_2FM_0061_03901,
# SPARKLE_SPARKLE_0036_01901).  Newer files lead with it; older ones put
# the title first.  The four digits then five are what mark it; the
# library's letters run to any length.
_CODE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z0-9]{2,12}_[A-Z0-9]{2,12}_\d{4}_\d{5})(?!\d)")
_STEM_PART = re.compile(r"_STEM_\([^)]*\)?", re.IGNORECASE)
# Stems split out by hand, saved under the track's name without its _APM:
# ..._Abandoned_Village_JBSTEMS_Bass.
_OWN_STEM = re.compile(r"_[A-Za-z]{0,8}STEMS?_[A-Za-z0-9 ]+$")
_EXT = re.compile(r"\.(wav|aif|aiff|mp3|m4a|flac|bwf)$", re.IGNORECASE)
# Pro Tools' own endings: -01, .L, .dup1, .new.01
_PT_END = re.compile(r"([-.](\d+|[LR]|dup\d+|new\.\d+)|_[LR])+$",
                     re.IGNORECASE)
_MIX_DIR = re.compile(r"mix|bounce|full[\s_-]*episode|final", re.IGNORECASE)
# The date a name leads with: 261215_ or, with the year in full, 20261215_.
_DATE_NAME = re.compile(r"^(?:20)?(\d{2})(\d{2})(\d{2})(?=[_\s-]|$)")
# The number Pro Tools puts on a saved copy: ...-06.  (An ending like _2
# is left alone: it is as likely to be the episode's part.)
_SAVE_NO = re.compile(r"-\d{1,2}$")
_MEDIA_EXT = (".wav", ".mp3", ".m4a", ".aif", ".aiff", ".flac",
              ".mp4", ".mov")


class Cue(object):
    """One APM track used in the programme."""
    __slots__ = ("code", "track_id", "first", "used", "tracks", "pieces")

    def __init__(self, code, track_id):
        self.code = code
        self.track_id = track_id
        self.first = 0.0            # seconds: where it is first heard
        self.used = 0.0             # seconds it plays, stems counted once
        self.tracks = []            # the session tracks it sits on
        self.pieces = 0             # clips on tracks

    def __repr__(self):
        return "Cue({!r}, used={:.1f})".format(self.track_id, self.used)


class Report(object):
    __slots__ = ("session", "cues", "others", "muted", "length",
                 "length_from", "title", "date", "kind", "sequence",
                 "sequences")

    def __init__(self, session):
        self.session = session
        self.cues = []
        self.others = []
        self.muted = []             # Track I.D.s left out: every clip muted
        self.length = 0.0
        self.length_from = ""
        self.title = ""
        self.date = ""
        self.kind = "Pro Tools"
        self.sequence = ""          # Premiere: the sequence read
        self.sequences = []         # Premiere: those with sound


# ── Names ──────────────────────────────────────────────────────────────────
def track_id(name):
    """(catalogue code, Track I.D.) for a clip or file name, or None if it
    carries no APM code.  The I.D. is the library's own file name: no
    extension, no stem, none of Pro Tools' endings."""
    n = (name or "").strip()
    m = _CODE.search(n)
    if not m:
        return None
    n = _STEM_PART.sub("", n)
    cut = n.upper().rfind("_APM")
    if cut >= 0:
        n = n[:cut + 4]
    else:
        n = _PT_END.sub("", n)
        n = _EXT.sub("", n)
        n = _PT_END.sub("", n)
        own = _OWN_STEM.search(n, m.end())
        if own:
            # The library's own file is the name before the stem, with
            # the _APM every one of its files ends in.
            n = n[:own.start()] + "_APM"
    return m.group(1), n


def _plain(name):
    n = _PT_END.sub("", (name or "").strip())
    n = _EXT.sub("", n)
    return _PT_END.sub("", n)


def fmt_length(secs):
    """0:43:48, as the sheet has it."""
    s = int(round(max(0.0, secs)))
    return "{}:{:02d}:{:02d}".format(s // 3600, s % 3600 // 60, s % 60)


def _union(spans):
    total, end = 0.0, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total


# ── Guesses from the session's name ────────────────────────────────────────
def _name_date(path):
    """The date a session or one of its folders is named for
    (261215_GF_14_ or 20261215_GF_14_ -> 12/15/2026), else "".  The
    file's own name first, then the folders above it."""
    parts = os.path.normpath(os.path.abspath(path)).split(os.sep)
    for part in reversed(parts):
        m = _DATE_NAME.match(part)
        if not m:
            continue
        try:
            d = datetime.date(2000 + int(m.group(1)), int(m.group(2)),
                              int(m.group(3)))
        except ValueError:
            continue
        return "{}/{}/{}".format(d.month, d.day, d.year)
    return ""


def _name_title(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = _SAVE_NO.sub("", _DATE_NAME.sub("", stem))
    return re.sub(r"[_\s]+", " ", stem).strip()


def today():
    d = datetime.date.today()
    return "{}/{}/{}".format(d.month, d.day, d.year)


# ── Which files ────────────────────────────────────────────────────────────
def find_session(folder, kinds=(".ptx", ".prproj")):
    """What to report under a folder: the Pro Tools session or Premiere
    project saved last, with backups, auto-saves and templates left out.
    None if there is neither.  `kinds` narrows it to one of the two."""
    best = None
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs
                   if d.lower() != "session file backups"
                   and "auto-save" not in d.lower()
                   and not d.startswith(".")]
        if root[len(folder):].count(os.sep) >= 5:
            dirs[:] = []
        for fn in files:
            low = fn.lower()
            if fn.startswith(".") or not low.endswith(tuple(kinds)):
                continue
            if low.endswith(".prproj") and "template" in low:
                continue
            p = os.path.join(root, fn)
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            if best is None or mt > best[0]:
                best = (mt, p)
    return best[1] if best else None


def _episode_root(ptx_path):
    """The episode's folder above a session: the nearest one named for a
    date or holding a PostBridge episode file.  None if neither is found
    within four folders, so another episode's mix is never picked up."""
    folder = os.path.dirname(os.path.abspath(ptx_path))
    found = None
    for _ in range(4):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        if _DATE_NAME.match(os.path.basename(folder)) or any(
                n.endswith(".pb_episode.json") for n in names):
            found = folder                  # keep the highest that qualifies
        folder = parent
    return found


def production(path):
    """The folder that stands for the production a session or project
    belongs to: its episode folder, else the folder it is in.  Two files
    with the same one are the same production."""
    here = os.path.dirname(os.path.abspath(path))
    return os.path.normcase(_episode_root(path) or here)


def _words(name):
    stem = _SAVE_NO.sub("", os.path.splitext(os.path.basename(name))[0])
    return {w for w in re.split(r"[^a-z0-9]+", stem.lower()) if len(w) > 1}


def find_mix(ptx_path, span=0.0):
    """The mix of the session: a media file in its Bounced Files, or in a
    mix / final folder of its episode folder.  None if there is none.

    A Bounced Files folder holds promos, trailers and extracts beside the
    episode, so the newest file is not enough.  The files named most like
    the session come first, the newest of those first; and with `span`,
    the seconds from the session's first clip to its last, only a file
    that runs about that long is its mix."""
    return _pick_mix(ptx_path, span)[0]


def _pick_mix(ptx_path, span=0.0):
    """(the mix, its seconds), or (None, 0.0)."""
    here = os.path.dirname(os.path.abspath(ptx_path))
    folders = [os.path.join(here, "Bounced Files")]
    root = _episode_root(ptx_path)
    if root:
        for base, dirs, _files in os.walk(root):
            depth = base[len(root):].count(os.sep)
            dirs[:] = [d for d in dirs if d.lower() not in (
                "audio files", "session file backups", "clip groups",
                "video files") and "temp" not in d.lower()]
            if depth >= 2:
                keep = [d for d in dirs if _MIX_DIR.search(d)]
                dirs[:] = []
            else:
                keep = [d for d in dirs if _MIX_DIR.search(d)]
            for d in keep:
                p = os.path.join(base, d)
                folders.append(p)
                try:
                    folders.extend(os.path.join(p, s) for s in os.listdir(p)
                                   if os.path.isdir(os.path.join(p, s))
                                   and "temp" not in s.lower())
                except OSError:
                    pass
    mine = _words(ptx_path)
    found = []
    for folder in dict.fromkeys(folders):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for fn in names:
            if not fn.lower().endswith(_MEDIA_EXT) or fn.startswith("."):
                continue
            p = os.path.join(folder, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            # A file kept online only would be fetched to be measured.
            if getattr(st, "st_file_attributes", 0) & 0x401000:
                continue
            found.append((len(mine & _words(fn)), st.st_mtime, p))
    found.sort(reverse=True)
    if span <= 0:
        return (found[0][2], 0.0) if found else (None, 0.0)
    for _score, _mt, p in found[:80]:
        secs = _media_length(p)
        if span * 0.5 <= secs <= span * 1.5:
            return p, secs
    return None, 0.0


def _wav_length(path):
    """Seconds of audio in a WAV file, read from its header: 0.0 if it
    isn't one or can't be read.  Float and 64-bit (RF64) files included,
    which the wave module refuses."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
            if head[:4] not in (b"RIFF", b"RF64") or head[8:12] != b"WAVE":
                return 0.0
            rate = big = 0
            while True:
                hdr = fh.read(8)
                if len(hdr) < 8:
                    return 0.0
                tag, size = hdr[:4], struct.unpack("<I", hdr[4:])[0]
                if tag == b"ds64":
                    big = struct.unpack("<Q", fh.read(size)[8:16])[0]
                elif tag == b"fmt ":
                    rate = struct.unpack("<I", fh.read(size)[8:12])[0]
                elif tag == b"data":
                    if size == 0xffffffff and big:
                        size = big
                    return size / float(rate) if rate else 0.0
                else:
                    fh.seek(size, 1)
                if size % 2 and tag != b"data":
                    fh.seek(1, 1)
    except (OSError, struct.error):
        return 0.0


_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000),
              0: (11025, 12000, 8000)}
_MP3_KBPS = {  # layer III: MPEG 1, then MPEG 2 and 2.5
    True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}


def _mp3_length(path):
    """Seconds of audio in an MP3, from its first frame: the frame count a
    variable-rate file states, else its size at the constant rate.  0.0
    if it isn't one."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(10)
            start = 0
            if head[:3] == b"ID3":          # a tag in front: step over it
                start = 10 + ((head[6] & 0x7f) << 21 | (head[7] & 0x7f) << 14
                              | (head[8] & 0x7f) << 7 | (head[9] & 0x7f))
            fh.seek(start)
            buf = fh.read(65536)
    except OSError:
        return 0.0
    for i in range(len(buf) - 200):
        if buf[i] != 0xff or buf[i + 1] & 0xe0 != 0xe0:
            continue
        ver, layer = buf[i + 1] >> 3 & 3, buf[i + 1] >> 1 & 3
        bri, sri = buf[i + 2] >> 4, buf[i + 2] >> 2 & 3
        if ver == 1 or layer != 1 or bri in (0, 15) or sri == 3:
            continue
        rate = _MP3_RATES[ver][sri]
        kbps = _MP3_KBPS[ver == 3][bri]
        per_frame = 1152 if ver == 3 else 576
        mono = buf[i + 3] >> 6 == 3
        side = (17 if mono else 32) if ver == 3 else (9 if mono else 17)
        tag = buf[i + 4 + side:i + 8 + side]
        if tag in (b"Xing", b"Info"):
            flags = struct.unpack(">I", buf[i + 8 + side:i + 12 + side])[0]
            if flags & 1:
                frames = struct.unpack(
                    ">I", buf[i + 12 + side:i + 16 + side])[0]
                if frames:
                    return frames * per_frame / float(rate)
        return (size - start - i) * 8 / (kbps * 1000.0)
    return 0.0


def _mp4_length(path):
    """Seconds an MP4 / M4A / MOV runs, from its movie header.  0.0 if it
    isn't one."""
    try:
        with open(path, "rb") as fh:
            end = os.path.getsize(path)
            pos = 0
            while pos + 8 <= end:
                fh.seek(pos)
                size, kind = struct.unpack(">I4s", fh.read(8))
                hdr = 8
                if size == 1:
                    size, hdr = struct.unpack(">Q", fh.read(8))[0], 16
                elif size == 0:
                    size = end - pos
                if size < hdr:
                    return 0.0
                if kind == b"moov":
                    end, pos = pos + size, pos + hdr     # look inside it
                    continue
                if kind == b"mvhd":
                    body = fh.read(32)
                    if body[0] == 1:
                        scale, dur = struct.unpack(">IQ", body[20:32])
                    else:
                        scale, dur = struct.unpack(">II", body[12:20])
                    return dur / float(scale) if scale else 0.0
                pos += size
    except (OSError, struct.error):
        pass
    return 0.0


def _media_length(path):
    """Seconds a mix file runs.  WAV, MP3 and MP4-family files are read
    here; anything else needs PostBridge's ffprobe, which MusicReporter on
    its own doesn't carry."""
    ext = os.path.splitext(path)[1].lower()
    secs = (_mp3_length(path) if ext == ".mp3" else
            _mp4_length(path) if ext in (".m4a", ".mp4", ".mov") else
            _wav_length(path))
    if secs > 0:
        return secs
    try:
        from engines import get_media_duration
        return float(get_media_duration(path) or 0.0)
    except Exception:
        return 0.0


# ── The report ─────────────────────────────────────────────────────────────
def _pro_tools_items(path):
    """(items, None, [], None) for a Pro Tools session.  An item is one clip on
    a track: (track, clip name, file name, start s, end s, muted)."""
    try:
        session = ptx_reader.read_session(path)
    except ptx_reader.PtxError as exc:
        raise ReadError(str(exc))
    sr = float(session.sample_rate)
    items = []
    for t, p in session.placements():
        c = p.clip
        if not c.length or ".grp" in c.name:
            continue
        items.append((t.name, c.name, c.file_name, p.start / sr,
                      (p.start + c.length) / sr, p.muted))
    return items, None, [], None


def _nest_items(project, seq, track, lo, hi, shift, muted, depth, out):
    """Add to `out` the clips of `seq` that sound between lo and hi of its
    own time, moved by `shift` ticks onto the sequence being reported and
    filed under `track` (the outer track the nest sits on)."""
    for t in seq.audio_tracks:
        for c in t.clips:
            a, b = max(c.start, lo), min(c.end, hi)
            if b <= a:
                continue
            off = muted or t.muted or c.muted
            inner = project.sequence(c.nested) if c.nested else None
            if inner is not None and inner is not seq and depth < 6:
                # The nest's own time runs from the clip's in point.
                into = c.src_in - c.start
                _nest_items(project, inner, track or t.name, a + into,
                            b + into, shift - into, off, depth + 1, out)
                continue
            out.append((track or t.name, c.name,
                        os.path.basename((c.path or "").replace("\\", "/")),
                        (a + shift) / float(premiere_reader.TICKS),
                        (b + shift) / float(premiere_reader.TICKS), off))


def _premiere_items(path, sequence=None):
    """(items, the sequence read, every sequence with sound, the
    sequence's length in seconds) for a Premiere project.  The length is
    from the first clip to the last of the picture and the sound that
    plays: the sequence is the programme, where a Pro Tools session often
    runs past it."""
    try:
        project = premiere_reader.read_project(path)
    except premiere_reader.PrprojError as exc:
        raise ReadError(str(exc))
    names = [q.name for q in sorted(
        (q for q in project.sequences if q.audio_clips()),
        key=lambda q: (-len(q.audio_clips()), q.name.lower()))]
    seq = project.sequence(sequence) if sequence else None
    if seq is None:
        seq = project.main()
    if seq is None:
        raise ReadError("No sequence in {} has any sound on it.".format(
            os.path.basename(path)))
    items = []
    _nest_items(project, seq, None, 0, seq.end, 0, False, 0, items)
    ticks = float(premiere_reader.TICKS)
    spans = [(a, b) for _t, _n, _f, a, b, off in items if not off]
    spans += [(c.start / ticks, c.end / ticks)
              for t in seq.video_tracks for c in t.clips if not c.muted]
    length = (max(b for _a, b in spans) - min(a for a, _b in spans)
              if spans else 0.0)
    return items, seq.name, list(dict.fromkeys(names)), length


def read(path, mix=True, sequence=None):
    """The Report for the Pro Tools session or Premiere project at path.
    `sequence` names the Premiere sequence to read: the one with the most
    sound when left out.  With `mix`, a Pro Tools session's length is the
    episode's newest mix when one is found; a Premiere sequence's length
    is its own.  Raises ReadError if the file can't be read."""
    rep = Report(path)
    if path.lower().endswith(".prproj"):
        rep.kind = "Premiere"
        items, rep.sequence, rep.sequences, whole = _premiere_items(
            path, sequence)
    else:
        items, _seq, _all, whole = _pro_tools_items(path)
    by = {}
    spans = {}
    music_tracks = set()
    lo, hi = None, 0.0
    placed = []
    muted = {}
    for tname, name, file_name, a, b, off in items:
        # The clip's name says its source even when Pro Tools converted
        # the file under a name of its own; a renamed clip still plays a
        # library file.
        hit = track_id(name) or track_id(file_name)
        if off:
            # A muted clip isn't heard: it is not reported and doesn't
            # stretch the programme.
            if hit:
                muted.setdefault(hit[0], hit[1])
            continue
        lo = a if lo is None else min(lo, a)
        hi = max(hi, b)
        placed.append((tname, name, hit))
        if not hit:
            continue
        code, tid = hit
        cue = by.get(code)
        if cue is None:
            cue = by[code] = Cue(code, tid)
            cue.first = a
            rep.cues.append(cue)
        cue.first = min(cue.first, a)
        cue.pieces += 1
        if tname not in cue.tracks:
            cue.tracks.append(tname)
        spans.setdefault(code, []).append((a, b))
        music_tracks.add(tname)
    for cue in rep.cues:
        cue.used = _union(spans[cue.code])
    rep.cues.sort(key=lambda q: q.first)
    rep.muted = [tid for code, tid in muted.items() if code not in by]
    seen = set()
    for tname, name, hit in placed:
        if hit or tname not in music_tracks:
            continue
        n = _plain(name)
        if n and n.lower() not in seen:
            seen.add(n.lower())
            rep.others.append(n)
    rep.length = (hi - lo) if lo is not None else 0.0
    if whole is not None:
        rep.length = whole
    elif mix:
        found, secs = _pick_mix(path, rep.length)
        if found and secs <= 0:
            secs = _media_length(found)
        if found and secs > 0:
            rep.length, rep.length_from = secs, os.path.basename(found)
    rep.title = _name_title(path)
    rep.date = _name_date(path) or today()
    return rep


def rows(report, title=None, kind=DEFAULT_KIND, length=None, date=None):
    """The sheet's rows, one per track, every cell filled."""
    title = report.title if title is None else title
    length = fmt_length(report.length) if length is None else length
    date = report.date if date is None else date
    return [(title, kind, length, c.track_id, date) for c in report.cues]


def as_tsv(rws):
    """Rows as text that pastes into a spreadsheet's cells."""
    return "\n".join("\t".join(str(v).replace("\t", " ").replace("\n", " ")
                               for v in r) for r in rws)


def write_csv(path, rws, header=True):
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        if header:
            w.writerow(HEADER)
        w.writerows(rws)
    return path


if __name__ == "__main__":
    _p = sys.argv[1]
    if os.path.isdir(_p):
        _p = find_session(_p)
    _r = read(_p, sequence=sys.argv[2] if len(sys.argv) > 2 else None)
    print("{}: {}".format(_r.kind, _p))
    if _r.sequence:
        print("sequence: {}   (of: {})".format(
            _r.sequence, ", ".join(_r.sequences)))
    print("length: {} ({})".format(
        fmt_length(_r.length), _r.length_from or "first clip to last"))
    for _c in _r.cues:
        print("  {:>8}  used {:>8}  {}".format(
            fmt_length(_c.first), fmt_length(_c.used), _c.track_id))
    if _r.muted:
        print("muted, left out:", ", ".join(_r.muted))
    if _r.others:
        print("on the music tracks, not APM:", ", ".join(_r.others[:20]))
    print()
    print(as_tsv(rows(_r)))
