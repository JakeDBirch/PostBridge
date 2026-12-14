"""Read a Premiere Pro project (.prproj): its sequences, tracks and clips.

A .prproj is gzipped XML.  Every object sits at the top level under
<PremiereData>, carrying an ObjectID (a number) or an ObjectUID (a GUID);
the others point at it with ObjectRef / ObjectURef.  A clip on a track is

    Sequence > TrackGroups > AudioTrackGroup > AudioClipTrack
      > AudioClipTrackItem   Start, End on the timeline (Start left out at 0)
      > SubClip              the clip's name
      > AudioClip            InPoint, OutPoint in its source
      > AudioMediaSource > Media   the file (FilePath)

with the channels of the file it plays in the AudioClip's SecondaryContents:
one for a clip on a mono track, two for a stereo clip.
Times are ticks, 254016000000 to the second, which every audio and video
rate divides exactly.

A clip's level is two things, added here as Clip.gain_db:
  * the Level of its volume effect -- AudioClipTrackItem > ComponentOwner >
    AudioComponentChain > the AudioFilterComponent whose FilterMatchName is
    "Internal Volume ..." > the AudioComponentParam named Level.  Its value
    runs 0..1 with 1 at +15 dB, so 0 dB is 10^(-15/20) = 0.1778;
  * its Audio Gain -- <Gain> on the AudioClip, a plain multiplier, left out
    at 1.
Level keyframes are "ticks,value,..." in the source's own time, joined by
";": Clip.levels, and Clip.gain_points() as the clip plays them.

A fade or crossfade is an AudioTransitionTrackItem with its own Start and
End on the timeline, pointed at by the clip it ends (TailTransition) and
the clip it begins (HeadTransition): one clip for a fade, both for a
crossfade, which straddles the cut.  Clip.head and Clip.tail say how far
it reaches each side of the clip's edge.  Its shape is not read.

Mute is in two places:
  * a clip switched off (Enable unticked) has <IsMuted>true</IsMuted> on
    its ClipTrackItem: Clip.muted;
  * a track's M button is the Mute parameter of the track's fader --
    AudioClipTrack > AudioTrack > ComponentOwner > AudioComponentChain >
    AudioFader > the AudioComponentParam named Mute: Track.muted.
A track's solo is not read.

    project = read_project(path)
    seq = project.main()                  # the sequence with the most audio
    for track in seq.audio_tracks:
        for clip in track.clips: ...

Worked out on Premiere 2026 projects (Project Version 45).  Not read:
a fade's shape, a keyframe's curve (levels run straight between
keyframes), a track's solo.

Read only: the project is never written.
"""

import gzip
import math
import os
import sys
import xml.etree.ElementTree as ET

TICKS = 254016000000          # per second
LEVEL_TOP_DB = 15.0           # a volume effect's Level of 1.0
SILENT_DB = -144.0


class PrprojError(Exception):
    pass


class Clip(object):
    """One clip on a track.  Times in ticks."""

    def __init__(self, name, start, end, src_in, src_out, path, channel,
                 nested=None):
        self.name = name
        self.start, self.end = start, end            # on the timeline
        self.src_in, self.src_out = src_in, src_out  # in its source
        self.path = path            # the media file; None for a nested sequence
        # The channels of the file it plays, in order: [0] one channel on a
        # mono track, [0, 1] a stereo clip.  Empty for video.
        self.channels = list(channel or [])
        self.nested = nested        # the nested sequence's name, or None
        self.gain_db = 0.0          # its volume effect and Audio Gain, in dB
        self.levels = []            # level keyframes: [(source ticks, dB)]
        # A fade or crossfade at each end: (ticks before the edge, ticks
        # after it) that the transition covers, or None.  A fade in is
        # (0, n) at the head, a fade out (n, 0) at the tail; a crossfade
        # reaches both sides of the cut.
        self.head = None
        self.tail = None
        self.muted = False          # switched off on the timeline

    @property
    def keyframed(self):
        """Its level moves while it plays."""
        pts = self.gain_points()
        return bool(pts) and any(abs(db - pts[0][1]) >= 0.05 for _t, db in pts)

    def level_at(self, src):
        """Its gain in dB at *src* ticks of its source: the first keyframe's
        level before it, the last one's after, a straight line between."""
        keys = self.levels
        if not keys:
            return self.gain_db
        if src <= keys[0][0]:
            return keys[0][1]
        for (t0, a), (t1, b) in zip(keys, keys[1:]):
            if src <= t1:
                return a + (b - a) * (src - t0) / float(t1 - t0 or 1)
        return keys[-1][1]

    def gain_points(self):
        """Its level as it plays: [(ticks from the clip's start, dB)] from
        its start to its end, or [] with no keyframes."""
        if not self.levels:
            return []
        pts = [(0, self.level_at(self.src_in))]
        pts += [(t - self.src_in, db) for t, db in self.levels
                if 0 < t - self.src_in < self.length]
        return pts + [(self.length, self.level_at(self.src_in + self.length))]

    @property
    def channel(self):
        """The first channel it plays, or None for video."""
        return self.channels[0] if self.channels else None

    @property
    def length(self):
        return self.end - self.start

    @property
    def retimed(self):
        """Its source span is not its timeline span: a speed change."""
        return abs((self.src_out - self.src_in) - self.length) > TICKS // 1000

    def __repr__(self):
        return "<Clip {} {:.3f}-{:.3f} from {:.3f}>".format(
            self.name, self.start / TICKS, self.end / TICKS,
            self.src_in / TICKS)


class Track(object):
    def __init__(self, name, kind):
        self.name = name            # "A1", "V2": as Premiere numbers them
        self.kind = kind            # "audio" | "video"
        self.clips = []             # in timeline order
        self.transitions = 0        # fades and dissolves on it
        self.muted = False          # its M button is down


class Sequence(object):
    def __init__(self, name):
        self.name = name
        self.sample_rate = 48000
        self.audio_tracks = []
        self.video_tracks = []

    def audio_clips(self):
        return [c for t in self.audio_tracks for c in t.clips]

    @property
    def end(self):
        ends = [c.end for t in self.audio_tracks + self.video_tracks
                for c in t.clips]
        return max(ends) if ends else 0


class Project(object):
    def __init__(self, path):
        self.path = path
        self.version = None
        self.sequences = []

    def main(self):
        """The sequence with the most audio clips: the episode's cut, among
        the template sequences a project is started from.  The longest of
        those that tie."""
        live = [s for s in self.sequences if s.audio_clips()]
        if not live:
            return None
        return max(live, key=lambda s: (len(s.audio_clips()), s.end))

    def sequence(self, name):
        for s in self.sequences:
            if s.name == name:
                return s
        return None


def _int(el, tag, default=0):
    t = el.findtext(tag) if el is not None else None
    try:
        return int(t)
    except (TypeError, ValueError):
        return default


def _db(multiplier):
    return 20.0 * math.log10(multiplier) if multiplier > 0 else SILENT_DB


def read_project(path):
    try:
        with gzip.open(path, "rb") as f:
            raw = f.read()
    except (OSError, EOFError) as e:
        # Very old projects were saved as plain XML.
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            raise PrprojError("Couldn't read {}: {}".format(
                os.path.basename(path), e))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise PrprojError("{} is not a Premiere project: {}".format(
            os.path.basename(path), e))
    if root.tag != "PremiereData":
        raise PrprojError("{} is not a Premiere project.".format(
            os.path.basename(path)))

    ids, uids = {}, {}
    for el in root:
        if el.get("ObjectID"):
            # An ObjectID is only unique within its kind of reference: the
            # one <Project ObjectRef="1"/> pointer shares the top level.
            ids.setdefault(el.get("ObjectID"), el)
        if el.get("ObjectUID"):
            uids[el.get("ObjectUID")] = el

    def deref(el):
        if el is None:
            return None
        if el.get("ObjectRef"):
            return ids.get(el.get("ObjectRef"))
        if el.get("ObjectURef"):
            return uids.get(el.get("ObjectURef"))
        return el

    here = os.path.dirname(os.path.abspath(path))
    found = {}

    def located(media):
        """The media file on this machine.  A project names its files as
        the machine it was saved on saw them ("/Volumes/..." from a Mac),
        and also relative to itself: a file that has travelled with the
        project is found that way, or by name beside it.  The path as
        recorded when it is nowhere."""
        said = (media.findtext("ActualMediaFilePath")
                or media.findtext("FilePath") or None)
        key = (said, media.findtext("RelativePath"))
        if key not in found:
            tries = [said]
            if key[1]:
                tries.append(os.path.normpath(os.path.join(
                    here, key[1].replace("\\", os.sep).replace("/", os.sep))))
            if said:
                tries.append(os.path.join(
                    here, said.replace("\\", "/").rsplit("/", 1)[-1]))
            found[key] = next((t for t in tries if t and os.path.isfile(t)),
                              said)
        return found[key]

    def source_of(clip_el):
        """(path, nested sequence name) of a clip's source."""
        src = deref(clip_el.find("Clip/Source"))
        if src is None:
            return None, None
        media = deref(src.find(".//Media"))
        if media is not None:
            return located(media), None
        seq = deref(src.find(".//Sequence"))
        if seq is not None:
            return None, seq.findtext("Name") or "sequence"
        return None, None

    def level_of(item, clip_el):
        """(gain in dB where the clip starts, its level keyframes as
        [(source ticks, dB)]) of an audio clip."""
        gain = 0.0
        try:
            gain = _db(float(clip_el.findtext("Gain") or 1.0))
        except ValueError:
            pass
        flat, keys = 0.0, []
        chain = deref(item.find("ClipTrackItem/ComponentOwner/Components"))
        comps = chain.findall("ComponentChain/Components/Component") \
            if chain is not None else []
        for ref in comps:
            comp = deref(ref)
            if comp is None or not (comp.findtext("FilterMatchName")
                                    or "").startswith("Internal Volume"):
                continue
            for pref in comp.findall("AudioComponent/Component/Params/Param"):
                param = deref(pref)
                if param is None or param.findtext("Name") != "Level":
                    continue
                # "ticks,value,..." per keyframe, in the source's time.
                for k in (param.findtext("Keyframes") or "").split(";"):
                    f = k.split(",")
                    try:
                        keys.append((int(f[0]), max(
                            SILENT_DB, _db(float(f[1])) + LEVEL_TOP_DB + gain)))
                    except (IndexError, ValueError):
                        pass
                if not keys:
                    try:
                        flat = _db(float(param.findtext("CurrentValue"))) \
                            + LEVEL_TOP_DB
                    except (TypeError, ValueError):
                        pass
        keys.sort()
        return max(SILENT_DB, flat + gain), keys

    def fade_of(item, which, edge):
        """(ticks before, ticks after) *edge* that the clip's Head or Tail
        transition covers, or None."""
        tr = deref(item.find("ClipTrackItem/{}Transition".format(which)))
        ti = tr.find("TransitionTrackItem/TrackItem") if tr is not None else None
        if ti is None:
            return None
        a, b = _int(ti, "Start"), _int(ti, "End")
        if b <= a:
            return None
        return (max(0, edge - a), max(0, b - edge))

    def track_muted(track_el):
        chain = deref(track_el.find("AudioTrack/ComponentOwner/Components"))
        comps = chain.findall("ComponentChain/Components/Component") \
            if chain is not None else []
        for ref in comps:
            comp = deref(ref)
            if comp is None or comp.tag != "AudioFader":
                continue
            for pref in comp.findall("AudioComponent/Component/Params/Param"):
                param = deref(pref)
                if param is not None and param.findtext("Name") == "Mute":
                    return (param.findtext("CurrentValue") or "") == "true"
        return False

    def read_track(track_el, kind, n):
        track = Track("{}{}".format("A" if kind == "audio" else "V", n), kind)
        if kind == "audio":
            track.muted = track_muted(track_el)
        items = track_el.find("ClipTrack/ClipItems/TrackItems")
        for ref in (items if items is not None else []):
            item = deref(ref)
            if item is None:
                continue
            ti = item.find("ClipTrackItem/TrackItem")
            sub = deref(item.find("ClipTrackItem/SubClip"))
            clip_el = deref(sub.find("Clip")) if sub is not None else None
            if ti is None or clip_el is None:
                continue
            start, end = _int(ti, "Start"), _int(ti, "End")
            if end <= start:
                continue
            src_in = _int(clip_el, "Clip/InPoint")
            src_out = _int(clip_el, "Clip/OutPoint", src_in + end - start)
            path, nested = source_of(clip_el)
            channel = None
            if kind == "audio":
                channel = [_int(deref(sec), "ChannelIndex") for sec in
                           clip_el.findall(
                               "SecondaryContents/SecondaryContentItem")] or [0]
            clip = Clip(
                sub.findtext("Name") or os.path.basename(path or "") or "clip",
                start, end, src_in, src_out, path, channel, nested)
            clip.muted = item.findtext("ClipTrackItem/IsMuted") == "true"
            if kind == "audio":
                clip.gain_db, clip.levels = level_of(item, clip_el)
                if clip.levels:
                    clip.gain_db = clip.level_at(src_in)
                clip.head = fade_of(item, "Head", start)
                clip.tail = fade_of(item, "Tail", end)
            track.clips.append(clip)
        track.clips.sort(key=lambda c: c.start)
        trans = track_el.find("ClipTrack/TransitionItems/TrackItems")
        track.transitions = len(trans) if trans is not None else 0
        return track

    project = Project(path)
    head = root.find("Project[@ObjectID]")
    project.version = head.get("Version") if head is not None else None
    for seq_el in root.findall("Sequence"):
        seq = Sequence(seq_el.findtext("Name") or "Sequence")
        for tg in seq_el.findall("TrackGroups/TrackGroup"):
            group = deref(tg.find("Second"))
            if group is None or group.tag not in ("AudioTrackGroup",
                                                  "VideoTrackGroup"):
                continue
            kind = "audio" if group.tag == "AudioTrackGroup" else "video"
            if kind == "audio":
                per_sample = _int(group, "TrackGroup/FrameRate")
                if per_sample:
                    seq.sample_rate = int(round(TICKS / float(per_sample)))
            tracks = []
            for n, ref in enumerate(group.findall("TrackGroup/Tracks/Track")):
                track_el = deref(ref)
                if track_el is not None:
                    tracks.append(read_track(track_el, kind, n + 1))
            if kind == "audio":
                seq.audio_tracks = tracks
            else:
                seq.video_tracks = tracks
        project.sequences.append(seq)
    return project


def find_project(folder, depth=3):
    """The Premiere project saved last under *folder* (auto-saves, macOS
    "._" shadows and the template a folder is started from aside), or
    None."""
    best, best_t = None, -1.0
    folder = os.path.abspath(folder)
    base = folder.rstrip(os.sep).count(os.sep)
    for here, dirs, files in os.walk(folder):
        if here.count(os.sep) - base >= depth:
            dirs[:] = []
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and "auto-save" not in d.lower()]
        for name in files:
            if name.lower().endswith(".prproj") and not name.startswith("._") \
                    and "template" not in name.lower():
                p = os.path.join(here, name)
                try:
                    t = os.path.getmtime(p)
                except OSError:
                    continue
                if t > best_t:
                    best, best_t = p, t
    return best


def _tc(ticks):
    s = ticks / float(TICKS)
    return "{:d}:{:02d}:{:06.3f}".format(int(s // 3600), int(s % 3600 // 60),
                                         s % 60)


def lines(project):
    out = ["{}  (project version {})".format(
        os.path.basename(project.path), project.version)]
    main = project.main()
    for seq in project.sequences:
        out.append("{} {}  {} Hz  {}".format(
            "*" if seq is main else " ", seq.name, seq.sample_rate,
            _tc(seq.end)))
        for t in seq.video_tracks + seq.audio_tracks:
            if not t.clips:
                continue
            files = {}
            for c in t.clips:
                key = os.path.basename(c.path) if c.path else "[{}]".format(
                    c.nested or "no media")
                if len(c.channels) == 1 and c.channel:
                    key += " ch{}".format(c.channel + 1)
                elif len(c.channels) > 1:
                    key += " ({} channels)".format(len(c.channels))
                files[key] = files.get(key, 0) + 1
            gained = sum(1 for c in t.clips if abs(c.gain_db) >= 0.05)
            off = sum(1 for c in t.clips if c.muted)
            out.append("    {:<4}{:>5} clips{}{}{}{}  {}".format(
                t.name, len(t.clips),
                "  MUTED" if t.muted else "",
                "  {} switched off".format(off) if off else "",
                "  {} transitions".format(t.transitions) if t.transitions else "",
                "  {} with gain".format(gained) if gained else "",
                ", ".join("{} ({})".format(k, n) for k, n in files.items())))
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python premiere_reader.py project.prproj")
    print("\n".join(lines(read_project(sys.argv[1]))))
