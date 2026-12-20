"""A Premiere sequence as an AAF for Pro Tools.

    project = premiere_reader.read_project(path)
    plan = plan_sequence(project.main(), ep)       # ep: the episode, or None
    engines.build_aaf_from_clips(plan.slots, plan.track_order, name,
                                 plan.sample_rate, out_path, gains=plan.gains,
                                 fades=plan.fades)

Every audio clip of the sequence goes across where it sits, on its track.
With an episode, its pool says what each file is, and three things change:

  * the episode's mix is left out: it is what Pro Tools made;
  * a camera's sound is left out wherever its source's recording plays on
    another track under at least half of it -- the recording is the sound
    to mix;
  * a camera's sound with no recording under it is replaced by the
    recording, at the offset the two keep everywhere else in the sequence
    (once, however many cameras of the source play there).

and a track that plays one token's recordings is named for the token.

A stereo clip of a file whose sound is all on one channel -- a narrator's
read with nothing on the right, or the same on both -- goes across as that
channel, mono (engines.stereo_as_mono).

A clip's level -- its volume effect and its Audio Gain -- goes across as
clip gain, its keyframes with it, the level running straight from one to
the next.  A recording that stands in for camera sound plays at unity:
the camera clip's level was set for the camera.

Fades go across as fades and crossfades as crossfades, each as long as it
is in Premiere and where it is; their shapes do not.  The one fade that
cannot be written is a fade in or out on a clip that butts its neighbour
with a hard cut on the other side -- an AAF join is a cut or a crossfade.

A clip switched off in Premiere is left out, and is nothing to the rules
above: it covers no camera sound and is replaced by nothing.  A muted
track is left out the same way, and the plan says which were muted;
include_muted_tracks sends them -- for a sequence that keeps its
recordings muted under the mix, where the muted tracks are all there is
to send (plan.muted_only says so).

What is not carried: speed changes (the clip plays at normal speed from
its in point) and nested sequences.  plan.notes says which of those the
sequence had.
"""

import os

from premiere_reader import TICKS


class Plan(object):
    def __init__(self, name, sample_rate):
        self.name = name
        self.sample_rate = sample_rate
        # [(source, timeline start, length, source in, track)], samples; a
        # source is a path, or (path, channel) for one channel of a file.
        self.slots = []
        # Each slot's clip gain: dB, or [(samples from its start, dB)]
        # where the level moves.
        self.gains = []
        self.fades = []             # each slot's (fade in, fade out), samples
        self.track_order = []
        self.notes = []             # what was left out or changed, in words
        self.missing = []           # media files that are not on disk
        # Nothing goes across, and muted tracks were left out: including
        # them is what would send something.
        self.muted_only = False

    @property
    def clips(self):
        return len(self.slots)

    def summary(self):
        out = ["{} clip{} on {} track{}: {}".format(
            self.clips, "" if self.clips == 1 else "s",
            len(self.track_order), "" if len(self.track_order) == 1 else "s",
            ", ".join(self.track_order))]
        return out + self.notes


def _key(path):
    return os.path.basename(path or "").lower()


def _pool(ep):
    """What the episode says each file is, by file name:
    {name: (kind, source name)} with kind "audio" | "video" | "mix", and
    {name: path on this machine}."""
    kinds, paths = {}, {}
    if not ep:
        return kinds, paths
    import episode as EP
    for name, src in (ep.get("sources") or {}).items():
        for kind in ("video", "audio"):       # a recording wins a shared name
            for r in src.get(kind) or []:
                kinds[_key(r)] = (kind, name)
                paths[_key(r)] = EP.absp(ep, r)
    mix = (ep.get("links") or {}).get("mix")
    if mix:
        kinds[_key(mix)] = ("mix", None)
        paths[_key(mix)] = EP.absp(ep, mix)
    return kinds, paths


def _samples(ticks, sr):
    return int(round(ticks * sr / float(TICKS)))


def _covered(clip, spans):
    """Whether *spans* [(start, end)] play under at least half of *clip*."""
    got = 0
    for a, b in spans:
        got += max(0, min(b, clip.end) - max(a, clip.start))
    return got >= 0.5 * clip.length


def _median(values):
    values = sorted(values)
    return values[len(values) // 2]


def plan_sequence(seq, ep=None, channels=None, exists=os.path.isfile,
                  one_sided=None, include_muted_tracks=False):
    """What *seq* sends to Pro Tools: a Plan.

    channels : f(path) -> the file's channel count (engines.get_audio_channels
               when left out).  A clip playing one channel of a file with
               several is written as that channel alone.
    one_sided : f(path) -> the channel that is all of a stereo file's
               sound, or None (engines.stereo_as_mono when left out).
    """
    if channels is None or one_sided is None:
        import engines
        channels = channels or engines.get_audio_channels
        one_sided = one_sided or engines.stereo_as_mono
    kinds, pool_paths = _pool(ep)
    labels = {}
    if ep:
        import episode as EP
        for name, src in (ep.get("sources") or {}).items():
            label = EP.label_of(src) or ""
            labels[name] = "VO" if label.startswith("VO: ") else label

    def what(clip):
        return kinds.get(_key(clip.path), (None, None))

    # What plays: not a clip switched off, nor (when asked) a muted track.
    switched_off = sum(1 for t in seq.audio_tracks for c in t.clips
                       if c.muted)
    muted = [t.name for t in seq.audio_tracks if t.muted and t.clips]
    playing = [(t, [c for c in t.clips if not c.muted])
               for t in seq.audio_tracks
               if include_muted_tracks or not t.muted]

    # Where each source's recordings play, and the offset each camera keeps
    # from its recording: a recording clip and a camera clip of one source
    # that start together say how far apart the two files' clocks are.
    rec_spans, rec_at = {}, {}
    for t, clips in playing:
        for c in clips:
            kind, src = what(c)
            if kind == "audio":
                rec_spans.setdefault(src, []).append((c.start, c.end))
                rec_at.setdefault((src, c.start), c)
    offsets = {}                    # camera file -> [recording path, ticks]
    for t, clips in playing:
        for c in clips:
            kind, src = what(c)
            rec = rec_at.get((src, c.start)) if kind == "video" else None
            if rec is not None:
                offsets.setdefault(_key(c.path), {}).setdefault(
                    rec.path, []).append(rec.src_in - c.src_in)
    for cam, by_rec in offsets.items():
        path = max(by_rec, key=lambda p: len(by_rec[p]))
        offsets[cam] = (path, _median(by_rec[path]))

    plan = Plan(seq.name, seq.sample_rate)
    sr = seq.sample_rate
    n = {"mix": 0, "covered": 0, "swapped": 0, "camera": 0, "nested": 0,
         "retimed": 0, "fades": 0, "cutfades": 0, "gain": 0, "keyframed": 0}
    kept = []                       # the clip behind each slot
    missing = {}
    names = {}                      # track -> the labels of what it plays
    wide = {}                       # path -> its channel count
    lone = {}                       # stereo path -> its one live channel
    swapped = set()                 # (recording, start, end) already sent

    def source(path, used):
        """The whole file when the clip plays it whole (mono, or a stereo
        clip of a stereo file); else the one channel it plays."""
        if path not in wide:
            wide[path] = channels(path) or 1
        if wide[path] == 1:
            return path
        if len(used) > 1:
            if path not in lone:
                lone[path] = one_sided(path) if wide[path] == 2 else None
            return path if lone[path] is None else (path, lone[path])
        return (path, used[0] if used else 0)

    # The mix is left out because the recordings it was made from are what
    # Pro Tools wants.  A sequence with nothing else in it, muted and
    # switched off included, is cut FROM that file (a narration master
    # named like a mix): it is the material.
    _kinds = {what(c)[0] for t in seq.audio_tracks for c in t.clips
              if c.path is not None}
    mix_is_all = _kinds == {"mix"}

    for t, clips in playing:
        for c in clips:
            if c.path is None:
                n["nested"] += 1
                continue
            kind, src = what(c)
            if kind == "mix" and mix_is_all:
                kind = "audio"
            elif kind == "mix":
                n["mix"] += 1
                continue
            path, src_in, channel = c.path, c.src_in, c.channels
            gain = c.gain_db if abs(c.gain_db) >= 0.05 else 0.0
            if c.keyframed:
                gain = [(_samples(at, sr), db) for at, db in c.gain_points()]
            if kind == "video":
                if _covered(c, rec_spans.get(src, ())):
                    n["covered"] += 1
                    continue
                if _key(c.path) in offsets:
                    path, off = offsets[_key(c.path)]
                    if (path, c.start, c.end) in swapped:
                        n["covered"] += 1     # another camera's clip did it
                        continue
                    swapped.add((path, c.start, c.end))
                    src_in, channel = max(0, c.src_in + off), [0]
                    gain = 0.0
                    kind = "audio"
                    n["swapped"] += 1
                else:
                    n["camera"] += 1
            if not exists(path):
                # The project may name another machine's drive: the pool
                # knows where the file is here.
                here = pool_paths.get(_key(path))
                if here and exists(here):
                    path = here
                else:
                    missing[path] = missing.get(path, 0) + 1
                    continue
            if c.retimed:
                n["retimed"] += 1
            if isinstance(gain, list):
                n["keyframed"] += 1
            elif gain:
                n["gain"] += 1
            plan.gains.append(gain)
            kept.append(c)
            plan.slots.append((source(path, channel),
                               _samples(c.start, sr), _samples(c.length, sr),
                               _samples(src_in, sr), t.name))
            names.setdefault(t.name, set()).add(
                labels.get(src) if kind == "audio" else None)

    # A track that plays one token's recordings takes the token's name.
    renamed, used = {}, set()
    for t in seq.audio_tracks:
        if t.name not in names:
            continue
        label = next(iter(names[t.name])) if len(names[t.name]) == 1 else None
        name = label or t.name
        k = 2
        while name in used:
            name = "{} ({})".format(label or t.name, k)
            k += 1
        used.add(name)
        renamed[t.name] = name
        plan.track_order.append(name)
    plan.slots = [(s, a, d, i, renamed[tn]) for s, a, d, i, tn in plan.slots]
    plan.missing = sorted(missing)

    # Fades.  A slot's (fade in, fade out) is what engines.join_fades reads:
    # against silence, the fade's length; where two clips butt, a crossfade
    # reaching half the incoming clip's fade in before the cut and half the
    # outgoing clip's fade out after it.
    plan.fades = [(0, 0)] * len(plan.slots)
    by_track = {}
    for i, sl in enumerate(plan.slots):
        by_track.setdefault(sl[4], []).append(i)
    for ids in by_track.values():
        ids.sort(key=lambda i: plan.slots[i][1])
        for k, i in enumerate(ids):
            _s, start, length, _in, _tn = plan.slots[i]
            butts_prev = k > 0 and sum(plan.slots[ids[k - 1]][1:3]) == start
            butts_next = k + 1 < len(ids) and \
                plan.slots[ids[k + 1]][1] == start + length
            fade_in = fade_out = 0
            before, after = (_samples(x, sr) for x in kept[i].head or (0, 0))
            if after and before and butts_prev:
                fade_in = 2 * before            # a crossfade over the cut
            elif after and butts_prev:
                n["cutfades"] += 1
            else:
                fade_in = after
            before, after = (_samples(x, sr) for x in kept[i].tail or (0, 0))
            if before and after and butts_next:
                fade_out = 2 * after
                n["fades"] -= 1                 # the next clip counts it too
            elif before and butts_next:
                n["cutfades"] += 1
            else:
                fade_out = before
            fade_in, fade_out = min(fade_in, length), min(fade_out, length)
            n["fades"] += bool(fade_in) + bool(fade_out)
            plan.fades[i] = (fade_in, fade_out)

    def say(count, one, many):
        if count:
            plan.notes.append((one if count == 1 else many).format(count))
    say(switched_off, "{} clip switched off in Premiere is left out.",
        "{} clips switched off in Premiere are left out.")
    if muted:
        plan.notes.append("Muted in Premiere{}: {}.".format(
            ", sent all the same" if include_muted_tracks else " and left out",
            ", ".join(muted)))
    for path in sorted(p for p in lone if lone[p] is not None):
        plan.notes.append("{} has all its sound on one channel: sent as "
                          "mono.".format(os.path.basename(path)))
    say(n["covered"],
        "{} camera clip left out: its recording plays there.",
        "{} camera clips left out: their recordings play there.")
    say(n["swapped"],
        "{} camera clip replaced by its recording.",
        "{} camera clips replaced by their recordings.")
    say(n["camera"],
        "{} camera clip kept as camera sound: nothing in the sequence "
        "says where its recording lines up.",
        "{} camera clips kept as camera sound: nothing in the sequence "
        "says where their recordings line up.")
    if mix_is_all and plan.clips:
        plan.notes.append("The file the episode has as its mix is all this "
                          "sequence plays: it is sent.")
    say(n["mix"], "The episode's mix is left out ({} clip).",
        "The episode's mix is left out ({} clips).")
    say(n["gain"], "{} clip carries its gain.", "{} clips carry their gain.")
    say(n["keyframed"], "{} clip carries its level keyframes.",
        "{} clips carry their level keyframes.")
    say(n["fades"], "{} fade or crossfade carried.",
        "{} fades and crossfades carried.")
    say(n["cutfades"],
        "{} fade sits against a hard cut and is not carried.",
        "{} fades sit against a hard cut and are not carried.")
    say(n["retimed"],
        "{} clip has a speed change: it plays at normal speed here.",
        "{} clips have a speed change: they play at normal speed here.")
    say(n["nested"], "{} nested sequence left out.",
        "{} nested sequences left out.")
    plan.muted_only = bool(muted) and not include_muted_tracks \
        and not plan.slots
    for path in plan.missing:
        plan.notes.append("Not found, {} clip{} left out: {}".format(
            missing[path], "" if missing[path] == 1 else "s", path))
    return plan
