"""A pool file's label is unique against the whole pool.

The labels are worked out once per pool, not once per file against every other
file: with 800 recordings in the pool that was over a million filename splits,
three seconds, on every refresh of the Step 2 source rows.  These pin what the
labels are, so the quick way says what the slow way said.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import aaf_workflow  # noqa: E402


class _Holder(aaf_workflow.AafWorkflowMixin):
    pass


def _labels(pool):
    h = _Holder.__new__(_Holder)
    return [h._aaf_pool_label(p, pool) for p in pool]


def test_a_name_no_other_file_has_is_the_label():
    assert _labels(["a/one.mp4", "b/two.mp4"]) == ["one.mp4", "two.mp4"]


def test_the_same_name_on_two_cards_is_told_apart_by_folder():
    assert _labels(["cardA/C0001.MP4", "cardB/C0001.MP4", "x/other.wav"]) == [
        "C0001.MP4  ·  cardA", "C0001.MP4  ·  cardB", "other.wav"]


def test_the_same_name_in_folders_of_the_same_name_is_numbered():
    pool = ["1/cam/C1.MP4", "2/cam/C1.MP4", "3/other/C1.MP4"]
    assert _labels(pool) == ["C1.MP4  ·  cam (1)", "C1.MP4  ·  cam (2)",
                             "C1.MP4  ·  other"]
    assert len(set(_labels(pool))) == len(pool)


def test_a_file_the_pool_does_not_hold_still_gets_a_label():
    h = _Holder.__new__(_Holder)
    assert h._aaf_pool_label("elsewhere/C1.MP4", ["a/C1.MP4"]) == "C1.MP4"


def test_the_labels_follow_the_pool_as_it_changes():
    h = _Holder.__new__(_Holder)
    pool = ["a/C1.MP4"]
    assert h._aaf_pool_label("a/C1.MP4", pool) == "C1.MP4"
    pool.append("b/C1.MP4")
    assert h._aaf_pool_label("a/C1.MP4", pool) == "C1.MP4  ·  a"
