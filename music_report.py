"""The APM music report for an episode, read from its Pro Tools session.

APM's reporting sheet takes one row per library track used:

    Production Title | Production Type | Length of Production | Track I.D. | Production Date

The Track I.D. is the track's file name without its extension
(KPM_KPM_2160_00401_Drum_n_Grass__a__APM).  This reads the session, finds
every clip ON A TRACK whose name or file carries an APM catalogue code,
and folds stems and split clips into one row per track:

    read(ptx_path) -> Report
        .cues           one Cue per APM track, in order of first use
        .others         names on the music tracks that are not APM's
        .muted          Track I.D.s left out because every clip is muted
        .length         the programme's length in seconds
        .length_from    where that came from: a mix file's name, or ""
                        when it is the span of the session's clips
        .title, .date   guesses from the session's name, to be corrected
    rows(report, title, kind, length, date) -> the sheet's rows
    as_tsv(rows)        the rows as text that pastes into the sheet's cells
    write_csv(path, rows)

Only what is heard counts: a clip on the playlist a track is playing, and
not muted.  A track auditioned and left in the clip list, a muted clip and
a clip on an alternate playlist are not reported.  A track's own mute
button is not read, so music on a muted track is reported as used.

    python music_report.py session.ptx        prints the report
"""

import csv
import datetime
import os
import re
import struct
import sys

import ptx_reader

__all__ = ["Cue", "Report", "track_id", "read", "rows", "as_tsv",
           "write_csv", "find_session", "find_mix", "fmt_length",
           "DEFAULT_KIND", "HEADER"]

HEADER = ("Production Title", "Production Type", "Length of Production",
          "Track I.D.", "Production Date")
DEFAULT_KIND = "Podcast + Youtube"

# An APM catalogue code: library, album prefix, album number, track number
# (CEZ_CEZ_4163_01701, KAPT_KFC_0064_00501, 2FM_2FM_0061_03901).  Newer
# files lead with it; older ones put the title first.
_CODE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z0-9]{2,6}_[A-Z0-9]{2,8}_\d{4}_\d{5})(?!\d)")
_STEM_PART = re.compile(r"_STEM_\([^)]*\)?", re.IGNORECASE)
_EXT = re.compile(r"\.(wav|aif|aiff|mp3|m4a|flac|bwf)$", re.IGNORECASE)
# Pro Tools' own endings: -01, .L, .dup1, .new.01
_PT_END = re.compile(r"([-.](\d+|[LR]|dup\d+|new\.\d+)|_[LR])+$",
                     re.IGNORECASE)
_MIX_DIR = re.compile(r"mix|bounce|full[\s_-]*episode|final", re.IGNORECASE)
_DATE_NAME = re.compile(r"^(\d{2})(\d{2})(\d{2})(?=[_\s-]|$)")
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
                 "length_from", "title", "date")

    def __init__(self, session):
        self.session = session
        self.cues = []
        self.others = []
        self.muted = []             # Track I.D.s left out: every clip muted
        self.length = 0.0
        self.length_from = ""
        self.title = ""
        self.date = ""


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
    (261215_GF_14_ -> 12/15/2026), else ""."""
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
    stem = _DATE_NAME.sub("", stem)
    return re.sub(r"[_\s]+", " ", stem).strip()


def today():
    d = datetime.date.today()
    return "{}/{}/{}".format(d.month, d.day, d.year)


# ── Which files ────────────────────────────────────────────────────────────
def find_session(folder):
    """The session to report under a folder: the .ptx saved last, its
    Session File Backups left out.  None if there is none."""
    best = None
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs
                   if d.lower() != "session file backups"
                   and not d.startswith(".")]
        if root[len(folder):].count(os.sep) >= 5:
            dirs[:] = []
        for fn in files:
            if fn.lower().endswith(".ptx") and not fn.startswith("."):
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


def find_mix(ptx_path):
    """The newest mix of the episode a session belongs to: a media file in
    the session's Bounced Files, or in a mix / final folder of its episode
    folder.  None if there is none."""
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
    best = None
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
                mt = os.path.getmtime(p)
            except OSError:
                continue
            if best is None or mt > best[0]:
                best = (mt, p)
    return best[1] if best else None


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
def read(ptx_path, mix=True):
    """The Report for the session at ptx_path.  With `mix`, the programme's
    length is the episode's newest mix when one is found.  Raises
    ptx_reader.PtxError if the session can't be read."""
    session = ptx_reader.read_session(ptx_path)
    sr = float(session.sample_rate)
    rep = Report(ptx_path)
    by = {}
    spans = {}
    music_tracks = set()
    lo, hi = None, 0.0
    placed = []
    muted = {}
    for t, p in session.placements():
        c = p.clip
        if not c.length or ".grp" in c.name:
            continue
        if p.muted:
            # A muted clip isn't heard: it is not reported and doesn't
            # stretch the programme.
            hit = track_id(c.name) or track_id(c.file_name)
            if hit:
                muted.setdefault(hit[0], hit[1])
            continue
        a = p.start / sr
        b = a + c.length / sr
        lo = a if lo is None else min(lo, a)
        hi = max(hi, b)
        # The clip's name says its source even when Pro Tools converted
        # the file under a name of its own; a renamed clip still plays a
        # library file.
        hit = track_id(c.name) or track_id(c.file_name)
        placed.append((t.name, c, hit))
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
        if t.name not in cue.tracks:
            cue.tracks.append(t.name)
        spans.setdefault(code, []).append((a, b))
        music_tracks.add(t.name)
    for cue in rep.cues:
        cue.used = _union(spans[cue.code])
    rep.cues.sort(key=lambda q: q.first)
    rep.muted = [tid for code, tid in muted.items() if code not in by]
    seen = set()
    for tname, c, hit in placed:
        if hit or tname not in music_tracks:
            continue
        n = _plain(c.name)
        if n and n.lower() not in seen:
            seen.add(n.lower())
            rep.others.append(n)
    rep.length = (hi - lo) if lo is not None else 0.0
    if mix:
        path = find_mix(ptx_path)
        secs = _media_length(path) if path else 0.0
        if secs > 0:
            rep.length, rep.length_from = secs, os.path.basename(path)
    rep.title = _name_title(ptx_path)
    rep.date = _name_date(ptx_path) or today()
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
    _r = read(_p)
    print("session:", _p)
    print("length: {} ({})".format(
        fmt_length(_r.length),
        _r.length_from or "first clip to last in the session"))
    for _c in _r.cues:
        print("  {:>8}  used {:>8}  {}".format(
            fmt_length(_c.first), fmt_length(_c.used), _c.track_id))
    if _r.muted:
        print("muted, left out:", ", ".join(_r.muted))
    if _r.others:
        print("on the music tracks, not APM:", ", ".join(_r.others[:20]))
    print()
    print(as_tsv(rows(_r)))
