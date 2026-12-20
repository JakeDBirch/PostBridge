"""Premiere → AAF: reading a .prproj (premiere_reader), deciding what goes
across (premiere_aaf.plan_sequence) and writing it
(engines.build_aaf_from_clips).

The project here is written the way Premiere 2026 writes one: every object
at the top level, pointed at by ObjectRef / ObjectURef, times in ticks.
"""
import gzip
import os
import sys
import time
import wave

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import premiere_aaf
import premiere_reader
from premiere_reader import TICKS

S = 48000
PER_SAMPLE = TICKS // S


def T(secs):
    return int(round(secs * S)) * PER_SAMPLE


class _Project(object):
    """A .prproj in the making."""

    def __init__(self):
        self.n = 100
        self.objs = []
        self.media = {}
        self.transitions = {}
        self.sequences = []

    def _id(self):
        self.n += 1
        return str(self.n)

    def _media(self, path, kind):
        if (path, kind) not in self.media:
            uid, sid = "media-{}".format(len(self.media)), self._id()
            self.objs.append(
                '<Media ObjectUID="{}"><FilePath>{}</FilePath>'
                '<RelativePath>./{}</RelativePath>'
                '<ActualMediaFilePath>{}</ActualMediaFilePath></Media>'.format(
                    uid, path, path.replace("\\", "/").rsplit("/", 1)[-1],
                    path))
            self.objs.append(
                '<{k}MediaSource ObjectID="{i}"><MediaSource>'
                '<Media ObjectURef="{u}"/></MediaSource></{k}MediaSource>'.format(
                    k=kind, i=sid, u=uid))
            self.media[(path, kind)] = sid
        return self.media[(path, kind)]

    def _transition(self, span):
        """One transition object per (start, end): a crossfade's two clips
        point at the same one."""
        if span not in self.transitions:
            tid = self.transitions[span] = self._id()
            self.objs.append(
                '<AudioTransitionTrackItem ObjectID="{}"><TransitionTrackItem>'
                '<TrackItem><Start>{}</Start><End>{}</End></TrackItem>'
                '<MatchName>Constant Power</MatchName></TransitionTrackItem>'
                '</AudioTransitionTrackItem>'.format(tid, T(span[0]), T(span[1])))
        return self.transitions[span]

    def _volume(self, level, keyframes=None):
        """A clip's volume effect, as its component chain."""
        mute, lev, comp, chain = (self._id() for _ in range(4))
        self.objs.append('<AudioComponentParam ObjectID="{}"><Name>Mute</Name>'
                         '</AudioComponentParam>'.format(mute))
        self.objs.append(
            '<AudioComponentParam ObjectID="{}"><StartKeyframe>-9144576,{},0,0'
            '</StartKeyframe><CurrentValue>{}</CurrentValue>{}<Name>Level</Name>'
            '</AudioComponentParam>'.format(
                lev, level, level if keyframes is None else keyframes[-1][1],
                "" if keyframes is None else "<Keyframes>{}</Keyframes>".format(
                    "".join("{},{},0,0;".format(T(at), v)
                            for at, v in keyframes))))
        self.objs.append(
            '<AudioFilterComponent ObjectID="{}"><AudioComponent><Component>'
            '<Params><Param Index="0" ObjectRef="{}"/><Param Index="1" '
            'ObjectRef="{}"/></Params></Component></AudioComponent>'
            '<FilterMatchName>Internal Volume Mono</FilterMatchName>'
            '</AudioFilterComponent>'.format(comp, mute, lev))
        self.objs.append(
            '<AudioComponentChain ObjectID="{}"><ComponentChain><Components>'
            '<Component Index="0" ObjectRef="{}"/></Components>'
            '</ComponentChain></AudioComponentChain>'.format(chain, comp))
        return chain

    def _clip(self, kind, start, end, src_in, path=None, channel=0,
              nested=None, src_len=None, level=None, gain=None,
              keyframes=None, head=None, tail=None, off=False):
        """head / tail: the (start, end) on the timeline, in seconds, of
        the fade or crossfade at that end of the clip."""
        if nested:
            src = self._id()
            self.objs.append(
                '<AudioSequenceSource ObjectID="{}"><SequenceSource>'
                '<Sequence ObjectURef="{}"/></SequenceSource>'
                '</AudioSequenceSource>'.format(src, nested))
        else:
            src = self._media(path, kind)
        sec, clip, sub, item = (self._id() for _ in range(4))
        length = (end - start) if src_len is None else src_len
        chans = channel if isinstance(channel, (list, tuple)) else [channel]
        secs = []
        if kind == "Audio":
            for ch in chans:
                secs.append(sec if not secs else self._id())
                self.objs.append(
                    '<SecondaryContent ObjectID="{}"><Content ObjectRef="{}"/>'
                    '<ChannelIndex>{}</ChannelIndex></SecondaryContent>'.format(
                        secs[-1], src, ch))
        self.objs.append(
            '<{k}Clip ObjectID="{i}"><Clip><Source ObjectRef="{s}"/>'
            '<InPoint>{a}</InPoint><OutPoint>{b}</OutPoint></Clip>{sec}{g}'
            '</{k}Clip>'.format(
                k=kind, i=clip, s=src, a=T(src_in), b=T(src_in + length),
                g="" if gain is None else "<Gain>{}</Gain>".format(gain),
                sec="<SecondaryContents>{}</SecondaryContents>".format("".join(
                    '<SecondaryContentItem Index="{}" ObjectRef="{}"/>'.format(
                        i, s) for i, s in enumerate(secs)))
                if kind == "Audio" else ""))
        self.objs.append(
            '<SubClip ObjectID="{}"><Clip ObjectRef="{}"/><Name>{}</Name>'
            '</SubClip>'.format(sub, clip, os.path.basename(path or "nest")))
        self.objs.append(
            '<{k}ClipTrackItem ObjectID="{i}"><ClipTrackItem>{vol}<TrackItem>{st}'
            '<End>{e}</End></TrackItem><SubClip ObjectRef="{s}"/>'
            '</ClipTrackItem></{k}ClipTrackItem>'.format(
                k=kind, i=item, s=sub, e=T(end),
                vol=("" if level is None else
                     '<ComponentOwner><Components ObjectRef="{}"/>'
                     '</ComponentOwner>'.format(self._volume(level, keyframes)))
                + "".join('<{}Transition ObjectRef="{}"/>'.format(
                    w, self._transition(span))
                    for w, span in (("Head", head), ("Tail", tail)) if span)
                + ("<IsMuted>true</IsMuted>" if off else ""),
                # Premiere leaves Start out of a clip at the very start.
                st="<Start>{}</Start>".format(T(start)) if start else ""))
        return item

    def _fader(self, muted):
        """A track's fader, as its component chain."""
        vol, mute, fader, chain = (self._id() for _ in range(4))
        self.objs.append('<AudioComponentParam ObjectID="{}"><Name>Volume</Name>'
                         '</AudioComponentParam>'.format(vol))
        self.objs.append(
            '<AudioComponentParam ObjectID="{}">{}<Name>Mute</Name>'
            '</AudioComponentParam>'.format(
                mute, "<CurrentValue>true</CurrentValue>" if muted else ""))
        self.objs.append(
            '<AudioFader ObjectID="{}"><AudioComponent><Component><Params>'
            '<Param Index="0" ObjectRef="{}"/><Param Index="1" ObjectRef="{}"/>'
            '</Params></Component></AudioComponent></AudioFader>'.format(
                fader, vol, mute))
        self.objs.append(
            '<AudioComponentChain ObjectID="{}"><ComponentChain><Components>'
            '<Component Index="0" ObjectRef="{}"/></Components>'
            '</ComponentChain></AudioComponentChain>'.format(chain, fader))
        return ('<AudioTrack><ComponentOwner><Components ObjectRef="{}"/>'
                '</ComponentOwner></AudioTrack>'.format(chain))

    def sequence(self, name, audio=(), video=(), fades=0, muted=()):
        """audio / video: one list of clip dicts per track.  muted: the
        audio tracks (from 0) whose M button is down."""
        uid = "seq-{}".format(len(self.sequences))
        groups = []
        for kind, tracks in (("Video", video), ("Audio", audio)):
            refs = []
            for clips in tracks:
                tuid = "track-{}".format(self._id())
                items = [self._clip(kind, **c) for c in clips]
                trans = ['<TrackItem Index="{}" ObjectRef="0"/>'.format(i)
                         for i in range(fades if kind == "Audio" else 0)]
                fades = 0
                self.objs.append(
                    '<{k}ClipTrack ObjectUID="{u}"><ClipTrack><ClipItems>'
                    '<TrackItems>{items}</TrackItems></ClipItems>'
                    '<TransitionItems>{t}</TransitionItems></ClipTrack>{f}'
                    '</{k}ClipTrack>'.format(
                        k=kind, u=tuid,
                        f=self._fader(len(refs) in muted)
                        if kind == "Audio" else "",
                        items="".join('<TrackItem Index="{}" ObjectRef="{}"/>'
                                      .format(i, r) for i, r in enumerate(items)),
                        t="<TrackItems>{}</TrackItems>".format("".join(trans))
                        if trans else ""))
                refs.append(tuid)
            gid = self._id()
            self.objs.append(
                '<{k}TrackGroup ObjectID="{g}"><TrackGroup><Tracks>{t}</Tracks>'
                '<FrameRate>{r}</FrameRate></TrackGroup></{k}TrackGroup>'.format(
                    k=kind, g=gid, r=PER_SAMPLE,
                    t="".join('<Track Index="{}" ObjectURef="{}"/>'.format(i, u)
                              for i, u in enumerate(refs))))
            groups.append(gid)
        self.sequences.append(
            '<Sequence ObjectUID="{}"><TrackGroups>{}</TrackGroups>'
            '<Name>{}</Name></Sequence>'.format(
                uid, "".join('<TrackGroup Index="{}"><First>x</First>'
                             '<Second ObjectRef="{}"/></TrackGroup>'.format(i, g)
                             for i, g in enumerate(groups)), name))
        return uid

    def save(self, path):
        xml = ('<?xml version="1.0" encoding="UTF-8" ?>\n'
               '<PremiereData Version="3"><Project ObjectRef="1"/>'
               '<Project ObjectID="1" Version="45"/>{}{}</PremiereData>'.format(
                   "".join(self.sequences), "".join(self.objs)))
        with gzip.open(path, "wb") as f:
            f.write(xml.encode("utf-8"))
        return str(path)


def _wav(path, seconds=30, channels=1):
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with wave.open(str(path), "w") as w:
        w.setnchannels(channels); w.setsampwidth(2); w.setframerate(S)
        w.writeframes(b"\x00\x00" * channels * S * seconds)
    return str(path)


def _episode(tmp_path):
    """An episode with one guest (a recording and two cameras) and a mix."""
    root = tmp_path / "ep"
    mic = _wav(root / "audio" / "01MIC1.WAV")
    mix = _wav(root / "audio" / "mix.wav", channels=2)
    cam1 = str(root / "video" / "CAM 1.mp4")
    cam2 = str(root / "video" / "CAM 2.mp4")
    ep = {"root": str(root),
          "sources": {"01MIC1": {"token": "ADAM", "audio": ["audio/01MIC1.WAV"],
                                 "video": ["video/CAM 1.mp4", "video/CAM 2.mp4"],
                                 "session": None}},
          "links": {"mix": "audio/mix.wav"}}
    return ep, mic, mix, cam1, cam2


OFF = 2.5          # the recording runs this far ahead of the cameras


def _cut(tmp_path, bare=()):
    """The episode's sequence: three pulls, the recording on A1 with each
    camera's sound under it, and the mix.  *bare*: pulls (by number) whose
    recording clip is missing, so only camera sound plays there."""
    ep, mic, mix, cam1, cam2 = _episode(tmp_path)
    pulls = [(0.0, 4.0, 10.0), (5.0, 8.0, 14.0), (9.0, 12.0, 20.0)]
    p = _Project()
    p.sequence("TEMPLATE")
    a1 = [dict(start=a, end=b, src_in=i + OFF, path=mic)
          for n, (a, b, i) in enumerate(pulls) if n not in bare]
    cams = [[dict(start=a, end=b, src_in=i, path=cam) for a, b, i in pulls]
            for cam in (cam1, cam2)]
    p.sequence("EP 1", audio=[a1] + cams + [
        [dict(start=0, end=12, src_in=0, path=mix, channel=0)],
        [dict(start=0, end=12, src_in=0, path=mix, channel=1)]],
        video=[[dict(start=a, end=b, src_in=i, path=cam1) for a, b, i in pulls]])
    return ep, mic, premiere_reader.read_project(
        p.save(tmp_path / "ep.prproj"))


def test_a_project_reads_as_sequences_tracks_and_clips(tmp_path):
    _ep, mic, project = _cut(tmp_path)
    assert [s.name for s in project.sequences] == ["TEMPLATE", "EP 1"]
    seq = project.main()
    assert seq.name == "EP 1" and seq.sample_rate == S
    assert [t.name for t in seq.audio_tracks] == ["A1", "A2", "A3", "A4", "A5"]
    assert [len(t.clips) for t in seq.audio_tracks] == [3, 3, 3, 1, 1]
    assert [t.name for t in seq.video_tracks] == ["V1"]
    first, second = seq.audio_tracks[0].clips[:2]
    assert (first.start, first.end, first.src_in) == (0, T(4), T(12.5))
    assert (second.start, second.end, second.src_in) == (T(5), T(8), T(16.5))
    assert first.path == mic and first.channel == 0 and not first.retimed
    assert seq.audio_tracks[4].clips[0].channel == 1
    assert project.version == "45"


def test_a_file_that_is_no_project_says_so(tmp_path):
    bad = tmp_path / "x.prproj"
    bad.write_bytes(b"not a project")
    with pytest.raises(premiere_reader.PrprojError):
        premiere_reader.read_project(str(bad))


def test_the_newest_project_is_found_and_auto_saves_are_not(tmp_path):
    p = _Project()
    os.makedirs(str(tmp_path / "01_PROJECT FILES"))
    old = p.save(tmp_path / "01_PROJECT FILES" / "a.prproj")
    new = p.save(tmp_path / "01_PROJECT FILES" / "b.prproj")
    os.makedirs(str(tmp_path / "01_PROJECT FILES" / "Adobe Premiere Pro Auto-Save"))
    auto = p.save(tmp_path / "01_PROJECT FILES" / "Adobe Premiere Pro Auto-Save"
                  / "b-1.prproj")
    blank = p.save(tmp_path / "01_PROJECT FILES"
                   / "YYMMDD_PROJECT_TEMPLATE_2026.prproj")
    now = time.time()
    os.utime(blank, (now, now))
    os.utime(old, (now - 100, now - 100))
    os.utime(new, (now - 50, now - 50))
    os.utime(auto, (now, now))
    assert premiere_reader.find_project(str(tmp_path)) == new


def test_with_no_episode_every_clip_goes_across_as_it_is(tmp_path):
    _ep, _mic, project = _cut(tmp_path)
    plan = premiere_aaf.plan_sequence(project.main(), None,
                                      channels=lambda p: 2 if "mix" in p else 1,
                                      exists=lambda p: True)
    assert plan.track_order == ["A1", "A2", "A3", "A4", "A5"]
    assert plan.clips == 11 and not plan.notes
    # One channel of a stereo file is that channel alone; a mono file is itself.
    assert [s[0][1] for s in plan.slots if s[4] in ("A4", "A5")] == [0, 1]
    assert all(isinstance(s[0], str) for s in plan.slots if s[4] == "A1")


def test_the_pool_leaves_out_covered_camera_sound_and_the_mix(tmp_path):
    ep, mic, project = _cut(tmp_path)
    plan = premiere_aaf.plan_sequence(project.main(), ep)
    # The recording alone, on a track named for its token.
    assert plan.track_order == ["ADAM"]
    assert [(s[0], s[1], s[2], s[3]) for s in plan.slots] == [
        (mic, 0, 4 * S, int(12.5 * S)),
        (mic, 5 * S, 3 * S, int(16.5 * S)),
        (mic, 9 * S, 3 * S, int(22.5 * S))]
    assert plan.notes == [
        "6 camera clips left out: their recordings play there.",
        "The episode's mix is left out (2 clips)."]


def test_camera_sound_with_no_recording_under_it_becomes_the_recording(tmp_path):
    ep, mic, project = _cut(tmp_path, bare=(1,))
    plan = premiere_aaf.plan_sequence(project.main(), ep)
    # Once, on the first camera's track, at the offset the other pulls keep.
    assert plan.track_order == ["ADAM", "ADAM (2)"]
    swapped = [s for s in plan.slots if s[4] == "ADAM (2)"]
    assert swapped == [(mic, 5 * S, 3 * S, int(16.5 * S), "ADAM (2)")]
    assert "1 camera clip replaced by its recording." in plan.notes
    assert "5 camera clips left out: their recordings play there." in plan.notes


def test_a_sequence_cut_from_the_mix_alone_sends_it(tmp_path):
    """A narration master named like a mix ("... MASTER VO.wav") was taken
    for the episode's mix, and a sequence cut from nothing else sent
    nothing."""
    ep, _mic, mix, _cam1, _cam2 = _episode(tmp_path)
    p = _Project()
    p.sequence("VO", audio=[[dict(start=0, end=4, src_in=10, path=mix),
                             dict(start=5, end=8, src_in=20, path=mix)]])
    seq = premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()
    plan = premiere_aaf.plan_sequence(seq, ep)
    assert plan.clips == 2 and plan.track_order == ["A1"]
    assert plan.notes[-1] == ("The file the episode has as its mix is all "
                              "this sequence plays: it is sent.")
    assert not any("left out" in n for n in plan.notes)


def test_a_narration_named_master_is_not_the_mix():
    import episode as EP
    assert EP.classify_path("03_AUDIO/RAW/Polar Bear Hunter MASTER VO.wav") == (None, "")
    assert EP.classify_path("03_AUDIO/RAW/Narration_master.wav") == (None, "")
    assert EP.classify_path("03_AUDIO/RAW/Ep_MASTER.wav")[0] == "mix"
    assert EP.classify_path("03_AUDIO/RAW/Volcano bounce.wav")[0] == "mix"
    assert EP.classify_path("03_AUDIO/04_MIXED AUDIO/Ep VO.wav")[0] == "mix"


def test_a_camera_nothing_lines_up_stays_camera_sound(tmp_path):
    ep, _mic, _mix, cam1, _cam2 = _episode(tmp_path)
    p = _Project()
    p.sequence("EP", audio=[[dict(start=0, end=4, src_in=10, path=cam1)]])
    seq = premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()
    plan = premiere_aaf.plan_sequence(seq, ep, channels=lambda p: 2,
                                      exists=lambda p: True)
    assert plan.slots == [((cam1, 0), 0, 4 * S, 10 * S, "A1")]
    assert plan.notes[0].startswith("1 camera clip kept as camera sound")


def test_a_stereo_clip_of_a_stereo_file_goes_across_whole(tmp_path):
    """A narrator's stereo WAV on a stereo track is one clip playing both
    channels: it must not come out as its left channel alone."""
    p = _Project()
    vo = str(tmp_path / "Master VO .wav")
    p.sequence("VO", audio=[[dict(start=0, end=4, src_in=2, path=vo,
                                  channel=[0, 1])]])
    seq = premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()
    assert seq.audio_tracks[0].clips[0].channels == [0, 1]
    plan = premiere_aaf.plan_sequence(seq, None, channels=lambda p: 2,
                                      exists=lambda p: True,
                                      one_sided=lambda p: None)
    assert plan.slots == [(vo, 0, 4 * S, 2 * S, "A1")]
    # ...unless one channel is all of it: a voice on the left alone.
    plan = premiere_aaf.plan_sequence(seq, None, channels=lambda p: 2,
                                      exists=lambda p: True,
                                      one_sided=lambda p: 0)
    assert plan.slots == [((vo, 0), 0, 4 * S, 2 * S, "A1")]
    assert plan.notes == ["Master VO .wav has all its sound on one channel: "
                          "sent as mono."]


def _tone(path, left, right, seconds=1):
    import math
    import struct
    with wave.open(str(path), "w") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(S)
        w.writeframes(b"".join(
            struct.pack("<hh", int(left(i)), int(right(i)))
            for i in range(S * seconds)))
    return str(path)


def test_a_file_with_its_sound_on_one_channel_is_known(tmp_path):
    import math
    import engines
    if not engines.check_ffmpeg():
        pytest.skip("ffmpeg not available")
    a = lambda i: 12000 * math.sin(i * 0.05)
    b = lambda i: 9000 * math.sin(i * 0.013)
    none = lambda i: 0
    assert engines.stereo_as_mono(_tone(tmp_path / "l.wav", a, none)) == 0
    assert engines.stereo_as_mono(_tone(tmp_path / "r.wav", none, a)) == 1
    assert engines.stereo_as_mono(_tone(tmp_path / "same.wav", a, a)) == 0
    assert engines.stereo_as_mono(_tone(tmp_path / "wide.wav", a, b)) is None
    assert engines.stereo_as_mono(_tone(tmp_path / "quiet.wav", none, none)) is None


def test_what_cannot_be_carried_is_said(tmp_path):
    ep, mic, _mix, _c1, _c2 = _episode(tmp_path)
    p = _Project()
    nest = p.sequence("NEST")
    p.sequence("EP", audio=[[
        dict(start=0, end=4, src_in=1, path=mic, src_len=8),   # at 200%
        dict(start=5, end=6, src_in=0, nested=nest),
        dict(start=7, end=8, src_in=0, path=str(tmp_path / "gone.wav"))]])
    seq = premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()
    assert seq.audio_tracks[0].clips[0].retimed
    plan = premiere_aaf.plan_sequence(seq, ep)
    assert plan.slots == [(mic, 0, 4 * S, 1 * S, "ADAM")]
    assert plan.notes[:2] == [
        "1 clip has a speed change: it plays at normal speed here.",
        "1 nested sequence left out."]
    assert plan.notes[2].startswith("Not found, 1 clip left out: ")
    assert plan.missing == [str(tmp_path / "gone.wav")]


def test_a_project_from_another_machine_uses_the_episodes_files(tmp_path):
    ep, mic, _mix, _c1, _c2 = _episode(tmp_path)
    p = _Project()
    p.sequence("EP", audio=[[dict(start=0, end=4, src_in=1,
                                  path="/Volumes/Jordan/GF/audio/01MIC1.WAV")]])
    seq = premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()
    plan = premiere_aaf.plan_sequence(seq, ep)
    assert plan.slots == [(os.path.normpath(mic), 0, 4 * S, 1 * S, "ADAM")] \
        or plan.slots == [(mic, 0, 4 * S, 1 * S, "ADAM")]
    assert not plan.missing


def test_media_that_travelled_with_the_project_is_found_beside_it(tmp_path):
    """A project saved on a Mac names "/Volumes/..."; the WAV sits in the
    project's folder, as the project's own relative path says."""
    vo = _wav(tmp_path / "proj" / "Master VO .wav", channels=2)
    p = _Project()
    p.sequence("VO", audio=[[dict(
        start=0, end=4, src_in=2, channel=[0, 1],
        path="/Volumes/BG Shared/Inuit 4/Master VO .wav")]])
    seq = premiere_reader.read_project(
        p.save(tmp_path / "proj" / "x.prproj")).main()
    assert os.path.samefile(seq.audio_tracks[0].clips[0].path, vo)
    plan = premiere_aaf.plan_sequence(seq, None)
    assert plan.clips == 1 and not plan.missing


def test_the_aaf_holds_the_clips_where_the_sequence_has_them(tmp_path):
    pytest.importorskip("aaf2")
    import engines
    import pt_check
    if not engines.check_ffmpeg():
        pytest.skip("ffmpeg not available")
    ep, _mic, project = _cut(tmp_path, bare=(1,))
    # The mix too this time: one channel of a stereo file.
    ep["links"] = {}
    plan = premiere_aaf.plan_sequence(project.main(), ep)
    assert plan.track_order == ["ADAM", "ADAM (2)", "A4", "A5"]
    out = str(tmp_path / "out" / "cut.aaf")
    os.makedirs(os.path.dirname(out))
    said = []
    engines.build_aaf_from_clips(plan.slots, plan.track_order, plan.name,
                                 plan.sample_rate, out, progress_cb=said.append)
    got = sorted((c.track, c.source, round(c.pos, 4), round(c.length, 4),
                  round(c.src_start, 4)) for c in pt_check.read_aaf_clips(out))
    assert got == sorted([
        ("ADAM", "01MIC1.WAV", 0.0, 4.0, 12.5),
        ("ADAM", "01MIC1.WAV", 9.0, 3.0, 22.5),
        ("ADAM (2)", "01MIC1.WAV", 5.0, 3.0, 16.5),
        ("A4", "mix.wav", 0.0, 12.0, 0.0),
        ("A5", "mix.wav", 0.0, 12.0, 0.0)])
    # The recording once, each channel of the mix as a mono file of its own.
    made = [f for f in os.listdir(str(tmp_path / "out" / "cut Audio Files"))
            if not f.startswith("_")]
    assert len(made) == 3
    for name in made:
        with wave.open(str(tmp_path / "out" / "cut Audio Files" / name)) as w:
            assert w.getnchannels() == 1 and w.getframerate() == S


UNITY = 10 ** (-15 / 20.0)        # a volume effect's Level at 0 dB


def _gained(tmp_path):
    """Four clips of one recording: at unity, turned down 6 dB on its volume
    effect, given 3 dB of Audio Gain on top of that, and keyframed -- down
    12 dB until half a second in, up to unity by a second and a half."""
    mic = _wav(tmp_path / "audio" / "01MIC1.WAV")
    p = _Project()
    p.sequence("EP", audio=[[
        dict(start=0, end=2, src_in=1, path=mic, level=UNITY),
        dict(start=3, end=5, src_in=4, path=mic, level=UNITY * 10 ** (-6 / 20.0)),
        dict(start=6, end=8, src_in=7, path=mic, level=UNITY * 10 ** (-6 / 20.0),
             gain=10 ** (3 / 20.0)),
        dict(start=9, end=11, src_in=10, path=mic, level=UNITY,
             keyframes=[(10.5, UNITY * 10 ** (-12 / 20.0)), (11.5, UNITY),
                        (30.0, UNITY)])]])
    return mic, premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()


def test_a_clips_level_and_audio_gain_are_read_in_db(tmp_path):
    _mic, seq = _gained(tmp_path)
    clips = seq.audio_tracks[0].clips
    assert [round(c.gain_db, 2) for c in clips] == [0.0, -6.0, -3.0, -12.0]
    assert [c.keyframed for c in clips] == [False, False, False, True]
    # Keyframes are in the source's time: held before the first, a straight
    # line to the next, and only those the clip plays through.
    assert [(at / float(TICKS), round(db, 2)) for at, db in
            clips[3].gain_points()] == [(0.0, -12.0), (0.5, -12.0), (1.5, 0.0),
                                        (2.0, 0.0)]
    assert round(clips[3].level_at(T(11.0)), 2) == -6.0
    assert clips[0].gain_points() == []
    # A clip Premiere never gave a volume effect is at unity.
    os.makedirs(str(tmp_path / "plain"))
    _ep, _m, project = _cut(tmp_path / "plain")
    assert {c.gain_db for c in project.main().audio_clips()} == {0.0}


def test_a_clips_gain_goes_across_and_a_swapped_in_recording_plays_at_unity(tmp_path):
    _mic, seq = _gained(tmp_path)
    plan = premiere_aaf.plan_sequence(seq, None)
    assert [round(g, 2) for g in plan.gains[:3]] == [0.0, -6.0, -3.0]
    assert [(at, round(db, 2)) for at, db in plan.gains[3]] == [
        (0, -12.0), (S // 2, -12.0), (S + S // 2, 0.0), (2 * S, 0.0)]
    assert plan.notes == ["2 clips carry their gain.",
                          "1 clip carries its level keyframes."]
    # The camera's level was set for the camera, not for the recording.
    ep, mic, _mix, cam1, _c2 = _episode(tmp_path / "swap")
    p = _Project()
    p.sequence("EP", audio=[
        [dict(start=0, end=2, src_in=3.5, path=mic)],
        [dict(start=0, end=2, src_in=1, path=cam1, level=UNITY / 2),
         dict(start=5, end=7, src_in=6, path=cam1, level=UNITY / 2)]])
    seq = premiere_reader.read_project(p.save(tmp_path / "swap.prproj")).main()
    plan = premiere_aaf.plan_sequence(seq, ep)
    assert [(s[1], s[3]) for s in plan.slots] == [(0, int(3.5 * S)),
                                                  (5 * S, int(8.5 * S))]
    assert plan.gains == [0.0, 0.0]


def test_the_aaf_carries_clip_gain_the_way_premieres_own_does(tmp_path):
    import math
    aaf2 = pytest.importorskip("aaf2")
    import engines
    import pt_check
    if not engines.check_ffmpeg():
        pytest.skip("ffmpeg not available")
    _mic, seq = _gained(tmp_path)
    plan = premiere_aaf.plan_sequence(seq, None)
    out = str(tmp_path / "gain.aaf")
    # Handed over out of order: each gain must stay with its clip.
    back = list(reversed(range(plan.clips)))
    engines.build_aaf_from_clips([plan.slots[i] for i in back],
                                 plan.track_order, plan.name, S, out,
                                 gains=[plan.gains[i] for i in back])
    got = []
    with aaf2.open(out, "r") as f:
        slot = next(sl for sl in next(f.content.toplevel()).slots
                    if sl.name == "A1")
        pos = 0
        for c in slot.segment.components:
            kind = type(c).__name__
            if kind == "OperationGroup":
                assert c.operation.name == "Mono Audio Gain"
                assert str(c.operation.auid) == engines._AAF_MONO_GAIN
                (param,) = list(c.parameters)
                assert param.name == "Amplitude multiplier"
                (inner,) = list(c.segments)
                assert inner.length == c.length
                if type(param).__name__ == "VaryingValue":
                    assert param.interpolation.name == "LinearInterp"
                    got.append((pos // S, inner.start // S, [
                        (float(k.time), round(20 * math.log10(float(k.value)), 2))
                        for k in param.pointlist]))
                    continue
                got.append((pos // S, inner.start // S,
                            round(20 * math.log10(float(param.value)), 2)))
            elif kind == "SourceClip":
                got.append((pos // S, c.start // S, 0.0))
            pos += c.length
    # Unity is a bare clip; the rest sit in the gain effect at their level.
    # A level that moves is the same effect with its points along the clip.
    assert got == [(0, 1, 0.0), (3, 4, -6.0), (6, 7, -3.0),
                   (9, 10, [(0.0, -12.0), (0.25, -12.0), (0.75, 0.0), (1.0, 0.0)])]
    # ...and the check that reads an AAF back sees all four where they are.
    assert sorted((round(c.pos, 3), round(c.length, 3), round(c.src_start, 3))
                  for c in pt_check.read_aaf_clips(out)) == [
        (0.0, 2.0, 1.0), (3.0, 2.0, 4.0), (6.0, 2.0, 7.0), (9.0, 2.0, 10.0)]


def _faded(tmp_path):
    """One recording, cut five ways on a track:
      0-2    fades in over 0.5 s, and crossfades into the next: the
             crossfade runs from 0.3 s before the cut to 0.2 s after it;
      2-4    fades out over 1 s into silence;
      6-8    fades out over 0.5 s -- against a hard cut to
      8-10   which fades out over 0.25 s at the end of the track."""
    mic = _wav(tmp_path / "audio" / "01MIC1.WAV")
    p = _Project()
    p.sequence("EP", audio=[[
        dict(start=0, end=2, src_in=1, path=mic, head=(0, 0.5), tail=(1.7, 2.2)),
        dict(start=2, end=4, src_in=10, path=mic, head=(1.7, 2.2), tail=(3, 4)),
        dict(start=6, end=8, src_in=15, path=mic, tail=(7.5, 8)),
        dict(start=8, end=10, src_in=20, path=mic, tail=(9.75, 10))]])
    return mic, premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()


def test_a_clips_fades_are_read_as_how_far_they_reach_past_its_edges(tmp_path):
    _mic, seq = _faded(tmp_path)
    a, b, c, d = seq.audio_tracks[0].clips
    secs = lambda pair: pair and tuple(round(x / float(TICKS), 3) for x in pair)
    assert (secs(a.head), secs(a.tail)) == ((0.0, 0.5), (0.3, 0.2))
    assert (secs(b.head), secs(b.tail)) == ((0.3, 0.2), (1.0, 0.0))
    assert (secs(c.head), secs(c.tail)) == (None, (0.5, 0.0))
    assert (secs(d.head), secs(d.tail)) == (None, (0.25, 0.0))


def test_fades_go_across_as_fades_and_crossfades(tmp_path):
    _mic, seq = _faded(tmp_path)
    plan = premiere_aaf.plan_sequence(seq, None)
    k = S // 1000
    # As engines.join_fades reads them: a crossfade is half the incoming
    # fade in before the cut and half the outgoing fade out after it.
    assert [(a // k, b // k) for a, b in plan.fades] == [
        (500, 400), (600, 1000), (0, 0), (0, 250)]
    assert plan.notes == ["4 fades and crossfades carried.",
                          "1 fade sits against a hard cut and is not carried."]


def test_the_aaf_has_each_fade_where_premiere_has_it(tmp_path):
    aaf2 = pytest.importorskip("aaf2")
    import engines
    import pt_check
    if not engines.check_ffmpeg():
        pytest.skip("ffmpeg not available")
    _mic, seq = _faded(tmp_path)
    plan = premiere_aaf.plan_sequence(seq, None)
    out = str(tmp_path / "fades.aaf")
    engines.build_aaf_from_clips(plan.slots, plan.track_order, plan.name, S,
                                 out, gains=plan.gains, fades=plan.fades)
    trans, pos = [], 0
    with aaf2.open(out, "r") as f:
        slot = next(sl for sl in next(f.content.toplevel()).slots
                    if sl.name == "A1")
        for c in slot.segment.components:
            if type(c).__name__ == "Transition":
                # It lies over the end of what came before it, and what
                # follows starts where it starts.
                trans.append((round((pos - c.length) / float(S), 3),
                              round(pos / float(S), 3),
                              round(c.cutpoint / float(S), 3)))
                pos -= c.length
                continue
            pos += c.length
    # (from, to, the cut inside it) on the timeline: the fade in, the
    # crossfade over the cut at 2, the fade out to 4, and the last one.
    assert trans == [(0.0, 0.5, 0.0), (1.7, 2.2, 0.3), (3.0, 4.0, 1.0),
                     (9.75, 10.0, 0.25)]
    # No clip has moved: each sits and plays what it did without fades.
    assert sorted((round(c.pos, 3), round(c.length, 3), round(c.src_start, 3))
                  for c in pt_check.read_aaf_clips(out)) == [
        (0.0, 2.0, 1.0), (2.0, 2.0, 10.0), (6.0, 2.0, 15.0), (8.0, 2.0, 20.0)]


def test_a_keyframed_clip_in_a_crossfade_keeps_its_points_on_the_clip(tmp_path):
    """A crossfade plays tape from before the clip's own start, so the gain
    effect is longer than the clip: its points must not slide with it."""
    aaf2 = pytest.importorskip("aaf2")
    import math
    import engines
    if not engines.check_ffmpeg():
        pytest.skip("ffmpeg not available")
    mic = _wav(tmp_path / "audio" / "01MIC1.WAV")
    p = _Project()
    p.sequence("EP", audio=[[
        dict(start=0, end=2, src_in=1, path=mic, tail=(1.5, 2.5)),
        dict(start=2, end=4, src_in=10, path=mic, head=(1.5, 2.5), level=UNITY,
             keyframes=[(10.0, UNITY), (11.0, UNITY * 10 ** (-6 / 20.0))])]])
    seq = premiere_reader.read_project(p.save(tmp_path / "x.prproj")).main()
    plan = premiere_aaf.plan_sequence(seq, None)
    out = str(tmp_path / "x.aaf")
    engines.build_aaf_from_clips(plan.slots, plan.track_order, plan.name, S,
                                 out, gains=plan.gains, fades=plan.fades)
    with aaf2.open(out, "r") as f:
        slot = next(sl for sl in next(f.content.toplevel()).slots
                    if sl.name == "A1")
        og = next(c for c in slot.segment.components
                  if type(c).__name__ == "OperationGroup")
        (inner,) = list(og.segments)
        (param,) = list(og.parameters)
        # Half a second of tape before the clip's in, for the crossfade.
        assert (inner.start, og.length) == (int(9.5 * S), int(2.5 * S))
        assert [(round(float(k.time) * og.length / S, 3),
                 round(20 * math.log10(float(k.value)), 2))
                for k in param.pointlist] == [(0.0, 0.0), (0.5, 0.0),
                                              (1.5, -6.0), (2.5, -6.0)]


def _muted(tmp_path, **kw):
    """The episode's cut as it sits in Premiere: the recording and the
    cameras muted under the mix, and the second pull's recording clip
    switched off."""
    ep, mic, mix, cam1, cam2 = _episode(tmp_path)
    pulls = [(0.0, 4.0, 10.0), (5.0, 8.0, 14.0), (9.0, 12.0, 20.0)]
    p = _Project()
    p.sequence("EP 1", muted=(0, 1), audio=[
        [dict(start=a, end=b, src_in=i + OFF, path=mic, off=(n == 1))
         for n, (a, b, i) in enumerate(pulls)],
        [dict(start=a, end=b, src_in=i, path=cam1, off=(n == 2))
         for n, (a, b, i) in enumerate(pulls)],
        [dict(start=0, end=12, src_in=0, path=mix, channel=[0, 1])]])
    seq = premiere_reader.read_project(p.save(tmp_path / "m.prproj")).main()
    return ep, mic, seq


def test_a_switched_off_clip_and_a_muted_track_are_read(tmp_path):
    _ep, _mic, seq = _muted(tmp_path)
    assert [t.muted for t in seq.audio_tracks] == [True, True, False]
    assert [[c.muted for c in t.clips] for t in seq.audio_tracks] == [
        [False, True, False], [False, False, True], [False]]
    # A project with no faders written out has nothing muted.
    os.makedirs(str(tmp_path / "plain"))
    _e, _m, project = _cut(tmp_path / "plain")
    assert not any(t.muted for t in project.main().audio_tracks)


def test_a_switched_off_clip_is_left_out_and_covers_nothing(tmp_path):
    ep, mic, seq = _muted(tmp_path)
    plan = premiere_aaf.plan_sequence(seq, ep, include_muted_tracks=True)
    # The second pull's recording is off, so its camera sound is not
    # covered: the recording stands in for it, from the camera's track.
    # The third pull's camera clip is off: nothing to say about it.
    assert sorted((s[4], s[1] // S, s[3] / float(S)) for s in plan.slots) == [
        ("ADAM", 0, 12.5), ("ADAM", 9, 22.5), ("ADAM (2)", 5, 16.5)]
    assert plan.notes[:2] == [
        "2 clips switched off in Premiere are left out.",
        "Muted in Premiere, sent all the same: A1, A2."]


def test_muted_tracks_are_left_out_unless_asked_for(tmp_path):
    ep, _mic, seq = _muted(tmp_path)
    # The recordings sit muted under the mix, and the mix is not sent:
    # nothing goes, and the plan says including them is what would.
    plan = premiere_aaf.plan_sequence(seq, ep)
    assert plan.clips == 0 and plan.muted_only
    assert plan.notes[:2] == [
        "2 clips switched off in Premiere are left out.",
        "Muted in Premiere and left out: A1, A2."]
    assert not premiere_aaf.plan_sequence(
        seq, ep, include_muted_tracks=True).muted_only
    # Where something live is left to send, that is what goes.
    ep["links"] = {}                 # the mix is just a file this time
    plan = premiere_aaf.plan_sequence(seq, ep)
    assert plan.track_order == ["A3"] and plan.clips == 1
    assert not plan.muted_only


def test_the_session_converter_goes_by_what_the_file_is(tmp_path):
    import session_converter_view as scv
    assert [scv.direction_of(p) for p in
            ("a.PTX", "b.aaf", "c.prproj", "d.wav", "")] == [
        "xml", "xml", "aaf", None, None]
    tk = pytest.importorskip("tkinter")
    import main
    try:
        app = main.App()
    except tk.TclError:
        pytest.skip("no display")
    try:
        app.withdraw()

        def _until(cond, secs=30):
            import time
            end = time.time() + secs
            while time.time() < end and not cond():
                app._pump_ui()
                app.update()
                time.sleep(0.02)
            assert cond()
        _ep, _mic, project = _cut(tmp_path)
        loaded = []
        app._aaf_load = loaded.append
        # One tile on the home page, where there were two.
        app._select_workflow("session_converter")
        app._sc_take(str(tmp_path / "x.wav"))
        assert "not a Pro Tools session" in app._sc_status.cget("text")
        app._sc_take(str(tmp_path / "s.ptx"))
        assert loaded == [str(tmp_path / "s.ptx")] and app.workflow == "pt_xml"
        app._session_converter()
        app._sc_take(project.path)
        _until(lambda: app._pa_plan is not None)
        assert app._pa_plan.clips
        # Back from there is back to the converter, not home.
        app._pa_back()
        assert app._sc_status.winfo_exists()
    finally:
        app.destroy()


def test_an_empty_plan_is_not_written(tmp_path):
    pytest.importorskip("aaf2")
    import engines
    with pytest.raises(RuntimeError, match="Nothing to export"):
        engines.build_aaf_from_clips([], [], "x", S, str(tmp_path / "x.aaf"))


def test_the_screen_reads_a_project_and_builds_its_aaf(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    pytest.importorskip("aaf2")
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("no display")
    import engines
    if not engines.check_ffmpeg():
        pytest.skip("ffmpeg not available")
    try:
        import main
        app = main.App()
    except tk.TclError as e:
        pytest.skip("Tk unavailable: {}".format(e))
    app.withdraw()

    def _until(cond, secs=30):
        end = time.time() + secs
        while time.time() < end and not cond():
            app._pump_ui()
            app.update()
            time.sleep(0.02)
        assert cond()
    try:
        ep, _mic, project = _cut(tmp_path)
        os.makedirs(str(tmp_path / "muted"))
        muted_path = str(tmp_path / "muted" / "m.prproj")
        app._ep = ep
        app._premiere_aaf(project.path, from_episode=True)
        _until(lambda: app._pa_plan is not None)
        assert app._pa_seq.get() == "EP 1"
        shown = app._pa_list.get("1.0", "end")
        assert "3 clips on 1 track: ADAM" in shown
        assert "camera clips left out" in shown
        # Muted tracks stay out until asked for; the screen says when that
        # leaves nothing.
        _e, _m, muted = _muted(tmp_path / "muted")
        app._premiere_aaf(muted_path, from_episode=True)
        _until(lambda: app._pa_plan is not None)
        assert app._pa_plan.clips == 0
        assert "Include muted tracks" in app._pa_status.cget("text")
        app._pa_with_muted.set(True)
        app._pa_pick(app._pa_seq.get())
        _until(lambda: app._pa_plan is not None and app._pa_plan.clips)
        assert app._pa_status.cget("text") == "Ready to build."
        app._premiere_aaf(project.path, from_episode=True)
        _until(lambda: app._pa_plan is not None)
        out = str(tmp_path / "EP 1 from Premiere.aaf")
        monkeypatch.setattr(main.filedialog, "asksaveasfilename",
                            lambda **k: out)
        import premiere_view
        monkeypatch.setattr(premiere_view.filedialog, "asksaveasfilename",
                            lambda **k: out)
        # The plan's clip gain and fades go to the builder with its clips:
        # the screen once sent the clips alone.
        import engines
        sent = {}
        real = engines.build_aaf_from_clips

        def _spy(*a, **k):
            sent.update(k)
            return real(*a, **k)
        monkeypatch.setattr(engines, "build_aaf_from_clips", _spy)
        plan = app._pa_plan
        app._pa_build()
        _until(lambda: app._pa_building is None)
        assert sent["gains"] is plan.gains and sent["fades"] is plan.fades
        assert os.path.isfile(out), app._pa_status.cget("text")
        assert app._pa_status.cget("text").startswith("Built ")
    finally:
        app._ep = None
        app.destroy()
