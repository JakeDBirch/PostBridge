"""Each microphone of a call gets its own camera in the AAF -> XML setup.

A source with a mic and a camera per person was pre-filled with every
camera on every mic.  The mics play at once, so each placed the same
camera and a two-way came out as one shot stacked on itself.
"""
from parsers import NO_VIDEO, give_each_mic_its_camera

A = "riverside_{}_raw-audio_blood_trails_{}"
V = "riverside_{}_raw-video-cfr_blood_trails_{}.mp4"


def _setup(mics, cams, **more):
    s = {"assignments": {m: cams[0] for m in mics},
         "extra_assignments": {m: list(cams[1:]) for m in mics},
         "slot_counts": {m: len(cams) for m in mics}}
    s.update(more)
    return s


def test_a_three_way_is_three_shots():
    mics = [A.format("joshua", 4745), A.format("jordan", 6339),
            A.format("jordan_loomis", 2810)]
    cams = [V.format("jordan_loomis", 2810), V.format("jordan", 6339),
            V.format("joshua", 4745)]
    s = _setup(mics, cams, track_map={m: ["Video 1", "Video 2", "Video 3"]
                                      for m in mics})
    assert sorted(give_each_mic_its_camera(s)) == sorted(mics)
    assert s["assignments"] == {mics[0]: cams[2], mics[1]: cams[1], mics[2]: cams[0]}
    assert s["extra_assignments"] == {} and s["slot_counts"] == {}
    # Each camera stays on the track it had.
    assert s["track_map"] == {mics[0]: ["Video 3"], mics[1]: ["Video 2"],
                              mics[2]: ["Video 1"]}


def test_a_camera_with_no_mic_in_the_cut_is_not_stacked_on_another():
    mics = [A.format("daniel_williams", 1140), A.format("jordan", 9319)]
    cams = [V.format("daniel_williams", 1140), V.format("jordan", 9319),
            V.format("tess", 5931)]
    s = _setup(mics, cams)
    give_each_mic_its_camera(s)
    assert s["assignments"] == {mics[0]: cams[0], mics[1]: cams[1]}
    assert s["extra_assignments"] == {}


def test_a_mic_with_no_camera_of_its_own_takes_the_one_left():
    mics = [A.format("dawn", 557), "host lav"]
    cams = [V.format("dawn", 557), "wide shot.mp4"]
    s = _setup(mics, cams)
    give_each_mic_its_camera(s)
    assert s["assignments"] == {mics[0]: cams[0], "host lav": "wide shot.mp4"}
    s = _setup(mics, [V.format("dawn", 557), V.format("dawn", 558)][:1] + ["b.mp4"])
    s["assignments"]["host lav"] = NO_VIDEO          # a different list: not a call
    s["extra_assignments"]["host lav"] = []
    before = {k: dict(v) if isinstance(v, dict) else v for k, v in s.items()}
    assert give_each_mic_its_camera(s) == []
    assert s["assignments"] == before["assignments"]


def test_what_the_user_set_up_is_left_alone():
    # One source with several angles; synced sources; names that pair nothing.
    one = _setup(["Loomis Part 1"], ["cam a.mp4", "cam b.mp4"])
    synced_mics = [A.format("dawn", 557), A.format("jordan", 556)]
    cams = [V.format("dawn", 557), V.format("jordan", 556)]
    synced = _setup(synced_mics, cams,
                    sync={m: {"enabled": True} for m in synced_mics})
    blind = _setup(["lav 1", "lav 2"], ["cam a.mp4", "cam b.mp4"])
    for s in (one, synced, blind):
        was = repr(s)
        assert give_each_mic_its_camera(s) == []
        assert repr(s) == was
