"""Read a Pro Tools session file (.ptx).  Read only: nothing here writes one.

A .ptx is a tree of blocks behind a simple XOR mask.  This reads the parts
PostBridge needs to see what Pro Tools did with an AAF it was given:

    read_session(path) -> Session
        .sample_rate    the session's rate
        .drop_frame     True when the session counts drop-frame timecode,
                        False when it doesn't, None when the file doesn't say
        .audio_files    the file names in the clip list, in file order
        .clips          every whole-file and trimmed clip: its name, the
                        file it plays, where in that file it starts
                        (src_start) and how long it is, in samples
        .tracks         the audio tracks, each with the clips placed on it,
                        where (Placement.start, in samples) and whether
                        the clip is muted (Placement.muted).  A track is
                        its playlist in use: the clips heard
        .alternates     the playlists no track is using, in the same form

The layout follows the open-source ptformat reader (Damien Zammit); the
block numbers are the ones that reader names.  Sessions saved by Pro Tools
10 and later are read; anything else raises PtxError.

    python ptx_reader.py session.ptx        prints what was read
"""

import re
import struct
import sys

__all__ = ["PtxError", "Session", "Clip", "Track", "Placement",
           "decode", "read_session"]


class PtxError(Exception):
    """The file is not a Pro Tools session this reader understands."""


class Clip(object):
    """One clip in the session's clip list."""
    __slots__ = ("index", "name", "file_index", "file_name",
                 "src_start", "length")

    def __init__(self, index, name, file_index, file_name, src_start, length):
        self.index = index
        self.name = name
        self.file_index = file_index
        self.file_name = file_name          # "" when the file isn't listed
        self.src_start = src_start          # samples into the file
        self.length = length                # samples

    def __repr__(self):
        return "Clip({!r}, file={!r}, src_start={}, length={})".format(
            self.name, self.file_name, self.src_start, self.length)


class Placement(object):
    """A clip where it sits on a track."""
    __slots__ = ("clip", "start", "muted")

    def __init__(self, clip, start, muted=False):
        self.clip = clip
        self.start = start                  # samples from the session start
        self.muted = muted                  # the clip itself is muted

    def __repr__(self):
        return "Placement({!r} at {})".format(self.clip.name, self.start)


class Track(object):
    __slots__ = ("name", "placements")

    def __init__(self, name):
        self.name = name
        self.placements = []


class Session(object):
    __slots__ = ("path", "sample_rate", "drop_frame", "audio_files", "clips",
                 "tracks", "alternates")

    def __init__(self, path):
        self.path = path
        self.sample_rate = 0
        self.drop_frame = None
        self.audio_files = []
        self.clips = []
        self.tracks = []
        self.alternates = []

    def placements(self):
        """Every (track, placement), in track order."""
        for t in self.tracks:
            for p in t.placements:
                yield t, p


# ── The mask ───────────────────────────────────────────────────────────────
def decode(raw):
    """The plain bytes of a session file's contents."""
    if len(raw) < 0x14 or raw[0] != 0x03:
        raise PtxError("not a Pro Tools session file")
    kind, value = raw[0x12], raw[0x13]
    if kind == 0x01:
        mul = 53
    elif kind == 0x05:
        mul = 11
    else:
        raise PtxError("unknown session encoding ({:#x})".format(kind))
    delta = next((i for i in range(256) if (i * mul) & 0xff == value), None)
    if delta is None:
        raise PtxError("unreadable session key")
    if kind == 0x05:
        delta = (-delta) & 0xff
    key = bytes((i * delta) & 0xff for i in range(256))
    n = len(raw)
    if kind == 0x05:
        # One key byte per 4096-byte page: XOR a page at a time.
        out = bytearray(raw)
        for page in range(0, n, 4096):
            k = key[(page >> 12) & 0xff]
            if not k:
                continue
            lo = max(page, 0x14)
            hi = min(page + 4096, n)
            chunk = int.from_bytes(out[lo:hi], "little") ^ \
                int.from_bytes(bytes([k]) * (hi - lo), "little")
            out[lo:hi] = chunk.to_bytes(hi - lo, "little")
        return bytes(out)
    # The key repeats every 256 bytes.
    out = bytearray(raw)
    reps = (n - 0x14) // 256 + 2
    mask = (key[0x14:] + key * reps)[:n - 0x14]
    out[0x14:] = (int.from_bytes(out[0x14:], "little") ^
                  int.from_bytes(mask, "little")).to_bytes(n - 0x14, "little")
    return bytes(out)


# ── The block tree ─────────────────────────────────────────────────────────
class _Block(object):
    __slots__ = ("off", "size", "kind", "kids")

    def __init__(self, off, size, kind, kids):
        self.off = off                      # of the content-type word
        self.size = size
        self.kind = kind
        self.kids = kids

    def all(self, kind):
        return [b for b in self.kids if b.kind == kind]


def _blocks(d, start, end):
    out = []
    i = start
    unpack = struct.unpack_from
    while i < end - 9:
        if d[i] == 0x5a:
            btype, size, kind = unpack("<HIH", d, i + 1)
            if btype <= 0x0a and 0 < size <= end - i - 7:
                out.append(_Block(i + 7, size, kind,
                                  _blocks(d, i + 9, i + 7 + size)))
                i += 7 + size
                continue
        i += 1
    return out


def _u32(d, j):
    return struct.unpack_from("<I", d, j)[0]


def _str(d, j):
    """A length-prefixed string at j, and the offset just past it."""
    n = _u32(d, j)
    if n > 4096 or j + 4 + n > len(d):
        raise PtxError("unreadable name in the session")
    return d[j + 4:j + 4 + n].decode("utf-8", "replace"), j + 4 + n


_ZERO_TICKS = 1000000000000      # what a 5-byte field holds for "nothing"


def _read_files(d, top):
    names = []
    for b in top:
        if b.kind != 0x1004:
            continue
        want = _u32(d, b.off + 2)
        for c in b.all(0x103a):
            pos = c.off + 11
            end = c.off + c.size
            while pos < end and len(names) < want:
                name, pos = _str(d, pos)
                kind = d[pos:pos + 4]
                pos += 9
                if kind in (b"WAVE", b"EVAW", b"AIFF", b"FFIA"):
                    names.append(name)
            if names:
                break
        break
    return names


def _read_clips(d, top, files):
    clips = []
    for b in top:
        if b.kind not in (0x262a, 0x100b):
            continue
        entries = []
        for c in b.kids:
            if c.kind in (0x2628, 0x1007):
                entries.append(c)
            elif c.kind in (0x2629, 0x1008):
                entries.extend(e for e in c.kids if e.kind in (0x2628, 0x1007))
        for e in entries:
            name, j = _str(d, e.off + 2)
            nb_off, nb_len = d[j + 1] >> 4, d[j + 2] >> 4
            k = j + 5
            src = int.from_bytes(d[k:k + nb_off], "little")
            k += nb_off
            length = int.from_bytes(d[k:k + nb_len], "little")
            if src >= _ZERO_TICKS:
                src -= _ZERO_TICKS
            fidx = _u32(d, e.off + e.size)
            fname = files[fidx] if fidx < len(files) else ""
            clips.append(Clip(len(clips), name, fidx, fname, src, length))
        break
    return clips


def _in_use(d, top):
    """The names of the playlists the session's tracks are using, or None
    when the file doesn't list its tracks (then every playlist counts).
    A track goes by the name of the playlist it is playing."""
    names = set()
    for b in top:
        if b.kind != 0x2107:
            continue
        for c in b.all(0x210b):
            try:
                names.add(_str(d, c.off + 6)[0])
            except (PtxError, struct.error):
                return None
        break
    return names or None


def _read_tracks(d, top, clips):
    # 0x1014 lists every playlist, a track's alternates among them, by
    # name with its channel numbers; the per-channel lists of placed clips
    # come in channel order.  0x210b lists the tracks, each under the name
    # of the playlist it is using: the rest are alternates and aren't heard.
    by_channel = {}
    tracks = []
    for b in top:
        if b.kind != 0x1015:
            continue
        for c in b.all(0x1014):
            name, j = _str(d, c.off + 2)
            t = Track(name)
            tracks.append(t)
            j += 1
            nch = _u32(d, j)
            j += 4
            for _ in range(min(nch, 64)):
                by_channel.setdefault(struct.unpack_from("<H", d, j)[0], t)
                j += 2
        break
    for b in top:
        if b.kind != 0x1054:
            continue
        for ch, c in enumerate(b.all(0x1052)):
            t = by_channel.get(ch)
            if t is None:
                continue
            first = by_channel and all(
                by_channel.get(o) is not t for o in range(ch))
            if not first:
                continue                    # a stereo track's other side
            for e in c.all(0x1050):
                if d[e.off + 46] == 0x01:
                    continue                # a fade, not a clip
                for f in e.all(0x104f):
                    idx = _u32(d, f.off + 4)
                    start = _u32(d, f.off + 9)
                    if idx < len(clips):
                        # Byte 2 is the clip's own mute (Ctrl+M), worked
                        # out from a session's backups; ptformat doesn't
                        # name it.
                        t.placements.append(Placement(
                            clips[idx], start, d[f.off + 2] == 0x01))
        break
    for t in tracks:
        t.placements.sort(key=lambda p: p.start)
    used = _in_use(d, top)
    if used is None or not any(t.name in used for t in tracks):
        return tracks, []
    return ([t for t in tracks if t.name in used],
            [t for t in tracks if t.name not in used])


def _drop_frame(d, top):
    """Whether the session counts drop-frame.  Block 0x204d holds the
    timecode format and a timecode written in it ("24:00:00;00"): the
    semicolon is drop-frame.  Worked out from sessions whose Session Info
    text states the format (29.97 Drop Frame, 30 Frame); ptformat doesn't
    name the block."""
    for b in top:
        if b.kind == 0x204d:
            m = re.search(rb"\d\d:\d\d:\d\d([;:])\d\d",
                          d[b.off:b.off + b.size])
            return (m.group(1) == b";") if m else None
    return None


def read_session(path):
    """The Session in the .ptx file at path."""
    with open(path, "rb") as fh:
        raw = fh.read()
    d = decode(raw)
    top = _blocks(d, 0x14, len(d))
    if not top:
        raise PtxError("no session data found")
    s = Session(path)
    for b in top:
        if b.kind == 0x1028:
            s.sample_rate = _u32(d, b.off + 4)
            break
    s.drop_frame = _drop_frame(d, top)
    try:
        s.audio_files = _read_files(d, top)
        s.clips = _read_clips(d, top, s.audio_files)
        s.tracks, s.alternates = _read_tracks(d, top, s.clips)
    except (struct.error, IndexError) as exc:
        raise PtxError("unreadable session: {}".format(exc))
    if not s.sample_rate:
        raise PtxError("no sample rate in the session")
    return s


if __name__ == "__main__":
    _s = read_session(sys.argv[1])
    print("{} Hz, {}, {} files, {} clips".format(
        _s.sample_rate,
        {True: "drop-frame", False: "non-drop"}.get(_s.drop_frame,
                                                    "timecode format unknown"),
        len(_s.audio_files), len(_s.clips)))
    for _t in _s.tracks:
        print("{!r}: {} clips".format(_t.name, len(_t.placements)))
        for _p in _t.placements[:int(sys.argv[2]) if len(sys.argv) > 2 else 5]:
            print("   {:>12}  {}{}".format(
                _p.start, _p.clip, "  MUTED" if _p.muted else ""))
    for _t in _s.alternates:
        print("not in use: {!r}: {} clips".format(_t.name, len(_t.placements)))
