"""Cameras of one take stack under every clip, synced yet or not.

Episode 17's three cameras, built before their sync was run, came out as
camera 1 under the first clip, camera 2 under the second and camera 3 under
all the rest: stacking had been tied to the source being synced.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aaf_workflow  # noqa: E402


def test_cameras_stack_whether_or_not_the_source_is_synced():
    cams = ["CAM 1.mp4", "CAM 2.mp4", "CAM 3.mp4"]
    assert aaf_workflow.stacks_angles(cams, "simultaneous")
    assert not aaf_workflow.stacks_angles(cams, "sequential")
    assert not aaf_workflow.stacks_angles(cams[:1], "single")
    assert not aaf_workflow.stacks_angles(None, "simultaneous")


def test_the_build_goes_by_the_setting_and_asks_about_an_unsynced_source():
    src = open(aaf_workflow.__file__.replace(".pyc", ".py"), encoding="utf-8").read()
    build = src[src.index("    def _aaf_build(self):"):]
    assert "stacks_angles(_paths, self._aaf_multi_mode(base))" in build
    assert "base in source_sync_done and len(_paths) > 1" not in build
    assert '"Not synced yet"' in build
