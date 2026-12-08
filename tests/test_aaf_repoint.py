"""An exported AAF still finds its audio after its folder is renamed.

An AAF names each audio file by its full path.  An episode folder renamed
after an export (261215_GF_14_ -> 261215_GF_14_JesseJames) left the AAF
pointing at a folder that no longer existed, and Pro Tools found none of
its files on import.  The audio is still beside the AAF, so the links are
pointed back at it.
"""
import os

import pytest

import engines

aaf2 = pytest.importorskip("aaf2")


def _export(folder, stem="Ep 14 (AUTO)", names=("AB12.wav", "_part_markers.wav")):
    """An AAF in *folder* linked to audio in its "<stem> Audio Files"."""
    audio = os.path.join(folder, stem + " Audio Files")
    os.makedirs(audio)
    path = os.path.join(folder, stem + ".aaf")
    with aaf2.open(path, "w") as f:
        for n in names:
            wav = os.path.join(audio, n)
            with open(wav, "wb") as w:
                w.write(b"RIFF")
            mob = f.create.SourceMob()
            mob.name = n
            f.content.mobs.append(mob)
            slot = mob.create_timeline_slot(48000)
            slot.segment = f.create.SourceClip(media_kind="sound", length=48000)
            desc = f.create.WAVEDescriptor()
            desc["Summary"].value = list(b"RIFF")
            desc["SampleRate"].value = 48000
            desc.length = 48000
            mob.descriptor = desc
            loc = f.create.NetworkLocator()
            loc["URLString"].value = engines.aaf_file_uri(wav)
            mob.descriptor["Locator"].append(loc)
    return path


def _links(path):
    with aaf2.open(path, "r") as f:
        return [engines._aaf_uri_path(loc["URLString"].value)
                for mob in f.content.mobs
                for loc in mob.descriptor["Locator"].value]


def test_a_renamed_folder_s_aaf_is_pointed_at_its_audio_again(tmp_path):
    old = tmp_path / "261215_GF_14_"
    (old / "AAF").mkdir(parents=True)
    _export(str(old / "AAF"))
    new = tmp_path / "261215_GF_14_JesseJames"
    old.rename(new)
    aaf = str(new / "AAF" / "Ep 14 (AUTO).aaf")
    assert not any(os.path.isfile(p) for p in _links(aaf))

    assert engines.repoint_aaf(aaf) == (2, 0)

    links = _links(aaf)
    assert all(os.path.isfile(p) for p in links)
    assert all(str(new) in p for p in links)
    assert not os.path.exists(aaf + ".relink")


def test_an_aaf_whose_links_are_good_is_not_rewritten(tmp_path):
    aaf = _export(str(tmp_path))
    before = os.stat(aaf).st_mtime_ns
    assert engines.repoint_aaf(aaf) == (0, 0)
    assert os.stat(aaf).st_mtime_ns == before


def test_audio_that_is_nowhere_is_counted_not_guessed(tmp_path):
    old = tmp_path / "a"
    old.mkdir()
    _export(str(old))
    new = tmp_path / "b"
    old.rename(new)
    os.remove(str(new / "Ep 14 (AUTO) Audio Files" / "AB12.wav"))
    aaf = str(new / "Ep 14 (AUTO).aaf")
    assert engines.repoint_aaf(aaf) == (1, 1)


def test_every_export_under_an_episode_is_found(tmp_path):
    old = tmp_path / "ep"
    (old / "01_PROJECT FILES" / "AAF").mkdir(parents=True)
    (old / "01_PROJECT FILES" / "PRO TOOLS" / "Audio Files").mkdir(parents=True)
    _export(str(old / "01_PROJECT FILES" / "AAF"))
    _export(str(old), stem="pull 3")
    new = tmp_path / "ep renamed"
    old.rename(new)
    found = engines.repoint_aafs_under(str(new))
    assert sorted(os.path.basename(a) for a, _n in found) == [
        "Ep 14 (AUTO).aaf", "pull 3.aaf"]
    assert all(n == 2 for _a, n in found)
    assert engines.repoint_aafs_under(str(new)) == []


def test_opening_the_aaf_itself_repairs_it_and_says_so(tmp_path, monkeypatch):
    """Not only through its episode: the AAF opened on its own."""
    import aaf_workflow
    old = tmp_path / "a"
    old.mkdir()
    _export(str(old))
    new = tmp_path / "b"
    old.rename(new)
    aaf = str(new / "Ep 14 (AUTO).aaf")
    said = []
    monkeypatch.setattr(aaf_workflow.messagebox, "showinfo",
                        lambda title, msg, **k: said.append((title, msg)))

    aaf_workflow.AafWorkflowMixin._aaf_repoint(object(), aaf)

    assert all(os.path.isfile(p) for p in _links(aaf))
    assert len(said) == 1 and "2 audio links" in said[0][1]
    # Nothing to repair, nothing said; and an AAF with no audio folder
    # beside it (one from Pro Tools) is not even read.
    aaf_workflow.AafWorkflowMixin._aaf_repoint(object(), aaf)
    assert len(said) == 1
    lone = tmp_path / "lone"
    lone.mkdir()
    assert not engines.aaf_audio_beside(str(lone / "session.aaf"))


# ── A re-export is a new file ──────────────────────────────────────────────
def test_an_export_never_replaces_an_aaf(tmp_path):
    """Pro Tools brought a re-exported AAF in as the first export of that
    name: the edits made in between were in the file, not in the session."""
    first = str(tmp_path / "Ep 14 (AUTO).aaf")
    assert engines.fresh_aaf_path(first) == first          # nothing there yet
    open(first, "w").close()
    second = engines.fresh_aaf_path(first)
    assert os.path.basename(second) == "Ep 14 (AUTO) v2.aaf"
    open(second, "w").close()
    # Whichever of them the export screen still names, the next is v3.
    assert os.path.basename(engines.fresh_aaf_path(first)) == "Ep 14 (AUTO) v3.aaf"
    assert os.path.basename(engines.fresh_aaf_path(second)) == "Ep 14 (AUTO) v3.aaf"
    assert engines.aaf_base_stem(second) == "Ep 14 (AUTO)"


def test_a_re_export_is_repaired_with_the_first(tmp_path):
    old = tmp_path / "a"
    old.mkdir()
    first = _export(str(old))
    import shutil
    shutil.copy(first, str(old / "Ep 14 (AUTO) v2.aaf"))   # shares the audio
    new = tmp_path / "b"
    old.rename(new)
    found = engines.repoint_aafs_under(str(new))
    assert sorted(os.path.basename(a) for a, _n in found) == [
        "Ep 14 (AUTO) v2.aaf", "Ep 14 (AUTO).aaf"]
    assert all(os.path.isfile(p)
               for p in _links(str(new / "Ep 14 (AUTO) v2.aaf")))
