"""AAF → XML workflow — extracted from main.py as a mixin.

Every method here runs with ``self`` bound to the App instance, so shared
helpers (_btn, _ui, _center_dialog, _mark_saved, _clear, _home, _reset,
_section, _scroll_frame, _tooltip) and shared App state resolve normally via
inheritance.  App is declared ``class App(AafWorkflowMixin, ...)``.

Pure code-move from main.py: every method body is identical to its original.
"""
import os
import keys
from utils import app_state_dir as _app_state_dir
import re
import json
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

import tkinter as tk
from tkinter import filedialog, messagebox

# Optional drag-and-drop, detected per-module so this file never imports
# main.py (which would be a circular import).
try:
    from tkinterdnd2 import DND_FILES
    HAS_DND = True
except ImportError:
    HAS_DND = False
    DND_FILES = None

from config import *
from config import _SANS
from utils import (basename, is_video, is_audio, is_media, is_dvd_menu_vob,
                   MEDIA_EXTS, VIDEO_EXTS, run_hidden,
                   offline_media, offline_media_message)
from parsers import (get_clip_base_name, parse_aaf_session, is_pt_session,
                     match_source_to_video, detect_sync_offset,
                     verify_sync_at_offset)
from gui_components import _FlatDropdown, _FlatProgressBar
from sync_preview import SyncPreviewDialog
import engines


def parse_offset_text(text):
    """Seconds from a typed offset: '3280.5', '54:40.5' or '0:54:40.5',
    optionally negative.  None when it isn't a time."""
    s = (text or "").strip().rstrip("s").strip()
    neg = s.startswith("-")
    s = s.lstrip("+-").strip()
    parts = s.split(":")
    if not s or len(parts) > 3:
        return None
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        return None
    if any(v < 0 for v in vals) or any(v >= 60 for v in vals[1:]):
        return None
    t = 0.0
    for v in vals:
        t = t * 60.0 + v
    return -t if neg else t


def fmt_duration(secs):
    """'27:41.5' / '1:22:09.0' -- a length or offset, to a tenth."""
    if secs is None:
        return "?"
    sign = "-" if secs < 0 else ""
    t = round(abs(secs), 1)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "{}{}:{:02d}:{:04.1f}".format(sign, int(h), int(m), s)
    return "{}{}:{:04.1f}".format(sign, int(m), s)


def _open_file(path):
    """Open *path* in the system's default app."""
    import sys as _sys
    if _sys.platform.startswith("win"):
        os.startfile(path)
    else:
        import subprocess as _sp
        _sp.Popen(["open" if _sys.platform == "darwin" else "xdg-open", path])


def _covered_fraction(s, e, intervals):
    """How much of [s, e] the union of *intervals* covers, 0..1."""
    if e <= s:
        return 0.0
    cov, cur = 0.0, s
    for a, b in sorted(intervals):
        if b <= cur or a >= e:
            continue
        a = max(a, cur)
        b = min(b, e)
        if b > a:
            cov += b - a
            cur = b
    return cov / (e - s)


def missing_video_report(missing, video_intervals, oor_warnings, info):
    """The editor's reference for an AAF -> XML build: every clip that has
    no picture of its own, at its record timecode, so a hole in the cut
    can be looked up instead of hunted for.

    missing:          [{clip_name, base, track, start_secs, end_secs,
                        hidden}] -- clips the build gave no video.
    video_intervals:  [(start_secs, end_secs)] of clips that did get video;
                      says whether another camera covers the hole.
    oor_warnings:     per-source lines from build_xml_from_pt about clips
                      clamped back inside their video.
    info:             {seq_name, xml_path, fps, drop_frame, start_tc_secs,
                       total_clips}.
    """
    import datetime as _dt
    fps   = info.get("fps") or 29.97
    drop  = bool(info.get("drop_frame"))
    t0    = float(info.get("start_tc_secs") or 0.0)

    def tc(secs):
        return engines.secs_to_tc(t0 + secs, fps, drop)[0]

    def dur(secs):
        return fmt_duration(max(0.0, secs))

    shown  = sorted((m for m in missing if not m.get("hidden")),
                    key=lambda m: (m["start_secs"], m["track"]))
    hidden = [m for m in missing if m.get("hidden")]
    total  = info.get("total_clips") or 0

    L = []
    L.append("CLIPS WITHOUT VIDEO")
    L.append("=" * 78)
    L.append("Sequence:  {}".format(info.get("seq_name", "")))
    L.append("XML:       {}".format(os.path.basename(info.get("xml_path", ""))))
    L.append("Built:     {}".format(_dt.datetime.now().strftime("%Y-%m-%d %H:%M")))
    L.append("Timecode:  {} fps{}, sequence starts {}".format(
        "{:g}".format(fps), " drop-frame" if drop else "", tc(0.0)))
    L.append("")
    if not shown:
        L.append("Every clip in the AAF has video.")
    else:
        L.append("{} of {} clips have no video of their own.  In the XML they "
                 "are sound only:".format(len(shown), total))
        L.append("the picture tracks are empty under them unless another "
                 "camera covers that")
        L.append("moment (PICTURE column).")
        L.append("")
        L.append("  PICTURE  none = nothing on screen   partly = some of it "
                 "covered   other = another")
        L.append("           camera covers it all")
        L.append("")
        L.append("  Every none/partly spot also has a NO VIDEO marker on the "
                 "sequence.")
        L.append("")
        hdr = "  {:<11}  {:<11}  {:>8}  {:<7}  {:<8}  {}".format(
            "REC IN", "REC OUT", "DUR", "PICTURE", "TRACK", "CLIP  (source)")
        L.append(hdr)
        L.append("  " + "-" * (len(hdr) - 2))
        n_black = 0
        for m in shown:
            f = _covered_fraction(m["start_secs"], m["end_secs"], video_intervals)
            pic = "other" if f >= 0.99 else ("partly" if f > 0.01 else "none")
            n_black += pic != "other"
            name = m["clip_name"]
            if m.get("base") and m["base"] not in name:
                name += "  ({})".format(m["base"])
            L.append("  {:<11}  {:<11}  {:>8}  {:<7}  {:<8}  {}".format(
                tc(m["start_secs"]), tc(m["end_secs"]),
                dur(m["end_secs"] - m["start_secs"]), pic,
                (m.get("track") or "")[:8], name))
        L.append("")
        L.append("{} of these {} the screen empty for some or all of "
                 "{} length.".format(n_black,
                                     "leaves" if n_black == 1 else "leave",
                                     "its" if n_black == 1 else "their"))
        L.append("")
        L.append("By source:")
        by_src = {}
        for m in shown:
            by_src.setdefault(m.get("base") or m["clip_name"], []).append(m)
        for src in sorted(by_src, key=natural_key):
            ms = by_src[src]
            L.append("  {:<44}  {:>3} clip{}  {}".format(
                src[:44], len(ms), "s" if len(ms) != 1 else " ",
                dur(sum(x["end_secs"] - x["start_secs"] for x in ms))))
    if oor_warnings:
        L.append("")
        L.append("PICTURE THAT MAY NOT MATCH")
        L.append("-" * 78)
        L.append("These sources have clips whose sync placed them outside "
                 "their video file.")
        L.append("They were clamped back in, so there is picture, but it may "
                 "not be the right")
        L.append("moment:")
        for w in oor_warnings:
            L.append("  * " + w)
    if hidden:
        L.append("")
        L.append("LEFT OUT ON PURPOSE")
        L.append("-" * 78)
        L.append("Sources hidden in setup (music, effects, etc.) -- not "
                 "expected to have video:")
        counts = {}
        for m in hidden:
            counts[m.get("base") or m["clip_name"]] = counts.get(
                m.get("base") or m["clip_name"], 0) + 1
        for src in sorted(counts, key=natural_key):
            L.append("  {:<44}  {:>3} clip{}".format(
                src[:44], counts[src], "s" if counts[src] != 1 else ""))
    L.append("")
    return "\n".join(L)


def missing_video_markers(missing, video_intervals, merge_gap_secs=1.0):
    """Sequence markers over the holes in the picture: clips with no video
    that no other camera fully covers (the report's PICTURE none/partly).
    Holes from one source less than *merge_gap_secs* apart share a marker,
    so a run of short lines reads as one spot on the timeline."""
    holes = []
    for m in missing:
        if m.get("hidden"):
            continue
        if _covered_fraction(m["start_secs"], m["end_secs"],
                             video_intervals) >= 0.99:
            continue
        holes.append(m)
    holes.sort(key=lambda m: (m.get("base") or "", m["start_secs"]))
    spans = []
    for m in holes:
        src = m.get("base") or m["clip_name"]
        last = spans[-1] if spans else None
        if (last and last["src"] == src
                and m["start_secs"] - last["end"] < merge_gap_secs):
            last["end"] = max(last["end"], m["end_secs"])
            last["clips"].append(m["clip_name"])
        else:
            spans.append({"src": src, "start": m["start_secs"],
                          "end": m["end_secs"], "clips": [m["clip_name"]]})
    spans.sort(key=lambda s: s["start"])
    out = []
    for s in spans:
        n = len(s["clips"])
        out.append({
            "name": "NO VIDEO: {}".format(s["src"]),
            "comment": "{} clip{} with no video ({}).  See the "
                       "_missing_video.txt report.".format(
                           n, "s" if n != 1 else "",
                           ", ".join(s["clips"][:6])
                           + (", ..." if n > 6 else "")),
            "start_secs": s["start"],
            "end_secs": s["end"],
        })
    return out


def stacks_angles(paths, mode):
    """Do a source's video files play together, one track each, under
    every clip?  Yes for two or more unless the source is "sequential"
    (one file after another, a clip each).  Being synced has no say."""
    return bool(paths) and len(paths) > 1 and mode != "sequential"


def natural_key(name):
    """Sort key putting 'Part 2' before 'Part 10'."""
    return [int(t) if t.isdigit() else t
            for t in re.split(r"(\d+)", name.lower())]


# Sequence preset table: (display_name, width, height, fps)
# width/height/fps = None means "detect from media" or "custom — leave fields as-is"
_AAF_SEQ_PRESETS = [
    ("Detect from media",  None,  None,   None),
    ("1080p  23.976 fps",  1920,  1080,  23.976),
    ("1080p  24 fps",      1920,  1080,  24.0),
    ("1080p  25 fps",      1920,  1080,  25.0),
    ("1080p  29.97 fps",   1920,  1080,  29.97),
    ("1080p  30 fps",      1920,  1080,  30.0),
    ("4K UHD  23.976 fps", 3840,  2160,  23.976),
    ("4K UHD  24 fps",     3840,  2160,  24.0),
    ("4K UHD  25 fps",     3840,  2160,  25.0),
    ("4K UHD  29.97 fps",  3840,  2160,  29.97),
    ("4K UHD  30 fps",     3840,  2160,  30.0),
    ("720p  29.97 fps",    1280,   720,  29.97),
    ("720p  30 fps",       1280,   720,  30.0),
    ("Custom",             None,  None,   None),
]
_AAF_PRESET_LOOKUP = {p[0]: p[1:] for p in _AAF_SEQ_PRESETS}


# What AAF → XML opens: the session itself, or an AAF exported from it.
PT_SOURCE_TYPES = [("Pro Tools session or AAF", "*.ptx *.aaf"),
                   ("Pro Tools session", "*.ptx"), ("AAF", "*.aaf"),
                   ("All", "*.*")]


class AafWorkflowMixin:
    """All AAF → XML workflow methods, mixed into App."""

    def _aaf_step1(self):
        self._clear()
        self._aaf_step1_next_added  = False
        self._section("STEP 1 — LOAD PRO TOOLS SESSION OR AAF  (AAF → XML)")

        # ── Nav pinned to bottom first so it's always visible ─────────────────
        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8,0))
        self._btn(nav, "\u2190 HOME", self._home).pack(side="left")
        self._aaf_step1_nav = nav   # NEXT button appended here once AAF is loaded

        # ── Scrollable content area fills remaining space ─────────────────────
        sf = self._scroll_frame(self.body)

        card = tk.Frame(sf, bg=SURF,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x")
        if HAS_DND:
            card.drop_target_register(DND_FILES)
            card.dnd_bind("<<Drop>>",
                          lambda e: self._aaf_load(e.data.strip().strip("{}")))

        inner = tk.Frame(card, bg=SURF)
        inner.pack(padx=40, pady=30)
        self._aaf_s1 = tk.Label(inner,
                             text="Drop a Pro Tools session (.ptx) or an "
                                  ".aaf here  or  click below"
                                  if HAS_DND else
                                  "Click below to open a session or an AAF",
                             font=FB, bg=SURF, fg=SUB,
                             wraplength=720, justify="center")
        self._aaf_s1.pack(pady=(0,14))

        tk.Label(inner,
                 text="The session file is read as it was last saved: "
                      "save in Pro Tools, open it here, pick the tracks.\n"
                      "Or an AAF from File \u2192 Export \u2192 As AAF/OMF  "
                      "\u00b7  Audio: Link to Source Media",
                 font=FB, bg=SURF, fg=SUB, justify="center").pack(pady=(0,14))

        self._btn(inner, "OPEN SESSION OR AAF",
                  lambda: self._aaf_load(
                      filedialog.askopenfilename(
                          filetypes=PT_SOURCE_TYPES))).pack()

        # If we already have parsed AAF data (e.g. user pressed Back from Step 2),
        # restore the status label and show the NEXT button immediately — no reload needed.
        if self._aaf_data:
            total_clips = sum(len(t["clips"]) for t in self._aaf_data["tracks"])
            self._aaf_s1.config(
                text="\u2713  {}  \u00b7  {} tracks  \u00b7  {} clips  \u00b7  {} sources".format(
                    self._aaf_data["session_name"],
                    len(self._aaf_data["tracks"]),
                    total_clips,
                    len(getattr(self, "_aaf_sources", []))),
                fg=SUCCESS)
            self._btn(nav, "NEXT  \u2192  ASSIGN VIDEO",
                      self._aaf_step2, color=ACCENT).pack(side="right")
            self._aaf_step1_next_added = True

    def _aaf_s1_status(self, text, fg):
        """Update the Step 1 status label if that screen is still showing.

        The label outlives its screen as an attribute: once the user is on
        Step 2 (and presses REIMPORT AAF there) it is a destroyed widget,
        and configuring it raised TclError out of the button callback."""
        lbl = getattr(self, "_aaf_s1", None)
        if lbl is None:
            return
        try:
            if lbl.winfo_exists():
                lbl.config(text=text, fg=fg)
        except tk.TclError:
            pass

    def _aaf_repoint(self, path):
        """An AAF this app exported names its audio by full path: opened
        from a folder renamed or moved since, its links are pointed at the
        audio still beside it, and the screen says so."""
        try:
            if not engines.aaf_audio_beside(path):
                return
            fixed, _missing = engines.repoint_aaf(path)
        except Exception as e:
            print("AAF links: couldn't check {}: {}".format(path, e))
            return
        if fixed:
            messagebox.showinfo(
                "AAF links repaired",
                "{} audio link{} in “{}” pointed at a folder that has "
                "been renamed or moved.\n\nThey now point at the audio beside "
                "the AAF, so Pro Tools will find it.".format(
                    fixed, "" if fixed == 1 else "s", os.path.basename(path)))

    def _aaf_load(self, path):
        def _clear_pending_restore():
            # _open_session arms these for THIS load.  If the load fails
            # they must not survive \u2014 a stale _pending_aaf_setup would
            # silently restore the wrong setup onto the next AAF the user
            # opens, and a stale _pending_aaf_saved_path would route that
            # AAF's quick-saves into the previous setup's file.
            self._pending_aaf_setup      = None
            self._pending_aaf_saved_path = None
            self._pending_mark_saved     = False
            self._pending_aaf_after_restore = None

        if not path or not os.path.isfile(path):
            _clear_pending_restore()
            return
        from_pt = is_pt_session(path)
        if not from_pt:
            self._aaf_repoint(path)
        self._aaf_s1_status("Reading the session\u2026" if from_pt
                            else "Parsing AAF\u2026", SUB)
        self.update_idletasks()
        try:
            parsed = parse_aaf_session(path)
        except Exception as e:
            _clear_pending_restore()
            messagebox.showerror(
                "Pro Tools session" if from_pt else "AAF Error",
                "{}\n\n{}".format(os.path.basename(path), e) if from_pt
                else str(e))
            return

        if not parsed["tracks"]:
            _clear_pending_restore()
            if from_pt:
                messagebox.showerror("No Tracks",
                    "No audio track with clips on it was found in this "
                    "session.")
            else:
                messagebox.showerror("No Tracks",
                    "No audio tracks found in this AAF.\n"
                    "Make sure the session has track EDL data and was exported\n"
                    "with 'Link to Source Media' (not embedded audio).")
            return

        # A session holds every track; an AAF held the ones chosen at
        # export.  The choice is made here instead, and kept in the setup.
        pt_tracks = None
        if from_pt:
            pt_tracks = self._aaf_pt_track_choice(path, parsed)
            if not pt_tracks:
                _clear_pending_restore()
                self._aaf_s1_status("No tracks chosen.", SUB)
                return
            parsed["tracks"] = [t for t in parsed["tracks"]
                                if t["name"] in pt_tracks]
        self._aaf_pt_tracks = pt_tracks

        self._aaf_data = parsed
        self._aaf_path = os.path.abspath(path)
        self.workflow  = "aaf_xml"   # tells save/load routing which flow is active
        # Fresh AAF — no chosen save file yet, so the first Ctrl+S prompts
        # for a location (Save As).  Overwritten by _aaf_restore_setup when
        # opening a previously-saved setup.
        self._aaf_saved_path = None
        # Point the engine cache dir at a .pb_cache folder next to the AAF so
        # detect_rx_offset results persist across builds of the same session.
        engines._cache_dir = os.path.join(os.path.dirname(self._aaf_path), ".pb_cache")
        total_clips  = sum(len(t["clips"]) for t in parsed["tracks"])

        # Collect unique source base names and clip counts
        sources     = {}
        clip_counts = {}
        for track in parsed["tracks"]:
            for clip in track["clips"]:
                base = get_clip_base_name(clip["clip_name"])
                if base is None:
                    continue
                sources.setdefault(base, set()).add(track["name"])
                clip_counts[base] = clip_counts.get(base, 0) + 1
        # The AAF states, per clip, which file its src_in values are measured
        # against.  That file is the ONLY correct sync reference: an offset
        # measured against any other recording of the same session is in a
        # different origin, and every video in-point inherits the difference.
        source_media = {}
        for track in parsed["tracks"]:
            for clip in track["clips"]:
                b = get_clip_base_name(clip.get("clip_name", ""))
                sf = clip.get("source_file") or ""
                if b is not None and sf and b not in source_media:
                    source_media[b] = sf
        self._aaf_source_media = source_media   # base -> file src_in refers to
        self._aaf_sources            = sorted(sources.keys())
        self._aaf_source_tracks      = sources     # base_name -> set of track names
        self._aaf_source_clip_counts = clip_counts # base_name -> total clip count

        # Prune per-source state left over from a previously-opened AAF.
        # These dicts are keyed by source base and are DELIBERATELY
        # persistent across row rebuilds / page-mode toggles (so user
        # assignments survive those), so they are NOT in the rebuild
        # reset block — but a NEW AAF load must drop entries for sources
        # that no longer exist, or they leak into this session's saved
        # setup and can mis-restore onto a source the new AAF lacks.
        # Only non-current keys are dropped, so same-AAF reloads are a
        # no-op and current assignments are untouched.
        _live = set(self._aaf_sources)
        for _dname in (
                "_aaf_source_file_vars", "_aaf_source_extra_vars",
                "_aaf_source_sync_vars", "_aaf_source_syncaudio_vars",
                "_aaf_source_offset_vars", "_aaf_source_sync_label_vars",
                "_aaf_source_audio_disp_vars", "_aaf_source_slot_counts",
                "_aaf_source_sync_cand_idx", "_aaf_source_sync_candidates",
                "_aaf_source_has_slate_vars",
                "_aaf_sync_state_vars", "_aaf_needs_sync_vars",
                "_aaf_sync_locked_vars",
                # Slice A extras — same prune rules as their scalar
                # counterparts, otherwise stale entries would leak into
                # the setup save and mis-restore onto a source the new
                # AAF lacks.
                "_aaf_source_sync_extra_vars",
                "_aaf_source_syncaudio_extra_vars",
                "_aaf_source_offset_extra_vars",
                "_aaf_source_multi_mode_vars",
                # Camera-clock drift measured by the sync probes (plain
                # dicts, not Tk vars) -- same prune rules.
                "_aaf_source_drift", "_aaf_source_drift_auto"):
            _d = getattr(self, _dname, None)
            if isinstance(_d, dict):
                for _stale in [k for k in _d if k not in _live]:
                    _d.pop(_stale, None)
        _tm = getattr(self, "_aaf_track_map_vars", None)
        if isinstance(_tm, dict):
            for _k in [k for k in _tm if k[0] not in _live]:
                _tm.pop(_k, None)
        # Reset column widths so they recompute from new content on next visit
        if hasattr(self, "_aaf_col_widths"):
            del self._aaf_col_widths
        self._aaf_col_widths_vid_count = (-1, -1)
        # Reset hidden sources and sort for new AAF
        self._aaf_hidden_sources = set()
        self._aaf_sort_col = "name"   # default: source clip A→Z (▲ visible from start)
        self._aaf_sort_dir = "asc"

        self._aaf_s1_status(
            "\u2713  {}  \u00b7  {} tracks  \u00b7  {} clips  \u00b7  {} sources".format(
                parsed["session_name"], len(parsed["tracks"]),
                total_clips, len(self._aaf_sources)),
            SUCCESS)

        self.seq_name.set(parsed["session_name"])
        # If we're on the step-1 screen, add the NEXT button; otherwise advance directly.
        if hasattr(self, "_aaf_step1_nav") and not getattr(self, "_aaf_step1_next_added", False):
            self._btn(self._aaf_step1_nav, "NEXT  →  ASSIGN VIDEO",
                      self._aaf_step2, color=ACCENT).pack(side="right")
            self._aaf_step1_next_added = True
        else:
            self._ui(self._aaf_step2)

    def _aaf_pt_track_choice(self, path, parsed):
        """The names of the session's tracks to bring in.  A setup being
        opened knows them already; a session opened fresh, or read again
        with REIMPORT, asks -- with the last choice ticked.  None when the
        user backs out."""
        names = [t["name"] for t in parsed["tracks"]]
        pending = getattr(self, "_pending_aaf_setup", None) or {}
        kept = [n for n in (pending.get("pt_tracks") or []) if n in names]
        asking = getattr(self, "_aaf_pt_ask", False)
        self._aaf_pt_ask = False
        if kept and not asking:
            return kept
        if not kept:
            same = (os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                getattr(self, "_aaf_path", None) or ""))
            kept = [n for n in (getattr(self, "_aaf_pt_tracks", None) or [])
                    if n in names] if same else []
        chosen = self._aaf_pick_pt_tracks(
            path, parsed, kept or self._aaf_pt_first_ticks(parsed))
        if chosen:
            self._aaf_pt_remember(names, chosen)
        return chosen

    def _aaf_pt_first_ticks(self, parsed):
        """The tracks ticked for a session not opened before: the ones
        chosen by name in other sessions (a show's VO and DIALOG are called
        the same every episode), else the mono ones."""
        known = set(getattr(self, "_prefs", {}).get("pt_tracks_chosen") or [])
        hit = [t["name"] for t in parsed["tracks"]
               if t["name"].strip().lower() in known]
        return hit or self._aaf_pt_default_tracks(parsed)

    def _aaf_pt_remember(self, offered, chosen):
        """Keep the names chosen, and forget the ones offered and left out."""
        key = lambda n: n.strip().lower()
        known = set(getattr(self, "_prefs", {}).get("pt_tracks_chosen") or [])
        known -= {key(n) for n in offered}
        known |= {key(n) for n in chosen}
        try:
            self._prefs["pt_tracks_chosen"] = sorted(known)
            self._save_prefs()
        except Exception as e:
            print("Track choice not remembered: {}".format(e))

    @staticmethod
    def _aaf_pt_default_tracks(parsed):
        """The tracks ticked when no choice is remembered: the mono ones, which is where
        the people talking are.  Music and effects sit on stereo tracks,
        whose clips Pro Tools names ".L"."""
        mono = [t["name"] for t in parsed["tracks"]
                if not all(re.search(r"\.[LR]$", c["clip_name"])
                           for c in t["clips"])]
        return mono or [t["name"] for t in parsed["tracks"]]

    def _aaf_pick_pt_tracks(self, path, parsed, ticked=None):
        """Ask which of the session's tracks to bring in.  The names, in
        session order, or None if cancelled."""
        tracks = parsed["tracks"]
        if ticked is None:
            ticked = self._aaf_pt_default_tracks(parsed)
        ticked = set(ticked)

        win = tk.Toplevel(self)
        win.title("Tracks")
        win.configure(bg=BG)
        win.transient(self); win.grab_set()

        tk.Label(win, text="Which tracks?", font=FH,
                 bg=BG, fg=TEXT, padx=20).pack(anchor="w", pady=(14, 2))
        tk.Label(win,
                 text=("{}\n\nTick only the tracks the picture follows: "
                       "the people talking.  Leave out music, effects and "
                       "any track that is muted or unused.  Tracks ticked "
                       "here are ticked by name next time.").format(
                           os.path.basename(path)),
                 font=FB, bg=BG, fg=SUB, padx=20, wraplength=520,
                 justify="left").pack(anchor="w", pady=(0, 8))

        nav = tk.Frame(win, bg=BG)
        nav.pack(side="bottom", fill="x", padx=20, pady=(8, 14))
        note = tk.Label(win, text="", font=FB, bg=BG, fg=WARN, padx=20,
                        anchor="w")
        note.pack(side="bottom", fill="x")

        wrap = tk.Frame(win, bg=SURF2, padx=2, pady=2)
        wrap.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        inner = self._scroll_frame(wrap) if len(tracks) > 16 else wrap
        inner.configure(bg=SURF2)
        check_vars = []
        for t in tracks:
            v = tk.BooleanVar(value=t["name"] in ticked)
            check_vars.append((t["name"], v))
            n = len(t["clips"])
            tk.Checkbutton(
                inner, text="  {}    ({} clip{})".format(
                    t["name"], n, "" if n == 1 else "s"),
                variable=v, font=FB, bg=SURF2, fg=TEXT, selectcolor=SURF3,
                activebackground=SURF2, activeforeground=TEXT,
                anchor="w", highlightthickness=0, bd=0).pack(
                    fill="x", anchor="w")

        chosen = {"names": None}

        def _close(_e=None):
            try: win.grab_release()
            except tk.TclError: pass
            win.destroy()

        def _ok(_e=None):
            names = [n for n, v in check_vars if v.get()]
            if not names:
                note.config(text="Tick at least one track.")
                return
            chosen["names"] = names
            _close()

        def _all(on):
            for _n, v in check_vars:
                v.set(on)

        _W = 12
        self._btn(nav, "OPEN", _ok, color=ACCENT, width=_W).pack(side="right")
        self._btn(nav, "CANCEL", _close, width=_W).pack(
            side="right", padx=(0, 8))
        self._btn(nav, "ALL", lambda: _all(True), small=True).pack(side="left")
        self._btn(nav, "NONE", lambda: _all(False), small=True).pack(
            side="left", padx=(6, 0))
        win.bind("<Escape>", _close)
        win.bind("<Return>", _ok)
        win.protocol("WM_DELETE_WINDOW", _close)
        self._center_dialog(win, min_h=min(720, 260 + 26 * min(len(tracks), 16)))
        self.wait_window(win)
        return chosen["names"]

    def _aaf_reimport(self, new_path=None):
        """Swap in a re-exported AAF while preserving every non-AAF piece
        of the setup — pool files, assignments, per-slot sync/offsets,
        multi-mode, hide selections, grouping, seq params, mix path.

        Use case: the Pro Tools session got a notes-driven re-cut but
        the underlying media, pool assignments, and syncs didn't change.
        Only the clip timing/boundaries differ.  Round-trips the setup
        through _aaf_build_setup_data / _aaf_restore_setup so any base
        common to old + new keeps its state; new bases seed defaults,
        removed bases silently drop out.
        """
        if not new_path:
            # A session is read where it is: the file to read again is the
            # one open, unless a later version has been saved beside it.
            _cur = getattr(self, "_aaf_path", None) or ""
            _here = {"initialdir": os.path.dirname(_cur),
                     "initialfile": os.path.basename(_cur)} \
                if is_pt_session(_cur) and os.path.isfile(_cur) else {}
            new_path = filedialog.askopenfilename(
                title="Read again (the setup is kept)",
                filetypes=PT_SOURCE_TYPES, **_here)
        if not new_path or not os.path.isfile(new_path):
            return
        # Tracks may have been added or renamed since: ask again, with the
        # ones in use ticked.
        self._aaf_pt_ask = is_pt_session(new_path)
        if not getattr(self, "_aaf_data", None):
            # No current setup to preserve — behave like a normal load.
            self._aaf_load(new_path)
            return

        old_sources = set(getattr(self, "_aaf_sources", []) or [])
        try:
            saved = self._aaf_build_setup_data()
        except Exception as e:
            messagebox.showerror("Reimport error",
                                 "Could not capture current setup:\n{}".format(e))
            return

        # Override the AAF path in the snapshot so the restored setup (and
        # the next save) point at the new file, not the old.
        saved["aaf"] = os.path.abspath(new_path)

        # Apply the snapshot AFTER Step 2 has been rebuilt for the new AAF
        # -- the same deferred path Open Session uses -- not synchronously
        # onto the page that _aaf_load is about to tear down.  Quick-saves
        # keep going to the project's setup file: _aaf_load clears
        # _aaf_saved_path for a fresh AAF, and the pending path re-arms it
        # once the restore has run.  The baseline is NOT marked clean: the
        # setup on disk still names the old AAF.
        self._pending_aaf_setup         = saved
        self._pending_aaf_saved_path    = getattr(self, "_aaf_saved_path", None)
        self._pending_mark_saved        = False
        self._pending_aaf_after_restore = (
            lambda old=old_sources: self._aaf_reimport_report(old))

        self._aaf_load(new_path)
        # On failure _aaf_load surfaced the error and cleared the pending
        # state; the current setup is untouched.

    def _aaf_reimport_report(self, old_sources):
        """Summarise a completed reimport: which sources kept their state,
        which are new (need assignment), which dropped out."""
        new_sources = set(getattr(self, "_aaf_sources", []) or [])
        common  = old_sources & new_sources
        added   = new_sources - old_sources
        removed = old_sources - new_sources

        _lines = [
            "AAF reimported.  Setup preserved for shared sources.",
            "",
            "  Kept:    {} source{}".format(len(common), "s" if len(common) != 1 else ""),
            "  Added:   {} source{}".format(len(added),  "s" if len(added)  != 1 else ""),
            "  Removed: {} source{}".format(len(removed), "s" if len(removed) != 1 else ""),
        ]
        if added:
            _lines.append("")
            _lines.append("  New (needs assignment):")
            for _b in sorted(added)[:8]:
                _lines.append("    \u2022 " + _b)
            if len(added) > 8:
                _lines.append("    \u2026 and {} more".format(len(added) - 8))
        if removed:
            _lines.append("")
            _lines.append("  Removed (state dropped):")
            for _b in sorted(removed)[:8]:
                _lines.append("    \u2022 " + _b)
            if len(removed) > 8:
                _lines.append("    \u2026 and {} more".format(len(removed) - 8))
        messagebox.showinfo("Reimport complete", "\n".join(_lines))

    def _aaf_step2(self):
        # Preserve pool state so Back → Next doesn't lose work
        _saved_vpaths = list(getattr(self, "_aaf_video_paths", []))
        _saved_apaths = list(getattr(self, "_aaf_audio_paths", []))
        self._clear()
        # Header row: step title on left, UNDO/REDO/CLEAN UP grouped on right
        _hdr = tk.Frame(self.body, bg=BG)
        _hdr.pack(fill="x", pady=(20, 6))
        tk.Frame(_hdr, bg=ACCENT, width=3, height=20).pack(side="left", padx=(0, 10))
        tk.Label(_hdr, text="STEP 2 \u2014 ASSIGN VIDEO MEDIA",
                 font=FL, bg=BG, fg=TEXT).pack(side="left", anchor="w")
        self._btn(_hdr, "CLEAN UP",
                  self._aaf_remove_unassigned, small=True).pack(side="right")
        self._btn(_hdr, "\u21b7 REDO",
                  self._aaf_sync_redo, small=True).pack(side="right", padx=(0, 4))
        self._btn(_hdr, "\u21b6 UNDO",
                  self._aaf_sync_undo, small=True).pack(side="right", padx=(0, 4))
        # Swap in a re-exported AAF while keeping every non-AAF piece
        # of the setup \u2014 pool, assignments, per-slot sync/offsets, hide
        # selections, seq params.  For the Pro-Tools-recut case where
        # only clip timing changed.
        self._btn(_hdr, "READ SESSION AGAIN\u2026"
                  if is_pt_session(getattr(self, "_aaf_path", ""))
                  else "REIMPORT AAF\u2026",
                  self._aaf_reimport, small=True).pack(side="right", padx=(0, 12))
        # Keyboard bindings (idempotent — safe to re-bind each visit)
        self.bind_all(keys.seq("<Control-z>"), lambda e: self._aaf_sync_undo())
        self.bind_all(keys.seq("<Control-y>"), lambda e: self._aaf_sync_redo())
        self.bind_all(keys.seq("<Control-Shift-Z>"),
                      lambda e: self._aaf_sync_redo())

        total_clips  = sum(len(t["clips"]) for t in self._aaf_data["tracks"])
        tk.Label(self.body,
                 text="{} clips \u00b7 {} tracks \u00b7 {} sources \u2014 "
                      "add video files below, then assign each source to its video.".format(
                          total_clips, len(self._aaf_data["tracks"]),
                          len(self._aaf_sources)),
                 font=FB, bg=BG, fg=SUB).pack(anchor="w", pady=(0, 10))

        # ── Progress bar and nav pinned to bottom so they're always visible ────
        self._aaf_prog_frame = tk.Frame(self.body, bg=BG)
        self._aaf_prog_frame.pack(side="bottom", fill="x", pady=(6, 0))
        self._aaf_prog_lbl = tk.Label(self._aaf_prog_frame, text="", font=FB,
                                      bg=BG, fg=SUB, anchor="w")
        self._aaf_prog_lbl.pack(fill="x", pady=(0, 3))
        self._aaf_prog_bar = _FlatProgressBar(self._aaf_prog_frame, height=4)
        self._aaf_prog_bar.pack(fill="x")
        self._aaf_prog_frame.pack_forget()   # hidden until build starts

        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8,0))
        self._aaf_build_btn = self._btn(nav, "BUILD XML  \u2192", self._aaf_build,
                                        color=ACCENT)
        self._aaf_build_btn.pack(side="right")

        # ── Scrollable content area fills remaining space ─────────────────────
        sf = self._scroll_frame(self.body)

        # ── Video file pool (collapsible) ──────────────────────────────────────
        pool_frame = tk.Frame(sf, bg=SURF,
                              highlightbackground=BORDER, highlightthickness=1)
        pool_frame.pack(fill="x", pady=(0,8), padx=2)

        v_body = tk.Frame(pool_frame, bg=SURF)   # collapsible content
        v_open = [False]

        ph = tk.Frame(pool_frame, bg=SURF, cursor="hand2")
        ph.pack(fill="x", padx=12, pady=(10,4))

        v_arrow = tk.Label(ph, text="\u25b6",
                           font=FB, bg=SURF, fg=ACCENT, cursor="hand2")
        v_arrow.pack(side="left", padx=(0, 6))
        tk.Label(ph, text="VIDEO FILES", font=FL, bg=SURF, fg=ACCENT,
                 cursor="hand2").pack(side="left")
        self._aaf_count_lbl = tk.Label(ph, text="0 files", font=FB, bg=SURF, fg=SUB)
        self._aaf_count_lbl.pack(side="right")
        self._btn(ph, "\u21bb REFRESH", self._aaf_refresh_pool,
                  small=True).pack(side="right", padx=(0, 4))
        self._btn(ph, "+ BROWSE FOLDER", self._aaf_browse_folder,
                  small=True).pack(side="right", padx=(0, 4))
        self._btn(ph, "+ BROWSE FILES",  self._aaf_browse_files,
                  small=True).pack(side="right", padx=(0, 4))

        def _toggle_vpool(arr=v_arrow, body=v_body, state=v_open):
            if state[0]:
                body.pack_forget()
                arr.config(text="\u25b6")
                state[0] = False
            else:
                self._aaf_pool_fill("video")
                body.pack(fill="x")
                arr.config(text="\u25bc")
                state[0] = True

        for w in (ph, v_arrow):
            w.bind("<Button-1>", lambda e: _toggle_vpool())

        # Body starts collapsed, and its rows are not made until it is
        # opened (_aaf_pool_fill): a pool of 800 recordings is 3,000
        # controls nobody may ever look at, a second of every visit here.
        self._aaf_pool_shown  = set()
        self._aaf_video_paths = []
        self._aaf_video_rows  = {}   # full path → row Frame (identity, not label text)
        # Pool-scoped tools live inside the drawer so they only show when open
        v_tools = tk.Frame(v_body, bg=SURF)
        v_tools.pack(fill="x", padx=12, pady=(0, 6))
        self._btn(v_tools, "\u26d3 JOIN SPLIT", self._aaf_join_split_dialog,
                  small=True).pack(side="right")

        self._aaf_file_list   = tk.Frame(v_body, bg=SURF)
        self._aaf_file_list.pack(fill="x", padx=12)

        self._aaf_status_lbl = tk.Label(v_body, text="", font=FB, bg=SURF, fg=SUB)
        self._aaf_status_lbl.pack(anchor="w", padx=12, pady=(4, 10))

        if HAS_DND:
            for w in [pool_frame, ph]:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>",
                           lambda e: self._aaf_add_video_batch(engines.parse_dnd(e.data)))

        # ── Reference audio pool (collapsible) ────────────────────────────────
        apool_frame = tk.Frame(sf, bg=SURF,
                               highlightbackground=BORDER, highlightthickness=1)
        apool_frame.pack(fill="x", pady=(0, 8), padx=2)

        a_body = tk.Frame(apool_frame, bg=SURF)   # collapsible content
        a_open = [False]

        aph = tk.Frame(apool_frame, bg=SURF, cursor="hand2")
        aph.pack(fill="x", padx=12, pady=(10, 4))

        a_arrow = tk.Label(aph, text="\u25b6",
                           font=FB, bg=SURF, fg=ACCENT, cursor="hand2")
        a_arrow.pack(side="left", padx=(0, 6))
        tk.Label(aph, text="REFERENCE AUDIO FILES", font=FL, bg=SURF, fg=ACCENT,
                 cursor="hand2").pack(side="left")
        tk.Label(aph, text="  (camera / scratch audio for dual-system sync \u2014 optional)",
                 font=FB, bg=SURF, fg=SUB).pack(side="left")
        self._aaf_audio_count_lbl = tk.Label(aph, text="0 files", font=FB,
                                             bg=SURF, fg=SUB)
        self._aaf_audio_count_lbl.pack(side="right")
        self._btn(aph, "\u21bb REFRESH", self._aaf_refresh_pool,
                  small=True).pack(side="right", padx=(0, 4))
        self._btn(aph, "+ BROWSE FOLDER", self._aaf_browse_audio_folder,
                  small=True).pack(side="right", padx=(0, 4))
        self._btn(aph, "+ BROWSE FILES",  self._aaf_browse_audio_files,
                  small=True).pack(side="right", padx=(0, 4))

        def _toggle_apool(arr=a_arrow, body=a_body, state=a_open):
            if state[0]:
                body.pack_forget()
                arr.config(text="\u25b6")
                state[0] = False
            else:
                self._aaf_pool_fill("audio")
                body.pack(fill="x")
                arr.config(text="\u25bc")
                state[0] = True

        for w in (aph, a_arrow):
            w.bind("<Button-1>", lambda e: _toggle_apool())

        # Body starts collapsed
        self._aaf_audio_paths     = []
        self._aaf_audio_rows      = {}   # full path → row Frame (sister of _aaf_video_rows)
        # Pool-scoped tools live inside the drawer so they only show when open
        a_tools = tk.Frame(a_body, bg=SURF)
        a_tools.pack(fill="x", padx=12, pady=(0, 6))
        self._btn(a_tools, "\u26d3 MIX TO REF", self._aaf_mix_reference_dialog,
                  small=True).pack(side="right")

        self._aaf_audio_file_list = tk.Frame(a_body, bg=SURF)
        self._aaf_audio_file_list.pack(fill="x", padx=12)

        # -- Restore the pool BEFORE the first row rebuild below -----------
        # The lists were emptied above (their row widgets went with the old
        # page).  _rebuild_aaf_source_rows resets any assignment whose
        # video is not in the pool, and the assignment-change trace then
        # wipes that source's sync (offset, state, lock).  Rebuilding
        # against the transiently-empty pool therefore cleared every sync
        # on each revisit -- Back from Step 1, and REIMPORT AAF -- while
        # auto-match re-assigned the videos by name afterwards, so only
        # the sync appeared to be lost.  Back-navigation takes priority
        # over prefetch.  Batch adds only; the fps probe and preset scan
        # run once the settings widgets exist (end of this method).
        _restore_v, _restore_a = _saved_vpaths, _saved_apaths
        if not (_restore_v or _restore_a):
            prefetch   = getattr(self, "_prefetch_aaf_media", [])
            _restore_v = [p for p in prefetch if is_video(p)]
            _restore_a = [p for p in prefetch if is_audio(p)]
        for _p in _restore_v:
            self._aaf_add_video(_p, _batch=True)
        for _p in _restore_a:
            self._aaf_add_audio(_p, _batch=True)
        _pool_restored = bool(_restore_v or _restore_a)
        _nv = len(self._aaf_video_paths)
        self._aaf_count_lbl.config(
            text="{} file{}".format(_nv, "s" if _nv != 1 else ""))
        _na = len(self._aaf_audio_paths)
        self._aaf_audio_count_lbl.config(
            text="{} file{}".format(_na, "s" if _na != 1 else ""))

        # -- Seed the pool with the AAF's own source media ------------------
        # Every clip's src_in is measured against a specific file, named in
        # the AAF.  When that file is on disk it is the only reference that
        # yields an offset in the right origin: a rendered nest starts
        # wherever the nest began inside the footage, so syncing against a
        # different recording of the same session gives a confident answer
        # in the wrong coordinate system.  Put it in the pool up front so it
        # is present and pre-selected rather than something to know about.
        _pool_ci = {os.path.normcase(os.path.abspath(_q))
                    for _q in self._aaf_audio_paths}
        for _p in dict.fromkeys(
                getattr(self, "_aaf_source_media", {}).values()):
            if not _p or not os.path.isfile(_p):
                continue
            _p = os.path.abspath(_p)
            if os.path.normcase(_p) in _pool_ci:
                continue
            self._aaf_add_audio(_p)
            _pool_ci.add(os.path.normcase(_p))

        if HAS_DND:
            for w in [apool_frame, aph]:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>",
                           lambda e: self._aaf_add_audio_batch(engines.parse_dnd(e.data)))

        # ── Per-source assignment dropdowns ────────────────────────────────────
        assign_frame = tk.Frame(sf, bg=SURF,
                                highlightbackground=BORDER, highlightthickness=1)
        assign_frame.pack(fill="x", pady=(0,8), padx=2)

        ah = tk.Frame(assign_frame, bg=SURF)
        ah.pack(fill="x", padx=12, pady=(10, 4))
        # (no redundant label before tabs)

        # ── Initialise page-mode var NOW so _make_tab can read it ─────────────
        if not hasattr(self, "_aaf_page_mode"):
            self._aaf_page_mode = tk.StringVar(value="assign")
        if not hasattr(self, "_aaf_sync_state_vars"):
            self._aaf_sync_state_vars = {}
        if not hasattr(self, "_aaf_sync_dot_labels"):
            self._aaf_sync_dot_labels = {}   # base → dot Label widget
        if not hasattr(self, "_aaf_qa_btns"):
            self._aaf_qa_btns = {}           # base → QA button widget
        if not hasattr(self, "_aaf_qa_playing"):
            self._aaf_qa_playing = None      # base currently being QA-played
        if not hasattr(self, "_aaf_needs_sync_vars"):
            self._aaf_needs_sync_vars = {}   # base → BooleanVar: "show on sync page"
        if not hasattr(self, "_aaf_sync_locked_vars"):
            self._aaf_sync_locked_vars = {}  # base → BooleanVar: sync frozen
        if not hasattr(self, "_aaf_ck_lbl_map"):
            self._aaf_ck_lbl_map = {}        # base → checkbox Label (for drag-select)
        if not hasattr(self, "_aaf_ck_container_map"):
            self._aaf_ck_container_map = {}  # base → row container Frame
        if not hasattr(self, "_aaf_drag_sync"):
            self._aaf_drag_sync = None       # drag state: {"start_idx", "target", "last_idx"}
        if not hasattr(self, "_aaf_confirm_btns"):
            self._aaf_confirm_btns = {}      # base → confirm Label widget
        if not hasattr(self, "_aaf_lock_btns"):
            self._aaf_lock_btns = {}         # base → lock Label widget
        if not hasattr(self, "_aaf_hidden_sources"):
            self._aaf_hidden_sources = set()  # sources hidden by user (reversible)

        # ── Column order (persists across rebuilds; widths computed in _rebuild) ─
        if not hasattr(self, "_aaf_col_order"):
            self._aaf_col_order = ["video", "tracks"]  # Source|Video|Track|Sync|hide

        # ── Page toggle: ASSIGN  /  SYNC ──────────────────────────────────────
        tab_frame = tk.Frame(ah, bg=SURF)
        tab_frame.pack(side="left", padx=(4, 0))
        self._aaf_assign_tab_btn = None
        self._aaf_sync_tab_btn   = None

        def _make_tab(parent, label, mode):
            active  = self._aaf_page_mode.get() == mode
            bg      = ACCENT if active else SURF3
            fg      = BG     if active else SUB
            b = tk.Label(parent, text=label, font=FB, bg=bg, fg=fg,
                         cursor="hand2", padx=10, pady=2, bd=0,
                         highlightbackground=BORDER, highlightthickness=1)
            def _click(e, m=mode):
                self._aaf_page_mode.set(m)
                self._rebuild_aaf_source_rows()
            b.bind("<ButtonRelease-1>", _click)
            return b

        self._aaf_assign_tab_btn = _make_tab(tab_frame, "SOURCE ASSIGN", "assign")
        self._aaf_assign_tab_btn.pack(side="left")
        self._aaf_sync_tab_btn = _make_tab(tab_frame, "SOURCE SYNC", "sync")
        self._aaf_sync_tab_btn.pack(side="left", padx=(2, 0))

        # Undo / Redo — only meaningful on the SYNC page
        if not hasattr(self, "_sync_undo_stack"):
            self._sync_undo_stack = []
            self._sync_redo_stack = []

        # Column headers (rebuilt by _rebuild_aaf_source_rows)
        self._aaf_col_hdr_frame = tk.Frame(assign_frame, bg=SURF)
        self._aaf_col_hdr_frame.pack(fill="x", padx=12, pady=(2, 0))

        self._aaf_assign_frame = tk.Frame(assign_frame, bg=SURF)
        self._aaf_assign_frame.pack(fill="x", padx=12, pady=(0,10))
        # Preserve assignment state across back-navigation; only init on first visit
        if not hasattr(self, "_aaf_source_file_vars"):
            self._aaf_source_file_vars       = {}
        if not hasattr(self, "_aaf_source_sync_vars"):
            self._aaf_source_sync_vars       = {}
        if not hasattr(self, "_aaf_source_syncaudio_vars"):
            self._aaf_source_syncaudio_vars  = {}
        if not hasattr(self, "_aaf_source_audio_disp_vars"):
            self._aaf_source_audio_disp_vars = {}
        if not hasattr(self, "_aaf_source_offset_vars"):
            self._aaf_source_offset_vars     = {}
        if not hasattr(self, "_aaf_source_sync_label_vars"):
            self._aaf_source_sync_label_vars = {}
        if not hasattr(self, "_aaf_source_slot_counts"):
            self._aaf_source_slot_counts = {}   # base → int (default 1)
        if not hasattr(self, "_aaf_source_extra_vars"):
            self._aaf_source_extra_vars = {}    # base → list of StringVars (slots 2..N)
        # ── Per-slot state parallel to _aaf_source_extra_vars ──────────
        # Each list holds one entry per SLOT (index 0 = slot 1 = the
        # same value as the shared scalar _aaf_source_{sync,syncaudio,
        # offset}_vars[base]; indices 1..N-1 hold slot 2..N).  Kept in
        # lock-step with _aaf_source_extra_vars length by
        # _aaf_update_slot_count.  The scalar readers at ~997, 1276,
        # 1426, 2607, 3051 keep working (they see slot-1's value) until
        # Slice B rewires the UI and Slice C rewires the exporter.
        if not hasattr(self, "_aaf_source_sync_extra_vars"):
            self._aaf_source_sync_extra_vars      = {}  # base → [BooleanVar, ...]
        if not hasattr(self, "_aaf_source_syncaudio_extra_vars"):
            self._aaf_source_syncaudio_extra_vars = {}  # base → [StringVar,  ...]
        if not hasattr(self, "_aaf_source_offset_extra_vars"):
            self._aaf_source_offset_extra_vars    = {}  # base → [StringVar,  ...]
        if not hasattr(self, "_aaf_source_multi_mode_vars"):
            # StringVar per source; "simultaneous" | "sequential".
            # Only meaningful when slot_count > 1.  Default
            # "simultaneous" preserves post-a94bac2 stacking semantics
            # so anyone with a saved-since-a94bac2 session gets the
            # same export they had before.
            self._aaf_source_multi_mode_vars      = {}
        self._aaf_reset_pages()    # the old page's widgets went with _clear()
        # Close any sync preview dialogs left open from a previous visit
        for _dlg in getattr(self, "_aaf_sync_previews", {}).values():
            try: _dlg.close()
            except Exception: pass
        self._aaf_sync_previews = {}

        self._rebuild_aaf_source_rows()

        # ── Settings ───────────────────────────────────────────────────────────
        settings_frame = tk.Frame(sf, bg=SURF,
                                  highlightbackground=BORDER, highlightthickness=1)
        settings_frame.pack(fill="x", pady=(0,8), padx=2)

        sh = tk.Frame(settings_frame, bg=SURF)
        sh.pack(fill="x", padx=12, pady=(10,6))
        tk.Label(sh, text="SETTINGS", font=FL, bg=SURF, fg=ACCENT).pack(side="left")

        row_grp = tk.Frame(settings_frame, bg=SURF)
        row_grp.pack(anchor="w", padx=12, pady=(0,4))
        tk.Label(row_grp, text="Video tracks:", font=FB, bg=SURF, fg=TEXT,
                 width=18, anchor="w").pack(side="left")
        # Persist across revisits (Back / Next) like the other settings.
        if not hasattr(self, "_aaf_group_var"):
            self._aaf_group_var = tk.StringVar(value="single")
        for val, lbl in [("single",    "Consolidate to one video track"),
                         ("by_source", "Group by source video file"),
                         ("by_track",  "Group by audio track"),
                         ("custom",    "Custom track map")]:
            tk.Radiobutton(row_grp, text=lbl, variable=self._aaf_group_var, value=val,
                           font=FB, bg=SURF, fg=TEXT, activebackground=SURF,
                           selectcolor=BG).pack(side="left", padx=(0,14))

        # ── Custom track map: one row per camera (source x slot) ──────────
        # One narrator shot on the same three cameras over two days is two
        # AAF sources, and "group by source video file" gives each day its
        # own stack: 6 video and 8 audio tracks where the editor wants 3
        # and 4.  Here each camera is pointed at a track by name; cameras
        # that share a video track share its clip-audio and camera-audio
        # tracks too, because the build keys all three by that name.
        self._aaf_track_map_frame = tk.Frame(settings_frame, bg=SURF)
        if not hasattr(self, "_aaf_track_map_vars"):
            self._aaf_track_map_vars = {}   # (base, slot) -> StringVar "Video N"

        def _show_track_map(*_):
            try:
                if self._aaf_group_var.get() == "custom":
                    self._aaf_build_track_map_panel()
                    if not self._aaf_track_map_frame.winfo_ismapped():
                        self._aaf_track_map_frame.pack(
                            anchor="w", padx=12, pady=(0, 6), fill="x",
                            after=row_grp)
                else:
                    self._aaf_track_map_frame.pack_forget()
            except tk.TclError:
                pass
        for _tr in list(self._aaf_group_var.trace_info()):
            if _tr[0] == "write":
                try: self._aaf_group_var.trace_remove("write", _tr[1])
                except Exception: pass
        self._aaf_group_var.trace_add("write", _show_track_map)
        _show_track_map()

        # ── Sequence settings (preset + editable resolution/fps) ──────────────
        if not hasattr(self, "_aaf_preset_var"):
            self._aaf_preset_var = tk.StringVar(value="Detect from media")
        if not hasattr(self, "_aaf_fps_var"):
            self._aaf_fps_var = tk.StringVar(value="29.97")
        if not hasattr(self, "_aaf_seq_w_var"):
            self._aaf_seq_w_var = tk.StringVar(value="")
        if not hasattr(self, "_aaf_seq_h_var"):
            self._aaf_seq_h_var = tk.StringVar(value="")

        def _on_preset_change(*_):
            name = self._aaf_preset_var.get()
            # Fixed preset?
            if name in _AAF_PRESET_LOOKUP:
                pw, ph, pfps = _AAF_PRESET_LOOKUP[name]
                if pw is not None:
                    self._aaf_seq_w_var.set(str(pw))
                    self._aaf_seq_h_var.set(str(ph))
                    self._aaf_fps_var.set(
                        "{:.3f}".format(pfps).rstrip("0").rstrip("."))
                elif name == "Detect from media":
                    self._aaf_seq_w_var.set("")
                    self._aaf_seq_h_var.set("")
                    self._aaf_schedule_detect_fps()
                # "Custom" — leave fields untouched so user can type freely
                return
            # Detected-from-source entry?
            detected = getattr(self, "_aaf_detected_presets", {})
            if name in detected:
                pw, ph, pfps = detected[name]
                self._aaf_seq_w_var.set(str(pw))
                self._aaf_seq_h_var.set(str(ph))
                self._aaf_fps_var.set(
                    "{:.3f}".format(pfps).rstrip("0").rstrip("."))

        self._aaf_preset_var.trace_add("write", _on_preset_change)

        row_preset = tk.Frame(settings_frame, bg=SURF)
        row_preset.pack(anchor="w", padx=12, pady=(0, 4))
        tk.Label(row_preset, text="Sequence Preset:", font=FB, bg=SURF, fg=TEXT,
                 width=18, anchor="w").pack(side="left")
        self._aaf_preset_dd = _FlatDropdown(row_preset, self._aaf_preset_var,
                                            [p[0] for p in _AAF_SEQ_PRESETS],
                                            font=FB, width=26)
        self._aaf_preset_dd.pack(side="left")

        row_fps = tk.Frame(settings_frame, bg=SURF)
        row_fps.pack(anchor="w", padx=12, pady=(0, 10))
        tk.Label(row_fps, text="Resolution / FPS:", font=FB, bg=SURF, fg=TEXT,
                 width=18, anchor="w").pack(side="left")
        tk.Entry(row_fps, textvariable=self._aaf_seq_w_var,
                 font=FB, bg=SURF2, fg=TEXT, insertbackground=TEXT,
                 relief="flat", width=5).pack(side="left")
        tk.Label(row_fps, text=" × ", font=FB, bg=SURF, fg=SUB).pack(side="left")
        tk.Entry(row_fps, textvariable=self._aaf_seq_h_var,
                 font=FB, bg=SURF2, fg=TEXT, insertbackground=TEXT,
                 relief="flat", width=5).pack(side="left")
        tk.Label(row_fps, text="   FPS:", font=FB, bg=SURF, fg=TEXT).pack(side="left", padx=(10, 4))
        tk.Entry(row_fps, textvariable=self._aaf_fps_var,
                 font=FB, bg=SURF2, fg=TEXT, insertbackground=TEXT,
                 relief="flat", width=8).pack(side="left")
        tk.Label(row_fps, text="  (auto-filled from preset; edit to override)",
                 font=FB, bg=SURF, fg=SUB).pack(side="left")

        # ── Stereo mix (optional full-sequence audio track) ───────────────────
        mix_frame = tk.Frame(sf, bg=SURF,
                             highlightbackground=BORDER, highlightthickness=1)
        mix_frame.pack(fill="x", pady=(0, 8), padx=2)

        mh = tk.Frame(mix_frame, bg=SURF)
        mh.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(mh, text="STEREO MIX", font=FL, bg=SURF, fg=ACCENT).pack(side="left")
        tk.Label(mh, text="  (optional — full-sequence stereo mix that syncs to picture)",
                 font=FB, bg=SURF, fg=SUB).pack(side="left")

        if not hasattr(self, "_aaf_mix_var"):
            self._aaf_mix_var = tk.StringVar(value="")
        # If audio files were prefetched before this step rendered, scan them
        # now for a FOR VID file and pre-fill the mix field if it's still empty.
        if not self._aaf_mix_var.get():
            for _p in self._aaf_audio_paths:
                if "FOR VID" in os.path.basename(_p).upper():
                    self._aaf_mix_var.set(_p)
                    break

        mix_body = tk.Frame(mix_frame, bg=SURF)
        mix_body.pack(fill="x", padx=12, pady=(0, 10))

        mix_disp = tk.Label(mix_body, textvariable=self._aaf_mix_var,
                            font=FB, bg=SURF2, fg=TEXT, anchor="w",
                            relief="flat", padx=8, pady=4)
        mix_disp.pack(fill="x", pady=(0, 6))

        mix_btn_row = tk.Frame(mix_body, bg=SURF)
        mix_btn_row.pack(anchor="w")
        self._btn(mix_btn_row, "+ BROWSE MIX FILE", self._aaf_browse_mix,
                  small=True).pack(side="left", padx=(0, 8))
        self._btn(mix_btn_row, "✕ CLEAR", lambda: self._aaf_mix_var.set(""),
                  small=True).pack(side="left")

        if HAS_DND:
            mix_frame.drop_target_register(DND_FILES)
            mix_frame.dnd_bind("<<Drop>>",
                               lambda e: self._aaf_set_mix(engines.parse_dnd(e.data)))

        # ── Camera audio option ───────────────────────────────────────────────
        if not hasattr(self, "_aaf_cam_audio_var"):
            self._aaf_cam_audio_var = tk.BooleanVar(value=False)
        cam_row = tk.Frame(sf, bg=SURF)
        cam_row.pack(fill="x", padx=14, pady=(0, 8))
        tk.Checkbutton(cam_row, text="Include camera audio from video files",
                       variable=self._aaf_cam_audio_var,
                       font=FB, bg=SURF, fg=TEXT, selectcolor=SURF2,
                       activebackground=SURF, activeforeground=TEXT,
                       relief="flat", bd=0).pack(side="left")

        # ── Video-gap closing ───────────────────────────────────────────
        # An audio edit (a cut breath, a removed stumble) leaves a short hole
        # that picture never asked for.  Closing it grows the video on either
        # side toward the middle — half the hole each — so the cut lands
        # where the hole was.  Audio placement is untouched.  Holes at a
        # SOURCE CHANGE are authored cuts, so they need the second box.
        if not hasattr(self, "_aaf_close_gaps_var"):
            self._aaf_close_gaps_var = tk.BooleanVar(value=False)
        if not hasattr(self, "_aaf_close_gaps_secs_var"):
            self._aaf_close_gaps_secs_var = tk.StringVar(value="0.3")
        if not hasattr(self, "_aaf_close_gaps_src_var"):
            self._aaf_close_gaps_src_var = tk.BooleanVar(value=False)

        # ── A take that runs on ─────────────────────────────────────────
        # Sound cut out of a take with nothing moved (a breath silenced)
        # leaves a hole in the audio only: the picture plays through it as
        # one clip, however long the hole.
        if not hasattr(self, "_aaf_join_var"):
            self._aaf_join_var = tk.BooleanVar(value=True)
        join_row = tk.Frame(sf, bg=SURF)
        join_row.pack(fill="x", padx=14, pady=(0, 2))
        tk.Checkbutton(join_row,
                       text="Continuous video where possible  (no black where "
                            "sound was cut out of a take)",
                       variable=self._aaf_join_var,
                       font=FB, bg=SURF, fg=TEXT, selectcolor=SURF2,
                       activebackground=SURF, activeforeground=TEXT,
                       relief="flat", bd=0).pack(side="left")

        gap_row = tk.Frame(sf, bg=SURF)
        gap_row.pack(fill="x", padx=14, pady=(0, 2))
        tk.Checkbutton(gap_row, text="Close video gaps up to:",
                       variable=self._aaf_close_gaps_var,
                       font=FB, bg=SURF, fg=TEXT, selectcolor=SURF2,
                       activebackground=SURF, activeforeground=TEXT,
                       relief="flat", bd=0).pack(side="left")
        tk.Entry(gap_row, textvariable=self._aaf_close_gaps_secs_var,
                 font=FB, bg=SURF2, fg=TEXT, insertbackground=TEXT,
                 relief="flat", width=4, justify="center").pack(side="left",
                                                               padx=(2, 5))
        tk.Label(gap_row, text="sec", font=FB, bg=SURF, fg=SUB).pack(side="left")

        src_row = tk.Frame(sf, bg=SURF)
        src_row.pack(fill="x", padx=14, pady=(0, 8))
        self._aaf_close_gaps_src_ck = tk.Checkbutton(
            src_row, text="Including gaps at a source change",
            variable=self._aaf_close_gaps_src_var,
            font=FB, bg=SURF, fg=TEXT, selectcolor=SURF2,
            activebackground=SURF, activeforeground=TEXT,
            disabledforeground=SUB, relief="flat", bd=0)
        self._aaf_close_gaps_src_ck.pack(side="left", padx=(26, 0))

        def _sync_gap_sub(*_):
            # Greys out the sub-option while gap closing is off.  Re-entering
            # Step 2 re-points the widget, so a stale trace is harmless.
            try:
                self._aaf_close_gaps_src_ck.config(
                    state="normal" if self._aaf_close_gaps_var.get()
                    else "disabled")
            except Exception:
                pass
        self._aaf_close_gaps_var.trace_add("write", _sync_gap_sub)
        _sync_gap_sub()

        # The pool was restored before the row rebuild (see above); these
        # are the follow-ups _aaf_add_video_batch would have run, deferred
        # until the preset dropdown and fps field they write to exist.
        if _pool_restored:
            self._aaf_schedule_detect_fps()
            self._aaf_update_seq_presets()

    # Palette of subtle background tints — one per assigned video file.
    # Unassigned rows use a warm amber tint so they stand out immediately.
    _ASSIGN_PALETTE  = ["#162b16", "#16162b", "#2b1616",
                        "#2b2516", "#162b2b", "#261626"]
    _UNASSIGNED_ROW  = "#2a1a08"

    def _aaf_pool_label(self, path, pool):
        """Collision-free display label for `path` against a given media
        pool (list of full paths).  Used as the STABLE 1:1 key for the
        path everywhere the pool is shown or resolved (dropdown options,
        the assignment picker, and every {label: path} resolution map
        for sync / align / QA / build).

        The bare basename is NOT a safe key: multicam shoots routinely
        name files identically on every card (C0001.MP4 on card A *and*
        card B; scratch.wav on every cam), and the pool dedups only by
        full path — so two distinct files share a basename.  A
        basename-keyed lookup then collapses them last-one-wins, and a
        source assigned card A's clip silently syncs/exports against
        card B's.  When (and only when) a basename collides in the pool,
        this disambiguates by parent folder, then by a stable index, so
        the returned label maps back to exactly one path.  With no
        collision the label IS the basename, so behaviour is unchanged
        for the common case."""
        labels = self._aaf_pool_labels(pool)
        if path in labels:
            return labels[path]
        bn = basename(path)                 # a file the pool does not hold
        twins = [p for p in pool if basename(p) == bn]
        if len(twins) <= 1:
            return bn
        parent = os.path.basename(os.path.dirname(path)) or os.path.dirname(path)
        same_parent = [p for p in twins
                       if (os.path.basename(os.path.dirname(p))
                           or os.path.dirname(p)) == parent]
        if len(same_parent) > 1:
            # Parent folders also collide — fall back to a stable index
            # (position among the twins, which is deterministic for a
            # given pool ordering).
            return "{}  ·  {} ({})".format(bn, parent, twins.index(path) + 1)
        return "{}  ·  {}".format(bn, parent)

    def _aaf_pool_labels(self, pool):
        """{path: label} for every file in *pool*, worked out once per pool.

        A label is only unique against the whole pool, and working one out
        reads every other file's name.  Done per file that was the pool
        squared: with 800 recordings in it, over a million filename splits
        and three seconds, on every refresh of the source rows -- which
        follows nearly every click on this screen."""
        snap = tuple(pool)
        cache = self.__dict__.setdefault("_aaf_label_cache", {})
        labels = cache.get(snap)
        if labels is not None:
            return labels
        by_name = {}
        for p in snap:
            by_name.setdefault(basename(p), []).append(p)
        folder = lambda p: os.path.basename(os.path.dirname(p)) or os.path.dirname(p)
        labels = {}
        for bn, twins in by_name.items():
            if len(twins) == 1:
                labels[twins[0]] = bn
                continue
            shared = {}
            for p in twins:
                shared[folder(p)] = shared.get(folder(p), 0) + 1
            for i, p in enumerate(twins):
                if p in labels:
                    continue                # listed twice: its first place
                labels[p] = ("{}  ·  {} ({})".format(bn, folder(p), i + 1)
                             if shared[folder(p)] > 1
                             else "{}  ·  {}".format(bn, folder(p)))
        if len(cache) > 8:
            cache.clear()
        cache[snap] = labels
        return labels

    def _aaf_vid_label(self, path):
        """Collision-free display label for a video-pool path (see _aaf_pool_label)."""
        return self._aaf_pool_label(path, getattr(self, "_aaf_video_paths", []))

    def _aaf_aud_label(self, path):
        """Collision-free display label for an audio-pool path.

        Sister of _aaf_vid_label.  Without this, the reference-audio
        dropdown showed bare basenames and the on-change trace re-resolved
        the display string to a full path via a {basename: path} dict —
        when two pool files shared a basename (e.g. `scratch.wav` on every
        camera card) the dict collapsed last-one-wins and every source
        that picked that filename pointed at the SAME physical file.  The
        canonical full path is stored in _aaf_source_syncaudio_vars, so
        making the display label injective is what actually disambiguates
        the user's choice end-to-end."""
        return self._aaf_pool_label(path, getattr(self, "_aaf_audio_paths", []))

    # ── Source rows ─────────────────────────────────────────────────────────
    # A Step 2 page is 300+ widgets, and on Windows every Tk widget is a
    # native window: about 1-2 ms each to create, lay out and destroy.
    # Redrawing a whole page therefore froze the window for most of a
    # second -- and it happened on every SOURCE ASSIGN / SOURCE SYNC switch,
    # lock, accept, undo and reference change.  So each page is kept while
    # the other one is showing, and every row remembers the state it was
    # drawn from (_aaf_row_signature): a rebuild redraws only the rows whose
    # state changed, and a page is redrawn whole only when its shape -- which
    # rows, in what order, against which pools and columns -- changed
    # (_aaf_page_signature).

    # Widget registries filled by each page's rows.  In-place updaters
    # (sync results, lock icon, QA button...) look widgets up here, so a
    # page's entries live exactly as long as its rows.
    _AAF_PAGE_WIDGETS = {
        "assign": ("_aaf_vid_btn_labels", "_aaf_ctr_n_labels",
                   "_aaf_ctr_minus_btns", "_aaf_ck_lbl_map",
                   "_aaf_ck_container_map"),
        "sync":   ("_aaf_sync_btns", "_aaf_align_btns",
                   "_aaf_sync_dot_labels", "_aaf_qa_btns",
                   "_aaf_try_next_btns", "_aaf_confirm_btns",
                   "_aaf_lock_btns", "_aaf_aud_dur_labels",
                   "_aaf_offset_entry_vars"),
    }

    def _aaf_reset_pages(self):
        """Forget both pages.  For a fresh Step 2 screen: the widgets went
        with the old one."""
        self._aaf_pages = {}
        for names in self._AAF_PAGE_WIDGETS.values():
            for name in names:
                setattr(self, name, {})

    def _aaf_forget_page(self, mode):
        """Destroy *mode*'s page and drop its widget registries."""
        page = getattr(self, "_aaf_pages", {}).pop(mode, None)
        for name in self._AAF_PAGE_WIDGETS[mode]:
            reg = getattr(self, name, None)
            if reg is None:
                setattr(self, name, {})
            else:
                reg.clear()
        if page:
            for key in ("hdr", "rows_frame"):
                try:
                    page[key].destroy()
                except tk.TclError:
                    pass

    def _aaf_page_bases(self, mode):
        """The sources *mode*'s page shows, in display order."""
        hidden = getattr(self, "_aaf_hidden_sources", set())
        return [b for b in self._aaf_sources
                if b not in hidden
                and (mode != "sync" or self._aaf_needs_sync_vars[b].get())]

    def _aaf_page_signature(self, mode):
        """The shape of a page.  When it changes the page is redrawn whole."""
        sig = (mode, tuple(self._aaf_page_bases(mode)),
               tuple(self._aaf_video_paths), tuple(self._aaf_audio_paths),
               tuple(sorted(self._aaf_col_widths.items())))
        if mode == "assign":
            hidden = getattr(self, "_aaf_hidden_sources", set())
            sig += (tuple(getattr(self, "_aaf_col_order", ["video", "tracks"])),
                    getattr(self, "_aaf_sort_col", None),
                    getattr(self, "_aaf_sort_dir", "asc"),
                    tuple(b for b in self._aaf_sources if b in hidden))
        return sig

    def _aaf_row_signature(self, mode, base):
        """Everything *base*'s row on *mode*'s page is drawn from.  Parts of
        a row also update in place (a sync result, the lock icon, the state
        dot); those values are in here too, so a row an in-place update
        missed is redrawn rather than left wrong.  The vars a row binds to
        are in by identity: a replaced var leaves the old row bound to
        nothing."""
        sv = self._aaf_source_file_vars[base]
        sig = (id(sv), sv.get(), self._aaf_needs_sync_vars[base].get())
        if mode == "assign":
            return sig + (
                self._aaf_source_slot_counts.get(base, 1),
                tuple(ev.get() for ev in
                      self._aaf_source_extra_vars.get(base, [])))
        ov = self._aaf_source_offset_vars[base]
        return sig + (
            id(ov), ov.get(),
            self._aaf_sync_locked_vars[base].get(),
            self._aaf_sync_state_vars[base].get(),
            self._aaf_source_syncaudio_vars[base].get(),
            self._aaf_source_sync_label_vars[base].get(),
            self._aaf_source_has_slate_vars[base].get(),
            tuple(getattr(self, "_aaf_source_sync_candidates", {}).get(base, [])),
            getattr(self, "_aaf_source_sync_cand_idx", {}).get(base, 0),
            getattr(self, "_aaf_qa_playing", None) == base)

    def _aaf_row_is_current(self, mode, base):
        """True when *base*'s row on *mode*'s page shows its state as it
        stands now."""
        page = getattr(self, "_aaf_pages", {}).get(mode)
        return (page is not None and base in page["rows"]
                and page["row_sigs"].get(base) == self._aaf_row_signature(mode, base))

    def _aaf_mark_row_current(self, mode, base):
        """Record that *base*'s row on *mode*'s page -- brought up to date
        in place by the caller -- shows its state as it stands now."""
        page = getattr(self, "_aaf_pages", {}).get(mode)
        if page is not None and base in page["rows"]:
            page["row_sigs"][base] = self._aaf_row_signature(mode, base)

    def _rebuild_aaf_source_rows(self, force=False):
        """Bring the current page's source rows in line with the state:
        rows whose state changed are redrawn, a page whose shape changed is
        redrawn whole, and a page switched back to is reused when nothing it
        shows has changed.  force=True redraws the whole page."""
        if not hasattr(self, "_aaf_pages"):
            self._aaf_reset_pages()
        self._aaf_drag_sync = None

        # Ensure vars exist even if called before full page init
        if not hasattr(self, "_aaf_page_mode"):
            self._aaf_page_mode = tk.StringVar(value="assign")
        if not hasattr(self, "_aaf_sync_state_vars"):
            self._aaf_sync_state_vars = {}

        # ── Auto-compute column widths from current content ────────────────────
        # Recomputes whenever _aaf_col_widths is absent OR the video path count has
        # changed (e.g. after loading a setup or browsing files).  Manual sash resizes
        # are preserved as long as the video pool doesn't change.
        _cur_vid_count = len(getattr(self, "_aaf_video_paths", []))
        _cur_aud_count = len(getattr(self, "_aaf_audio_paths", []))
        _cur_sentinel  = (_cur_vid_count, _cur_aud_count)
        if (not hasattr(self, "_aaf_col_widths") or
                getattr(self, "_aaf_col_widths_vid_count", (-1, -1)) != _cur_sentinel):
            # Derive per-character pixel width from the actual screen DPI so column
            # widths are correct at any Windows scaling level (96 → 192+ DPI).
            try:
                _dpi = self.winfo_fpixels('1i')           # pixels per inch
            except Exception:
                _dpi = 96.0
            _ppc = max(9, int(9.0 * _dpi / 96.0 + 0.9))  # px per char, round up

            _sources  = getattr(self, "_aaf_sources", [])
            _name_nat = max((len(b) for b in _sources), default=14) * _ppc + 40
            _trk_strs = [", ".join(sorted(getattr(self, "_aaf_source_tracks", {}).get(b, set())))
                         for b in _sources]
            _trk_nat  = max((len(t) for t in _trk_strs), default=8) * _ppc + 30
            _vid_fns  = [self._aaf_vid_label(p) for p in getattr(self, "_aaf_video_paths", [])]
            _vid_nat  = max((len(fn) for fn in _vid_fns), default=20) * _ppc + 80
            _aud_fns  = [basename(p) for p in getattr(self, "_aaf_audio_paths", [])]
            _aud_nat  = max((len(fn) for fn in _aud_fns), default=20) * _ppc + 40
            self._aaf_col_widths = {
                "name":   max(140, _name_nat),
                "tracks": min(max(60,  _trk_nat),  300),
                "video":  max(200, _vid_nat),
                "audio":  max(200, _aud_nat),
                "files":  82,
            }
            self._aaf_col_widths_vid_count = _cur_sentinel

        # ── Apply active column sort ───────────────────────────────────────────
        _sort_col = getattr(self, "_aaf_sort_col", None)
        _sort_dir = getattr(self, "_aaf_sort_dir", "asc")
        if _sort_col and hasattr(self, "_aaf_sources"):
            def _sort_key(b):
                if _sort_col == "name":
                    return b.lower()
                if _sort_col == "video":
                    return self._aaf_source_file_vars.get(
                        b, tk.StringVar(value="")).get().lower()
                if _sort_col == "tracks":
                    return ", ".join(sorted(
                        self._aaf_source_tracks.get(b, set()))).lower()
                return b.lower()
            self._aaf_sources.sort(key=_sort_key, reverse=(_sort_dir == "desc"))

        # ── Update tab button appearance ───────────────────────────────────────
        mode = self._aaf_page_mode.get()
        for btn, m in [(getattr(self, "_aaf_assign_tab_btn", None), "assign"),
                       (getattr(self, "_aaf_sync_tab_btn",   None), "sync")]:
            if btn:
                try:
                    active = (mode == m)
                    btn.config(bg=ACCENT if active else SURF3,
                               fg=BG     if active else SUB)
                except Exception:
                    pass

        # Ensure clip counts exist — may be absent if AAF was loaded before this
        # field was added, or if a setup was restored without a fresh AAF parse.
        if not hasattr(self, "_aaf_source_clip_counts") or not self._aaf_source_clip_counts:
            _cc = {}
            for _trk in getattr(self, "_aaf_data", {}).get("tracks", []):
                for _cl in _trk.get("clips", []):
                    _b = get_clip_base_name(_cl.get("clip_name", ""))
                    if _b:
                        _cc[_b] = _cc.get(_b, 0) + 1
            self._aaf_source_clip_counts = _cc

        ctx = self._aaf_row_context()
        for base in self._aaf_sources:
            self._aaf_init_source_state(base, ctx["options"])
        # Before drawing, so rows are drawn from the matched state.
        self._aaf_auto_match()

        sig  = self._aaf_page_signature(mode)
        page = self._aaf_pages.get(mode)
        try:
            alive = page is not None and bool(page["rows_frame"].winfo_exists())
        except tk.TclError:
            alive = False
        if force or not alive or page["sig"] != sig:
            self._aaf_build_page(mode, ctx, sig)
        else:
            for base, row in list(page["rows"].items()):
                if page["row_sigs"].get(base) != self._aaf_row_signature(mode, base):
                    self._aaf_build_source_row(page, mode, base, ctx, replace=row)
        self._aaf_show_page(mode)

        # The custom track map lists cameras by assignment and slot count;
        # redraw it when those changed.
        if getattr(self, "_aaf_group_var", None) is not None and \
                self._aaf_group_var.get() == "custom":
            try:
                if (not self._aaf_track_map_frame.winfo_children()
                        or self._aaf_track_map_signature()
                        != getattr(self, "_aaf_track_map_sig", None)):
                    self._aaf_build_track_map_panel()
            except tk.TclError:
                pass

        # If opened via the generic Open Session from the home screen, restore
        # any saved setup state that was stashed before navigating here.
        pending = getattr(self, "_pending_aaf_setup", None)
        if pending is not None:
            self._pending_aaf_setup = None
            after = getattr(self, "_pending_aaf_after_restore", None)
            self._pending_aaf_after_restore = None
            def _apply(d=pending, after=after):
                self._aaf_restore_setup(d)
                if after is not None:
                    after()
            self._ui(_apply)

    def _aaf_show_page(self, mode):
        """Show *mode*'s page; the other one stays built, out of sight."""
        for m, page in getattr(self, "_aaf_pages", {}).items():
            for key in ("hdr", "rows_frame"):
                w = page[key]
                try:
                    if m == mode:
                        if not w.winfo_manager():
                            w.pack(fill="x")
                    elif w.winfo_manager():
                        w.pack_forget()
                except tk.TclError:
                    pass

    def _aaf_build_page(self, mode, ctx, sig):
        """Draw *mode*'s page from scratch: column headers, a row per
        source, and the footer."""
        self._aaf_forget_page(mode)
        page = {"hdr":        tk.Frame(self._aaf_col_hdr_frame, bg=SURF),
                "rows_frame": tk.Frame(self._aaf_assign_frame, bg=SURF),
                "rows": {}, "row_sigs": {}, "sig": sig}
        self._aaf_pages[mode] = page
        self._aaf_build_page_header(page["hdr"], mode)
        bases = self._aaf_page_bases(mode)
        for base in bases:
            self._aaf_build_source_row(page, mode, base, ctx)

        # Show placeholder when SYNC page has nothing to display
        if mode == "sync" and not bases:
            tk.Label(page["rows_frame"],
                     text="No sources marked for sync.\n"
                          "Go to SOURCE ASSIGN and tick the sync checkbox on each source.",
                     font=FB, bg=SURF, fg=SUB, justify="center",
                     pady=20).pack(fill="x")

        # ── Hidden sources collapsible section (assign mode only) ─────────────
        if mode == "assign":
            self._aaf_build_hidden_section(page["rows_frame"])
        return page

    def _aaf_build_page_header(self, hdr, mode):
        """Column headers for *mode*'s page."""
        if mode == "assign":
            _col_widths = getattr(self, "_aaf_col_widths",
                                  {"name": 200, "tracks": 110, "video": 200})
            _col_order  = getattr(self, "_aaf_col_order",  ["video", "tracks"])

            # Sort indicator helper
            _sc = getattr(self, "_aaf_sort_col", None)
            _sd = getattr(self, "_aaf_sort_dir", "asc")
            def _sort_lbl(text, sort_key):
                if _sc == sort_key:
                    return text + (" \u25b2" if _sd == "asc" else " \u25bc")
                return text

            # SOURCE CLIP (click-to-sort, fixed width from content measurement)
            nf = tk.Frame(hdr, bg=SURF, width=_col_widths["name"], cursor="hand2")
            nf.pack_propagate(False)
            nf.pack(side="left", fill="y")
            _nl = tk.Label(nf, text=_sort_lbl("SOURCE CLIP", "name"),
                           font=FB, bg=SURF, fg=SUB, anchor="w", padx=4,
                           cursor="hand2")
            _nl.pack(fill="both", expand=True)
            for _w in (nf, _nl):
                _w.bind("<ButtonRelease-1>", lambda e: self._aaf_sort_by("name"))
            self._aaf_col_sash(hdr, "name", SURF)

            # Middle columns (click-to-sort only)
            for _col in _col_order:
                if _col == "tracks":
                    tf = tk.Frame(hdr, bg=SURF,
                                  width=_col_widths.get("tracks", 80),
                                  cursor="hand2")
                    tf.pack_propagate(False)
                    tf.pack(side="left", fill="y")
                    _th = tk.Label(tf, text=_sort_lbl("TRACK", "tracks"),
                                   font=FB, bg=SURF, fg=SUB,
                                   cursor="hand2", anchor="w", padx=4)
                    _th.pack(fill="both", expand=True)
                    for _w in (tf, _th):
                        _w.bind("<ButtonRelease-1>",
                                lambda e: self._aaf_sort_by("tracks"))
                    self._aaf_col_sash(hdr, "tracks", SURF)
                elif _col == "video":
                    vf = tk.Frame(hdr, bg=SURF,
                                  width=_col_widths.get("video", 200),
                                  cursor="hand2")
                    vf.pack_propagate(False)
                    vf.pack(side="left", fill="y")
                    _vh = tk.Label(vf, text=_sort_lbl("VIDEO FILE", "video"),
                                   font=FB, bg=SURF, fg=SUB,
                                   cursor="hand2", anchor="w", padx=4)
                    _vh.pack(fill="both", expand=True)
                    for _w in (vf, _vh):
                        _w.bind("<ButtonRelease-1>",
                                lambda e: self._aaf_sort_by("video"))
                    self._aaf_col_sash(hdr, "video", SURF)

            # FILES — dedicated column for multi-slot counter
            _ff = tk.Frame(hdr, bg=SURF,
                           width=_col_widths.get("files", 82))
            _ff.pack_propagate(False)
            _ff.pack(side="left", fill="y")
            tk.Label(_ff, text="FILES", font=FB, bg=SURF, fg=SUB,
                     anchor="center").pack(fill="both", expand=True)

            # SYNC and HIDE — left-packed immediately after last column
            tk.Label(hdr, text="SYNC", font=FB, bg=SURF, fg=SUB,
                     width=5, anchor="center").pack(side="left", padx=(6, 0))
            tk.Label(hdr, text="HIDE", font=FB, bg=SURF, fg=SUB,
                     width=5, anchor="center").pack(side="left", padx=(2, 0))

        else:
            _cw_s   = getattr(self, "_aaf_col_widths", {"name": 200, "audio": 260})
            _nw_s   = _cw_s.get("name", 200)
            _aw_s   = _cw_s.get("audio", 260)
            _ow_s   = 110   # offset column width — shared with rows

            # Global controls anchor far right (packed right-to-left)
            self._btn(hdr, "SYNC ALL",
                      self._aaf_sync_all, small=True).pack(side="right", padx=(0, 4))
            self._btn(hdr, "RESET ALL",
                      self._aaf_reset_all, small=True).pack(side="right", padx=(0, 4))
            self._btn(hdr, "UNLOCK ALL",
                      self._aaf_unlock_all, small=True).pack(side="right", padx=(0, 4))
            _chain = self._btn(hdr, "CHAIN PARTS",
                               self._aaf_chain_parts, small=True)
            _chain.pack(side="right", padx=(0, 4))
            self._tooltip(_chain,
                "Audio split into parts from one video (Part 1, 2, 3...):\n"
                "sync each part in turn, starting the next one where the\n"
                "last one ends.  Rows sharing a video are chained in\n"
                "file-name order; locked rows are kept as they are.")

            # SOURCE CLIP (left, fixed width)
            _snf = tk.Frame(hdr, bg=SURF, width=_nw_s)
            _snf.pack_propagate(False)
            _snf.pack(side="left", fill="y")
            tk.Label(_snf, text="\u25cf SOURCE CLIP", font=FB, bg=SURF, fg=SUB,
                     anchor="w", padx=4).pack(fill="both", expand=True)
            self._aaf_col_sash(hdr, "name", SURF)

            # REFERENCE AUDIO (left, fixed width)
            af = tk.Frame(hdr, bg=SURF, width=_aw_s)
            af.pack_propagate(False)
            af.pack(side="left", fill="y")
            tk.Label(af, text="REFERENCE AUDIO", font=FB, bg=SURF, fg=SUB,
                     anchor="w", padx=4).pack(fill="both", expand=True)
            self._aaf_col_sash(hdr, "audio", SURF)

            # OFFSET (left, fixed width)
            _sof = tk.Frame(hdr, bg=SURF, width=_ow_s)
            _sof.pack_propagate(False)
            _sof.pack(side="left", fill="y")
            tk.Label(_sof, text="OFFSET", font=FB, bg=SURF, fg=SUB,
                     anchor="w", padx=4).pack(fill="both", expand=True)

            # SYNC (remaining space)
            tk.Label(hdr, text="SYNC", font=FB, bg=SURF, fg=SUB,
                     anchor="w", padx=8).pack(side="left", fill="x", expand=True)

    def _aaf_row_context(self):
        """What every row of a page is drawn against: the pool options and
        the colour each assigned video gives its row."""
        options      = ["— no video —"] + [self._aaf_vid_label(p) for p in self._aaf_video_paths]
        aud_options  = ["— no audio —"] + [self._aaf_aud_label(p) for p in self._aaf_audio_paths]
        aud_by_name  = {self._aaf_aud_label(p): p for p in self._aaf_audio_paths}

        vid_fns   = [self._aaf_vid_label(p) for p in self._aaf_video_paths]
        vid_color = {fn: self._ASSIGN_PALETTE[i % len(self._ASSIGN_PALETTE)]
                     for i, fn in enumerate(vid_fns)}

        def _row_bg(sv_val):
            return vid_color.get(sv_val, self._UNASSIGNED_ROW)

        def _apply_color(container, color):
            try:
                if not container.winfo_exists():
                    return
            except Exception:
                return
            container.config(bg=color)
            def _recurse(w):
                if hasattr(w, "set_bg"):
                    w.set_bg(color)
                else:
                    try:    w.config(bg=color)
                    except: pass
                for child in w.winfo_children():
                    _recurse(child)
            _recurse(container)

        # Sync state dot colours
        _STATE_DOT = {"": SUB, "auto": WARN, "manual": SUCCESS}

        return {"options": options, "aud_options": aud_options,
                "row_bg": _row_bg, "apply_color": _apply_color,
                "state_dot": _STATE_DOT}

    def _aaf_init_source_state(self, base, options):
        """Create *base*'s persistent vars on first sight, and drop
        assignments whose file has left the pool."""
        # ── Persistent vars (survive rebuilds) ────────────────────────────
        if base not in self._aaf_source_file_vars:
            self._aaf_source_file_vars[base]       = tk.StringVar(value="— no video —")
        if base not in self._aaf_source_sync_vars:
            self._aaf_source_sync_vars[base]       = tk.BooleanVar(value=False)
        if base not in self._aaf_source_syncaudio_vars:
            # Default to the file the AAF measures this source's src_in
            # against.  A user pick overwrites it and survives rebuilds;
            # only a new AAF (which prunes these dicts) resets it.
            # is_media() gates pool membership, so a file the pool
            # would reject must not become the default either - that
            # would point the picker at something it cannot show.
            _dflt = getattr(self, "_aaf_source_media", {}).get(base, "")
            _dflt = os.path.abspath(_dflt) if (
                _dflt and os.path.isfile(_dflt)
                and is_media(_dflt)) else ""
            self._aaf_source_syncaudio_vars[base]  = tk.StringVar(
                value=_dflt)
        if base not in self._aaf_source_offset_vars:
            self._aaf_source_offset_vars[base]     = tk.StringVar(value="0.000")
        # Per-extra-slot parallels + multi-mode.  Empty lists / default
        # "simultaneous" are correct for the N=1 case; grown by
        # _aaf_update_slot_count when the user adds slots.
        if base not in getattr(self, "_aaf_source_sync_extra_vars", {}):
            self._aaf_source_sync_extra_vars[base]      = []
        if base not in getattr(self, "_aaf_source_syncaudio_extra_vars", {}):
            self._aaf_source_syncaudio_extra_vars[base] = []
        if base not in getattr(self, "_aaf_source_offset_extra_vars", {}):
            self._aaf_source_offset_extra_vars[base]    = []
        if base not in getattr(self, "_aaf_source_multi_mode_vars", {}):
            self._aaf_source_multi_mode_vars[base]      = tk.StringVar(
                value="simultaneous")
        if base not in self._aaf_source_sync_label_vars:
            self._aaf_source_sync_label_vars[base] = tk.StringVar(value="")
        if base not in self._aaf_sync_state_vars:
            self._aaf_sync_state_vars[base]        = tk.StringVar(value="")
        if base not in self._aaf_needs_sync_vars:
            self._aaf_needs_sync_vars[base]        = tk.BooleanVar(value=False)
        if base not in self._aaf_sync_locked_vars:
            self._aaf_sync_locked_vars[base]       = tk.BooleanVar(value=False)
        # Has-slate flag enables PHAT-weighted xcorr in Pass A, which
        # sharpens slate transient peaks instead of smearing them.
        if not hasattr(self, "_aaf_source_has_slate_vars"):
            self._aaf_source_has_slate_vars = {}
        if base not in self._aaf_source_has_slate_vars:
            self._aaf_source_has_slate_vars[base] = tk.BooleanVar(value=False)

        # Multi-slot state
        if not hasattr(self, "_aaf_source_slot_counts"):
            self._aaf_source_slot_counts = {}
        if not hasattr(self, "_aaf_source_extra_vars"):
            self._aaf_source_extra_vars = {}
        if base not in self._aaf_source_slot_counts:
            self._aaf_source_slot_counts[base] = 1
        if base not in self._aaf_source_extra_vars:
            self._aaf_source_extra_vars[base] = []
        _n_slots = self._aaf_source_slot_counts[base]
        # Trim extra_vars if count decreased
        del self._aaf_source_extra_vars[base][_n_slots - 1:]
        # Extend extra_vars if count increased
        while len(self._aaf_source_extra_vars[base]) < _n_slots - 1:
            self._aaf_source_extra_vars[base].append(
                tk.StringVar(value="— no video —"))

        sv = self._aaf_source_file_vars[base]
        if sv.get() not in options:
            sv.set("— no video —")
        # Extra slots likewise (they have no row widget of their own).
        for _slot_ev in self._aaf_source_extra_vars.get(base, []):
            if _slot_ev.get() not in options:
                _slot_ev.set("— no video —")
        # The SYNC page's reference picker replaces this with its own var;
        # until it is drawn, readers still find one per source.
        if base not in self._aaf_source_audio_disp_vars:
            cur_full = self._aaf_source_syncaudio_vars[base].get()
            self._aaf_source_audio_disp_vars[base] = tk.StringVar(
                value=self._aaf_aud_label(cur_full)
                if cur_full and cur_full in self._aaf_audio_paths
                else "— no audio —")

    def _aaf_build_source_row(self, page, mode, base, ctx, replace=None):
        """Draw *base*'s row on *mode*'s page -- in place of *replace*, the
        row it supersedes, when given."""
        page["row_sigs"][base] = self._aaf_row_signature(mode, base)
        container = self._aaf_draw_source_row(page["rows_frame"], mode, base, ctx)
        if replace is None:
            container.pack(fill="x", pady=2)
        else:
            # Lay the new row out before it takes the old one's place.  Packed
            # unsized, it starts out flat: the rows shrink, then grow back,
            # and each change of height runs up through every frame that
            # holds the rows -- each of which repaints all of its 300-odd
            # widgets on Windows.  Same size in, same size out, and only
            # the new row draws.
            container.update_idletasks()
            container.pack(fill="x", pady=2, before=replace)
            replace.destroy()
        page["rows"][base] = container
        return container

    def _aaf_draw_source_row(self, parent, mode, base, ctx):
        """Build *base*'s row widgets for *mode*'s page inside a new frame
        in *parent*, and return that frame unpacked."""
        aud_options  = ctx["aud_options"]
        _row_bg      = ctx["row_bg"]
        _apply_color = ctx["apply_color"]
        _STATE_DOT   = ctx["state_dot"]
        sv = self._aaf_source_file_vars[base]

        # ── Container — accent border when source is marked for sync ──────
        _is_sync = self._aaf_needs_sync_vars[base].get()
        bg = _row_bg(sv.get())
        container = tk.Frame(parent, bg=bg,
                             highlightbackground=ACCENT if _is_sync else BORDER,
                             highlightthickness=2 if _is_sync else 1)

        row1 = tk.Frame(container, bg=bg)
        row1.pack(fill="x", padx=6, pady=(4, 0))

        if mode == "assign":
            # ── ASSIGN mode: SOURCE | VIDEO | PT TRACK | SYNC | hide ────
            _col_widths = getattr(self, "_aaf_col_widths",
                                  {"name": 200, "tracks": 110, "video": 200})
            _col_order  = getattr(self, "_aaf_col_order",  ["video", "tracks"])

            # Left side: name | video | tracks | SYNC | HIDE
            nf = tk.Frame(row1, bg=bg, width=_col_widths["name"])
            nf.pack_propagate(False)
            nf.pack(side="left", fill="y")
            name_lbl = tk.Label(nf, text=base, font=FB, bg=bg, fg=TEXT,
                                anchor="w")
            name_lbl.pack(fill="x")
            self._tooltip(name_lbl, base)

            # Middle columns in stored order
            tracks_str = ", ".join(sorted(self._aaf_source_tracks.get(base, set())))
            for _col in _col_order:
                if _col == "tracks":
                    tf = tk.Frame(row1, bg=bg,
                                  width=_col_widths.get("tracks", 110))
                    tf.pack_propagate(False)
                    tf.pack(side="left", fill="y", padx=(1, 0))
                    tk.Label(tf, text=tracks_str, font=FB, bg=bg, fg=SUB,
                             anchor="w").pack(fill="x")
                elif _col == "video":
                    _n_slots2  = self._aaf_source_slot_counts.get(base, 1)
                    _extra_evs = self._aaf_source_extra_vars.get(base, [])
                    _n_filled2 = (1 if sv.get() != "— no video —" else 0) + sum(
                        1 for _ev in _extra_evs if _ev.get() != "— no video —")
                    _partial2  = _n_slots2 > 1 and _n_filled2 < _n_slots2

                    # Build button label text
                    if _n_slots2 == 1:
                        _vid_lbl_txt = sv.get()
                    else:
                        _clip_cnt2 = getattr(self, "_aaf_source_clip_counts", {}).get(base, 0)
                        _vid_lbl_txt = "{}/{} files".format(_n_filled2, _n_slots2)
                        if _clip_cnt2 > 0:
                            _vid_lbl_txt += "  ·  {} clips".format(_clip_cnt2)

                    vrf = tk.Frame(row1, bg=bg,
                                   width=_col_widths.get("video", 200))
                    vrf.pack_propagate(False)
                    vrf.pack(side="left", fill="y", padx=(1, 0))

                    # Multi-select button (replaces _FlatDropdown)
                    _vid_btn_frame = tk.Frame(
                        vrf, bg=SURF3,
                        highlightbackground=BORDER, highlightthickness=1,
                        cursor="hand2")
                    _vid_btn_frame.pack(fill="x")
                    _vid_btn_lbl = tk.Label(
                        _vid_btn_frame,
                        text=_vid_lbl_txt,
                        font=FB, bg=SURF3,
                        fg=WARN if _partial2 else (SUB if sv.get() == "— no video —" else TEXT),
                        anchor="w", padx=6, pady=3)
                    _vid_btn_lbl.pack(side="left", fill="x", expand=True)
                    tk.Label(_vid_btn_frame, text="\u25bc", font=(_SANS, 7),
                             bg=SURF3, fg=SUB, padx=4).pack(side="right")
                    # Store ref for in-place update (avoids full rebuild on popup apply)
                    self._aaf_vid_btn_labels[base] = _vid_btn_lbl

                    def _open_ms(e, b=base, w=_vid_btn_frame):
                        self._aaf_open_video_multiselect(b, w)
                    _vid_btn_frame.bind("<ButtonRelease-1>", _open_ms)
                    _vid_btn_lbl.bind("<ButtonRelease-1>",   _open_ms)

            # ── FILES column: dedicated counter [−] N [+] ─────────────────
            _n_slots   = self._aaf_source_slot_counts.get(base, 1)
            _extra_evs = self._aaf_source_extra_vars.get(base, [])
            _n_filled  = (1 if sv.get() != "— no video —" else 0) + sum(
                1 for _ev in _extra_evs if _ev.get() != "— no video —")
            _partial   = _n_slots > 1 and _n_filled < _n_slots
            _clip_cnt  = getattr(self, "_aaf_source_clip_counts", {}).get(base, 0)

            _files_col = tk.Frame(row1, bg=bg,
                                  width=_col_widths.get("files", 82))
            _files_col.pack_propagate(False)
            _files_col.pack(side="left", fill="y")

            _ctr = tk.Frame(_files_col, bg=bg)
            _ctr.pack(anchor="center", expand=True)
            _minus_btn = tk.Label(
                _ctr, text="\u2212", font=FB,
                bg=SURF3, fg=TEXT if _n_slots > 1 else BORDER,
                cursor="hand2" if _n_slots > 1 else "",
                padx=5, pady=1, bd=0,
                highlightbackground=BORDER, highlightthickness=1)
            _minus_btn.pack(side="left")
            _n_lbl = tk.Label(
                _ctr, text=str(_n_slots), font=FB,
                bg=SURF3, fg=WARN if _partial else TEXT,
                padx=6, pady=1)
            _n_lbl.pack(side="left", padx=(1, 1))
            _plus_btn = tk.Label(
                _ctr, text="+", font=FB,
                bg=SURF3, fg=TEXT,
                cursor="hand2", padx=5, pady=1, bd=0,
                highlightbackground=BORDER, highlightthickness=1)
            _plus_btn.pack(side="left")
            # Store refs for in-place counter updates (no rebuild needed)
            self._aaf_ctr_n_labels[base]   = _n_lbl
            self._aaf_ctr_minus_btns[base] = _minus_btn

            # Always bind both buttons; handler guards against N<1
            _plus_btn.bind("<ButtonRelease-1>",
                           lambda e, b=base: self._aaf_update_slot_count(b, +1))
            _minus_btn.bind("<ButtonRelease-1>",
                            lambda e, b=base: self._aaf_update_slot_count(b, -1))

            # SYNC checkbox + HIDE — left-packed immediately after TRACK
            _ck_var = self._aaf_needs_sync_vars[base]
            _ck_lbl = tk.Label(row1,
                               text="\u2611" if _ck_var.get() else "\u2610",
                               font=(_SANS, 15), bg=bg,
                               fg=ACCENT if _ck_var.get() else SUB,
                               cursor="hand2", padx=4, width=5, anchor="center")
            _ck_lbl.pack(side="left", padx=(6, 0))
            # Register in maps for drag-select hit-testing
            self._aaf_ck_lbl_map[base]       = _ck_lbl
            self._aaf_ck_container_map[base] = container

            def _ck_press(e, b=base):
                idx    = self._aaf_sources.index(b)
                target = not self._aaf_needs_sync_vars[b].get()
                self._aaf_drag_sync = {"start_idx": idx, "target": target,
                                       "last_idx": idx}
                self._aaf_apply_sync_range(idx, idx, target)

            def _ck_move(e, b=base):
                if not self._aaf_drag_sync:
                    return
                cur = self._aaf_ck_hit_test(e.y_root)
                if cur is None:
                    return
                try:
                    cur_idx = self._aaf_sources.index(cur)
                except ValueError:
                    return
                if cur_idx == self._aaf_drag_sync.get("last_idx"):
                    return
                self._aaf_drag_sync["last_idx"] = cur_idx
                lo = min(self._aaf_drag_sync["start_idx"], cur_idx)
                hi = max(self._aaf_drag_sync["start_idx"], cur_idx)
                self._aaf_apply_sync_range(lo, hi,
                                           self._aaf_drag_sync["target"])

            def _ck_release(e):
                self._aaf_drag_sync = None

            _ck_lbl.bind("<ButtonPress-1>",   _ck_press)
            _ck_lbl.bind("<B1-Motion>",        _ck_move)
            _ck_lbl.bind("<ButtonRelease-1>",  _ck_release)

            hide_lbl = tk.Label(row1, text="HIDE", font=FB, bg=bg, fg=SUB,
                                cursor="hand2", padx=4, width=5, anchor="center")
            hide_lbl.pack(side="left", padx=(2, 0))
            hide_lbl.bind("<Enter>",  lambda e, w=hide_lbl: w.config(fg=WARN))
            hide_lbl.bind("<Leave>",  lambda e, w=hide_lbl: w.config(fg=SUB))
            hide_lbl.bind("<Button-1>",
                          lambda e, b=base: self._aaf_hide_source(b))

            # Remove stale video-change traces then re-add
            for _tr in list(sv.trace_info()):
                if _tr[0] == "write":
                    try: sv.trace_remove("write", _tr[1])
                    except Exception: pass
            def _on_vid_change(*args, c=container, s=sv, b=base,
                               _last=[sv.get()]):
                _new = s.get()
                _apply_color(c, _row_bg(_new))
                # Keep the button label in sync with the StringVar too —
                # the trace previously only refreshed the background,
                # so _aaf_auto_match (which writes sv directly) and any
                # other programmatic sv.set() left the label stuck at
                # its row-construction value (reported: bg updated,
                # label still "— no video —" until picker round-trip).
                self._aaf_refresh_vid_btn_label(b)
                # A write of the SAME video is not a change.  Tk fires
                # write traces on every set(); a setup restore re-sets
                # each assignment to its current value, and that must
                # not invalidate a sync measured against that video.
                if _new == _last[0]:
                    return
                _last[0] = _new
                # If this source had a locked/completed sync, invalidate it —
                # the assignment changed so the old sync result is stale.
                lkv = self._aaf_sync_locked_vars.get(b)
                was_locked = lkv and lkv.get()
                ssv = self._aaf_sync_state_vars.get(b, tk.StringVar()).get()
                if was_locked or ssv:
                    if lkv: lkv.set(False)
                    ov = self._aaf_source_offset_vars.get(b)
                    if ov: ov.set("0.000")
                    sv2 = self._aaf_source_sync_vars.get(b)
                    if sv2: sv2.set(False)
                    lv = self._aaf_source_sync_label_vars.get(b)
                    if lv: lv.set("")
                    self._aaf_set_sync_state(b, "")
                    self._aaf_set_drift(b, None)
                    # Drop the now-stale candidate list too — they
                    # were measured against the previous video.
                    # Without this, TRY NEXT remains visible and
                    # clicking it applies an offset that doesn't
                    # match the freshly-picked video.
                    self._aaf_clear_sync_candidates(b)
                    # Refresh sync-tab row so lock icon updates immediately
                    self._ui(self._rebuild_aaf_source_rows)
            sv.trace_add("write", _on_vid_change)

            # Remove stale traces on extra slot vars (no row rendered — managed via popup)
            for _slot_ev in self._aaf_source_extra_vars.get(base, []):
                for _tr in list(_slot_ev.trace_info()):
                    if _tr[0] == "write":
                        try: _slot_ev.trace_remove("write", _tr[1])
                        except Exception: pass
                _slot_ev.trace_add("write", lambda *_a: None)

            # Pad bottom of assign-mode row
            tk.Frame(container, bg=bg, height=4).pack()

        else:
            # ── Audio display var — a fresh one for each SYNC row ──────────
            # Use _aaf_aud_label so the displayed string matches the dropdown
            # options (which now go through the same label) on a basename
            # collision; bare basename here would leave the picker showing a
            # value the dropdown doesn't recognize.
            cur_full  = self._aaf_source_syncaudio_vars[base].get()
            cur_lbl   = (self._aaf_aud_label(cur_full)
                         if cur_full and cur_full in self._aaf_audio_paths
                         else "")
            aud_disp  = tk.StringVar(value=cur_lbl if cur_lbl else "— no audio —")
            self._aaf_source_audio_disp_vars[base] = aud_disp

            locked    = self._aaf_sync_locked_vars[base].get()
            state_val = self._aaf_sync_state_vars[base].get()
            _cw_s     = getattr(self, "_aaf_col_widths", {"name": 200, "audio": 260})
            _nw_s     = _cw_s.get("name", 200)
            _aw_s     = _cw_s.get("audio", 260)
            _ow_s     = 110   # offset column — matches sync header

            # ── SOURCE CLIP (left, fixed width) ───────────────────────────
            dot_color  = _STATE_DOT.get(state_val, SUB)
            clip_frame = tk.Frame(row1, bg=bg, width=_nw_s)
            clip_frame.pack_propagate(False)
            clip_frame.pack(side="left", fill="y")
            dot_lbl = tk.Label(clip_frame, text="\u25cf", font=FB, bg=bg,
                               fg=dot_color, padx=2)
            dot_lbl.pack(side="left")
            self._aaf_sync_dot_labels[base] = dot_lbl
            name_lbl = tk.Label(clip_frame, text=base, font=FB, bg=bg,
                                fg=TEXT, anchor="w")
            name_lbl.pack(side="left", fill="x", expand=True)
            self._tooltip(name_lbl, base)

            # ── REFERENCE AUDIO (left, fixed width) ───────────────────────
            aud_frame    = tk.Frame(row1, bg=bg, width=_aw_s)
            aud_frame.pack_propagate(False)
            aud_frame.pack(side="left", fill="y")
            aud_dd_state = "disabled" if locked else "readonly"
            # The file's length, right of its name: a split recording's
            # parts start where the ones before them end, so the lengths
            # are the offsets.
            dur_lbl = tk.Label(aud_frame, text=self._aaf_dur_text(cur_full),
                               font=FB, bg=bg, fg=SUB, padx=4)
            dur_lbl.pack(side="right")
            self._aaf_aud_dur_labels[base] = dur_lbl
            if cur_full:
                self._aaf_probe_durations([cur_full])
            aud_dd = _FlatDropdown(aud_frame, textvariable=aud_disp,
                                   values=aud_options,
                                   state=aud_dd_state, font=FB)
            aud_dd.pack(side="left", fill="x", expand=True)

            # ── OFFSET (left, fixed width) ─────────────────────────────────
            # Typed in seconds or as h:mm:ss; Enter or leaving the box sets
            # it.  A typed offset is where SYNC starts looking.
            off_frame = tk.Frame(row1, bg=bg, width=_ow_s)
            off_frame.pack_propagate(False)
            off_frame.pack(side="left", fill="y")
            ov = self._aaf_source_offset_vars[base]
            if locked:
                tk.Label(off_frame, textvariable=ov,
                         font=FB, bg=bg, fg=ACCENT,
                         anchor="e").pack(side="left", fill="x", expand=True)
            else:
                ev = tk.StringVar(value=ov.get())
                self._aaf_offset_entry_vars[base] = ev
                ent = tk.Entry(off_frame, textvariable=ev, font=FB,
                               bg=SURF2, fg=ACCENT, insertbackground=TEXT,
                               relief="flat", justify="right", width=9)
                ent.pack(side="left", fill="x", expand=True)
                ent.bind("<Return>",
                         lambda e, b=base, v=ev: self._aaf_commit_offset(b, v))
                ent.bind("<FocusOut>",
                         lambda e, b=base, v=ev: self._aaf_commit_offset(b, v))
                self._tooltip(ent, "Seconds into the video this audio starts\n"
                                   "(or h:mm:ss).  SYNC searches around it.")
            tk.Label(off_frame, text="s", font=FB, bg=bg,
                     fg=SUB).pack(side="left", padx=(2, 4))

            # ── SYNC controls (left, remaining space) ─────────────────────
            # 🔒 Lock toggle
            lock_text = "\U0001f512" if locked else "\U0001f513"
            lock_fg   = WARN if locked else SUB
            lock_btn  = tk.Label(row1, text=lock_text, font=FB, bg=SURF3,
                                 fg=lock_fg, cursor="hand2", padx=6, pady=2,
                                 bd=0, highlightbackground=BORDER,
                                 highlightthickness=1)
            lock_btn.pack(side="left", padx=(8, 2))
            lock_btn.bind("<Enter>",  lambda e, w=lock_btn: w.config(bg=ACCENT))
            lock_btn.bind("<Leave>",  lambda e, w=lock_btn: w.config(bg=SURF3))
            lock_btn.bind("<ButtonRelease-1>",
                          lambda e, b=base: self._aaf_toggle_lock(b))
            self._aaf_lock_btns[base] = lock_btn

            # ✓ ACCEPT
            cfm_text, cfm_fg = self._confirm_btn_style(state_val)
            cfm_btn = tk.Label(row1, text=cfm_text, font=FB, bg=SURF3,
                               fg=cfm_fg, cursor="hand2", padx=6, pady=2,
                               bd=0, highlightbackground=BORDER,
                               highlightthickness=1)
            cfm_btn.pack(side="left", padx=(2, 0))
            cfm_btn.bind("<Enter>",  lambda e, w=cfm_btn: w.config(bg=ACCENT))
            cfm_btn.bind("<Leave>",  lambda e, w=cfm_btn: w.config(bg=SURF3))
            cfm_btn.bind("<ButtonRelease-1>",
                         lambda e, b=base: self._aaf_confirm_sync(b))
            if locked:
                cfm_btn.config(state="disabled", fg=SUB)
            self._aaf_confirm_btns[base] = cfm_btn

            # ▶ PREVIEW
            # Initial state must consult _aaf_qa_playing so a row
            # rebuild during QA playback (page toggle, ALIGN accept,
            # drag-select apply, etc.) doesn't show "play" on a
            # button whose audio is actively playing.  The previous
            # always-default construction left the button reading
            # PREVIEW while audio kept rolling; the eventual
            # _qa_poll-driven _aaf_qa_stop then tried to reset an
            # already-default-styled (new) widget \u2014 silent no-op.
            _is_playing = getattr(self, "_aaf_qa_playing", None) == base
            _qa_text    = "\u25a0 STOP" if _is_playing else "\u25b6 PREVIEW"
            _qa_fg      = WARN          if _is_playing else TEXT
            prev_btn = tk.Label(row1, text=_qa_text, font=FB, bg=SURF3,
                                fg=_qa_fg, cursor="hand2", padx=6, pady=2, bd=0,
                                highlightbackground=BORDER, highlightthickness=1)
            prev_btn.pack(side="left", padx=(2, 0))
            prev_btn.bind("<Enter>",  lambda e, w=prev_btn: w.config(bg=ACCENT))
            prev_btn.bind("<Leave>",  lambda e, w=prev_btn: w.config(bg=SURF3))
            prev_btn.bind("<ButtonRelease-1>",
                          lambda e, b=base: self._aaf_qa_toggle(b))
            self._aaf_qa_btns[base] = prev_btn

            # ALIGN…
            align_btn = tk.Label(row1, text="ALIGN\u2026", font=FB, bg=SURF3,
                                 fg=SUB if locked else TEXT,
                                 cursor="" if locked else "hand2",
                                 padx=6, pady=2, bd=0,
                                 highlightbackground=BORDER, highlightthickness=1)
            align_btn.pack(side="left", padx=(2, 0))
            if not locked:
                align_btn.bind("<Enter>",  lambda e, w=align_btn: w.config(bg=ACCENT))
                align_btn.bind("<Leave>",  lambda e, w=align_btn: w.config(bg=SURF3))
                align_btn.bind("<ButtonRelease-1>",
                               lambda e, b=base: self._aaf_open_align(b))
            self._aaf_align_btns[base] = align_btn
            # Grey out when the assigned video carries no audio track
            # (kicks off the probe on first sight of the file).
            self._aaf_refresh_align_btn(base)

            # ↺ Reset
            rst_btn = tk.Label(row1, text="\u21ba", font=FB, bg=SURF3,
                               fg=SUB, cursor="hand2", padx=6, pady=2, bd=0,
                               highlightbackground=BORDER, highlightthickness=1)
            rst_btn.pack(side="left", padx=(2, 0))
            if locked:
                rst_btn.config(state="disabled", cursor="")
            else:
                rst_btn.bind("<Enter>",  lambda e, w=rst_btn: w.config(bg="#5a2020"))
                rst_btn.bind("<Leave>",  lambda e, w=rst_btn: w.config(bg=SURF3))
                rst_btn.bind("<ButtonRelease-1>",
                             lambda e, b=base: self._aaf_reset_sync(b))

            # Slate-aware toggle — when checked, the next SYNC run uses
            # GCC-PHAT weighting to lock onto the slate transient peak
            # instead of treating it as broadband noise.  Useful when
            # the clapper is the strongest/cleanest sync signal in
            # short clips where the speech-rhythm xcorr is ambiguous.
            slate_var = self._aaf_source_has_slate_vars[base]
            slate_ck = tk.Label(row1,
                text="☑ slate" if slate_var.get() else "☐ slate",
                font=FB, bg=BG,
                fg=ACCENT if slate_var.get() else SUB,
                cursor="hand2", padx=4)
            slate_ck.pack(side="left", padx=(8, 0))
            if locked:
                slate_ck.config(cursor="")
            else:
                def _toggle_slate(_e=None, b=base, w=slate_ck,
                                   v=slate_var):
                    v.set(not v.get())
                    w.config(text="☑ slate" if v.get() else "☐ slate",
                             fg=ACCENT if v.get() else SUB)
                slate_ck.bind("<Button-1>", _toggle_slate)

            # SYNC button
            sync_btn = self._btn(row1, "SYNC",
                                 lambda b=base: self._aaf_do_sync(b),
                                 small=True)
            sync_btn.pack(side="left", padx=(2, 0))
            if locked:
                sync_btn.config(state="disabled", fg=SUB)
            self._aaf_sync_btns[base] = sync_btn
            self._aaf_refresh_sync_btn(base, sync_btn)
            # A sync still running for this source keeps spinning on the
            # redrawn row (see _aaf_do_sync).
            if base in getattr(self, "_aaf_syncing", {}):
                sync_btn.config(text=self._aaf_syncing[base],
                                state="disabled", fg=SUB)

            # ⏭ TRY NEXT — cycles through alternate sync candidates
            # right here on the row so the user doesn't have to open
            # ALIGN just to audition a runner-up.  Only visible when
            # auto-sync produced one or more alternates; otherwise
            # packed-hidden so the row width stays consistent.
            nxt_btn = tk.Label(
                row1, text="⏭ NEXT", font=FB, bg=SURF3, fg=SUB,
                cursor="hand2", padx=6, pady=2, bd=0,
                highlightbackground=BORDER, highlightthickness=1)
            nxt_btn.bind(
                "<Enter>", lambda e, w=nxt_btn: w.config(bg=ACCENT))
            nxt_btn.bind(
                "<Leave>", lambda e, w=nxt_btn: w.config(bg=SURF3))
            nxt_btn.bind(
                "<ButtonRelease-1>",
                lambda e, b=base: self._aaf_cycle_candidate(b))
            if not hasattr(self, "_aaf_try_next_btns"):
                self._aaf_try_next_btns = {}
            self._aaf_try_next_btns[base] = nxt_btn
            # Pack only when there are alternates to audition.
            self._aaf_refresh_try_next_btn(base)

            # Audio dropdown trace — keep the canonical full-path var
            # in sync with the displayed label AND fully invalidate
            # any prior sync state for this source.  Mirror of the
            # _on_vid_change invalidation: changing the reference
            # audio invalidates the offset just as fully as changing
            # the video does.  The previous version only cleared the
            # sync label, leaving offset / sync_var / state dot /
            # lock / candidates stale — TRY NEXT would still cycle
            # offsets measured against the previous reference audio.
            def _on_aud_change(*args, b=base, dv=aud_disp,
                               _last=[aud_disp.get()]):
                fn   = dv.get()
                full = {self._aaf_aud_label(p): p for p in self._aaf_audio_paths}.get(fn, "")
                self._aaf_source_syncaudio_vars[b].set(full)
                # Same reference audio re-set (setup restore): not a
                # change; the offset measured against it still holds.
                if fn == _last[0]:
                    return
                _last[0] = fn
                lkv = self._aaf_sync_locked_vars.get(b)
                was_locked = lkv and lkv.get()
                ssv = self._aaf_sync_state_vars.get(b, tk.StringVar()).get()
                lv  = self._aaf_source_sync_label_vars.get(b)
                had_label = lv and lv.get()
                if was_locked or ssv or had_label:
                    if lkv: lkv.set(False)
                    ov = self._aaf_source_offset_vars.get(b)
                    if ov: ov.set("0.000")
                    sv2 = self._aaf_source_sync_vars.get(b)
                    if sv2: sv2.set(False)
                    if lv: lv.set("")
                    self._aaf_set_sync_state(b, "")
                    self._aaf_set_drift(b, None)
                    self._aaf_clear_sync_candidates(b)
                    btn_ = self._aaf_sync_btns.get(b)
                    if btn_:
                        self._aaf_refresh_sync_btn(b, btn_)
                    # Refresh row layout so lock icon / state colour update.
                    self._ui(self._rebuild_aaf_source_rows)
            aud_disp.trace_add("write", _on_aud_change)
        return container

    def _aaf_build_hidden_section(self, parent):
        """The collapsible list of hidden sources under the ASSIGN rows."""
        _hidden_set = getattr(self, "_aaf_hidden_sources", set())
        _hidden_list = [b for b in self._aaf_sources if b in _hidden_set]
        if _hidden_list:
            if not hasattr(self, "_aaf_hidden_expanded"):
                self._aaf_hidden_expanded = False
            _exp = self._aaf_hidden_expanded
            _count = len(_hidden_list)

            h_hdr = tk.Frame(parent, bg=SURF3, cursor="hand2")
            h_hdr.pack(fill="x", pady=(10, 0))
            tk.Label(h_hdr,
                     text=("  \u25be " if _exp else "  \u25b8 ") +
                          "HIDDEN  ({})".format(_count),
                     font=FB, bg=SURF3, fg=SUB,
                     anchor="w", pady=4).pack(side="left")
            tk.Label(h_hdr, text="click to expand / collapse",
                     font=FB, bg=SURF3, fg=BORDER,
                     anchor="e", padx=8).pack(side="right")

            h_body = tk.Frame(parent, bg=SURF3)
            if _exp:
                h_body.pack(fill="x")
                for _hb in _hidden_list:
                    _hr = tk.Frame(h_body, bg=SURF3)
                    _hr.pack(fill="x", padx=12, pady=1)
                    tk.Label(_hr, text=_hb, font=FB, bg=SURF3, fg=SUB,
                             anchor="w").pack(side="left", fill="x", expand=True)
                    _show = tk.Label(_hr, text="SHOW", font=FB, bg=SURF3,
                                     fg=ACCENT, cursor="hand2", padx=8)
                    _show.pack(side="right")
                    _show.bind("<Button-1>",
                               lambda e, b=_hb: self._aaf_unhide_source(b))

            def _toggle_hidden(e, body=h_body, hdr_lbl=h_hdr.winfo_children()[0],
                               lst=_hidden_list):
                self._aaf_hidden_expanded = not getattr(self, "_aaf_hidden_expanded", False)
                ex = self._aaf_hidden_expanded
                hdr_lbl.config(text=("  \u25be " if ex else "  \u25b8 ") +
                                    "HIDDEN  ({})".format(len(lst)))
                if ex:
                    body.pack(fill="x")
                    for _hb in lst:
                        _hr = tk.Frame(body, bg=SURF3)
                        _hr.pack(fill="x", padx=12, pady=1)
                        tk.Label(_hr, text=_hb, font=FB, bg=SURF3, fg=SUB,
                                 anchor="w").pack(side="left", fill="x", expand=True)
                        _s = tk.Label(_hr, text="SHOW", font=FB, bg=SURF3,
                                      fg=ACCENT, cursor="hand2", padx=8)
                        _s.pack(side="right")
                        _s.bind("<Button-1>",
                                lambda ev, b=_hb: self._aaf_unhide_source(b))
                else:
                    for _w in list(body.winfo_children()):
                        _w.destroy()
                    body.pack_forget()
            h_hdr.bind("<Button-1>", _toggle_hidden)
            for _ch in h_hdr.winfo_children():
                _ch.bind("<Button-1>", _toggle_hidden)

    # FPS priority order: higher quality / higher frame rate wins
    _FPS_PRIORITY = [
        120.0, 119.88, 60.0, 59.94, 50.0, 48.0, 47.952,
        30.0, 29.97, 25.0, 24.0, 23.976, 23.98,
    ]

    def _aaf_schedule_detect_fps(self):
        """Debounce: cancel any pending detect job and schedule a fresh one."""
        job = getattr(self, "_aaf_fps_job", None)
        if job:
            self.after_cancel(job)
        self._aaf_set_status("Detecting frame rate…")
        self._aaf_fps_job = self.after(300, self._aaf_detect_fps)

    def _aaf_detect_fps(self):
        """Probe pooled video files off the main thread; update FPS field when done."""
        self._aaf_fps_job = None
        paths = list(self._aaf_video_paths)   # snapshot so thread is safe
        if not paths:
            return

        priority = self._FPS_PRIORITY

        def _probe():
            import subprocess, json as _json
            best_fps  = None
            best_rank = len(priority)
            for vp in paths:
                try:
                    result = run_hidden(
                        engines._ffprobe_cmd() + [
                         "-v", "quiet", "-print_format", "json",
                         "-show_streams", vp],
                        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10)
                    info = _json.loads(result.stdout)
                    for stream in info.get("streams", []):
                        if stream.get("codec_type") != "video":
                            continue
                        r = stream.get("r_frame_rate", "")
                        if "/" in r:
                            num, den = r.split("/")
                            fps = round(int(num) / int(den), 3)
                        else:
                            try:    fps = float(r)
                            except: continue
                        rank = len(priority)
                        for i, ref in enumerate(priority):
                            if abs(fps - ref) < 0.1:
                                rank = i
                                break
                        if rank < best_rank or best_fps is None:
                            best_rank = rank
                            best_fps  = fps
                except Exception:
                    continue
            return best_fps

        def _done(fut):
            try:
                best_fps = fut.result()
            except Exception:
                self._ui(lambda: self._aaf_set_status(""))
                return
            def _apply():
                if best_fps is not None:
                    # Only auto-fill FPS when a fixed preset hasn't been chosen
                    preset = getattr(self, "_aaf_preset_var", None)
                    preset_val = preset.get() if preset else "Detect from media"
                    if preset_val in ("Detect from media", "Custom"):
                        display = "{:.3f}".format(best_fps).rstrip("0").rstrip(".")
                        self._aaf_fps_var.set(display)
                self._aaf_set_status("")
            self._ui(_apply)

        try:
            from concurrent.futures import ThreadPoolExecutor
            ex = ThreadPoolExecutor(max_workers=1)
            fut = ex.submit(_probe)
            fut.add_done_callback(_done)
            ex.shutdown(wait=False)
        except Exception:
            pass   # ffprobe not available or thread error — leave FPS as typed

    def _aaf_update_seq_presets(self):
        """Probe loaded video files and add detected (W×H @ fps) options to the
        sequence preset dropdown below a divider, so the user can pick directly
        from their source media without having to look it up."""
        dd = getattr(self, "_aaf_preset_dd", None)
        if dd is None:
            return
        vpaths = list(getattr(self, "_aaf_video_paths", []))

        def _probe():
            seen     = set()
            detected = []
            for vp in vpaths:
                if not os.path.isfile(vp):
                    continue
                try:
                    w, h, fps, _ = engines.probe_media_settings([vp])
                    if w > 0 and h > 0 and fps > 0:
                        key = (w, h, round(fps, 3))
                        if key not in seen:
                            seen.add(key)
                            fps_s = "{:.3f}".format(fps).rstrip("0").rstrip(".")
                            label = "{}×{}  @  {}fps".format(w, h, fps_s)
                            detected.append((w, h, fps, label))
                except Exception:
                    pass
            return detected

        def _apply(detected):
            base_names = [p[0] for p in _AAF_SEQ_PRESETS]
            new_values = list(base_names)
            if detected:
                new_values.append(
                    _FlatDropdown.separator("──── Detected from source ────"))
                for _, _, _, label in detected:
                    new_values.append(label)
            dd.configure(values=new_values)
            self._aaf_detected_presets = {
                label: (w, h, fps) for w, h, fps, label in detected}

        try:
            from concurrent.futures import ThreadPoolExecutor
            ex = ThreadPoolExecutor(max_workers=1)
            fut = ex.submit(_probe)
            fut.add_done_callback(
                lambda f: self._ui(
                    lambda: _apply([] if f.exception() else f.result())))
            ex.shutdown(wait=False)
        except Exception:
            pass

    def _aaf_refresh_vid_btn_label(self, base):
        """Refresh the per-source video-assign button label + N-counter
        colour from the current _aaf_source_file_vars[base] /
        _aaf_source_extra_vars state.  Called from both the picker's
        in-place apply AND the sv 'write' trace so any sv change — manual
        (picker) or programmatic (_aaf_auto_match, restore-setup) —
        updates the visible label.  Without this, auto-match set sv and
        updated the row's background colour via the existing trace but
        left the button text reading '— no video —' until the user
        round-tripped the picker (reported)."""
        btn_lbl = getattr(self, "_aaf_vid_btn_labels", {}).get(base)
        if not (btn_lbl and btn_lbl.winfo_exists()):
            return
        sv = self._aaf_source_file_vars.get(base)
        if sv is None:
            return
        evs     = self._aaf_source_extra_vars.get(base, [])
        n_slots = self._aaf_source_slot_counts.get(base, 1)
        n_filled = ((1 if sv.get() != "— no video —" else 0)
                    + sum(1 for ev in evs if ev.get() != "— no video —"))
        partial  = n_slots > 1 and n_filled < n_slots
        if n_slots == 1:
            new_text = sv.get()
        else:
            _cc = getattr(self, "_aaf_source_clip_counts", {}).get(base, 0)
            new_text = "{}/{} files".format(n_filled, n_slots)
            if _cc > 0:
                new_text += "  ·  {} clips".format(_cc)
        new_fg = WARN if partial else (SUB if sv.get() == "— no video —" else TEXT)
        try:
            btn_lbl.config(text=new_text, fg=new_fg)
            n_lbl = getattr(self, "_aaf_ctr_n_labels", {}).get(base)
            if n_lbl and n_lbl.winfo_exists():
                n_lbl.config(fg=WARN if partial else TEXT)
        except tk.TclError:
            pass
        # The newly-assigned file may be video-only — ALIGN follows the
        # assignment, not just the row rebuild.
        self._aaf_refresh_align_btn(base)

    def _aaf_auto_match(self):
        """Auto-assign video AND reference audio files to unassigned sources."""
        vid_options = ["— no video —"] + [self._aaf_vid_label(p) for p in self._aaf_video_paths]

        for base in self._aaf_sources:
            # Video auto-match (never override a manual assignment).
            # The picked path goes through _aaf_vid_label so the StringVar
            # value matches the collision-disambiguated dropdown options;
            # writing bare basename(vp) would NOT match options on a
            # multicam basename collision and the rebuild guard would
            # silently wipe the assignment.
            sv = self._aaf_source_file_vars.get(base)
            if sv and sv.get() == "— no video —" and self._aaf_video_paths:
                vp = match_source_to_video(base, self._aaf_video_paths)
                if vp:
                    fn = self._aaf_vid_label(vp)
                    if fn in vid_options:
                        sv.set(fn)

            # Audio auto-match (never override a manual assignment).  The
            # canonical full path is set directly -- the SYNC row's picker
            # may not be drawn yet -- and the picker shows it through the
            # same collision-safe label as video.
            full_var = self._aaf_source_syncaudio_vars.get(base)
            if (full_var is not None and self._aaf_audio_paths
                    and full_var.get() not in self._aaf_audio_paths):
                ap = match_source_to_video(base, self._aaf_audio_paths)
                if ap:
                    full_var.set(ap)
                    aud_disp = self._aaf_source_audio_disp_vars.get(base)
                    if aud_disp is not None:
                        aud_disp.set(self._aaf_aud_label(ap))

    # ── Sync checkbox drag-select helpers ────────────────────────────────────

    def _aaf_ck_hit_test(self, y_root):
        """Return the base whose checkbox row's screen rect contains y_root.
        Falls back to the nearest row if none contains it exactly (e.g. gap
        between rows).  Returns None if no checkboxes are registered."""
        best_base = None
        best_dist = float("inf")
        for base, lbl in self._aaf_ck_lbl_map.items():
            try:
                y_top = lbl.winfo_rooty()
                y_bot = y_top + lbl.winfo_height()
                if y_top <= y_root <= y_bot:
                    return base          # exact hit
                dist = min(abs(y_root - y_top), abs(y_root - y_bot))
                if dist < best_dist:
                    best_dist = dist
                    best_base = base
            except Exception:
                pass
        return best_base

    def _aaf_apply_sync_range(self, lo_idx, hi_idx, target):
        """Set needs-sync to *target* for every source in index range [lo, hi].
        Updates the BoolVar, checkbox label, and container highlight in-place
        without triggering a full row rebuild."""
        for i in range(lo_idx, hi_idx + 1):
            if i < 0 or i >= len(self._aaf_sources):
                continue
            base = self._aaf_sources[i]
            v   = self._aaf_needs_sync_vars.get(base)
            lbl = self._aaf_ck_lbl_map.get(base)
            con = self._aaf_ck_container_map.get(base)
            if v:
                v.set(target)
            if lbl:
                try:
                    lbl.config(text="\u2611" if target else "\u2610",
                               fg=ACCENT if target else SUB)
                except Exception:
                    pass
            if con:
                try:
                    con.config(
                        highlightbackground=ACCENT if target else BORDER,
                        highlightthickness=2 if target else 1)
                except Exception:
                    pass

    def _aaf_unlock_all(self):
        """Unlock every locked source on the sync page."""
        sources = [b for b in self._aaf_sources
                   if self._aaf_needs_sync_vars.get(b, tk.BooleanVar()).get()
                   and self._aaf_sync_locked_vars.get(b, tk.BooleanVar()).get()]
        if not sources:
            return
        for base in sources:
            lkv = self._aaf_sync_locked_vars.get(base)
            if lkv:
                lkv.set(False)
        self._rebuild_aaf_source_rows()

    def _aaf_reset_all(self):
        """Reset sync state for every unlocked source on the sync page."""
        sources = [b for b in self._aaf_sources
                   if self._aaf_needs_sync_vars.get(b, tk.BooleanVar()).get()
                   and not self._aaf_sync_locked_vars.get(b, tk.BooleanVar()).get()]
        if not sources:
            return
        if not messagebox.askyesno("Reset All",
                "Reset sync for {} unlocked source{}?\n"
                "This cannot be undone.".format(
                    len(sources), "s" if len(sources) != 1 else "")):
            return
        for base in sources:
            ov = self._aaf_source_offset_vars.get(base)
            if ov: ov.set("0.000")
            sv = self._aaf_source_sync_vars.get(base)
            if sv: sv.set(False)
            lv = self._aaf_source_sync_label_vars.get(base)
            if lv: lv.set("")
            self._aaf_set_sync_state(base, "")
            self._aaf_set_drift(base, None)
        self._rebuild_aaf_source_rows()

    def _aaf_ffmpeg_ready(self):
        """True when ffmpeg/ffprobe can run; otherwise say why and return False.

        Every waveform sync and probe shells out to them.  Without this
        check a missing ffmpeg surfaced as "This file has no audio track"
        on every source.  Success is remembered for the session; failure
        is not, so installing ffmpeg and retrying works without a restart."""
        if getattr(self, "_aaf_ffmpeg_ok", False):
            return True
        ok, err = engines.check_ffmpeg()
        if not ok:
            messagebox.showerror("ffmpeg unavailable",
                (err or "Could not use or install ffmpeg.") +
                "\n\nAudio sync and alignment need ffmpeg to read waveforms.")
            return False
        self._aaf_ffmpeg_ok = True
        return True

    # ── Audio lengths, typed offsets, chained parts ─────────────────────
    # A long recording split into Part 1/2/3 audio files (for an older
    # transcription pass) still has one video.  Each part starts where the
    # ones before it end, so the parts' lengths are the offsets, and SYNC
    # searches around whatever offset the row holds (parsers.offset_hint).

    def _aaf_dur_text(self, path):
        """The length shown beside a reference audio's name: '' when there
        is no file, '…' while it is being measured."""
        if not path:
            return ""
        cache = getattr(self, "_aaf_audio_durations", {})
        if path not in cache:
            return "…"
        return fmt_duration(cache[path])

    def _aaf_probe_durations(self, paths):
        """Measure the lengths of *paths* off the main thread and show them
        on every row that uses them."""
        if not hasattr(self, "_aaf_audio_durations"):
            self._aaf_audio_durations = {}
            self._aaf_dur_probing = set()
        todo = [p for p in paths if p and p not in self._aaf_audio_durations
                and p not in self._aaf_dur_probing]
        if not todo:
            return
        self._aaf_dur_probing.update(todo)

        def _run():
            got = {}
            for p in todo:
                try:
                    got[p] = engines.get_media_duration(p)
                except Exception:
                    got[p] = None

            def _show():
                self._aaf_audio_durations.update(got)
                self._aaf_dur_probing.difference_update(got)
                for b, lbl in list(getattr(self, "_aaf_aud_dur_labels", {}).items()):
                    p = self._aaf_source_syncaudio_vars.get(b, tk.StringVar()).get()
                    if p in got:
                        try:
                            lbl.config(text=self._aaf_dur_text(p))
                        except tk.TclError:
                            pass
            self._ui(_show)
        threading.Thread(target=_run, daemon=True).start()

    def _aaf_commit_offset(self, base, entry_var):
        """Set *base*'s offset from what was typed in its OFFSET box.  The
        row is then synced-by-hand (used by the build) but not verified:
        SYNC refines it, ALIGN or ACCEPT confirms it."""
        ov = self._aaf_source_offset_vars.get(base)
        if ov is None or self._aaf_sync_locked_vars.get(
                base, tk.BooleanVar()).get():
            return
        t = parse_offset_text(entry_var.get())
        if t is None:
            entry_var.set(ov.get())          # not a time: put it back
            return
        new = "{:.3f}".format(t)
        entry_var.set(new)
        if new == ov.get():
            return
        self._aaf_push_undo(base)
        self._aaf_set_typed_offset(base, t)
        self._rebuild_aaf_source_rows()

    def _aaf_set_typed_offset(self, base, t):
        """Give *base* the offset *t* as an unverified starting point."""
        self._aaf_source_offset_vars[base].set("{:.3f}".format(t))
        sv = self._aaf_source_sync_vars.get(base)
        if sv:
            sv.set(True)
        lv = self._aaf_source_sync_label_vars.get(base)
        if lv:
            lv.set("≈ {} (typed)".format(fmt_duration(t)))
        self._aaf_set_sync_state(base, "")
        self._aaf_set_drift(base, None)
        if hasattr(self, "_aaf_source_sync_candidates"):
            self._aaf_source_sync_candidates.pop(base, None)

    def _aaf_chain_groups(self):
        """{video label: [source, ...]} for every video that two or more
        sync rows share, each list in its audio files' name order (natural:
        Part 2 before Part 10)."""
        groups = {}
        for b in self._aaf_page_bases("sync"):
            v = self._aaf_source_file_vars[b].get()
            a = self._aaf_source_syncaudio_vars[b].get()
            if v == "— no video —" or not a:
                continue
            groups.setdefault(v, []).append(b)
        return {v: sorted(bs, key=lambda b: natural_key(
                    basename(self._aaf_source_syncaudio_vars[b].get())))
                for v, bs in groups.items() if len(bs) >= 2}

    def _aaf_chain_parts(self):
        """Sync split parts one after another: Part 1 as usual, then each
        next part searched for where the previous one ends (its synced
        offset plus its length).  Each part starts from the previous part's
        measured offset, so a gap or overlap at a cut doesn't add up down
        the chain.  Locked rows keep their offset and the chain carries on
        from it."""
        groups = self._aaf_chain_groups()
        if not groups:
            messagebox.showinfo("Chain Parts",
                "No video is shared by two or more rows.\n\n"
                "Give each part's row the same video file and its own "
                "reference audio, then CHAIN PARTS syncs them in order.")
            return
        if not self._aaf_ffmpeg_ready():
            return
        chains = list(groups.values())
        paths = [self._aaf_source_syncaudio_vars[b].get()
                 for bs in chains for b in bs]

        def _measure():
            durs = {}
            for p in paths:
                try:
                    durs[p] = engines.get_media_duration(p)
                except Exception:
                    durs[p] = None
            def _go():
                if not hasattr(self, "_aaf_audio_durations"):
                    self._aaf_audio_durations = {}
                    self._aaf_dur_probing = set()
                self._aaf_audio_durations.update(durs)
                for bs in chains:
                    self._aaf_chain_step(bs, 0, durs)
            self._ui(_go)
        threading.Thread(target=_measure, daemon=True).start()

    def _aaf_chain_step(self, chain, i, durs):
        """Sync chain[i] (seeded from chain[i-1]), then carry on with the
        rest once it lands."""
        if i >= len(chain):
            return
        base = chain[i]
        if base in getattr(self, "_aaf_syncing", {}):
            self.after(300, lambda: self._aaf_chain_step(chain, i, durs))
            return
        locked = self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get()
        if not locked:
            if i > 0:
                prev = chain[i - 1]
                try:
                    p_off = float(self._aaf_source_offset_vars[prev].get())
                except ValueError:
                    p_off = 0.0
                p_len = durs.get(self._aaf_source_syncaudio_vars[prev].get())
                if not p_len:
                    messagebox.showwarning("Chain Parts",
                        "Could not read the length of {}, so the parts after "
                        "it were left alone.".format(basename(
                            self._aaf_source_syncaudio_vars[prev].get())))
                    return
                self._aaf_push_undo(base)
                self._aaf_set_typed_offset(base, p_off + p_len)
                self._rebuild_aaf_source_rows()
            # Part 1 is synced from zero unless it already has a result.
            if i > 0 or not self._aaf_sync_state_vars[base].get():
                self._aaf_do_sync(base)
        self.after(300, lambda: self._aaf_chain_wait(chain, i, durs))

    def _aaf_chain_wait(self, chain, i, durs):
        if chain[i] in getattr(self, "_aaf_syncing", {}):
            self.after(300, lambda: self._aaf_chain_wait(chain, i, durs))
            return
        self._aaf_chain_step(chain, i + 1, durs)

    def _aaf_sync_all(self):
        """Run sync detection for every source marked 'needs sync' that has video + audio."""
        sources_to_sync = [
            base for base in self._aaf_sources
            if (self._aaf_needs_sync_vars.get(base, tk.BooleanVar()).get()
                and self._aaf_source_file_vars.get(base, tk.StringVar()).get() != "— no video —"
                and self._aaf_source_audio_disp_vars.get(base, tk.StringVar()).get() != "— no audio —")
        ]
        if not sources_to_sync:
            messagebox.showwarning("Nothing to sync",
                "Tick the 'sync' checkbox on at least one source that has both a video "
                "and a reference audio file assigned.")
            return
        if not self._aaf_ffmpeg_ready():
            return
        # Gate concurrency: cpu_count-1 syncs running simultaneously (same
        # scheme as reconcile), so we don't saturate disk I/O or CPU.
        _cpu = os.cpu_count() or 2
        _sem = threading.Semaphore(max(1, _cpu - 1))
        for base in sources_to_sync:
            self._aaf_do_sync(base, _sem=_sem)

    # ── Per-slot accessors (Slice A foundation) ────────────────────────
    # Each returns a list of length N (N = slot_counts[base]).  Index 0
    # is slot 1's value (from the scalar var); indices 1..N-1 come from
    # the _extra_vars lists.  Missing/short extras get sensible defaults
    # so callers can iterate without bounds-checking.

    def _aaf_slot_syncs(self, base):
        n = self._aaf_source_slot_counts.get(base, 1)
        out = [bool(self._aaf_source_sync_vars.get(
            base, tk.BooleanVar()).get())]
        for bv in getattr(self, "_aaf_source_sync_extra_vars",
                          {}).get(base, [])[:n - 1]:
            try:    out.append(bool(bv.get()))
            except Exception: out.append(False)
        while len(out) < n:
            out.append(False)
        return out

    def _aaf_slot_syncaudios(self, base):
        n = self._aaf_source_slot_counts.get(base, 1)
        out = [str(self._aaf_source_syncaudio_vars.get(
            base, tk.StringVar()).get() or "")]
        for sv in getattr(self, "_aaf_source_syncaudio_extra_vars",
                          {}).get(base, [])[:n - 1]:
            try:    out.append(str(sv.get() or ""))
            except Exception: out.append("")
        while len(out) < n:
            out.append("")
        return out

    def _aaf_slot_offsets(self, base):
        n = self._aaf_source_slot_counts.get(base, 1)
        def _to_f(v):
            try:    return float(v)
            except (TypeError, ValueError): return 0.0
        out = [_to_f(self._aaf_source_offset_vars.get(
            base, tk.StringVar(value="0.000")).get())]
        for sv in getattr(self, "_aaf_source_offset_extra_vars",
                          {}).get(base, [])[:n - 1]:
            try:    out.append(_to_f(sv.get()))
            except Exception: out.append(0.0)
        while len(out) < n:
            out.append(0.0)
        return out

    def _aaf_multi_mode(self, base):
        """Return "simultaneous" | "sequential" | "single".
        Sources with N==1 always report "single" regardless of stored
        mode — the toggle only matters when multiple slots exist."""
        n = self._aaf_source_slot_counts.get(base, 1)
        if n <= 1:
            return "single"
        mv = getattr(self, "_aaf_source_multi_mode_vars", {}).get(base)
        val = mv.get() if mv is not None else "simultaneous"
        return val if val in ("simultaneous", "sequential") else "simultaneous"

    def _aaf_update_slot_count(self, base, delta):
        """Increment or decrement the slot counter in-place — no row rebuild."""
        old_n = self._aaf_source_slot_counts.get(base, 1)
        new_n = max(1, old_n + delta)
        if new_n == old_n:
            return
        self._aaf_source_slot_counts[base] = new_n

        # Trim / extend extra_vars to match new count
        evs = self._aaf_source_extra_vars.get(base, [])
        del evs[new_n - 1:]
        while len(evs) < new_n - 1:
            evs.append(tk.StringVar(value="— no video —"))
        self._aaf_source_extra_vars[base] = evs

        # Keep per-slot sync/syncaudio/offset extras in lock-step with
        # the file-slot count.  Each list holds one entry per EXTRA slot
        # (index 0 = slot 2, index 1 = slot 3, ...); slot 1's value
        # stays in the scalar _aaf_source_{sync,syncaudio,offset}_vars.
        # New slots get sensible defaults — Slice B's UI will let the
        # user override them per-slot.
        for _attr, _seed in (
            ("_aaf_source_sync_extra_vars",      lambda: tk.BooleanVar(value=False)),
            ("_aaf_source_syncaudio_extra_vars", lambda: tk.StringVar(value="")),
            ("_aaf_source_offset_extra_vars",    lambda: tk.StringVar(value="0.000")),
        ):
            _d = getattr(self, _attr, None)
            if _d is None:
                continue
            _lst = _d.get(base, [])
            del _lst[new_n - 1:]
            while len(_lst) < new_n - 1:
                _lst.append(_seed())
            _d[base] = _lst

        sv = self._aaf_source_file_vars.get(base)
        n_filled = 0
        if sv and sv.get() != "— no video —":
            n_filled += 1
        n_filled += sum(1 for ev in evs if ev.get() != "— no video —")
        partial = new_n > 1 and n_filled < new_n

        # ── Update N label ────────────────────────────────────────────────────
        try:
            n_lbl = self._aaf_ctr_n_labels.get(base)
            if n_lbl and n_lbl.winfo_exists():
                n_lbl.config(text=str(new_n), fg=WARN if partial else TEXT)
        except Exception:
            pass

        # ── Update minus button state ─────────────────────────────────────────
        try:
            mb = self._aaf_ctr_minus_btns.get(base)
            if mb and mb.winfo_exists():
                mb.config(fg=TEXT if new_n > 1 else BORDER,
                          cursor="hand2" if new_n > 1 else "")
        except Exception:
            pass

        # ── Update video button label ─────────────────────────────────────────
        try:
            btn_lbl = self._aaf_vid_btn_labels.get(base)
            if btn_lbl and btn_lbl.winfo_exists():
                if new_n == 1:
                    new_text = sv.get() if sv else "— no video —"
                else:
                    clip_cnt = getattr(self, "_aaf_source_clip_counts", {}).get(base, 0)
                    new_text = "{}/{} files".format(n_filled, new_n)
                    if clip_cnt > 0:
                        new_text += "  ·  {} clips".format(clip_cnt)
                new_fg = WARN if partial else (
                    SUB if (not sv or sv.get() == "— no video —") else TEXT)
                btn_lbl.config(text=new_text, fg=new_fg)
        except Exception:
            pass

    def _aaf_open_video_multiselect(self, base, anchor_widget):
        """Open a scrollable listbox to assign video files to a source token.

        The slot counter (N) is intentionally NOT modified here — only the file
        assignments change.  When N=1 the listbox uses SINGLE select mode;
        when N>1 it uses MULTIPLE.  Selected files are clamped to N slots.
        """
        options_bn = [self._aaf_vid_label(p) for p in self._aaf_video_paths]
        if not options_bn:
            return
        sv        = self._aaf_source_file_vars[base]
        extra_evs = self._aaf_source_extra_vars.get(base, [])
        n_slots   = self._aaf_source_slot_counts.get(base, 1)

        # First listbox row is an explicit un-assign sentinel.  Without
        # it there was no way to clear a wrongly-assigned video — a
        # SINGLE-select listbox always keeps one item picked, and a
        # MULTIPLE one needs a "clear" affordance.  Clicking this row
        # (single mode) or selecting it (multi mode) un-assigns.
        _NONE_ROW = "  ⊘  (none — unassign)"

        current_set = set()
        if sv.get() != "— no video —":
            current_set.add(sv.get())
        for ev in extra_evs:
            if ev.get() != "— no video —":
                current_set.add(ev.get())

        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.config(bg=BORDER)

        try:
            anchor_widget.update_idletasks()
            ax = anchor_widget.winfo_rootx()
            ay = anchor_widget.winfo_rooty() + anchor_widget.winfo_height()
            aw = anchor_widget.winfo_width()
        except Exception:
            ax, ay, aw = 200, 200, 200
        popup.geometry("+{}+{}".format(ax, ay))

        inner = tk.Frame(popup, bg=SURF2, padx=6, pady=6)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        list_frame = tk.Frame(inner, bg=SURF2)
        list_frame.pack(fill="both", expand=True)

        _max_rows  = 12
        _lb_w      = max(aw - 20, 200)
        _sel_mode  = tk.SINGLE if n_slots == 1 else tk.MULTIPLE
        _hint      = ("Click to select  \u2022  Enter to apply" if n_slots == 1
                      else keys.kbd("Click to select  \u2022  Shift/Ctrl for multi  \u2022  Enter to apply"))

        sb = tk.Scrollbar(list_frame, orient="vertical")
        lb = tk.Listbox(
            list_frame,
            selectmode=_sel_mode,
            bg=SURF3, fg=TEXT, font=FB,
            selectbackground=ACCENT, selectforeground=BG,
            highlightthickness=0, bd=0, relief="flat",
            activestyle="dotbox",
            yscrollcommand=sb.set,
            height=min(len(options_bn) + 1, _max_rows),
            width=int(_lb_w // 9),
        )
        sb.config(command=lb.yview)
        lb.pack(side="left", fill="both", expand=True)
        if len(options_bn) + 1 > _max_rows:
            sb.pack(side="right", fill="y")

        # Row 0 = un-assign sentinel; rows 1.. = the video files.  File
        # index i therefore lives at listbox index i+1.
        lb.insert(tk.END, _NONE_ROW)
        for bn in options_bn:
            lb.insert(tk.END, "  " + bn)
        for i, bn in enumerate(options_bn):
            if bn in current_set:
                lb.selection_set(i + 1)

        def _scroll(e):
            lb.yview_scroll(int(-1 * (e.delta / 120)), "units")
        lb.bind("<MouseWheel>", _scroll)

        def _enforce_max(e):
            """Block selection of a new item once N slots are filled.
            The sentinel row (index 0) is always allowed — it clears."""
            if n_slots <= 1:
                return   # SINGLE mode handles itself
            idx = lb.nearest(e.y)
            if idx <= 0 or idx > len(options_bn):
                return   # sentinel row or out of range — always allow
            # Count only real file rows (index >= 1) toward the cap.
            real_sel = [i for i in lb.curselection() if i >= 1]
            if len(real_sel) >= n_slots and idx not in lb.curselection():
                return "break"   # at capacity and this item isn't selected — block
        lb.bind("<ButtonPress-1>", _enforce_max, add=True)

        if n_slots == 1:
            # Single-select: close immediately on item click — behaves like a
            # normal dropdown where choosing an item dismisses the list.
            lb.bind("<ButtonRelease-1>", lambda e: self.after(0, _apply))

        tk.Label(inner, text=_hint, font=(_SANS, 8),
                 bg=SURF2, fg=SUB).pack(anchor="w", pady=(4, 0))

        _closed = [False]

        def _apply():
            if _closed[0]:
                return
            _closed[0] = True

            # ── Assign selected files to existing slots — counter unchanged ──
            # Row 0 is the un-assign sentinel: if it's in the selection,
            # treat the whole thing as "clear".  Otherwise map listbox
            # rows back to files (file i is at listbox index i+1).
            _sel = lb.curselection()
            if 0 in _sel:
                selected = []
            else:
                selected = [options_bn[i - 1] for i in _sel if i >= 1]
            selected = selected[:n_slots]          # clamp to N — never exceeds

            # Ensure extra_vars list matches current N (may have drifted)
            evs = self._aaf_source_extra_vars.get(base, [])
            del evs[n_slots - 1:]
            while len(evs) < n_slots - 1:
                evs.append(tk.StringVar(value="— no video —"))
            self._aaf_source_extra_vars[base] = evs

            if selected:
                sv.set(selected[0])
                for i, ev in enumerate(evs):
                    ev.set(selected[i + 1] if i + 1 < len(selected) else "— no video —")
            else:
                sv.set("— no video —")
                for ev in evs:
                    ev.set("— no video —")

            popup.grab_release()
            popup.destroy()

            # In-place label update via the shared helper (also used by
            # the sv 'write' trace, so picker apply + programmatic
            # auto-match both keep the label in sync with sv).  If the
            # button widget is gone, fall back to a full row rebuild.
            btn_lbl = getattr(self, "_aaf_vid_btn_labels", {}).get(base)
            if btn_lbl and btn_lbl.winfo_exists():
                # The sv.set() calls above already fired the 'write'
                # trace which called the helper, but call it again here
                # in case any path bypassed the trace (e.g. setting sv
                # to the same value it already had — Tk skips the trace).
                self._aaf_refresh_vid_btn_label(base)
                return
            self._rebuild_aaf_source_rows()

        def _cancel():
            if _closed[0]:
                return
            _closed[0] = True
            popup.grab_release()
            popup.destroy()

        popup.grab_set()

        def _outside_release(e):
            # ButtonRelease events on children (listbox, scrollbar) bubble up
            # to this Toplevel binding.  Only close if the release was actually
            # outside the popup's screen bounds.
            try:
                if (popup.winfo_rootx() <= e.x_root <= popup.winfo_rootx() + popup.winfo_width()
                        and popup.winfo_rooty() <= e.y_root <= popup.winfo_rooty() + popup.winfo_height()):
                    return   # inside — keep popup open
            except Exception:
                pass
            _apply()

        popup.bind("<ButtonRelease-1>", _outside_release)
        popup.bind("<Return>",          lambda e: _apply())
        popup.bind("<Escape>",          lambda e: _cancel())
        lb.bind("<Return>",           lambda e: _apply())
        lb.focus_set()

    def _aaf_hide_source(self, base):
        """Hide a source from the assignment list (reversible — source preserved in AAF data)."""
        self._aaf_push_full_undo()
        if not hasattr(self, "_aaf_hidden_sources"):
            self._aaf_hidden_sources = set()
        self._aaf_hidden_sources.add(base)
        self._rebuild_aaf_source_rows()

    def _aaf_unhide_source(self, base):
        """Make a previously hidden source visible again."""
        self._aaf_push_full_undo()
        if hasattr(self, "_aaf_hidden_sources"):
            self._aaf_hidden_sources.discard(base)
        self._rebuild_aaf_source_rows()

    def _aaf_remove_source(self, base, container):
        """Legacy — now delegates to hide (keeps source in AAF data)."""
        self._aaf_hide_source(base)

    def _aaf_remove_unassigned_sources(self):
        """Remove all sources that have no video file assigned (legacy helper)."""
        self._aaf_remove_unassigned()

    def _aaf_remove_unassigned(self):
        """
        Clean up three categories of unused items:
          1. Source clips with no video assigned
          2. Video files in the pool not assigned to any source
          3. Audio files in the pool not used as sync audio for any source
        Confirms once before doing anything.
        """
        # 1 — unassigned sources (all slots empty)
        dead_sources = [b for b in self._aaf_sources
                        if self._aaf_source_file_vars.get(
                            b, tk.StringVar(value="— no video —")).get() == "— no video —"
                        and all(ev.get() == "— no video —"
                                for ev in getattr(self, "_aaf_source_extra_vars", {}).get(b, []))]

        # 2 — video pool files not used by any source (slot 1 or extra slots)
        used_vid_fns = {sv.get() for sv in self._aaf_source_file_vars.values()
                        if sv.get() not in ("— no video —", "")}
        for _evs in getattr(self, "_aaf_source_extra_vars", {}).values():
            used_vid_fns.update(
                ev.get() for ev in _evs if ev.get() not in ("— no video —", ""))
        dead_vids = [p for p in self._aaf_video_paths
                     if self._aaf_vid_label(p) not in used_vid_fns]

        # 3 — audio pool files not used as sync reference by any source
        used_aud_paths = {sv.get() for sv in self._aaf_source_syncaudio_vars.values()
                          if sv.get()}
        dead_auds = [p for p in self._aaf_audio_paths
                     if p not in used_aud_paths]

        if not dead_sources and not dead_vids and not dead_auds:
            messagebox.showinfo("Clean Up", "Nothing to remove — everything is assigned.")
            return

        lines = []
        if dead_sources:
            lines.append("{} unassigned source{}:".format(
                len(dead_sources), "s" if len(dead_sources) != 1 else ""))
            lines += ["  " + b for b in dead_sources[:5]]
            if len(dead_sources) > 5:
                lines.append("  … and {} more".format(len(dead_sources) - 5))
        if dead_vids:
            lines.append("{} unused video file{}".format(
                len(dead_vids), "s" if len(dead_vids) != 1 else ""))
        if dead_auds:
            lines.append("{} unused audio file{}".format(
                len(dead_auds), "s" if len(dead_auds) != 1 else ""))

        if not messagebox.askyesno("Clean Up", "\n".join(lines) + "\n\nHide unassigned sources / remove unused pool files?"):
            return

        self._aaf_push_full_undo()
        if not hasattr(self, "_aaf_hidden_sources"):
            self._aaf_hidden_sources = set()
        self._aaf_hidden_sources.update(dead_sources)

        # For each removed pool file, mirror _aaf_remove_video/_aaf_remove_audio:
        # drop from the path list AND destroy its row Frame in the pool
        # list view AND drop from the path→row registry.  Without this,
        # the count label said "3 files" while the list still showed all
        # the original rows (reported).
        vid_rows = getattr(self, "_aaf_video_rows", {})
        for p in dead_vids:
            if p in self._aaf_video_paths:
                self._aaf_video_paths.remove(p)
            _row = vid_rows.pop(p, None)
            if _row is not None:
                try: _row.destroy()
                except tk.TclError: pass
        nv = len(self._aaf_video_paths)
        if hasattr(self, "_aaf_count_lbl"):
            self._aaf_count_lbl.config(
                text="{} file{}".format(nv, "s" if nv != 1 else ""))

        aud_rows = getattr(self, "_aaf_audio_rows", {})
        for p in dead_auds:
            if p in self._aaf_audio_paths:
                self._aaf_audio_paths.remove(p)
            _row = aud_rows.pop(p, None)
            if _row is not None:
                try: _row.destroy()
                except tk.TclError: pass
        na = len(self._aaf_audio_paths)
        if hasattr(self, "_aaf_audio_count_lbl"):
            self._aaf_audio_count_lbl.config(
                text="{} file{}".format(na, "s" if na != 1 else ""))

        # Sequence-preset dropdown still offers W×H@fps entries detected
        # from videos that just got removed — same refresh _aaf_remove_video
        # does on the single-file path.
        if dead_vids:
            try: self._aaf_update_seq_presets()
            except Exception: pass

        self._rebuild_aaf_source_rows()

    def _aaf_col_sash(self, parent, col_key, bg):
        """
        Create a thin drag-handle between column headers.
        Dragging it adjusts _aaf_col_widths[col_key] and triggers a row rebuild.
        """
        sash = tk.Frame(parent, bg=SURF3, width=5, cursor="sb_h_double_arrow")
        sash.pack(side="left", fill="y", padx=0)
        drag = {}
        def _press(e, k=col_key):
            drag["x0"] = e.x_root
            drag["w0"] = getattr(self, "_aaf_col_widths", {}).get(k, 150)
        def _release(e, k=col_key):
            delta = e.x_root - drag.get("x0", e.x_root)
            old   = drag.get("w0", 150)
            new_w = max(60, old + delta)
            if not hasattr(self, "_aaf_col_widths"):
                self._aaf_col_widths = {}
            self._aaf_col_widths[k] = new_w
            self._rebuild_aaf_source_rows()
        sash.bind("<ButtonPress-1>",   _press)
        sash.bind("<ButtonRelease-1>", _release)
        # Visual feedback on hover
        sash.bind("<Enter>",  lambda e, w=sash: w.config(bg=ACCENT))
        sash.bind("<Leave>",  lambda e, w=sash: w.config(bg=SURF3))

    def _aaf_col_reorder(self, clicked_idx, col_name):
        """
        Reorder ASSIGN columns by swapping the clicked column with its neighbour.
        Each click on a column header rotates it one position to the right
        (wraps around).
        """
        order = getattr(self, "_aaf_col_order", ["video", "tracks"])
        if col_name not in order:
            return
        idx = order.index(col_name)
        # Swap with next (wraps to 0)
        next_idx = (idx + 1) % len(order)
        order[idx], order[next_idx] = order[next_idx], order[idx]
        self._aaf_col_order = order
        self._rebuild_aaf_source_rows()

    def _aaf_sort_by(self, col):
        """Sort the source list by col; second click on same col reverses direction."""
        if getattr(self, "_aaf_sort_col", None) == col:
            self._aaf_sort_dir = "desc" if getattr(self, "_aaf_sort_dir", "asc") == "asc" else "asc"
        else:
            self._aaf_sort_col = col
            self._aaf_sort_dir = "asc"
        self._rebuild_aaf_source_rows()

    def _aaf_refresh_sync_btn(self, base, btn):
        """Set button text/colour to reflect the stored sync state."""
        label = self._aaf_source_sync_label_vars.get(base)
        text  = label.get() if label else ""
        if not text:
            btn.config(text="SYNC", fg=SUB)
        elif text.startswith("\u2713"):          # ✓ green
            btn.config(text=text, fg=SUCCESS)
        elif text.startswith("\u26a0"):          # ⚠ orange or red
            # "verify ref audio!" means a large (suspicious) offset was detected
            clr = "#e05050" if ("no match" in text or "verify ref" in text) else "#e0a030"
            btn.config(text=text, fg=clr)
        else:
            btn.config(text=text, fg=SUB)


    def _aaf_refresh_try_next_btn(self, base):
        """Show / hide / restyle the inline TRY NEXT button on the
        sync row.  Visible only when auto-sync produced one or more
        alternate candidates; the label includes the cycle position
        so the user always knows which candidate the offset column
        currently reflects."""
        btn = getattr(self, "_aaf_try_next_btns", {}).get(base)
        if btn is None:
            return
        cands = getattr(self, "_aaf_source_sync_candidates", {}).get(
            base, [])
        if len(cands) <= 1:
            try:
                btn.pack_forget()
            except tk.TclError:
                pass
            return
        idx = getattr(self, "_aaf_source_sync_cand_idx", {}).get(base, 0)
        try:
            btn.config(text="⏭ NEXT  ({}/{})".format(
                idx + 1, len(cands)))
            if not btn.winfo_ismapped():
                sync_btn = self._aaf_sync_btns.get(base)
                if sync_btn is not None and sync_btn.winfo_ismapped():
                    btn.pack(side="left", padx=(2, 0), after=sync_btn)
                else:
                    btn.pack(side="left", padx=(2, 0))
        except tk.TclError:
            pass

    def _aaf_cycle_candidate(self, base):
        """Advance to the next sync candidate for `base` and apply its
        offset to the row.  Wraps around to the primary auto pick
        after the last alternate so the user can always return to the
        starting state without re-running SYNC.

        Cycling de-confirms the row (state -> "auto") since the
        offset is now unaccepted relative to the new pick."""
        if self._aaf_sync_locked_vars.get(
                base, tk.BooleanVar()).get():
            return
        cands = getattr(self, "_aaf_source_sync_candidates", {}).get(
            base, [])
        if len(cands) <= 1:
            return
        if not hasattr(self, "_aaf_source_sync_cand_idx"):
            self._aaf_source_sync_cand_idx = {}
        idx_cur = self._aaf_source_sync_cand_idx.get(base, 0)
        idx_new = (idx_cur + 1) % len(cands)
        self._aaf_source_sync_cand_idx[base] = idx_new
        offset, conf = cands[idx_new]
        # The measured drift goes with the primary pick only.
        self._aaf_set_drift(
            base, getattr(self, "_aaf_source_drift_auto", {}).get(base)
            if idx_new == 0 else None)

        # Push to offset column
        ov = self._aaf_source_offset_vars.get(base)
        if ov:
            try:
                ov.set("{:.3f}".format(offset))
            except tk.TclError:
                pass

        # Rebuild the SYNC button verdict label with the new offset
        # and confidence.  Mirrors the tier logic in
        # _aaf_do_sync._apply so the visual cue (verify recommended /
        # required / etc.) tracks the candidate's confidence, not the
        # primary's.
        pct = int(conf * 100)
        large = abs(offset) > 30.0
        if large:
            lbl = "⚠ {:.3f}s ({:d}%)  — verify ref audio!".format(
                offset, pct)
        elif conf >= 0.95:
            lbl = "✓ {:.3f}s ({:d}%)".format(offset, pct)
        elif conf >= 0.85:
            lbl = "⚠ {:.3f}s ({:d}%)  — verify recommended".format(
                offset, pct)
        elif conf >= 0.50:
            lbl = "⚠ {:.3f}s ({:d}%)  — verify required".format(
                offset, pct)
        else:
            lbl = "⚠ {:.3f}s ({:d}%)  — low conf, must verify".format(
                offset, pct)
        lbl = "[{}/{}] ".format(idx_new + 1, len(cands)) + lbl

        lv = self._aaf_source_sync_label_vars.get(base)
        if lv:
            lv.set(lbl)
        btn = self._aaf_sync_btns.get(base)
        if btn:
            self._aaf_refresh_sync_btn(base, btn)
        self._aaf_set_sync_state(base, "auto")
        self._aaf_refresh_try_next_btn(base)

        # Live audition: if a QA preview is already playing for this
        # source, re-extract + restart it at the NEW offset so the user
        # hears the candidate immediately instead of having to stop and
        # restart playback manually.  Only restart when this exact
        # source is the one currently auditioning.
        if getattr(self, "_aaf_qa_playing", None) == base:
            try:
                self._aaf_qa_stop()
                self._aaf_qa_play(base)
            except Exception:
                pass

    def _aaf_do_sync(self, base, _sem=None):
        """Run sync detection for this source using the selected reference audio."""
        if self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get():
            return
        if not hasattr(self, "_aaf_syncing"):
            self._aaf_syncing = {}   # base -> spinner text, while its sync runs
        if base in self._aaf_syncing:
            return                   # already running (SYNC ALL pressed twice)
        if not self._aaf_ffmpeg_ready():
            return
        # An offset typed but not yet entered (clicking SYNC doesn't take
        # the focus from the box) is the one meant.
        _pending = getattr(self, "_aaf_offset_entry_vars", {}).get(base)
        if _pending is not None:
            self._aaf_commit_offset(base, _pending)
        self._aaf_push_undo(base)

        # The reference audio is whatever the user has selected in the dropdown.
        # If nothing is selected yet, try one last auto-match.
        audio_var = self._aaf_source_syncaudio_vars.get(base)
        aud_disp  = self._aaf_source_audio_disp_vars.get(base)
        if audio_var and not audio_var.get() and self._aaf_audio_paths:
            ap = match_source_to_video(base, self._aaf_audio_paths)
            if ap:
                audio_var.set(ap)
                if aud_disp:
                    aud_disp.set(self._aaf_aud_label(ap))

        if not audio_var or not audio_var.get():
            messagebox.showwarning("No Reference Audio",
                "Select a reference audio file for this source using the dropdown,\n"
                "or add audio files to the reference audio pool.")
            return

        # Collect all assigned video files for this source (slot 1 + extras).
        # For N>1 files, sync is run against every file and the best confidence
        # winner is promoted to slot-1 — the user doesn't need to know which
        # file has the relevant audio in advance.
        path_by_fn = {self._aaf_vid_label(p): p for p in self._aaf_video_paths}
        _all_vps = []
        fn = self._aaf_source_file_vars.get(base, tk.StringVar()).get()
        if fn != "— no video —" and fn in path_by_fn:
            _all_vps.append(path_by_fn[fn])
        for _ev in getattr(self, "_aaf_source_extra_vars", {}).get(base, []):
            fn2 = _ev.get()
            if fn2 != "— no video —" and fn2 in path_by_fn:
                vp2 = path_by_fn[fn2]
                if vp2 not in _all_vps:
                    _all_vps.append(vp2)

        if not _all_vps:
            messagebox.showwarning("No Video",
                "Assign a video file to this source before syncing.")
            return

        ap = audio_var.get()
        if not os.path.isfile(ap):
            messagebox.showwarning("Missing Audio",
                "Reference audio file not found:\n{}".format(ap))
            return

        # Cloud-placeholder preflight.  os.path.isfile() above passes for a
        # Dropbox/OneDrive online-only file even though none of its bytes are
        # local, and every ffmpeg call downstream then blocks on hydration
        # until its timeout expires.  Detect it here and say so, rather than
        # letting the user watch SYNCING… spin for ten minutes and land on a
        # generic failure.
        _stale = offline_media(_all_vps + [ap])
        if _stale:
            messagebox.showwarning(
                "Media Not Downloaded",
                offline_media_message(_stale, action="sync"))
            return

        start_offset = 0.0
        # The OFFSET box seeds the search.  Sync on its own only looks about
        # ±2 minutes either side of zero, so audio that is a later piece of
        # one long recording (Part 2 of a file split for transcription)
        # starts out of its reach; typing roughly where it starts -- Part 1's
        # length -- lets SYNC find the exact frame there.  It is the offset
        # for the slot-1 video, so only that video is searched around it.
        try:
            _hint = float(self._aaf_source_offset_vars[base].get())
        except (KeyError, ValueError, tk.TclError):
            _hint = None
        _hint_vp = _all_vps[0]
        # Tk vars must be read on the main thread; cache the flag here so
        # the worker thread doesn't touch Tk state.
        _has_slate_flag = bool(self._aaf_source_has_slate_vars.get(
            base, tk.BooleanVar()).get())

        # Disable button and start spinner animation while running.  The row
        # can be redrawn mid-sync (a page switch, another row's lock), so
        # every step looks the button up afresh rather than holding on to
        # the one there now, and a redrawn row reads _aaf_syncing to come
        # back up spinning.
        _spin_frames = ["SYNCING \u00b7  ", "SYNCING \u00b7\u00b7 ", "SYNCING \u00b7\u00b7\u00b7"]
        _spin_idx    = [0]
        self._aaf_syncing[base] = _spin_frames[0]

        def _show_spin():
            btn = self._aaf_sync_btns.get(base)
            if btn is not None:
                try:
                    btn.config(text=self._aaf_syncing[base],
                               state="disabled", fg=SUB)
                except tk.TclError:
                    pass

        def _spin_tick():
            if base not in self._aaf_syncing:
                return
            _spin_idx[0] += 1
            self._aaf_syncing[base] = _spin_frames[_spin_idx[0] % len(_spin_frames)]
            _show_spin()
            self.after(350, _spin_tick)

        _show_spin()
        self.after(350, _spin_tick)

        _ap_basename = basename(ap)
        _n_vps = len(_all_vps)

        def _run():
            if _sem is not None:
                _sem.acquire()
            try:
                def _one(_vp):
                    # drift_out receives the camera-clock drift the three
                    # probes measured (ppm around t_ref); empty when they
                    # could not agree on a line.
                    _dr = {}
                    off, conf, alts = detect_sync_offset(
                        _vp, ap,
                        probe_duration=300.0,
                        start_offset=start_offset,
                        return_candidates=True,
                        has_slate=_has_slate_flag,
                        drift_out=_dr,
                        offset_hint=_hint if _vp == _hint_vp else None)
                    return off, conf, _vp, alts, (_dr or None)
                if _n_vps == 1:
                    return _one(_all_vps[0])
                # Multi-file: probe all candidates in parallel, pick best confidence
                from concurrent.futures import ThreadPoolExecutor as _TPE, as_completed as _asc
                results = []
                with _TPE(max_workers=_n_vps) as _ex:
                    _futs = [_ex.submit(_one, _vp) for _vp in _all_vps]
                    for _f in _asc(_futs):
                        try:
                            results.append(_f.result())
                        except Exception:
                            pass
                if not results:
                    raise RuntimeError(
                        "Sync failed on all {} video files".format(_n_vps))
                return max(results, key=lambda r: r[1])
            finally:
                if _sem is not None:
                    _sem.release()

        def _done(fut):
            try:
                offset, confidence, best_vp, alt_candidates, drift = fut.result()
            except Exception as exc:
                # Not `exc` inside _err: Python unbinds it when this block
                # ends, before _err runs, so the reason was never shown.
                msg = str(exc)
                def _err():
                    self._aaf_syncing.pop(base, None)
                    lv = self._aaf_source_sync_label_vars.get(base)
                    if lv: lv.set("\u26a0 error")
                    btn = self._aaf_sync_btns.get(base)
                    if btn:
                        btn.config(text="\u26a0 error", fg="#e05050", state="normal")
                    messagebox.showerror("Sync Failed", msg)
                self._ui(_err)
                return

            def _apply():
                self._aaf_syncing.pop(base, None)
                # Whether the SYNC row is up to date going in (see the end).
                was_current = self._aaf_row_is_current("sync", base)
                video_before = self._aaf_source_file_vars[base].get()
                # For multi-file sources, promote the winning file to slot-1 so
                # the build step always uses the sync-verified file for all clips.
                # Use _aaf_vid_label (not bare basename) so the stored value
                # matches the dropdown options on a multicam basename collision —
                # writing the bare basename would fall outside `options` and the
                # row's rebuild guard at line 968 would silently wipe the
                # assignment on the next rebuild.
                best_fn = self._aaf_vid_label(best_vp)
                sv = self._aaf_source_file_vars.get(base)
                if sv and sv.get() != best_fn:
                    # SWAP with the slot the winner already occupies — never
                    # a plain overwrite.  Every candidate came FROM this
                    # source's slots, so the winner is almost always sitting
                    # in an extra slot; assigning it to slot 1 without
                    # vacating that slot leaves it in both, which duplicates
                    # one camera and silently drops whatever slot 1 held.
                    # (Seen in the field: slots went [CAM 1, CAM 2, CAM 3] ->
                    # [CAM 2, CAM 2, CAM 3], so the build stacked CAM 2 twice
                    # and never used CAM 1.)  Only the file labels trade
                    # places: the parallel per-slot sync/audio/offset lists
                    # are unbuilt plumbing whose slot-1 entries are the
                    # source's real reference audio and offset, and swapping
                    # those would clear them.
                    _prev_fn = sv.get()
                    for _ev in getattr(self, "_aaf_source_extra_vars",
                                       {}).get(base, []):
                        if _ev.get() == best_fn:
                            _ev.set(_prev_fn)
                            break
                    sv.set(best_fn)
                    # For single-slot view, update the button label directly
                    n_slots = getattr(self, "_aaf_source_slot_counts", {}).get(base, 1)
                    if n_slots == 1:
                        btn_lbl = getattr(self, "_aaf_vid_btn_labels", {}).get(base)
                        if btn_lbl:
                            try:
                                btn_lbl.config(text=best_fn)
                            except Exception:
                                pass

                offset_var = self._aaf_source_offset_vars.get(base)
                if offset_var:
                    offset_var.set("{:.3f}".format(offset))
                sync_var = self._aaf_source_sync_vars.get(base)
                if sync_var:
                    sync_var.set(True)

                # Store the unified candidate list (primary auto pick at
                # index 0, alternates after) plus the active cycle index
                # so the inline TRY NEXT button can audition them
                # without opening the ALIGN dialog.
                if not hasattr(self, "_aaf_source_sync_candidates"):
                    self._aaf_source_sync_candidates = {}
                if not hasattr(self, "_aaf_source_sync_cand_idx"):
                    self._aaf_source_sync_cand_idx = {}
                self._aaf_source_sync_candidates[base] = (
                    [(float(offset), float(confidence))]
                    + [(float(t), float(c))
                       for (t, c) in (alt_candidates or [])
                       if abs(float(t) - float(offset)) > 0.01])
                self._aaf_source_sync_cand_idx[base] = 0
                # Drift belongs to the primary pick; cycling to an
                # alternate drops it, cycling back restores it.
                if not hasattr(self, "_aaf_source_drift_auto"):
                    self._aaf_source_drift_auto = {}
                self._aaf_source_drift_auto[base] = drift
                self._aaf_set_drift(base, drift)

                pct = int(confidence * 100)
                # Confidence tiers calibrated from real-world false-positive
                # rates in sync_corrections.jsonl: 0.95+ was consistently
                # correct, 0.85-0.94 was usually within ~0.5 s of truth,
                # below 0.85 had a meaningful rate of multi-second errors
                # that need manual verification.  Very large offsets (>30 s)
                # are almost always wrong-reference-file matches — flag
                # them distinctly regardless of confidence.
                large = abs(offset) > 30.0
                if large:
                    lbl = "\u26a0 {:.3f}s ({:d}%)  — verify ref audio!".format(offset, pct)
                elif confidence >= 0.95:
                    lbl = "\u2713 {:.3f}s ({:d}%)".format(offset, pct)
                elif confidence >= 0.85:
                    lbl = "\u26a0 {:.3f}s ({:d}%)  — verify recommended".format(offset, pct)
                elif confidence >= 0.50:
                    lbl = "\u26a0 {:.3f}s ({:d}%)  — verify required".format(offset, pct)
                else:
                    lbl = "\u26a0 {:.3f}s ({:d}%)  — low conf, must verify".format(offset, pct)
                lbl += self._aaf_drift_suffix(drift)

                lv = self._aaf_source_sync_label_vars.get(base)
                if lv: lv.set(lbl)
                # Stop the spinner here: a re-sync that lands on exactly the
                # result already shown leaves the row's state unchanged, so
                # the redraw below would skip it.
                btn = self._aaf_sync_btns.get(base)
                if btn:
                    btn.config(state="normal")
                    self._aaf_refresh_sync_btn(base, btn)

                # Mark as auto-synced (amber dot) until manually confirmed
                self._aaf_set_sync_state(base, "auto")
                # Show / refresh the inline TRY NEXT button on the row
                # so the user can cycle through alternates without
                # opening ALIGN.
                try:
                    self._aaf_refresh_try_next_btn(base)
                except Exception:
                    pass

                # That is every part of the SYNC row a result changes --
                # verdict, offset, dot, ACCEPT, TRY NEXT -- so a row that was
                # up to date going in still is: record it rather than redraw
                # it (SYNC ALL lands a dozen results at once, and a redraw
                # each stalled the window).  A row already behind, or whose
                # video was just swapped, is redrawn.
                if (was_current
                        and self._aaf_source_file_vars[base].get() == video_before):
                    self._aaf_mark_row_current("sync", base)
                else:
                    self._rebuild_aaf_source_rows()

            self._ui(_apply)

        from concurrent.futures import ThreadPoolExecutor
        ex  = ThreadPoolExecutor(max_workers=1)
        fut = ex.submit(_run)
        fut.add_done_callback(_done)
        ex.shutdown(wait=False)

    # ── Sync Preview ────────────────────────────────────────────────────────

    # ── Video-only sources ───────────────────────────────────────────────────
    # Riverside "raw-video" exports and most camera proxies carry no audio
    # track at all.  There is no second waveform to align against, so ALIGN
    # is a dead end on those rows — grey it out rather than let the user
    # open a dialog that can only report a failure.

    def _aaf_assigned_video_path(self, base):
        """Absolute path of the video in *base*'s first slot, or None."""
        sv = self._aaf_source_file_vars.get(base)
        fn = sv.get() if sv is not None else ""
        if not fn or fn == "— no video —":
            return None
        for p in getattr(self, "_aaf_video_paths", []):
            if self._aaf_vid_label(p) == fn:
                return p
        return None

    def _aaf_video_has_audio(self, path, on_ready=None):
        """True / False for *path* carrying an audio stream, or None when it
        has not been probed yet.

        ffprobe is far too slow to run inline on every row — a 30-source AAF
        would stall the rebuild for about a second — so the answer is cached
        and filled in from a worker thread.  Callers treat None as "assume
        audio for now" and re-render via *on_ready* once the probe lands.
        """
        cache = getattr(self, "_aaf_vid_audio_cache", None)
        if cache is None:
            cache = self._aaf_vid_audio_cache = {}
        if path in cache:
            return cache[path]

        pending = getattr(self, "_aaf_vid_audio_pending", None)
        if pending is None:
            pending = self._aaf_vid_audio_pending = set()
        if path in pending:
            return None
        pending.add(path)

        def _work():
            from engines import has_audio_track
            return has_audio_track(path)

        def _done(fut):
            try:
                has = fut.result()
            except Exception:
                has = True     # probe itself failed — do not punish the row
            def _apply():
                pending.discard(path)
                cache[path] = has
                if on_ready:
                    on_ready()
            self._ui(_apply)

        from concurrent.futures import ThreadPoolExecutor
        ex  = ThreadPoolExecutor(max_workers=1)
        fut = ex.submit(_work)
        fut.add_done_callback(_done)
        ex.shutdown(wait=False)
        return None

    def _aaf_refresh_align_btn(self, base):
        """Enable / grey the row's ALIGN button for the current assignment."""
        btn = getattr(self, "_aaf_align_btns", {}).get(base)
        if btn is None:
            return
        try:
            if not btn.winfo_exists():
                return
        except Exception:
            return

        locked = self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get()
        vp     = self._aaf_assigned_video_path(base)
        # None (not probed yet) reads as "has audio" so the button never
        # flickers disabled on a file that turns out to be fine.
        silent = (vp is not None
                  and self._aaf_video_has_audio(
                      vp, on_ready=lambda b=base: self._aaf_refresh_align_btn(b))
                  is False)
        dead = locked or silent
        try:
            btn.config(fg=SUB if dead else TEXT,
                       cursor="" if dead else "hand2",
                       bg=SURF3)
        except tk.TclError:
            pass

    def _aaf_open_align(self, base):
        """Open the waveform alignment dialog for manual verification/adjustment."""
        if self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get():
            return
        if not self._aaf_ffmpeg_ready():
            return
        fn = self._aaf_source_file_vars.get(base, tk.StringVar()).get()
        if fn == "— no video —":
            messagebox.showwarning("No Video",
                "Assign a video file to this source before opening alignment.")
            return
        path_by_fn = {self._aaf_vid_label(p): p for p in self._aaf_video_paths}
        vp = path_by_fn.get(fn)
        if not vp:
            return
        # A cold probe returns None and the dialog opens anyway — it now
        # reports the missing track clearly — but the button greys itself
        # once the answer lands, so the dead end is only ever hit once.
        if self._aaf_video_has_audio(
                vp, on_ready=lambda b=base: self._aaf_refresh_align_btn(b)) is False:
            messagebox.showwarning("Video Has No Audio",
                "{}\n\nThis file has no audio track, so there is no waveform "
                "to align against the reference. Assign the video that carries "
                "the scratch mic for this source."
                .format(os.path.basename(vp)))
            return
        ap = self._aaf_source_syncaudio_vars.get(base, tk.StringVar()).get()
        if not ap or not os.path.isfile(ap):
            messagebox.showwarning("No Reference Audio",
                "Select a reference audio file for this source before aligning.")
            return
        try:
            offset = float(self._aaf_source_offset_vars[base].get())
        except (KeyError, ValueError):
            offset = 0.0
        self._aaf_open_sync_preview(base, vp, ap, offset)

    def _aaf_open_sync_preview(self, base, video_path, audio_path, offset):
        """Open the waveform sync-preview dialog for manual verification."""
        def _on_accept(accepted_offset):
            # ── Log correction for feedback analysis ──────────────────────
            try:
                import json as _json, datetime as _dt, os as _os
                _cache_dir = _os.path.join(_app_state_dir(), ".pb_cache")
                _os.makedirs(_cache_dir, exist_ok=True)
                _correction_ms = round(abs(accepted_offset - offset) * 1000, 1)
                _verdict = ("exact"  if _correction_ms < 50  else
                            "close"  if _correction_ms < 500 else
                            "wrong")
                # Record the cal_global active at the time of this run so
                # detect_sync_offset can decode the auto_T correctly even if
                # _T_CAL_GLOBAL changes later.
                try:
                    from parsers import detect_sync_offset as _dso
                    import inspect as _ins
                    _src = _ins.getsource(_dso)
                    import re as _re
                    _m = _re.search(r"_T_CAL_GLOBAL\s*=\s*([-+]?[\d.]+)", _src)
                    _cal_global = float(_m.group(1)) if _m else -0.006
                except Exception:
                    _cal_global = -0.006

                _entry = {
                    "ts":            _dt.datetime.now().isoformat(timespec="seconds"),
                    "source":        base,
                    "video":         os.path.basename(video_path),
                    "audio":         os.path.basename(audio_path),
                    "auto_T":        round(offset, 4),
                    "accepted_T":    round(accepted_offset, 4),
                    "correction_ms": _correction_ms,
                    "verdict":       _verdict,
                    "cal_global":    _cal_global,
                }
                with open(_os.path.join(_cache_dir, "sync_corrections.jsonl"),
                          "a", encoding="utf-8") as _fh:
                    _fh.write(_json.dumps(_entry) + "\n")
            except Exception:
                pass

            # ── Background signal verification ────────────────────────────
            # Run a Stage-3 xcorr at the accepted offset to confirm waveform
            # agreement.  Appends a "verified" entry to sync_corrections.jsonl
            # so future algorithm runs have signal-backed ground truth.
            def _verify_bg(vp=video_path, ap=audio_path,
                           acc=accepted_offset, src=base):
                try:
                    import json as _jv, datetime as _dv, os as _ov
                    _v_T, _v_conf = verify_sync_at_offset(vp, ap, acc)
                    _cache = _ov.path.join(_app_state_dir(), ".pb_cache")
                    _ve = {
                        "ts":            _dv.datetime.now().isoformat(timespec="seconds"),
                        "source":        src,
                        "video":         _ov.path.basename(vp),
                        "audio":         _ov.path.basename(ap),
                        "accepted_T":    round(acc, 4),
                        "verified_T":    _v_T,
                        "verified_conf": _v_conf,
                        "verdict":       "verified",
                    }
                    with open(_ov.path.join(_cache, "sync_corrections.jsonl"),
                              "a", encoding="utf-8") as _fv:
                        _fv.write(_jv.dumps(_ve) + "\n")
                except Exception:
                    pass
            import threading as _thr
            _thr.Thread(target=_verify_bg, daemon=True).start()
            # ── Apply accepted offset to UI ────────────────────────────────
            self._aaf_push_undo(base)
            ov = self._aaf_source_offset_vars.get(base)
            if ov:
                ov.set("{:.3f}".format(accepted_offset))
            sv = self._aaf_source_sync_vars.get(base)
            if sv:
                sv.set(True)
            lv = self._aaf_source_sync_label_vars.get(base)
            if lv:
                lv.set("\u2713 {:.3f}s (manual)".format(accepted_offset)
                       + self._aaf_drift_suffix(self._aaf_get_drift(base)))
            btn = self._aaf_sync_btns.get(base)
            if btn:
                self._aaf_refresh_sync_btn(base, btn)
            # Mark as manually confirmed (green dot) and auto-lock
            self._aaf_set_sync_state(base, "manual")
            self._aaf_apply_lock(base, True)

        # Stop any in-progress sync preview playback before opening ALIGN.
        # The user clicking ALIGN signals they want to inspect — silence first.
        try:
            import winsound as _ws
            _ws.PlaySound(None, _ws.SND_PURGE)
        except Exception:
            pass

        # Close any existing preview for this source before opening a fresh one
        prev = self._aaf_sync_previews.get(base)
        if prev is not None:
            try: prev.close()
            except Exception: pass

        dlg = SyncPreviewDialog(
            self, video_path, audio_path,
            initial_offset=offset,
            on_accept=_on_accept,
            source_name=base)
        self._aaf_sync_previews[base] = dlg

    # ── Sync helpers ─────────────────────────────────────────────────────────

    _STATE_DOT_COLORS = {"": SUB, "auto": WARN, "manual": SUCCESS}

    @staticmethod
    def _confirm_btn_style(state):
        """Return (text, fg) for the ACCEPT confirm button given sync state."""
        if state == "auto":
            return "\u2713 ACCEPT", WARN
        if state == "manual":
            return "\u2713 ACCEPTED", SUCCESS
        return "\u2713 ACCEPT", SUB

    def _aaf_sync_snapshot(self, base):
        """Return a dict capturing the current sync state of *base*."""
        return {
            "offset":  self._aaf_source_offset_vars.get(base, tk.StringVar()).get(),
            "state":   self._aaf_sync_state_vars.get(base, tk.StringVar()).get(),
            "locked":  self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get(),
            "enabled": self._aaf_source_sync_vars.get(base, tk.BooleanVar()).get(),
            "label":   self._aaf_source_sync_label_vars.get(base, tk.StringVar()).get(),
            "drift":   self._aaf_get_drift(base),
        }

    def _aaf_push_undo(self, base):
        """Snapshot current state onto the undo stack; clear redo stack."""
        stack = getattr(self, "_sync_undo_stack", None)
        if stack is None:
            self._sync_undo_stack = []
            self._sync_redo_stack = []
            stack = self._sync_undo_stack
        stack.append((base, self._aaf_sync_snapshot(base)))
        if len(stack) > 30:
            stack.pop(0)
        self._sync_redo_stack.clear()

    def _aaf_full_snapshot(self):
        """Capture the complete source list and all state for full undo (e.g. source removal)."""
        snap = {
            "__type__": "full",
            "sources": list(self._aaf_sources),
            "hidden_sources": sorted(getattr(self, "_aaf_hidden_sources", set())),
            "assignments": {b: sv.get()
                            for b, sv in self._aaf_source_file_vars.items()},
            "sync": {},
        }
        for b in self._aaf_sources:
            snap["sync"][b] = {
                "enabled":    self._aaf_source_sync_vars.get(b, tk.BooleanVar()).get(),
                "audio_path": self._aaf_source_syncaudio_vars.get(b, tk.StringVar()).get(),
                "audio_disp": self._aaf_source_audio_disp_vars.get(b, tk.StringVar()).get(),
                "offset":     self._aaf_source_offset_vars.get(b, tk.StringVar(value="0.000")).get(),
                "label":      self._aaf_source_sync_label_vars.get(b, tk.StringVar()).get(),
                "state":      self._aaf_sync_state_vars.get(b, tk.StringVar()).get(),
                "needs_sync": self._aaf_needs_sync_vars.get(b, tk.BooleanVar()).get(),
                "locked":     self._aaf_sync_locked_vars.get(b, tk.BooleanVar()).get(),
                "drift":      self._aaf_get_drift(b),
                # Per-extra-slot values (Slice A) so undo restores per-slot
                # edits, not just slot 1.
                "extra_enabled":    [bv.get() for bv in
                    getattr(self, "_aaf_source_sync_extra_vars",      {}).get(b, [])],
                "extra_audio_path": [sv.get() for sv in
                    getattr(self, "_aaf_source_syncaudio_extra_vars", {}).get(b, [])],
                "extra_offset":     [sv.get() for sv in
                    getattr(self, "_aaf_source_offset_extra_vars",    {}).get(b, [])],
            }
        snap["multi_mode"] = {
            b: self._aaf_source_multi_mode_vars[b].get()
            for b in self._aaf_sources
            if b in getattr(self, "_aaf_source_multi_mode_vars", {})
        }
        snap["slot_counts"] = dict(getattr(self, "_aaf_source_slot_counts", {}))
        snap["extra_assignments"] = {
            b: [ev.get() for ev in
                getattr(self, "_aaf_source_extra_vars", {}).get(b, [])]
            for b in self._aaf_sources
        }
        return snap

    def _aaf_push_full_undo(self):
        """Push a full-state snapshot — used before destructive operations like source removal."""
        stack = getattr(self, "_sync_undo_stack", None)
        if stack is None:
            self._sync_undo_stack = []
            self._sync_redo_stack = []
            stack = self._sync_undo_stack
        stack.append(self._aaf_full_snapshot())
        if len(stack) > 30:
            stack.pop(0)
        self._sync_redo_stack.clear()

    def _aaf_full_restore(self, snap):
        """Restore a full-state snapshot captured by _aaf_full_snapshot."""
        saved_sources = snap.get("sources", [])
        assignments   = snap.get("assignments", {})
        sync_data     = snap.get("sync", {})

        # Restore source list order (only sources present in the snapshot)
        self._aaf_sources[:] = [b for b in saved_sources if b in self._aaf_sources
                                 or b in sync_data]
        self._aaf_hidden_sources = set(snap.get("hidden_sources", []))

        # Re-create any vars that were removed
        options = ["— no video —"] + [self._aaf_vid_label(p) for p in self._aaf_video_paths]
        for b in saved_sources:
            if b not in self._aaf_source_file_vars:
                self._aaf_source_file_vars[b]       = tk.StringVar(value="— no video —")
            # Per-slot extras + multi-mode default seeds (values applied
            # further down alongside the scalar restore).
            if b not in getattr(self, "_aaf_source_sync_extra_vars", {}):
                self._aaf_source_sync_extra_vars[b]      = []
            if b not in getattr(self, "_aaf_source_syncaudio_extra_vars", {}):
                self._aaf_source_syncaudio_extra_vars[b] = []
            if b not in getattr(self, "_aaf_source_offset_extra_vars", {}):
                self._aaf_source_offset_extra_vars[b]    = []
            if b not in getattr(self, "_aaf_source_multi_mode_vars", {}):
                self._aaf_source_multi_mode_vars[b]      = tk.StringVar(
                    value="simultaneous")
            if b not in self._aaf_source_sync_vars:
                self._aaf_source_sync_vars[b]       = tk.BooleanVar(value=False)
            if b not in self._aaf_source_syncaudio_vars:
                self._aaf_source_syncaudio_vars[b]  = tk.StringVar(value="")
            if b not in self._aaf_source_audio_disp_vars:
                self._aaf_source_audio_disp_vars[b] = tk.StringVar(value="— no audio —")
            if b not in self._aaf_source_offset_vars:
                self._aaf_source_offset_vars[b]     = tk.StringVar(value="0.000")
            if b not in self._aaf_source_sync_label_vars:
                self._aaf_source_sync_label_vars[b] = tk.StringVar(value="")
            if b not in self._aaf_sync_state_vars:
                self._aaf_sync_state_vars[b]        = tk.StringVar(value="")
            if b not in self._aaf_needs_sync_vars:
                self._aaf_needs_sync_vars[b]        = tk.BooleanVar(value=False)
            if b not in self._aaf_sync_locked_vars:
                self._aaf_sync_locked_vars[b]       = tk.BooleanVar(value=False)

        # Apply saved values
        _slot_counts_snap        = snap.get("slot_counts", {}) or {}
        _extra_assignments_snap  = snap.get("extra_assignments", {}) or {}
        _multi_mode_snap         = snap.get("multi_mode", {}) or {}
        for b in saved_sources:
            fn = assignments.get(b, "— no video —")
            if fn in options:
                self._aaf_source_file_vars[b].set(fn)
            sd = sync_data.get(b, {})
            self._aaf_source_sync_vars[b].set(sd.get("enabled", False))
            self._aaf_source_syncaudio_vars[b].set(sd.get("audio_path", ""))
            self._aaf_source_audio_disp_vars[b].set(sd.get("audio_disp", "— no audio —"))
            self._aaf_source_offset_vars[b].set(sd.get("offset", "0.000"))
            self._aaf_source_sync_label_vars[b].set(sd.get("label", ""))
            self._aaf_sync_state_vars[b].set(sd.get("state", ""))
            self._aaf_needs_sync_vars[b].set(sd.get("needs_sync", False))
            self._aaf_sync_locked_vars[b].set(sd.get("locked", False))
            self._aaf_set_drift(b, sd.get("drift"))

            # Restore slot count, extra file assignments, per-slot
            # sync/syncaudio/offset extras, and multi_mode.  Extras are
            # sized to match the restored slot count; legacy snapshots
            # missing these keys just get empty lists (safe defaults).
            _n = _slot_counts_snap.get(b, 1)
            self._aaf_source_slot_counts[b] = _n
            _n_extra = max(0, _n - 1)
            _evs = self._aaf_source_extra_vars.get(b, [])
            del _evs[_n_extra:]
            while len(_evs) < _n_extra:
                _evs.append(tk.StringVar(value="— no video —"))
            for _i, _fn in enumerate(_extra_assignments_snap.get(b, [])):
                if _i < _n_extra:
                    _evs[_i].set(_fn if _fn in options else "— no video —")
            self._aaf_source_extra_vars[b] = _evs
            for _attr, _key, _seed in (
                ("_aaf_source_sync_extra_vars",      "extra_enabled",    lambda: tk.BooleanVar(value=False)),
                ("_aaf_source_syncaudio_extra_vars", "extra_audio_path", lambda: tk.StringVar(value="")),
                ("_aaf_source_offset_extra_vars",    "extra_offset",     lambda: tk.StringVar(value="0.000")),
            ):
                _d = getattr(self, _attr, None)
                if _d is None:
                    continue
                _lst = _d.get(b, [])
                del _lst[_n_extra:]
                while len(_lst) < _n_extra:
                    _lst.append(_seed())
                for _i, _v in enumerate(sd.get(_key, []) or []):
                    if _i < _n_extra:
                        try: _lst[_i].set(_v)
                        except Exception: pass
                _d[b] = _lst
            if b in _multi_mode_snap and b in getattr(self, "_aaf_source_multi_mode_vars", {}):
                self._aaf_source_multi_mode_vars[b].set(_multi_mode_snap[b])

        # Everything may have changed: redraw the page outright.
        self._rebuild_aaf_source_rows(force=True)

    def _aaf_sync_restore(self, base, snap):
        """Apply a snapshot dict to *base* and refresh the UI."""
        ov = self._aaf_source_offset_vars.get(base)
        if ov: ov.set(snap.get("offset", "0.000"))
        lv = self._aaf_source_sync_label_vars.get(base)
        if lv: lv.set(snap.get("label", ""))
        sv = self._aaf_source_sync_vars.get(base)
        if sv: sv.set(snap.get("enabled", False))
        lkv = self._aaf_sync_locked_vars.get(base)
        if lkv: lkv.set(snap.get("locked", False))
        self._aaf_set_sync_state(base, snap.get("state", ""))
        self._aaf_set_drift(base, snap.get("drift"))
        btn = self._aaf_sync_btns.get(base)
        if btn:
            self._aaf_refresh_sync_btn(base, btn)
        # If locked state changed, rebuild so button enable/disable updates
        self._rebuild_aaf_source_rows()

    def _aaf_sync_undo(self):
        stack = getattr(self, "_sync_undo_stack", [])
        if not stack:
            return
        entry = stack.pop()
        if isinstance(entry, dict) and entry.get("__type__") == "full":
            redo = self._aaf_full_snapshot()
            getattr(self, "_sync_redo_stack", []).append(redo)
            self._aaf_full_restore(entry)
        else:
            base, snap = entry
            redo_snap = self._aaf_sync_snapshot(base)
            getattr(self, "_sync_redo_stack", []).append((base, redo_snap))
            self._aaf_sync_restore(base, snap)

    def _aaf_sync_redo(self):
        stack = getattr(self, "_sync_redo_stack", [])
        if not stack:
            return
        entry = stack.pop()
        if isinstance(entry, dict) and entry.get("__type__") == "full":
            undo = self._aaf_full_snapshot()
            getattr(self, "_sync_undo_stack", []).append(undo)
            self._aaf_full_restore(entry)
        else:
            base, snap = entry
            undo_snap = self._aaf_sync_snapshot(base)
            getattr(self, "_sync_undo_stack", []).append((base, undo_snap))
            self._aaf_sync_restore(base, snap)

    def _aaf_set_sync_state(self, base, state):
        """Set sync state var and update dot + confirm button colours."""
        ssv = self._aaf_sync_state_vars.get(base)
        if ssv:
            ssv.set(state)
        dot = getattr(self, "_aaf_sync_dot_labels", {}).get(base)
        if dot:
            try:
                dot.config(fg=self._STATE_DOT_COLORS.get(state, SUB))
            except Exception:
                pass
        cfm = getattr(self, "_aaf_confirm_btns", {}).get(base)
        if cfm:
            try:
                text, fg = self._confirm_btn_style(state)
                # Only update colour if not locked (locked items are greyed out)
                locked = self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get()
                if not locked:
                    cfm.config(text=text, fg=fg)
            except Exception:
                pass

    def _aaf_confirm_sync(self, base):
        """Accept the auto-detected offset, mark as confirmed, and lock."""
        if self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get():
            return
        state = self._aaf_sync_state_vars.get(base, tk.StringVar()).get()
        if not state:
            return   # nothing to confirm
        self._aaf_qa_stop()
        self._aaf_push_undo(base)
        sv = self._aaf_source_sync_vars.get(base)
        if sv:
            sv.set(True)
        self._aaf_set_sync_state(base, "manual")
        # Auto-lock after accepting so it can't be accidentally changed
        self._aaf_apply_lock(base, True)
        # ── Log acceptance for feedback analysis ──────────────────────────
        try:
            import json as _json, datetime as _dt, os as _os
            _ov = self._aaf_source_offset_vars.get(base)
            _offset = float(_ov.get()) if _ov else 0.0
            _vp = self._aaf_source_file_vars.get(base, tk.StringVar()).get()
            _ap = self._aaf_source_syncaudio_vars.get(base, tk.StringVar()).get()
            _cache_dir = _os.path.join(_app_state_dir(), ".pb_cache")
            _os.makedirs(_cache_dir, exist_ok=True)
            _entry = {
                "ts":      _dt.datetime.now().isoformat(timespec="seconds"),
                "source":  base,
                "video":   _os.path.basename(_vp) if _vp else "",
                "audio":   _os.path.basename(_ap) if _ap else "",
                "auto_T":  round(_offset, 4),
                "verdict": "accepted",   # user was happy with auto result
            }
            with open(_os.path.join(_cache_dir, "sync_corrections.jsonl"),
                      "a", encoding="utf-8") as _fh:
                _fh.write(_json.dumps(_entry) + "\n")
        except Exception:
            pass

    def _aaf_apply_lock(self, base, locked):
        """Set lock state and refresh lock button + dependent widgets."""
        lkv = self._aaf_sync_locked_vars.get(base)
        if lkv:
            lkv.set(locked)
        lock_btn = getattr(self, "_aaf_lock_btns", {}).get(base)
        if lock_btn:
            try:
                lock_btn.config(text="\U0001f512" if locked else "\U0001f513",
                                fg=WARN if locked else SUB)
            except Exception:
                pass
        # Rebuild so all dependent buttons (SYNC, ALIGN, RESET, apply ck) update
        self._rebuild_aaf_source_rows()

    def _aaf_toggle_lock(self, base):
        """Toggle the sync lock for *base*."""
        current = self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get()
        self._aaf_push_undo(base)
        self._aaf_apply_lock(base, not current)

    # ── Custom track map ─────────────────────────────────────────────────
    _TRACK_MAP_CHOICES = ["Video {}".format(i) for i in range(1, 9)]

    def _aaf_track_map_var(self, base, slot):
        """StringVar naming the video track for camera (*base*, *slot*).
        Default "Video {slot+1}": the same rig over several sessions lands
        each camera on one track with no setup at all."""
        if not hasattr(self, "_aaf_track_map_vars"):
            self._aaf_track_map_vars = {}
        v = self._aaf_track_map_vars.get((base, slot))
        if v is None:
            v = tk.StringVar(value="Video {}".format(slot + 1))
            self._aaf_track_map_vars[(base, slot)] = v
        return v

    def _aaf_track_name_for(self, group_mode, base, vp, angle_i, clip_track_name):
        """Video track name for one camera of one clip under *group_mode*.
        Audio tracks (clip audio on angle 0, camera audio per angle) take
        the same name, so cameras sharing a video track share those too.
        "_consolidate_" is the placeholder the interval scheduler replaces."""
        if group_mode == "custom":
            return self._aaf_track_map_var(base, angle_i).get().strip() or \
                "Video {}".format(angle_i + 1)
        if group_mode == "by_source":
            base_tn = self._aaf_vid_label(vp) if vp else "No Video"
        elif group_mode == "by_track":
            base_tn = clip_track_name or "Unknown Track"
        else:
            return "_consolidate_"
        if angle_i == 0:
            return base_tn
        return "{}  \u00b7  ANGLE {}".format(base_tn, angle_i + 1)

    @staticmethod
    def _aaf_sort_track_names(names):
        """"Video 1", "Video 2", ... in numeric order (Video 1 is V1, the
        bottom track); anything else after, in the order given."""
        def _key(n):
            m = re.match(r"^\s*Video\s+(\d+)\s*$", n, re.IGNORECASE)
            return (0, int(m.group(1)), "") if m else (1, 0, "")
        order = {n: i for i, n in enumerate(names)}
        return sorted(names, key=lambda n: _key(n) + (order[n],))

    def _aaf_build_track_map_panel(self):
        """(Re)populate the custom track map: one row per camera."""
        frame = getattr(self, "_aaf_track_map_frame", None)
        if frame is None:
            return
        for w in frame.winfo_children():
            w.destroy()
        tk.Label(frame,
                 text="Each camera goes to the track named here.  Cameras on "
                      "the same video track also share its clip-audio and "
                      "camera-audio tracks.",
                 font=FB, bg=SURF, fg=SUB, anchor="w", justify="left"
                 ).pack(anchor="w", pady=(2, 4))
        hidden = getattr(self, "_aaf_hidden_sources", set())
        for base in getattr(self, "_aaf_sources", []):
            if base in hidden:
                continue
            labels = [self._aaf_source_file_vars.get(base, tk.StringVar(
                value="\u2014 no video \u2014")).get()]
            labels += [ev.get() for ev in
                       getattr(self, "_aaf_source_extra_vars", {}).get(base, [])]
            n = max(1, getattr(self, "_aaf_source_slot_counts", {}).get(base, 1))
            for slot in range(n):
                lbl = labels[slot] if slot < len(labels) else "\u2014 no video \u2014"
                r = tk.Frame(frame, bg=SURF)
                r.pack(anchor="w", pady=1)
                tk.Label(r, text="{}  \u00b7  {}".format(base, lbl), font=FB,
                         bg=SURF, fg=TEXT, width=52, anchor="w").pack(side="left")
                tk.Label(r, text="\u2192", font=FB, bg=SURF, fg=SUB).pack(
                    side="left", padx=6)
                _FlatDropdown(r, self._aaf_track_map_var(base, slot),
                              self._TRACK_MAP_CHOICES, font=FB, width=10
                              ).pack(side="left")
        self._aaf_track_map_sig = self._aaf_track_map_signature()

    def _aaf_track_map_signature(self):
        """What the custom track map lists: each camera, and the var its
        dropdown is bound to.  The panel is redrawn when this changes."""
        hidden = getattr(self, "_aaf_hidden_sources", set())
        tm_vars = getattr(self, "_aaf_track_map_vars", {})
        sig = []
        for base in getattr(self, "_aaf_sources", []):
            if base in hidden:
                continue
            sv = self._aaf_source_file_vars.get(base)
            labels = [sv.get() if sv is not None else "— no video —"]
            labels += [ev.get() for ev in
                       getattr(self, "_aaf_source_extra_vars", {}).get(base, [])]
            n = max(1, getattr(self, "_aaf_source_slot_counts", {}).get(base, 1))
            sig.append((base, n, tuple(labels[:n]),
                        tuple(id(tm_vars.get((base, s))) for s in range(n))))
        return tuple(sig)

    def _aaf_get_drift(self, base):
        """Camera-clock drift for *base* as {"ppm", "t_ref", ...} or None."""
        d = getattr(self, "_aaf_source_drift", {}).get(base)
        return dict(d) if d else None

    def _aaf_set_drift(self, base, drift):
        """Store (or clear, with None) the drift the sync probes measured.
        Lives beside the offset: saved in the setup, carried by undo,
        cleared with the rest of the sync state when the video or the
        reference audio changes."""
        if not hasattr(self, "_aaf_source_drift"):
            self._aaf_source_drift = {}
        if drift:
            self._aaf_source_drift[base] = dict(drift)
        else:
            self._aaf_source_drift.pop(base, None)

    @staticmethod
    def _aaf_drift_suffix(drift):
        """Label tail for a measured drift; empty below 1 ppm."""
        try:
            ppm = float((drift or {}).get("ppm", 0.0) or 0.0)
        except Exception:
            return ""
        return ("  \u00b7 drift {:+.0f} ppm".format(ppm)
                if abs(ppm) >= 1.0 else "")

    def _aaf_clear_sync_candidates(self, base):
        """Drop the per-source sync candidate list + cycle index and
        refresh the inline TRY NEXT button.  Candidates are measured
        against a SPECIFIC (video, audio) pair — when either changes, or
        sync is reset/invalidated, the stored candidates are stale and
        clicking TRY NEXT would otherwise apply an offset measured
        against the previous file."""
        cands = getattr(self, "_aaf_source_sync_candidates", None)
        if cands is not None:
            cands.pop(base, None)
        idx = getattr(self, "_aaf_source_sync_cand_idx", None)
        if idx is not None:
            idx.pop(base, None)
        try:
            self._aaf_refresh_try_next_btn(base)
        except Exception:
            pass

    def _aaf_reset_sync(self, base):
        """Reset sync state for *base* back to zero."""
        if self._aaf_sync_locked_vars.get(base, tk.BooleanVar()).get():
            return
        if not self._aaf_ffmpeg_ready():
            return
        self._aaf_push_undo(base)
        ov = self._aaf_source_offset_vars.get(base)
        if ov: ov.set("0.000")
        sv = self._aaf_source_sync_vars.get(base)
        if sv: sv.set(False)
        lv = self._aaf_source_sync_label_vars.get(base)
        if lv: lv.set("")
        self._aaf_set_sync_state(base, "")
        # Drop stale candidates + hide the inline TRY NEXT — they were
        # measured against this base's previous sync run, so cycling
        # would apply a now-irrelevant offset.
        self._aaf_clear_sync_candidates(base)
        btn = self._aaf_sync_btns.get(base)
        if btn:
            self._aaf_refresh_sync_btn(base, btn)

    def _aaf_qa_stop(self):
        """Stop any currently-playing QA audio and reset its button."""
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
        prev = getattr(self, "_aaf_qa_playing", None)
        if prev:
            btn = self._aaf_qa_btns.get(prev)
            if btn:
                try:
                    btn.config(text="\u25b6 PREVIEW", fg=TEXT)
                except Exception:
                    pass
        self._aaf_qa_playing = None

    def _aaf_qa_toggle(self, base):
        """Toggle QA playback: start if idle/different source, stop if already playing."""
        if getattr(self, "_aaf_qa_playing", None) == base:
            self._aaf_qa_stop()
            return
        self._aaf_qa_stop()   # stop any other source first
        self._aaf_qa_play(base)

    def _aaf_qa_play(self, base):
        """Extract a 10-second middle segment of the aligned pair and play it."""
        fn = self._aaf_source_file_vars.get(base, tk.StringVar()).get()
        if fn == "— no video —":
            messagebox.showwarning("No Video",
                "Assign a video file to this source before QA playback.")
            return
        path_by_fn = {self._aaf_vid_label(p): p for p in self._aaf_video_paths}
        vp = path_by_fn.get(fn)
        if not vp:
            return
        ap = self._aaf_source_syncaudio_vars.get(base, tk.StringVar()).get()
        if not ap or not os.path.isfile(ap):
            messagebox.showwarning("No Reference Audio",
                "Select and sync a reference audio file before QA playback.")
            return
        try:
            offset_s = float(self._aaf_source_offset_vars[base].get())
        except (KeyError, ValueError):
            offset_s = 0.0

        import tempfile, wave as _wave
        tmp_dir = getattr(self, "_qa_tmp_dir", None)
        if not tmp_dir or not os.path.isdir(tmp_dir):
            self._qa_tmp_dir = tempfile.mkdtemp(prefix="pb_qa_")
            tmp_dir = self._qa_tmp_dir

        QA_DUR = 10.0
        QA_SR  = 16000

        # Mark as playing and switch button to stop icon
        self._aaf_qa_playing = base
        btn = self._aaf_qa_btns.get(base)
        if btn:
            try:
                btn.config(text="\u25a0 STOP", fg=WARN)
            except Exception:
                pass

        def _run():
            import numpy as _np
            # Probe reference duration; fall back to 60s estimate if probe fails
            ref_dur = engines._probe_duration(ap)
            if ref_dur <= 0:
                ref_dur = 60.0   # assume at least 60 s and try anyway

            # Try to find a speech-rich region near the middle of the file
            # using blob detection; fall back to simple midpoint if it fails.
            mid = ref_dur / 2.0
            start_s = max(0.0, mid - QA_DUR / 2.0)
            try:
                blobs = engines.detect_speech_blobs(ap)
                if blobs:
                    # Pick the blob whose onset is closest to the file midpoint
                    best = min(blobs, key=lambda b: abs(b["onset"] - mid))
                    # Start just before the onset so the speech begins naturally
                    start_s = max(0.0, best["onset"] - 0.5)
            except Exception:
                pass

            vid_start = start_s + offset_s
            if vid_start < 0.0:
                # Negative offset shifts video before frame 0 — trim audio start
                # forward by the overshoot to keep A/V locked together in the preview.
                start_s  = start_s + (-vid_start)
                vid_start = 0.0

            ref_wav = os.path.join(tmp_dir, "_qa_ref.wav")
            vid_wav = os.path.join(tmp_dir, "_qa_vid.wav")
            out_wav = os.path.join(tmp_dir, "_qa_mix.wav")

            engines.extract_audio_segment(ap, start_s,   QA_DUR, ref_wav, sample_rate=QA_SR)
            engines.extract_audio_segment(vp, vid_start, QA_DUR, vid_wav, sample_rate=QA_SR)

            def _rd(path):
                with _wave.open(path, "rb") as w:
                    data = w.readframes(w.getnframes())
                arr = _np.frombuffer(data, _np.int16).astype(_np.float32) / 32768.0
                rms = _np.sqrt(_np.mean(arr ** 2))
                return arr / rms * 0.4 if rms > 1e-6 else arr

            a = _rd(ref_wav); b = _rd(vid_wav)
            n = max(len(a), len(b))
            a = _np.pad(a, (0, n - len(a))); b = _np.pad(b, (0, n - len(b)))
            # Stereo: reference (DAW) → left ear, camera audio → right ear.
            # Interleave L/R samples: [L0, R0, L1, R1, ...]
            stereo = _np.empty(n * 2, dtype=_np.float32)
            stereo[0::2] = _np.clip(a, -1.0, 1.0)   # left  = reference
            stereo[1::2] = _np.clip(b, -1.0, 1.0)   # right = camera
            pcm = (stereo * 32767).astype(_np.int16)
            with _wave.open(out_wav, "wb") as w:
                w.setnchannels(2); w.setsampwidth(2)
                w.setframerate(QA_SR); w.writeframes(pcm.tobytes())
            return out_wav

        def _done(fut):
            try:
                wav = fut.result()
            except Exception as exc:
                msg = str(exc)    # `exc` is unbound by the time _err runs
                def _err():
                    self._aaf_qa_stop()
                    messagebox.showerror("QA Play failed", msg)
                self._ui(_err)
                return
            if not wav:
                self._ui(self._aaf_qa_stop)
                return

            def _play():
                # Guard: user may have clicked stop while extraction was running
                if getattr(self, "_aaf_qa_playing", None) != base:
                    return
                try:
                    import winsound
                    winsound.PlaySound(wav,
                        winsound.SND_FILENAME | winsound.SND_ASYNC)
                except Exception:
                    pass
                # winsound async gives no completion callback; poll until silent
                self._qa_poll(base, wav)

            self._ui(_play)

        from concurrent.futures import ThreadPoolExecutor
        ex = ThreadPoolExecutor(max_workers=1)
        ex.submit(_run).add_done_callback(_done)
        ex.shutdown(wait=False)

    def _qa_poll(self, base, wav_path):
        """Poll every 500 ms; reset button when the file has finished playing."""
        if getattr(self, "_aaf_qa_playing", None) != base:
            return   # stopped manually
        import os as _os
        # Heuristic: re-check if winsound is still holding the file open
        # by attempting a no-op rename — not reliable cross-platform, so
        # instead we estimate from file duration.
        try:
            import wave as _wave
            with _wave.open(wav_path, "rb") as w:
                dur_ms = int(w.getnframes() / w.getframerate() * 1000)
        except Exception:
            dur_ms = 10000  # 10 s fallback
        # Schedule the reset slightly after the expected end
        self.after(dur_ms + 200, lambda: self._aaf_qa_stop() if
                   getattr(self, "_aaf_qa_playing", None) == base else None)

    # ── Reference-audio pool ─────────────────────────────────────────────────

    def _aaf_add_audio(self, path, _batch=False):
        """Add one reference audio/video file to the audio pool."""
        if not path or not os.path.isfile(path): return
        if os.path.basename(path).startswith("._"): return
        if path in self._aaf_audio_paths: return
        if not is_media(path): return
        self._aaf_audio_paths.append(path)
        # Auto-fill the stereo mix field when a FOR VID file is added and
        # nothing has been set manually yet.
        if "FOR VID" in os.path.basename(path).upper():
            _mv = getattr(self, "_aaf_mix_var", None)
            if _mv is not None and not _mv.get():
                _mv.set(path)
        if "audio" in getattr(self, "_aaf_pool_shown", ()):
            self._aaf_audio_row(path)
        if not _batch:
            n = len(self._aaf_audio_paths)
            self._aaf_audio_count_lbl.config(
                text="{} file{}".format(n, "s" if n != 1 else ""))

    def _aaf_pool_fill(self, kind):
        """Make the rows of a pool's list, the first time it is opened.
        From then on a file added to the pool gets its row as it arrives."""
        shown = self.__dict__.setdefault("_aaf_pool_shown", set())
        if kind in shown:
            return
        shown.add(kind)
        if kind == "video":
            for p in self._aaf_video_paths:
                self._aaf_video_row(p)
        else:
            for p in self._aaf_audio_paths:
                self._aaf_audio_row(p)

    def _aaf_audio_row(self, path):
        row = tk.Frame(self._aaf_audio_file_list, bg=SURF2,
                       highlightbackground=BORDER, highlightthickness=1)
        row.pack(fill="x", pady=1)
        tk.Label(row, text="AUDIO", font=("Courier New", 9, "bold"),
                 bg="#2a2a3d", fg="#8888ff", padx=5, pady=3).pack(side="left")
        tk.Label(row, text=basename(path), font=FB, bg=SURF2, fg=TEXT,
                 padx=6, anchor="w").pack(side="left", fill="x", expand=True)
        rm = tk.Label(row, text=" \u2715 ", font=FB, bg=SURF2, fg=SUB,
                      cursor="hand2", padx=4)
        rm.pack(side="right")
        rm.bind("<Button-1>", lambda e, p=path, r=row: self._aaf_remove_audio(p, r))
        # Path \u2192 row Frame registry \u2014 mirror of _aaf_video_rows, so bulk
        # operations (CLEAN UP via _aaf_remove_unassigned) can find and
        # destroy the row by its stable identity instead of leaving an
        # orphaned Frame packed in _aaf_audio_file_list.
        if not hasattr(self, "_aaf_audio_rows"):
            self._aaf_audio_rows = {}
        self._aaf_audio_rows[path] = row

    def _aaf_remove_audio(self, path, row):
        if path in self._aaf_audio_paths:
            self._aaf_audio_paths.remove(path)
        getattr(self, "_aaf_audio_rows", {}).pop(path, None)
        row.destroy()
        n = len(self._aaf_audio_paths)
        self._aaf_audio_count_lbl.config(
            text="{} file{}".format(n, "s" if n != 1 else ""))

    def _aaf_mix_reference_dialog(self):
        """Sum several synchronous reference tracks into one aggregate
        WAV for dual-system sync.

        An on-camera GROUP mic matches the SUM of the individual lav
        tracks far better than any single lav, so syncing a camera
        against this mix locks cleanly — and you get a correct,
        independent offset for each camera.
        """
        pool = list(self._aaf_audio_paths)
        if len(pool) < 2:
            messagebox.showinfo(
                "Mix to Reference",
                "Add at least two reference audio tracks first (e.g. your "
                "individual lav files).\n\nThen mix them into one aggregate "
                "that a camera's group mic can sync against.")
            return
        pool_sorted = sorted(pool, key=lambda p: basename(p).lower())

        win = tk.Toplevel(self)
        win.title("Mix to Reference")
        win.configure(bg=BG)
        win.transient(self); win.grab_set()
        win.minsize(560, 420)

        tk.Label(win, text="Mix Reference Tracks", font=FH,
                 bg=BG, fg=TEXT, padx=20).pack(anchor="w", pady=(14, 2))
        tk.Label(win,
                 text=("Check the synchronous tracks to sum into one "
                       "aggregate (e.g. all 4 lavs).  A camera's group "
                       "mic matches this mix far better than any single "
                       "track, so sync locks cleanly.  Assumes the tracks "
                       "start at the same instant."),
                 font=FB, bg=BG, fg=SUB, padx=20, wraplength=520,
                 justify="left").pack(anchor="w", pady=(0, 8))

        nav = tk.Frame(win, bg=BG)
        nav.pack(side="bottom", fill="x", padx=20, pady=(8, 14))
        status_lbl = tk.Label(win, text="", font=FB, bg=BG, fg=SUB,
                              padx=20, anchor="w", wraplength=520,
                              justify="left")
        status_lbl.pack(side="bottom", fill="x", pady=(0, 4))

        list_wrap = tk.Frame(win, bg=SURF2, padx=2, pady=2)
        list_wrap.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        check_vars = {}
        for p in pool_sorted:
            v = tk.BooleanVar(value=True)   # default: mix all (the common case)
            check_vars[p] = v
            tk.Checkbutton(
                list_wrap, text="  " + basename(p), variable=v,
                font=FB, bg=SURF2, fg=TEXT, selectcolor=SURF3,
                activebackground=SURF2, activeforeground=TEXT,
                anchor="w", highlightthickness=0, bd=0).pack(
                    fill="x", anchor="w")

        out_box = {"path": None}

        def _selected():
            return [p for p in pool_sorted if check_vars[p].get()]

        def _default_out(sel):
            d = os.path.dirname(sel[0])
            stem = getattr(self, "_aaf_data", {}).get("session_name") \
                if getattr(self, "_aaf_data", None) else None
            stem = stem or "reference"
            stem = re.sub(r"[^A-Za-z0-9_\- ]+", "_", stem)
            return os.path.join(d, stem + "_mix.wav")

        _busy = {"running": False}

        def _do_mix():
            if _busy["running"]:
                return
            sel = _selected()
            if len(sel) < 2:
                status_lbl.config(text="Check at least two tracks.",
                                  fg=WARN)
                return
            out_path = out_box["path"] or _default_out(sel)
            if os.path.exists(out_path) and not messagebox.askyesno(
                    "Overwrite?",
                    "{} already exists. Overwrite?".format(
                        basename(out_path))):
                return
            _busy["running"] = True
            status_lbl.config(
                text="Mixing {} tracks…".format(len(sel)), fg=ACCENT)
            mix_btn.config(state="disabled")
            cancel_btn.config(state="disabled")

            def _worker():
                # Wrap mix_reference_audio — bare call would leave
                # _busy["running"]=True on exception, making the modal
                # uncloseable (same class as join-split's preflight).
                try:
                    ok, msg = engines.mix_reference_audio(sel, out_path)
                except Exception as e:
                    ok, msg = False, "exception: {}".format(e)
                def _finish():
                    _busy["running"] = False
                    try:
                        cancel_btn.config(state="normal")
                        mix_btn.config(state="normal")
                    except tk.TclError:
                        return
                    if not ok:
                        status_lbl.config(
                            text="Mix failed: " + (msg or "unknown error"),
                            fg=ERR)
                        return
                    self._aaf_add_audio(out_path)
                    win.grab_release(); win.destroy()
                    messagebox.showinfo(
                        "Mixed",
                        "Created {}\n\nAdded to the reference-audio pool — "
                        "assign it as the SYNC reference for each camera, "
                        "then sync each (they'll get their own "
                        "offset).".format(basename(out_path)))
                self._ui(_finish)

            threading.Thread(target=_worker, daemon=True).start()

        def _change_out():
            sel = _selected()
            init = out_box["path"] or (_default_out(sel) if sel
                                       else "reference_mix.wav")
            p = filedialog.asksaveasfilename(
                title="Save mixed reference as",
                initialdir=os.path.dirname(init),
                initialfile=os.path.basename(init),
                defaultextension=".wav",
                filetypes=[("WAV", "*.wav"), ("All", "*.*")])
            if p:
                out_box["path"] = p
                status_lbl.config(text="Output: " + basename(p), fg=SUB)

        _W = 12
        def _close(_e=None):
            # Release the modal grab BEFORE destroying — relying on Tk's
            # implicit release-on-destroy is fragile across platforms.
            if _busy["running"]:
                return
            try: win.grab_release()
            except tk.TclError: pass
            win.destroy()

        mix_btn = self._btn(nav, "MIX", _do_mix, color=ACCENT, width=_W)
        mix_btn.pack(side="right")
        cancel_btn = self._btn(nav, "CANCEL", _close, width=_W)
        cancel_btn.pack(side="right", padx=(0, 8))
        self._btn(nav, "OUTPUT…", _change_out, width=_W).pack(side="left")

        win.bind("<Escape>", _close)
        self._center_dialog(win)

    def _aaf_browse_audio_files(self):
        exts = sorted(MEDIA_EXTS)
        ext_glob = (" ".join("*" + e for e in exts) + " " +
                    " ".join("*" + e.upper() for e in exts))
        paths = filedialog.askopenfilenames(
            title="Select reference audio / video files",
            filetypes=[("Audio / video", ext_glob), ("All files", "*.*")])
        self._aaf_add_audio_batch(paths)

    def _aaf_browse_audio_folder(self):
        folder = filedialog.askdirectory(title="Select folder with reference audio files")
        if not folder: return
        paths = []
        for root, _, files in os.walk(folder):
            for fn in sorted(files):
                if (os.path.splitext(fn)[1].lower() in MEDIA_EXTS
                        and not is_dvd_menu_vob(fn)):
                    paths.append(os.path.join(root, fn))
        self._aaf_add_audio_batch(paths)

    def _aaf_add_audio_batch(self, paths):
        """Add multiple reference audio files efficiently."""
        for p in paths:
            self._aaf_add_audio(p, _batch=True)
        n = len(self._aaf_audio_paths)
        self._aaf_audio_count_lbl.config(
            text="{} file{}".format(n, "s" if n != 1 else ""))
        # Rebuild source rows so audio dropdowns include the new files
        # and auto-match can populate unassigned rows.
        if hasattr(self, "_aaf_assign_frame"):
            self._rebuild_aaf_source_rows()

    def _aaf_browse_mix(self):
        path = filedialog.askopenfilename(
            title="Select stereo mix file",
            filetypes=[("Audio files", "*.wav *.aiff *.aif *.mp3 *.m4a *.flac"),
                       ("All files", "*.*")])
        if path:
            self._aaf_mix_var.set(path)

    def _aaf_set_mix(self, paths):
        """Accept a DnD drop for the mix file — use the first valid audio path."""
        for p in (paths or []):
            if p and is_audio(p):
                self._aaf_mix_var.set(p)
                return

    # ── Video pool ───────────────────────────────────────────────────────────

    def _aaf_add_video(self, path, _batch=False):
        """Add one video file to the pool.

        Pass _batch=True when adding many files at once; the caller is then
        responsible for calling _rebuild_aaf_source_rows() and
        _aaf_schedule_detect_fps() once after the loop finishes.
        """
        if not path or not os.path.isfile(path): return
        if os.path.basename(path).startswith("._"): return
        if path in self._aaf_video_paths: return
        if not is_video(path): return
        self._aaf_video_paths.append(path)
        if "video" in getattr(self, "_aaf_pool_shown", ()):
            self._aaf_video_row(path)
        if not _batch:
            n = len(self._aaf_video_paths)
            self._aaf_count_lbl.config(text="{} file{}".format(n, "s" if n != 1 else ""))
            if hasattr(self, "_aaf_assign_frame"):
                self._rebuild_aaf_source_rows()
            self._aaf_schedule_detect_fps()

    def _aaf_video_row(self, path):
        row = tk.Frame(self._aaf_file_list, bg=SURF2,
                       highlightbackground=BORDER, highlightthickness=1)
        row.pack(fill="x", pady=1)
        tk.Label(row, text="VIDEO", font=("Courier New",9,"bold"),
                 bg="#2a3d2a", fg=SUCCESS, padx=5, pady=3).pack(side="left")
        tk.Label(row, text=basename(path), font=FB, bg=SURF2, fg=TEXT,
                 padx=6, anchor="w").pack(side="left", fill="x", expand=True)
        rm = tk.Label(row, text=" \u2715 ", font=FB, bg=SURF2, fg=SUB,
                      cursor="hand2", padx=4)
        rm.pack(side="right")
        rm.bind("<Button-1>", lambda e, p=path, r=row: self._aaf_remove_video(p, r))
        # Register by FULL PATH so removal is keyed to identity, never to
        # the displayed basename (two pool files can share a basename).
        if not hasattr(self, "_aaf_video_rows"):
            self._aaf_video_rows = {}
        self._aaf_video_rows[path] = row

    def _aaf_remove_video(self, path, row):
        if path in self._aaf_video_paths:
            self._aaf_video_paths.remove(path)
        getattr(self, "_aaf_video_rows", {}).pop(path, None)
        row.destroy()
        n = len(self._aaf_video_paths)
        self._aaf_count_lbl.config(text="{} file{}".format(n, "s" if n != 1 else ""))
        if hasattr(self, "_aaf_assign_frame"):
            self._rebuild_aaf_source_rows()
        self._aaf_update_seq_presets()

    def _aaf_join_split_dialog(self):
        """Join gapless file-size-split camera clips into one continuous
        file (lossless stream-copy concat), then add it to the pool.

        Cameras split long recordings at the FAT32 4 GB limit into
        successive files that are byte-identical in format, so they
        rejoin perfectly with `-c copy`.  Picking the pieces here and
        joining them turns a split camera into a single continuous
        source that syncs and lays out exactly like an un-split one.
        """
        pool = list(self._aaf_video_paths)
        if len(pool) < 2:
            messagebox.showinfo(
                "Join Split Clips",
                "Add at least two video files to the pool first.\n\n"
                "Then check the successive pieces of a single camera "
                "roll and join them into one continuous file.")
            return
        # Name order is the correct concat order for camera splits
        # (CLIP_0001, CLIP_0002, …).
        pool_sorted = sorted(pool, key=lambda p: basename(p).lower())

        win = tk.Toplevel(self)
        win.title("Join Split Clips")
        win.configure(bg=BG)
        win.transient(self); win.grab_set()
        win.minsize(560, 420)

        tk.Label(win, text="Join Split Camera Clips", font=FH,
                 bg=BG, fg=TEXT, padx=20).pack(anchor="w", pady=(14, 2))
        tk.Label(win,
                 text=("Check the successive pieces of ONE camera roll "
                       "(file-size splits).  They join losslessly in the "
                       "order shown — no re-encode."),
                 font=FB, bg=BG, fg=SUB, padx=20, wraplength=520,
                 justify="left").pack(anchor="w", pady=(0, 8))

        # Bottom action row first so it survives a short window.
        nav = tk.Frame(win, bg=BG)
        nav.pack(side="bottom", fill="x", padx=20, pady=(8, 14))
        status_lbl = tk.Label(win, text="", font=FB, bg=BG, fg=SUB,
                              padx=20, anchor="w", wraplength=520,
                              justify="left")
        status_lbl.pack(side="bottom", fill="x", pady=(0, 4))

        # Scrollable checklist of pool files.
        list_wrap = tk.Frame(win, bg=SURF2, padx=2, pady=2)
        list_wrap.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        check_vars = {}
        for p in pool_sorted:
            v = tk.BooleanVar(value=False)
            check_vars[p] = v
            cb = tk.Checkbutton(
                list_wrap, text="  " + basename(p), variable=v,
                font=FB, bg=SURF2, fg=TEXT, selectcolor=SURF3,
                activebackground=SURF2, activeforeground=TEXT,
                anchor="w", highlightthickness=0, bd=0)
            cb.pack(fill="x", anchor="w")

        # Output path + remove-originals option.
        opt = tk.Frame(win, bg=BG)
        opt.pack(side="bottom", fill="x", padx=20, pady=(0, 4))
        remove_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opt, text="Remove the source pieces from the pool after joining",
            variable=remove_var, font=FB, bg=BG, fg=TEXT,
            selectcolor=SURF2, activebackground=BG, activeforeground=TEXT,
            highlightthickness=0, bd=0).pack(anchor="w")

        out_box = {"path": None}

        def _selected():
            return [p for p in pool_sorted if check_vars[p].get()]

        def _default_out(sel):
            base0 = os.path.splitext(basename(sel[0]))[0]
            # Engine picks the right container (.mov for PCM-audio
            # sources, else the source extension).
            ext0  = engines.join_output_ext(sel)
            return os.path.join(os.path.dirname(sel[0]),
                                base0 + "_joined" + ext0)

        _busy = {"running": False}

        def _do_join():
            if _busy["running"]:
                return
            sel = _selected()
            if len(sel) < 2:
                status_lbl.config(
                    text="Check at least two files to join.", fg=WARN)
                return

            # Stage 1 — preflight probes on a WORKER thread.  Compat +
            # continuity + default-name probing spawn ~15-20 ffprobe
            # processes; running them on the Tk thread froze the
            # dialog for seconds after clicking JOIN.
            _busy["running"] = True
            join_btn.config(state="disabled")
            cancel_btn.config(state="disabled")
            status_lbl.config(
                text="Checking {} files…".format(len(sel)), fg=SUB)

            def _preflight():
                # Wrap engine probes — if either raises (missing ffprobe,
                # malformed media), the bare call would leave
                # _busy["running"]=True and the modal would be
                # uncloseable (CANCEL/Escape gate on _busy["running"])
                # until app restart.  Surface the error and clear busy.
                try:
                    ok, reason = engines.probe_concat_compat(sel)
                    cstatus, cmsg, csummary = engines.probe_join_continuity(sel)
                    out_default = out_box["path"] or _default_out(sel)
                except Exception as e:
                    self._ui(lambda err=e: _abort_preflight(err))
                    return
                self._ui(lambda: _confirm(ok, reason, cstatus, cmsg,
                                          csummary, out_default))

            def _abort_preflight(err):
                _busy["running"] = False
                try:
                    join_btn.config(state="normal")
                    cancel_btn.config(state="normal")
                    status_lbl.config(text="", fg=SUB)
                except tk.TclError:
                    return
                messagebox.showerror("Preflight failed",
                                     "Could not probe the selected files:\n\n{}".format(err))

            def _confirm(ok, reason, cstatus, cmsg, csummary, out_path):
                # Back on the Tk thread: release the busy lock so a "No"
                # answer leaves a usable dialog, then walk the
                # confirmation dialogs in order.
                _busy["running"] = False
                try:
                    join_btn.config(state="normal")
                    cancel_btn.config(state="normal")
                except tk.TclError:
                    return            # dialog was torn down mid-preflight
                if not ok:
                    if not messagebox.askyesno(
                            "Different formats",
                            "{}\n\nThese may not be splits of the same "
                            "recording.  A lossless join can still be "
                            "attempted but the result may not play "
                            "correctly.\n\nJoin anyway?".format(reason),
                            default="no", icon="warning"):
                        status_lbl.config(text="", fg=SUB)
                        return
                # Continuity — catch a missing middle piece or wrong
                # order before joining.  The summary (start TC + length)
                # is shown so the user can also spot a missing FIRST
                # piece, which can't be detected from the files alone.
                if cstatus == "gap":
                    if not messagebox.askyesno(
                            "Possible gap or missing piece",
                            "{}\n\n{}\n\nJoin anyway?".format(
                                cmsg, csummary),
                            default="no", icon="warning"):
                        status_lbl.config(text="", fg=SUB)
                        return
                elif csummary:
                    # Surface the span so a missing front/end is visible.
                    status_lbl.config(text=csummary, fg=SUB)
                if os.path.exists(out_path):
                    if not messagebox.askyesno(
                            "Overwrite?",
                            "{} already exists. Overwrite?".format(
                                basename(out_path))):
                        return
                _start_join(sel, out_path, csummary)

            def _start_join(sel, out_path, csummary):
                _busy["running"] = True
                status_lbl.config(
                    text="Joining {} clips… (lossless, no re-encode)".format(
                        len(sel)), fg=ACCENT)
                join_btn.config(state="disabled")
                cancel_btn.config(state="disabled")

                def _worker():
                    # Wrap engines.concat_video_files — bare call would
                    # leave _busy["running"]=True on an exception, with
                    # the same uncloseable-modal symptom as the preflight.
                    try:
                        ok2, msg, actual = engines.concat_video_files(sel, out_path)
                    except Exception as e:
                        ok2, msg, actual = False, "exception: {}".format(e), out_path
                    def _finish():
                        _busy["running"] = False
                        try:
                            cancel_btn.config(state="normal")
                            join_btn.config(state="normal")
                        except tk.TclError:
                            return
                        if not ok2:
                            status_lbl.config(
                                text="Join failed: " + (msg or "unknown error"),
                                fg=ERR)
                            return
                        # Add joined file to the pool; remove sources if asked.
                        if remove_var.get():
                            for p in sel:
                                self._aaf_remove_video_by_path(p)
                        self._aaf_add_video(actual)
                        win.grab_release(); win.destroy()
                        note = ""
                        if (actual.lower().endswith(".mov")
                                and not out_path.lower().endswith(".mov")):
                            note = ("\n\n(Saved as .mov — the source's PCM "
                                    "audio can't live in an .mp4 container.)")
                        # Engine-level caution (e.g. joined duration not
                        # matching the sum of the inputs).
                        if msg:
                            note += "\n\n⚠ " + msg
                        span = ("\n\n" + csummary) if csummary else ""
                        messagebox.showinfo(
                            "Joined",
                            "Created {}\n\nAdded to the video pool — assign "
                            "and sync it like any single continuous "
                            "file.{}{}\n\nSanity-check that length against the "
                            "full recording — if it's short, a piece may be "
                            "missing.".format(basename(actual), note, span))
                    self._ui(_finish)

                threading.Thread(target=_worker, daemon=True).start()

            threading.Thread(target=_preflight, daemon=True).start()

        def _change_out():
            sel = _selected()
            init = out_box["path"] or (_default_out(sel) if len(sel) >= 1
                                       else "joined.mp4")
            p = filedialog.asksaveasfilename(
                title="Save joined file as",
                initialdir=os.path.dirname(init),
                initialfile=os.path.basename(init),
                defaultextension=os.path.splitext(init)[1] or ".mp4")
            if p:
                out_box["path"] = p
                status_lbl.config(text="Output: " + basename(p), fg=SUB)

        _W = 12
        def _close(_e=None):
            # Release the modal grab BEFORE destroying — relying on Tk's
            # implicit release-on-destroy is fragile across platforms.
            if _busy["running"]:
                return
            try: win.grab_release()
            except tk.TclError: pass
            win.destroy()

        join_btn = self._btn(nav, "JOIN", _do_join, color=ACCENT, width=_W)
        join_btn.pack(side="right")
        cancel_btn = self._btn(nav, "CANCEL", _close, width=_W)
        cancel_btn.pack(side="right", padx=(0, 8))
        self._btn(nav, "OUTPUT…", _change_out, width=_W).pack(side="left")

        win.bind("<Escape>", _close)
        self._center_dialog(win)

    def _aaf_remove_video_by_path(self, path):
        """Remove a pooled video by path, destroying its list row.  Used
        by Join Split so the source pieces disappear from the pool.

        The row is looked up in the path→row registry — never by the
        displayed basename, which is ambiguous when two pool files from
        different folders share a filename (typical for camera cards)."""
        if path in self._aaf_video_paths:
            self._aaf_video_paths.remove(path)
        row = getattr(self, "_aaf_video_rows", {}).pop(path, None)
        if row is not None:
            try:
                row.destroy()
            except tk.TclError:
                pass
        n = len(self._aaf_video_paths)
        if hasattr(self, "_aaf_count_lbl"):
            self._aaf_count_lbl.config(
                text="{} file{}".format(n, "s" if n != 1 else ""))

    def _aaf_remove_unmatched(self):
        """Remove any pooled video files that aren't assigned to any source clip."""
        assigned_fns = {sv.get() for sv in self._aaf_source_file_vars.values()
                        if sv.get() != "— no video —"}
        for _evs in getattr(self, "_aaf_source_extra_vars", {}).values():
            assigned_fns.update(ev.get() for ev in _evs if ev.get() != "— no video —")
        to_remove = [p for p in self._aaf_video_paths
                     if self._aaf_vid_label(p) not in assigned_fns]
        if not to_remove:
            messagebox.showinfo("Remove Unmatched",
                                "All files in the pool are currently assigned.")
            return
        msg = ("Remove {} unmatched file{} from the pool?\n\n{}".format(
            len(to_remove),
            "s" if len(to_remove) != 1 else "",
            "\n".join(basename(p) for p in to_remove[:10])
            + ("\n…and {} more".format(len(to_remove) - 10) if len(to_remove) > 10 else "")))
        if not messagebox.askyesno("Remove Unmatched", msg):
            return
        # Destroy the file list rows for removed paths, then rebuild the
        # survivors through _aaf_add_video so the path\u2192row registry stays
        # coherent (an inline re-render here used to bypass it).
        for w in self._aaf_file_list.winfo_children():
            w.destroy()
        remaining = [p for p in self._aaf_video_paths if p not in to_remove]
        self._aaf_video_paths = []
        self._aaf_video_rows  = {}
        for path in remaining:
            self._aaf_add_video(path, _batch=True)
        n = len(self._aaf_video_paths)
        self._aaf_count_lbl.config(text="{} file{}".format(n, "s" if n != 1 else ""))
        self._rebuild_aaf_source_rows()
        self._aaf_update_seq_presets()

    def _aaf_browse_files(self):
        exts = sorted(VIDEO_EXTS)
        ext_glob = (" ".join("*" + e for e in exts) + " " +
                    " ".join("*" + e.upper() for e in exts))
        paths = filedialog.askopenfilenames(
            title="Select video files",
            filetypes=[("Video files", ext_glob), ("All files", "*.*")])
        self._aaf_add_video_batch(paths)

    def _aaf_browse_folder(self):
        folder = filedialog.askdirectory(title="Select folder with video files")
        if not folder: return
        self._aaf_set_status("Scanning folder…")
        paths = []
        for root, _, files in os.walk(folder):
            for fn in sorted(files):
                if (os.path.splitext(fn)[1].lower() in VIDEO_EXTS
                        and not is_dvd_menu_vob(fn)):
                    paths.append(os.path.join(root, fn))
        self._aaf_add_video_batch(paths)

    def _aaf_add_video_batch(self, paths):
        """Add multiple video files efficiently — one UI rebuild at the end."""
        total = len(paths)
        added = 0
        for i, p in enumerate(paths):
            if total > 1:
                self._aaf_set_status("Adding file {} of {}…".format(i + 1, total))
                # Deliberate throttle: flush every 5th file so the "N of M"
                # counter is visible, but let Tk coalesce the rest.  This
                # used to be silently defeated by _aaf_set_status itself
                # calling update_idletasks() on every call, so the loop
                # ran a full app-wide repaint per file — the per-file
                # paint on saved-session restore.
                if i % 5 == 0:
                    self.update_idletasks()
            self._aaf_add_video(p, _batch=True)
            added += 1

        n = len(self._aaf_video_paths)
        self._aaf_count_lbl.config(text="{} file{}".format(n, "s" if n != 1 else ""))
        if hasattr(self, "_aaf_assign_frame"):
            self._aaf_set_status("Building assignment rows…")
            self.update_idletasks()
            self._rebuild_aaf_source_rows()
        self._aaf_schedule_detect_fps()
        self._aaf_update_seq_presets()

    def _aaf_refresh_pool(self):
        """Scan each directory already in the video/audio pools for new media files.

        Existing entries are kept as-is.  Any file found in the same folder(s)
        that isn't already in a pool is added automatically.  This lets editors
        drop new footage into a watched folder and hit Refresh instead of
        re-browsing.
        """
        dirs = set()
        for p in self._aaf_video_paths + self._aaf_audio_paths:
            d = os.path.dirname(p)
            if os.path.isdir(d):
                dirs.add(d)
        if not dirs:
            return

        existing = set(self._aaf_video_paths) | set(self._aaf_audio_paths)
        new_video, new_audio = [], []
        for d in sorted(dirs):
            try:
                for fn in sorted(os.listdir(d)):
                    if fn.startswith("._"):
                        continue
                    fp = os.path.join(d, fn)
                    if not os.path.isfile(fp) or fp in existing:
                        continue
                    if is_video(fp):
                        new_video.append(fp)
                    elif is_audio(fp):
                        new_audio.append(fp)
            except OSError:
                pass

        if not new_video and not new_audio:
            self._aaf_set_status("No new files found.")
            return

        if new_video:
            self._aaf_add_video_batch(new_video)
        if new_audio:
            self._aaf_add_audio_batch(new_audio)

        total = len(new_video) + len(new_audio)
        self._aaf_set_status(
            "Added {} new file{}.".format(total, "s" if total != 1 else ""))

    def _aaf_set_status(self, msg):
        """Update the import status label (no-op if label not yet created).

        No forced flush.  The old code called self.update_idletasks() at
        the end so a "N of M" status would be visible during a batch
        import — but that ran a full app-wide layout+paint every call.
        On saved-session restore, _aaf_add_video_batch calls this per
        file, and that was silently defeating the i % 5 throttle two
        lines below its own call site.  Callers that genuinely need a
        mid-loop flush should do it themselves at a sensible cadence
        (or, better, do the work on a bg thread and post updates via
        self._ui).
        """
        if hasattr(self, "_aaf_status_lbl"):
            self._aaf_status_lbl.config(text=msg)

    def _aaf_sidecar_path(self):
        if not hasattr(self, "_aaf_path") or not self._aaf_path:
            return None
        return os.path.splitext(self._aaf_path)[0] + "_setup.json"

    def _aaf_build_setup_data(self):
        """Return the current AAF setup as a serialisable dict."""
        return {
            "version":     2,
            "aaf":         getattr(self, "_aaf_path", ""),
            # A Pro Tools session read in place of an AAF: its tracks in use.
            "pt_tracks":   list(getattr(self, "_aaf_pt_tracks", None) or []),
            "video_paths": self._aaf_video_paths,
            "audio_paths": self._aaf_audio_paths,
            # Bound by the CURRENT source set — _aaf_source_file_vars is
            # never pruned across AAF loads, so iterating it directly would
            # leak assignments for sources from a previously-opened AAF
            # into this setup's saved JSON (and mis-restore them later).
            "assignments": {base: self._aaf_source_file_vars[base].get()
                            for base in self._aaf_sources
                            if base in self._aaf_source_file_vars},
            "slot_counts": {base: getattr(self, "_aaf_source_slot_counts", {}).get(base, 1)
                            for base in self._aaf_sources
                            if getattr(self, "_aaf_source_slot_counts", {}).get(base, 1) > 1},
            "extra_assignments": {
                base: [ev.get() for ev in
                       getattr(self, "_aaf_source_extra_vars", {}).get(base, [])]
                for base in self._aaf_sources
                if getattr(self, "_aaf_source_slot_counts", {}).get(base, 1) > 1
            },
            "sync": {
                base: {
                    "enabled":    self._aaf_source_sync_vars[base].get(),
                    "audio_path": self._aaf_source_syncaudio_vars[base].get(),
                    "offset":     self._aaf_source_offset_vars[base].get(),
                    "label":      self._aaf_source_sync_label_vars.get(
                                      base, tk.StringVar()).get(),
                    "state":      self._aaf_sync_state_vars.get(
                                      base, tk.StringVar()).get(),
                    "needs_sync": self._aaf_needs_sync_vars.get(
                                      base, tk.BooleanVar()).get(),
                    "locked":     self._aaf_sync_locked_vars.get(
                                      base, tk.BooleanVar()).get(),
                    # Camera-clock drift from the sync probes (ppm, t_ref)
                    # or None.  Applied per clip at build time.
                    "drift":      self._aaf_get_drift(base),
                    # Per-extra-slot values (index 0 = slot 2, ...).  Only
                    # written when N > 1 so single-slot sources don't
                    # bloat the save file.  Slot 1's values live in the
                    # scalar fields above.
                    "extra_enabled":    [bv.get() for bv in
                        getattr(self, "_aaf_source_sync_extra_vars",      {}).get(base, [])],
                    "extra_audio_path": [sv.get() for sv in
                        getattr(self, "_aaf_source_syncaudio_extra_vars", {}).get(base, [])],
                    "extra_offset":     [sv.get() for sv in
                        getattr(self, "_aaf_source_offset_extra_vars",    {}).get(base, [])],
                }
                for base in self._aaf_sources
                if base in self._aaf_source_sync_vars
            },
            # simultaneous | sequential — only meaningful when slot_count>1.
            # Persisted per-source so users don't have to re-pick on reload.
            "multi_mode": {
                base: self._aaf_source_multi_mode_vars[base].get()
                for base in self._aaf_sources
                if base in getattr(self, "_aaf_source_multi_mode_vars", {})
            },
            "hidden_sources": sorted(getattr(self, "_aaf_hidden_sources", set())),
            "grouping":      self._aaf_group_var.get(),
            # Custom track map: base -> ["Video 1", "Video 2", ...] per slot.
            "track_map": {
                base: [self._aaf_track_map_var(base, s).get()
                       for s in range(max(1, getattr(
                           self, "_aaf_source_slot_counts", {}).get(base, 1)))]
                for base in self._aaf_sources
            },
            "fps":           self._aaf_fps_var.get(),
            "seq_preset":    getattr(self, "_aaf_preset_var",  tk.StringVar(value="Detect from media")).get(),
            "seq_w":         getattr(self, "_aaf_seq_w_var",   tk.StringVar()).get(),
            "seq_h":         getattr(self, "_aaf_seq_h_var",   tk.StringVar()).get(),
            "seq_name":      self.seq_name.get(),
            "mix_path":      getattr(self, "_aaf_mix_var", tk.StringVar()).get(),
            "camera_audio":  getattr(self, "_aaf_cam_audio_var", tk.BooleanVar()).get(),
            "join_continuous": getattr(self, "_aaf_join_var",
                                       tk.BooleanVar(value=True)).get(),
            "close_gaps":    getattr(self, "_aaf_close_gaps_var",
                                     tk.BooleanVar()).get(),
            "close_gaps_secs": getattr(self, "_aaf_close_gaps_secs_var",
                                       tk.StringVar(value="0.3")).get(),
            "close_gaps_across_sources": getattr(
                self, "_aaf_close_gaps_src_var", tk.BooleanVar()).get(),
        }

    def _aaf_save_setup(self, prompt=True):
        """Save the AAF setup.

        Behaves like a normal app: the FIRST save prompts for a location
        and name (Save As), and subsequent quick-saves (Ctrl+S) write
        back to that chosen file silently.  `prompt=True` always shows
        the dialog.  `_aaf_saved_path` holds the user-chosen file (None
        until first saved or loaded from).

        Returns True only when a file was actually written — callers use
        this to decide whether to show "SAVED" feedback (a cancelled
        Save-As dialog must NOT read as a successful save)."""
        data  = self._aaf_build_setup_data()
        saved = getattr(self, "_aaf_saved_path", None)

        # Quick-save to a file the user has already chosen — no dialog.
        if not prompt and saved:
            try:
                with open(saved, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                self._mark_saved()
                return True
            except Exception as e:
                messagebox.showerror("Save failed", str(e))
            return False

        # No chosen file yet (or explicit Save As) → prompt.  Suggest the
        # AAF-adjacent <name>_setup.json as a default, but let the user
        # put it wherever they like.
        sidecar = self._aaf_sidecar_path()
        init_dir  = (os.path.dirname(saved) if saved
                     else (os.path.dirname(sidecar) if sidecar else ""))
        init_file = (os.path.basename(saved) if saved
                     else (os.path.basename(sidecar) if sidecar
                           else "aaf_setup.json"))
        path = filedialog.asksaveasfilename(
            title="Save AAF setup",
            defaultextension=".json",
            filetypes=[("JSON","*.json"),("All","*.*")],
            initialdir=init_dir, initialfile=init_file)
        if not path:
            return False                  # user cancelled — nothing saved
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            self._aaf_saved_path = path   # future quick-saves go here
            self._mark_saved()
            return True
        except Exception as e:
            messagebox.showerror("Save failed", str(e))
            return False

    def _aaf_load_setup(self):
        path = filedialog.askopenfilename(
            title="Load AAF setup",
            filetypes=[("JSON setup files","*.json"),("All","*.*")])
        if not path or not os.path.exists(path): return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Load failed", str(e)); return
        self._aaf_restore_setup(data)
        # Quick-saves now write back to the file the user just loaded, and
        # the freshly-restored state is the clean baseline — without this,
        # closing an untouched setup falsely prompts "unsaved changes".
        self._aaf_saved_path = path
        self._mark_saved()

    def _aaf_restore_setup(self, data):
        """Apply a saved AAF setup dict to the current Step 2 UI state."""
        # ── Batch-add pool files (one rebuild at the very end) ────────────────
        missing = []
        for vp in data.get("video_paths", []):
            if os.path.exists(vp):
                self._aaf_add_video(vp, _batch=True)
            else:
                missing.append(vp)

        for ap in data.get("audio_paths", []):
            if os.path.exists(ap):
                self._aaf_add_audio(ap, _batch=True)
            else:
                missing.append(ap)

        # Update pool count labels
        nv = len(self._aaf_video_paths)
        self._aaf_count_lbl.config(
            text="{} file{}".format(nv, "s" if nv != 1 else ""))
        na = len(self._aaf_audio_paths)
        self._aaf_audio_count_lbl.config(
            text="{} file{}".format(na, "s" if na != 1 else ""))

        # ── Restore assignments and sync state (before the single rebuild) ────
        assignments = data.get("assignments", {})
        options = ["— no video —"] + [self._aaf_vid_label(p) for p in self._aaf_video_paths]
        for base, fn in assignments.items():
            if base in self._aaf_source_file_vars and fn in options:
                self._aaf_source_file_vars[base].set(fn)

        # ── Restore multi-slot counts and extra assignments ───────────────────
        if not hasattr(self, "_aaf_source_slot_counts"):
            self._aaf_source_slot_counts = {}
        if not hasattr(self, "_aaf_source_extra_vars"):
            self._aaf_source_extra_vars = {}
        for base, n in data.get("slot_counts", {}).items():
            if base in self._aaf_sources and n > 1:
                self._aaf_source_slot_counts[base] = n
                if base not in self._aaf_source_extra_vars:
                    self._aaf_source_extra_vars[base] = []
                while len(self._aaf_source_extra_vars[base]) < n - 1:
                    self._aaf_source_extra_vars[base].append(
                        tk.StringVar(value="— no video —"))
        for base, fns in data.get("extra_assignments", {}).items():
            _evs = self._aaf_source_extra_vars.get(base, [])
            for _i, _fn in enumerate(fns):
                if _i < len(_evs) and _fn in options:
                    _evs[_i].set(_fn)

        aud_by_name = {self._aaf_aud_label(p): p for p in self._aaf_audio_paths}
        for base, sd in data.get("sync", {}).items():
            if base in self._aaf_source_sync_vars:
                self._aaf_source_sync_vars[base].set(sd.get("enabled", False))
            if base in self._aaf_source_syncaudio_vars:
                full = sd.get("audio_path", "")
                self._aaf_source_syncaudio_vars[base].set(full)
                # Populate display var so the dropdown shows the filename.
                # Resolve through _aaf_aud_label so a multicam basename
                # collision restores to the EXACT same physical file the
                # setup was saved against — bare basename would route to
                # whichever same-named file is now last in the pool.
                if base not in self._aaf_source_audio_disp_vars:
                    self._aaf_source_audio_disp_vars[base] = tk.StringVar()
                if full and full in self._aaf_audio_paths:
                    lbl = self._aaf_aud_label(full)
                    self._aaf_source_audio_disp_vars[base].set(
                        lbl if lbl in aud_by_name else "— no audio —")
                else:
                    self._aaf_source_audio_disp_vars[base].set("— no audio —")
            if base in self._aaf_source_offset_vars:
                self._aaf_source_offset_vars[base].set(sd.get("offset", "0.000"))
            if base in self._aaf_source_sync_label_vars:
                self._aaf_source_sync_label_vars[base].set(sd.get("label", ""))
            if base in self._aaf_sync_state_vars:
                self._aaf_sync_state_vars[base].set(sd.get("state", ""))
            if base in self._aaf_needs_sync_vars:
                self._aaf_needs_sync_vars[base].set(sd.get("needs_sync", False))
            if base in self._aaf_sync_locked_vars:
                self._aaf_sync_locked_vars[base].set(sd.get("locked", False))
            self._aaf_set_drift(base, sd.get("drift"))

            # Per-extra-slot restore.  Legacy saves have no "extra_*"
            # keys — they get empty lists (default) which _aaf_update_
            # slot_count will then reseed when it grows the slot count
            # from persisted slot_counts below.  Post-Slice-A saves
            # carry the per-slot values verbatim.
            _n_extra = max(0, data.get("slot_counts", {}).get(base, 1) - 1)
            for _attr, _key, _seed in (
                ("_aaf_source_sync_extra_vars",      "extra_enabled",    lambda: tk.BooleanVar(value=False)),
                ("_aaf_source_syncaudio_extra_vars", "extra_audio_path", lambda: tk.StringVar(value="")),
                ("_aaf_source_offset_extra_vars",    "extra_offset",     lambda: tk.StringVar(value="0.000")),
            ):
                _d = getattr(self, _attr, None)
                if _d is None:
                    continue
                _saved = sd.get(_key, []) or []
                _lst = _d.get(base, [])
                del _lst[_n_extra:]
                while len(_lst) < _n_extra:
                    _lst.append(_seed())
                for _i in range(min(_n_extra, len(_saved))):
                    try:
                        _lst[_i].set(_saved[_i])
                    except Exception:
                        pass
                _d[base] = _lst

        # multi_mode: default "simultaneous" for multi-slot sources
        # (matches post-a94bac2 stacking); legacy pre-Slice-A saves get
        # this default automatically since the key won't be present.
        _mm_data = data.get("multi_mode", {})
        _mm_dict = getattr(self, "_aaf_source_multi_mode_vars", None)
        if _mm_dict is not None:
            for base in self._aaf_sources:
                if base not in _mm_dict:
                    _mm_dict[base] = tk.StringVar(
                        value=_mm_data.get(base, "simultaneous"))
                elif base in _mm_data:
                    _mm_dict[base].set(_mm_data[base])

        # Restore hidden sources
        self._aaf_hidden_sources = set(data.get("hidden_sources", []))

        # Single rebuild + FPS probe for the entire load
        if hasattr(self, "_aaf_assign_frame"):
            self._rebuild_aaf_source_rows(force=True)
        self._aaf_schedule_detect_fps()

        # Restore other settings
        for base, names in (data.get("track_map") or {}).items():
            if base in self._aaf_sources:
                for s, name in enumerate(names or []):
                    if name:
                        self._aaf_track_map_var(base, s).set(name)
        if "grouping" in data:  self._aaf_group_var.set(data["grouping"])
        if "fps"      in data:  self._aaf_fps_var.set(data["fps"])
        if "seq_preset" in data:
            if not hasattr(self, "_aaf_preset_var"):
                self._aaf_preset_var = tk.StringVar()
            self._aaf_preset_var.set(data["seq_preset"])
        if "seq_w" in data:
            if not hasattr(self, "_aaf_seq_w_var"):
                self._aaf_seq_w_var = tk.StringVar()
            self._aaf_seq_w_var.set(str(data.get("seq_w", "")))
        if "seq_h" in data:
            if not hasattr(self, "_aaf_seq_h_var"):
                self._aaf_seq_h_var = tk.StringVar()
            self._aaf_seq_h_var.set(str(data.get("seq_h", "")))
        if "seq_name" in data:  self.seq_name.set(data["seq_name"])
        if "mix_path" in data:
            if not hasattr(self, "_aaf_mix_var"):
                self._aaf_mix_var = tk.StringVar()
            self._aaf_mix_var.set(data["mix_path"])
        if "camera_audio" in data:
            if not hasattr(self, "_aaf_cam_audio_var"):
                self._aaf_cam_audio_var = tk.BooleanVar()
            self._aaf_cam_audio_var.set(bool(data["camera_audio"]))
        if "join_continuous" in data:
            if not hasattr(self, "_aaf_join_var"):
                self._aaf_join_var = tk.BooleanVar()
            self._aaf_join_var.set(bool(data["join_continuous"]))
        if "close_gaps" in data:
            if not hasattr(self, "_aaf_close_gaps_var"):
                self._aaf_close_gaps_var = tk.BooleanVar()
            self._aaf_close_gaps_var.set(bool(data["close_gaps"]))
        if "close_gaps_secs" in data:
            if not hasattr(self, "_aaf_close_gaps_secs_var"):
                self._aaf_close_gaps_secs_var = tk.StringVar()
            self._aaf_close_gaps_secs_var.set(str(data["close_gaps_secs"]))
        if "close_gaps_across_sources" in data:
            if not hasattr(self, "_aaf_close_gaps_src_var"):
                self._aaf_close_gaps_src_var = tk.BooleanVar()
            self._aaf_close_gaps_src_var.set(
                bool(data["close_gaps_across_sources"]))

        # Probe loaded files and populate the "Detected from source" preset entries
        self._aaf_update_seq_presets()

        if missing:
            messagebox.showwarning("Missing files",
                "{} video file(s) from the saved setup were not found:\n{}".format(
                    len(missing), "\n".join(basename(p) for p in missing[:5])))

        # Opened from a saved setup file — route future quick-saves back
        # to it instead of prompting again.
        _sp = getattr(self, "_pending_aaf_saved_path", None)
        if _sp is not None:
            self._aaf_saved_path = _sp
            self._pending_aaf_saved_path = None

        # Restore complete — capture the clean baseline for an opened
        # AAF setup so closing an unchanged setup doesn't falsely prompt.
        if getattr(self, "_pending_mark_saved", False):
            self._pending_mark_saved = False
            self._mark_saved()

    def _aaf_build_progress_hide(self):
        """Pack-forget the build progress frame, on any exit path that
        doesn't transition to a follow-up screen.  Without this, an
        _aaf_build early-return (no matches, user cancelled Save-As)
        leaves the progress bar stuck at its last percentage/text until
        the user navigates away from Step 2."""
        frame = getattr(self, "_aaf_prog_frame", None)
        if frame is not None:
            try: frame.pack_forget()
            except tk.TclError: pass

    def _aaf_build_progress(self, pct, text):
        """Show/update the build progress bar.  pct is 0–100.  Thread-safe."""
        def _upd():
            frame = getattr(self, "_aaf_prog_frame", None)
            if frame is None:
                return
            if not frame.winfo_ismapped():
                frame.pack(side="bottom", fill="x", pady=(6, 0))
            self._aaf_prog_lbl.config(text=text)
            self._aaf_prog_bar.set(pct, 100)
        if threading.current_thread() is threading.main_thread():
            _upd()
            self.update_idletasks()
        else:
            self._ui(_upd)

    def _aaf_build(self):
        vpaths = self._aaf_video_paths
        path_by_fn = {self._aaf_vid_label(p): p for p in vpaths}

        try:
            fps = float(self._aaf_fps_var.get())
        except ValueError:
            messagebox.showerror("Invalid FPS", "Enter a valid frame rate (e.g. 29.97).")
            return

        # Gap cap — validated here (alongside FPS) so a bad value is caught
        # before the user picks an output file.  Resolution is tenths of a
        # second; the field is rewritten to the snapped value so what the
        # build used is what the user sees.
        close_gaps_secs = 0.0
        _cg_var = getattr(self, "_aaf_close_gaps_var", None)
        if _cg_var is not None and _cg_var.get():
            try:
                close_gaps_secs = round(float(
                    self._aaf_close_gaps_secs_var.get().strip()), 1)
            except (ValueError, AttributeError):
                close_gaps_secs = 0.0
            if close_gaps_secs <= 0:
                messagebox.showerror(
                    "Invalid Gap Length",
                    "Enter the maximum gap length in seconds (e.g. 0.3), "
                    "or turn the option off.")
                return
            self._aaf_close_gaps_secs_var.set("{:.1f}".format(close_gaps_secs))
        close_gaps_src = bool(
            getattr(self, "_aaf_close_gaps_src_var", None)
            and self._aaf_close_gaps_src_var.get())
        _jv = getattr(self, "_aaf_join_var", None)
        join_continuous = bool(_jv.get()) if _jv is not None else True

        group_mode = self._aaf_group_var.get()   # "single" or "by_source"

        # Build source → video path list (slot 1 + any extra slots)
        source_video = {}
        for base, sv in self._aaf_source_file_vars.items():
            _paths = []
            # A source's slots are meant to be DISTINCT files — stacking the
            # same camera twice just doubles a lane, and in positional mode it
            # spends a slot on a repeat.  Dedupe defensively so a duplicate
            # assignment can never reach the XML, and say so.
            _seen_vp = set()
            def _add_slot(_fn, _base=base, _paths=_paths, _seen=_seen_vp):
                if _fn == "— no video —" or _fn not in path_by_fn:
                    return
                _vp = path_by_fn[_fn]
                if _vp in _seen:
                    print("  {}: '{}' assigned to more than one slot — "
                          "using it once.".format(_base, _fn))
                    return
                _seen.add(_vp)
                _paths.append(_vp)
            _add_slot(sv.get())
            for _ev in getattr(self, "_aaf_source_extra_vars", {}).get(base, []):
                _add_slot(_ev.get())
            if _paths:
                source_video[base] = _paths

        # Warn if any multi-slot source has unfilled slots.  DISTINCT files
        # is the count that matters: a file sitting in two slots covers no
        # more angles than one in a single slot, so it reads as an unfilled
        # slot here rather than slipping through as "3/3 filled".
        _partial_fills = []
        for base in self._aaf_sources:
            _n = getattr(self, "_aaf_source_slot_counts", {}).get(base, 1)
            if _n > 1:
                _sv0 = self._aaf_source_file_vars.get(base)
                _evs = getattr(self, "_aaf_source_extra_vars", {}).get(base, [])
                _assigned = {v.get() for v in ([_sv0] if _sv0 else []) + list(_evs)
                             if v.get() != "— no video —"}
                _filled = len(_assigned)
                if _filled < _n:
                    _partial_fills.append((base, _filled, _n))
        if _partial_fills:
            _pmsg = "Some sources have partially assigned slots:\n\n"
            for _pb, _pf, _pn in _partial_fills[:5]:
                _pmsg += "  {}  ({}/{} slots filled)\n".format(_pb, _pf, _pn)
            if len(_partial_fills) > 5:
                _pmsg += "  \u2026 and {} more\n".format(len(_partial_fills) - 5)
            _pmsg += "\nProceed? Unfilled slots fall back to the last assigned file."
            if not messagebox.askyesno("Incomplete Assignments", _pmsg):
                return

        # A source ticked for sync that was never synced has no offset: its
        # picture would be cut as if camera and recording started together.
        _unsynced = [
            b for b in self._aaf_sources
            if b in source_video
            and self._aaf_needs_sync_vars.get(b, tk.BooleanVar()).get()
            and not self._aaf_source_sync_vars.get(b, tk.BooleanVar()).get()]
        if _unsynced and not messagebox.askyesno(
                "Not synced yet",
                "{} marked for sync {} not been synced:\n\n  {}\n\n"
                "The picture would be cut as if each camera and its "
                "recording started at the same moment, which is almost "
                "never so.\n\nBuild the XML anyway?".format(
                    "This source" if len(_unsynced) == 1 else "These sources",
                    "has" if len(_unsynced) == 1 else "have",
                    "\n  ".join(_unsynced[:8])
                    + ("\n  …" if len(_unsynced) > 8 else "")),
                default="no", icon="warning"):
            return

        # Build per-source sync offset (seconds) and reference audio path.
        source_offset     = {}
        source_syncaudio  = {}
        source_sync_done  = set()
        for base in self._aaf_sources:
            if self._aaf_source_sync_vars.get(base, tk.BooleanVar()).get():
                source_sync_done.add(base)
                try:
                    source_offset[base] = float(
                        self._aaf_source_offset_vars[base].get())
                except ValueError:
                    source_offset[base] = 0.0
                ap = self._aaf_source_syncaudio_vars[base].get()
                if ap and os.path.isfile(ap):
                    source_syncaudio[base] = ap

        # ---- Reference-origin check -------------------------------------
        # src_in is expressed against the AAF's own source file.  Syncing to a
        # different recording of the same session yields a valid-looking offset
        # in the wrong origin, so the picture locks to the raw audio while
        # missing the edit by the distance between the two files.
        def _same_file(a, b):
            try:
                return os.path.samefile(a, b)
            except Exception:
                return (os.path.normcase(os.path.abspath(a))
                        == os.path.normcase(os.path.abspath(b)))

        for base, ap in sorted(source_syncaudio.items()):
            aaf_media = getattr(self, "_aaf_source_media", {}).get(base, "")
            if not aaf_media or not os.path.isfile(aaf_media):
                continue
            if _same_file(ap, aaf_media):
                continue
            # Different files, but often the same recording from the same
            # first sample (Pro Tools' mono copy of a stereo original).
            # Measure it rather than warn on every such session.
            try:
                _gap = engines.measure_start_gap(ap, aaf_media)
            except Exception:
                _gap = None
            if _gap is not None and abs(_gap) < 0.002:
                print("{}: reference audio {!r} and the AAF's {!r} are the "
                      "same recording from the same start (measured)."
                      .format(base, os.path.basename(ap),
                              os.path.basename(aaf_media)))
            elif _gap is not None:
                print("WARNING  {}: reference audio {!r} starts {:+.3f} s from "
                      "the AAF's {!r}, which src_in is measured against.  The "
                      "sync offset is in the wrong origin: every video "
                      "in-point for this source is off by that much."
                      .format(base, os.path.basename(ap), _gap,
                              os.path.basename(aaf_media)))
            else:
                print("WARNING  {}: reference audio is {!r} but the AAF "
                      "measures src_in against {!r}, and the two could not "
                      "be matched.  Unless they share a start point, the "
                      "sync offset is in the wrong origin and every video "
                      "in-point is off by the distance between them."
                      .format(base, os.path.basename(ap),
                              os.path.basename(aaf_media)))

        self._aaf_build_progress(10, "Processing clips\u2026")

        # Flatten all clips from all tracks
        all_clips = []
        for track in self._aaf_data["tracks"]:
            for clip in track["clips"]:
                all_clips.append({**clip, "track_name": track["name"]})

        matched      = 0
        unmatched    = 0
        clip_results = []   # (clip_name, video_label, color) — for the colored summary
        clips_with_media    = []
        track_names_ordered = []   # preserves insertion order for XML track sequence
        _occ_count = {}   # base → occurrence index (for multi-slot positional assignment)
        _no_video  = []   # clips left without picture -- the editor's report
        _hidden_srcs = set(getattr(self, "_aaf_hidden_sources", set()))

        for clip in all_clips:
            base = get_clip_base_name(clip["clip_name"])
            if base is None:
                continue   # skip fades and unresolvable clips entirely

            _paths = source_video.get(base)
            # Multi-angle stacking: when a source has sync enabled AND
            # holds >1 video, treat every video as a parallel camera
            # angle of the same take rather than picking one.  Sync is
            # what tells us "these files are aligned to the same audio,"
            # which is precisely the semantic that makes stacking
            # correct.  Each angle emits its own clips_with_media
            # entry on its own track_name so build_xml_from_pt renders
            # them as stacked <track>s; the sync audio path is attached
            # only to angle 1 to avoid triplicating the audio.
            # Whether they stack is the source's own setting (simultaneous
            # unless said to be sequential), not whether it has been synced:
            # three cameras of one take, built before their sync was run,
            # came out as camera 1 under the first clip, camera 2 under the
            # second and camera 3 under all the rest.
            _stack = stacks_angles(_paths, self._aaf_multi_mode(base))

            if _paths:
                if _stack:
                    vp = _paths[0]
                else:
                    _idx = _occ_count.get(base, 0)
                    vp   = _paths[min(_idx, len(_paths) - 1)]
                    _occ_count[base] = _idx + 1
                matched += 1
                if _stack:
                    _lbl = "{}  ({} angles stacked)".format(
                        basename(vp), len(_paths))
                    clip_results.append((clip["clip_name"], _lbl, SUCCESS))
                else:
                    clip_results.append((clip["clip_name"], basename(vp), SUCCESS))
            else:
                vp = None
                unmatched += 1
                clip_results.append((clip["clip_name"], "— no video assigned —", WARN))
                _no_video.append({
                    "clip_name":  clip["clip_name"],
                    "base":       base,
                    "track":      clip.get("track_name", ""),
                    "start_secs": float(clip.get("start_secs", 0.0)),
                    "end_secs":   float(clip.get("end_secs", 0.0)),
                    "hidden":     base in _hidden_srcs,
                })

            # Build the per-angle track name list.  Single-video sources
            # get one track (the historical behaviour); stacked sources
            # get one per angle — the first keeps the source's normal
            # label so its audio track lines up with the visual, then
            # ANGLE 2/3/... land on their own tracks above it.
            # Consolidate mode returns the "_consolidate_" placeholder so
            # the interval scheduler below distributes each angle to the
            # first free track by overlap; custom mode reads the track map.
            def _tn_for(_vp, _angle_i):
                return self._aaf_track_name_for(
                    group_mode, base, _vp, _angle_i, clip.get("track_name"))

            if _stack:
                _angle_paths = list(_paths)
            else:
                _angle_paths = [vp]   # historical single-angle case

            for _angle_i, _avp in enumerate(_angle_paths):
                tn = _tn_for(_avp, _angle_i)
                if tn not in track_names_ordered and tn != "_consolidate_":
                    track_names_ordered.append(tn)
                clips_with_media.append({
                    **clip,
                    "track_name":        tn,
                    "video_path":        _avp,
                    # Attach the sync audio only to angle 0 so it doesn't
                    # appear on every stacked track.  Camera audio (from
                    # the video file itself, when include_camera_audio is
                    # on) stays per-angle since each angle has its own
                    # embedded audio channel.
                    "audio_path":        (source_syncaudio.get(base)
                                          if _angle_i == 0 else None),
                    "video_offset_secs": source_offset.get(base, 0.0),
                    "video_drift":       self._aaf_get_drift(base),
                })

        if group_mode == "custom":
            # Video 1 is the bottom track whatever order the clips named it.
            track_names_ordered = self._aaf_sort_track_names(track_names_ordered)

        # Interval scheduling for "consolidate" mode — assign minimum tracks
        if group_mode == "single":
            clips_with_media.sort(key=lambda c: c["start_secs"])
            track_ends = []   # end_secs of the last clip assigned to each track
            track_names_ordered = []
            for c in clips_with_media:
                assigned = None
                for i, tend in enumerate(track_ends):
                    if c["start_secs"] >= tend:
                        assigned = i
                        break
                if assigned is None:
                    assigned = len(track_ends)
                    track_ends.append(0.0)
                tn = "Video {}".format(assigned + 1)
                track_ends[assigned] = c["end_secs"]
                c["track_name"] = tn
                if tn not in track_names_ordered:
                    track_names_ordered.append(tn)

        if matched == 0:
            self._aaf_build_progress_hide()
            messagebox.showerror("No Matches",
                "No clips were matched to video files.\n"
                "Add video files and assign at least one source to a video.")
            return

        self._aaf_build_progress(35, "Choose output file\u2026")
        out = filedialog.asksaveasfilename(
            title="Save Premiere XML",
            defaultextension=".xml",
            filetypes=[("XML","*.xml"),("All","*.*")],
            initialfile="{}_aaf.xml".format(
                self._aaf_data.get("session_name","postbridge").replace(" ","_")))
        if not out:
            self._aaf_build_progress_hide()
            return

        # Snapshot Tkinter vars before handing off to the worker thread.
        sr       = self._aaf_data.get("sample_rate", 48000)
        # Session start timecode - the composition's clip positions are all
        # relative to this.  Without it the XML asserts the sequence begins at
        # 00:00:00:00 and Premiere lands the whole conform off by the session
        # start (an hour, on any session started at 01:00:00:00).
        start_tc  = float(self._aaf_data.get("start_tc_secs", 0.0) or 0.0)
        drop_fr   = bool(self._aaf_data.get("drop_frame", False))
        try:
            seq_w = int(getattr(self, "_aaf_seq_w_var", tk.StringVar()).get() or "0")
            seq_h = int(getattr(self, "_aaf_seq_h_var", tk.StringVar()).get() or "0")
        except ValueError:
            seq_w, seq_h = 0, 0
        mix_path    = getattr(self, "_aaf_mix_var", None)
        mix_path    = mix_path.get() if mix_path else ""
        cam_audio   = getattr(self, "_aaf_cam_audio_var", None)
        cam_audio_v = bool(cam_audio and cam_audio.get())
        seq_name    = (self.seq_name.get()
                       or self._aaf_data.get("session_name", "PostBridge"))

        # Disable the button while the worker runs.
        try:
            self._aaf_build_btn.config(state="disabled")
        except Exception:
            pass

        # ── Worker thread — all heavy work runs here ───────────────────────────
        def _worker():
            _seq_w, _seq_h = seq_w, seq_h   # local copies (may be updated by probe)
            try:
                # Sequence dimensions
                if (_seq_w <= 0 or _seq_h <= 0) and vpaths:
                    self._aaf_build_progress(55, "Probing media settings\u2026")
                    print("Probing media settings ({} files)…".format(len(vpaths)))
                    _seq_w, _seq_h, _, _ = engines.probe_media_settings(vpaths)
                    print("  -> {}x{}".format(_seq_w, _seq_h))
                if _seq_w <= 0: _seq_w = 1280
                if _seq_h <= 0: _seq_h = 720

                # ── Fragment auto-sync ─────────────────────────────────────
                # When an AAF source's audio file is a short rendered fragment
                # (AudioSuite/RX/bounce) rather than the original full recording,
                # src_in from the AAF is relative to the fragment — not the
                # assigned video.  Detect where the fragment appears in the video
                # via cross-correlation so the video <in> points are correct.
                self._aaf_build_progress(60, "Scanning for audio fragments\u2026")
                print("Scanning {} clips for AudioSuite fragments…".format(
                    len(clips_with_media)))

                fragment_jobs = []
                frag_seen_sf  = set()
                for c in clips_with_media:
                    sf = c.get("source_file", "")
                    if not sf or sf in frag_seen_sf:
                        continue
                    base = get_clip_base_name(c["clip_name"])
                    off  = source_offset.get(base, 0.0)
                    if (not c.get("video_path")
                            or abs(off) >= 0.002
                            or bool(source_syncaudio.get(base))):
                        frag_seen_sf.add(sf)
                        continue
                    if not os.path.isfile(sf):
                        print("  skip (missing): {}".format(os.path.basename(sf)))
                        frag_seen_sf.add(sf)
                        continue
                    src_dur = engines._probe_duration(sf)
                    vid_dur = engines._probe_duration(c["video_path"])
                    if src_dur <= 0 or vid_dur <= 0 or src_dur >= vid_dur * 0.5:
                        print("  skip (dur ratio {:.1f}s / {:.1f}s): {}".format(
                            src_dur, vid_dur, os.path.basename(sf)))
                        frag_seen_sf.add(sf)
                        continue
                    print("  fragment: {} ({:.1f}s) vs {} ({:.1f}s)".format(
                        os.path.basename(sf), src_dur,
                        os.path.basename(c["video_path"]), vid_dur))
                    frag_seen_sf.add(sf)
                    fragment_jobs.append((sf, c["video_path"], src_dur, vid_dur))

                print("{} fragment job(s) queued.".format(len(fragment_jobs)))
                frag_offsets = {}
                n_frags = len(fragment_jobs)
                for i, (sf, vp, _sd, _vd) in enumerate(fragment_jobs, 1):
                    clip_label = os.path.basename(sf)
                    if len(clip_label) > 45:
                        clip_label = clip_label[:42] + "\u2026"
                    is_cached = engines._rx_offset_cache_load(sf, vp) is not None
                    print("  [{}/{}]{} {}".format(
                        i, n_frags, " [cached]" if is_cached else "", clip_label))
                    self._aaf_build_progress(
                        60 + int(9 * i / max(n_frags, 1)),
                        "Fragment sync {}/{}{}: {}".format(
                            i, n_frags,
                            " [cached]" if is_cached else "",
                            clip_label))
                    T = engines.detect_rx_offset(sf, vp)
                    print("    -> offset {:.3f}s{}".format(
                        T, " (cached)" if is_cached else ""))
                    if T != 0.0:
                        frag_offsets[os.path.normpath(sf).lower()] = T

                if frag_offsets:
                    for c in clips_with_media:
                        sf = c.get("source_file", "")
                        if sf:
                            key = os.path.normpath(sf).lower()
                            if key in frag_offsets:
                                c["video_offset_secs"] = frag_offsets[key]

                if DEV_DIAGNOSTIC:
                    self._aaf_build_progress(70, "Writing diagnostic report\u2026")
                    try:
                        diag_path = os.path.splitext(out)[0] + "_diagnostic.txt"
                        engines.write_build_diagnostic(
                            clips_with_media, fps, _seq_w, _seq_h, sr,
                            out_path=diag_path)
                    except Exception:
                        pass

                # Where does the stereo mix sit against the session clock?
                # A bounce can start before the session start or carry a
                # constant delay; the editor cuts to the mix, so picture
                # and clip audio are placed against it, not the clock.
                _mix_lag = 0.0
                if mix_path and os.path.isfile(mix_path):
                    self._aaf_build_progress(
                        75, "Measuring the mix against the session clock\u2026")
                    _mli = None
                    try:
                        _mli = engines.measure_mix_lag(clips_with_media, mix_path)
                    except Exception as _e:
                        print("Mix position: measurement failed ({})".format(_e))
                    if _mli:
                        _mix_lag = _mli[0]
                        print("Stereo mix sits {:+.1f} ms from the session clock "
                              "({} clips agree within {:.1f} ms); picture and "
                              "clip audio are placed against the mix.".format(
                                  _mix_lag * 1000.0, _mli[1], _mli[2]))
                    else:
                        print("Stereo mix: could not measure its position against "
                              "the session clock; placing against the clock (0 ms).")

                # A video Premiere has no decoder for (VP9 / AV1 web
                # downloads) is linked through an H.264 copy.
                _pm_made, _pm_failed = engines.make_premiere_copies(
                    [c["video_path"] for c in clips_with_media
                     if c.get("video_path")],
                    progress_cb=lambda _m: self._aaf_build_progress(78, _m))
                for _src, _dst in sorted(_pm_made.items()):
                    print("Premiere can't open {} ({} video): the XML links "
                          "an H.264 copy, {}".format(
                              os.path.basename(_src),
                              (engines.premiere_unreadable(_src) or "").upper(),
                              _dst))
                for _src, _why in _pm_failed:
                    print("WARNING: {}: {}".format(os.path.basename(_src), _why))

                self._aaf_build_progress(80, "Building XML\u2026")
                print("Sequence start timecode: {} ({}) - from AAF".format(
                    engines.secs_to_tc(start_tc, fps, drop_fr)[0],
                    "drop-frame" if drop_fr else "non-drop"))
                _oor_warnings = []
                _build_stats  = {}
                # A marker over every hole in the picture, so the editor
                # finds them on the timeline (the report lists them all).
                _vid_iv = [(c["start_secs"], c["end_secs"])
                           for c in clips_with_media if c.get("video_path")]
                _markers = missing_video_markers(_no_video, _vid_iv)
                if _markers:
                    print("{} NO VIDEO marker(s) on the sequence.".format(
                        len(_markers)))
                xmeml = engines.build_xml_from_pt(
                    clips_with_media,
                    track_names_ordered,
                    seq_name,
                    seq_w=_seq_w, seq_h=_seq_h, seq_fps=fps, seq_sr=sr,
                    mix_path=mix_path or None,
                    mix_lag_secs=_mix_lag,
                    include_camera_audio=cam_audio_v,
                    warnings_out=_oor_warnings,
                    close_gaps_max_secs=close_gaps_secs,
                    close_gaps_across_sources=close_gaps_src,
                    join_continuous=join_continuous,
                    stats_out=_build_stats,
                    seq_start_secs=start_tc, seq_drop_frame=drop_fr,
                    markers=_markers)
                _gaps_closed = _build_stats.get("gaps_closed", 0)
                _gaps_joined = _build_stats.get("gaps_joined", 0)
                if join_continuous:
                    print("Continuous video where possible: "
                          "{} place(s) joined".format(_gaps_joined))
                if close_gaps_secs:
                    print("Video gaps closed (\u2264{:.1f}s{}): {}".format(
                        close_gaps_secs,
                        ", source changes included" if close_gaps_src else "",
                        _gaps_closed))

                # Sub-frame sync leftover per source.  Picture can only sit on
                # frames, so a fraction of a frame always remains; this says
                # how much and which way, so a marginal source can be nudged
                # in Pro Tools rather than discovered on the timeline.
                _resid = _build_stats.get("sync_residuals") or []
                if _resid:
                    _lim = _build_stats.get("picture_late_limit_fr", 0.5)
                    print("Picture placement (picture sits on frames, sound does "
                          "not; each clip is rounded once into a one-frame "
                          "window: at most {:.2f} fr / {:.0f} ms late, the rest "
                          "early):".format(_lim, engines.PICTURE_LATE_LIMIT_MS))
                    for _r in _resid:
                        _dr = ("  drift {:+.0f} ppm".format(_r["drift_ppm"])
                               if abs(_r["drift_ppm"]) >= 1.0 else "")
                        print("  {:<30} offset {:+.3f}s{}  {} clips, late "
                              "<= {:.2f} fr, early <= {:.2f} fr, mean {:+.2f} fr"
                              .format(_r["source"][:30], _r["offset_secs"], _dr,
                                      _r["n_clips"], _r["late_max_fr"],
                                      _r["early_max_fr"], _r["mean_err_fr"]))

                self._aaf_build_progress(95, "Writing file\u2026")
                engines.write_xml(xmeml, out)
                engines.clear_rx_cache()
                _no_channels = engines.channels_unknown(xmeml)

                # The editor's reference: every clip with no picture, at
                # its record timecode, next to the XML.
                _report = None
                try:
                    _bases = [get_clip_base_name(c["clip_name"]) for c in all_clips]
                    _n_counted = sum(1 for _b in _bases
                                     if _b is not None and _b not in _hidden_srcs)
                    _txt = missing_video_report(
                        _no_video, _vid_iv, _oor_warnings,
                        {"seq_name": seq_name, "xml_path": out, "fps": fps,
                         "drop_frame": drop_fr, "start_tc_secs": start_tc,
                         "total_clips": _n_counted})
                    _report = os.path.splitext(out)[0] + "_missing_video.txt"
                    with open(_report, "w", encoding="utf-8") as _fh:
                        _fh.write(_txt)
                    print("Missing-video report: {}".format(_report))
                except Exception as _e:
                    print("Missing-video report not written: {}".format(_e))
                    _report = None

                def _finish():
                    self.out_path.set(out)
                    self._aaf_done(matched, unmatched,
                                   len(clips_with_media), clip_results,
                                   gaps_closed=_gaps_closed,
                                   gaps_joined=_gaps_joined,
                                   report_path=_report)
                    if _no_channels:
                        messagebox.showwarning(
                            "Audio channels unknown",
                            engines.channels_unknown_warning(_no_channels))
                    if _pm_failed:
                        messagebox.showwarning(
                            "Video Premiere can't open",
                            engines.premiere_copy_warning(_pm_failed))
                    # Surface any clips whose sync offset placed them
                    # outside their media \u2014 clamped (not dropped), but
                    # they need a re-sync.
                    if _oor_warnings:
                        shown = _oor_warnings[:12]
                        more  = len(_oor_warnings) - len(shown)
                        messagebox.showwarning(
                            "Sync offsets out of range",
                            "These clips had a sync offset that placed them "
                            "outside their video file.  They were clamped "
                            "back in (so they import instead of being "
                            "dropped), but they're mis-synced until "
                            "re-synced:\n\n" + "\n".join(
                                "\u2022 " + w for w in shown)
                            + ("\n\u2026and {} more".format(more) if more else ""))
                self._ui(_finish)

            except Exception as e:
                engines.clear_rx_cache()
                _err = str(e)
                def _show_err():
                    try:
                        self._aaf_build_btn.config(state="normal")
                    except Exception:
                        pass
                    messagebox.showerror("Build Error", _err)
                self._ui(_show_err)

        threading.Thread(target=_worker, daemon=True).start()

    def _aaf_done(self, matched, unmatched, total, clip_results=None,
                  gaps_closed=0, report_path=None, gaps_joined=0):
        self._clear()
        tk.Frame(self.body, bg=BG, height=20).pack()
        tk.Label(self.body, text="\u2713",
                 font=("Courier New",52,"bold"), bg=BG, fg=SUCCESS).pack()
        tk.Label(self.body, text="PREMIERE XML EXPORTED",
                 font=FL, bg=BG, fg=TEXT).pack(pady=(6,2))
        tk.Label(self.body, text=self.out_path.get(),
                 font=FB, bg=BG, fg=SUB).pack()
        tk.Frame(self.body, bg=BG, height=10).pack()

        card = tk.Frame(self.body, bg=SURF,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(padx=60, fill="x")
        _rows = [
            ("Total AAF clips",   str(total),     TEXT),
            ("Matched to video",  str(matched),   SUCCESS),
            ("Unmatched",         str(unmatched), WARN if unmatched else SUB),
        ]
        if gaps_joined:
            _rows.append(("Video made continuous",
                          str(gaps_joined), SUCCESS))
        if gaps_closed:
            _rows.append(("Video gaps closed", str(gaps_closed), SUCCESS))
        for lbl, val, col in _rows:
            r = tk.Frame(card, bg=SURF); r.pack(fill="x", padx=16, pady=3)
            tk.Label(r, text="{:<22}".format(lbl),
                     font=FB, bg=SURF, fg=SUB).pack(side="left")
            tk.Label(r, text=val, font=FB, bg=SURF, fg=col).pack(side="left")
        tk.Frame(card, bg=BG, height=8).pack()

        tk.Frame(self.body, bg=BG, height=10).pack()
        # Back returns to Step 2 with the whole setup intact (pool,
        # assignments, syncs) -- the usual next move after reading the
        # report is to adjust something and build again, not start over.
        nav = tk.Frame(self.body, bg=BG)
        nav.pack()
        self._btn(nav, "← BACK TO SETUP", self._aaf_step2).pack(
            side="left", padx=(0, 10))
        self._btn(nav, "START NEW EPISODE", self._reset).pack(side="left")
        if report_path and os.path.isfile(report_path):
            self._btn(nav, "OPEN EDITOR REPORT",
                      lambda p=report_path: _open_file(p)).pack(
                side="left", padx=(10, 0))
            tk.Label(self.body, text="Clips without video: " + report_path,
                     font=FB, bg=BG, fg=SUB).pack(pady=(6, 0))

        # ── Per-clip colored log (same scheme as Script→AAF reconcile view) ──
        if clip_results:
            tk.Frame(self.body, bg=BG, height=12).pack()
            tk.Label(self.body, text="CLIP DETAIL",
                     font=FL, bg=BG, fg=ACCENT).pack(anchor="w", pady=(0,4))
            log_outer = tk.Frame(self.body, bg=BG)
            log_outer.pack(fill="both", expand=True, pady=(0,6))
            log = tk.Text(log_outer,
                          font=("Courier New", 10), bg=SURF, fg=TEXT,
                          relief="flat", bd=0,
                          state="normal", wrap="none")
            sbv = tk.Scrollbar(log_outer, orient="vertical",   command=log.yview)
            sbh = tk.Scrollbar(log_outer, orient="horizontal", command=log.xview)
            log.configure(yscrollcommand=sbv.set, xscrollcommand=sbh.set)
            sbv.pack(side="right",  fill="y")
            sbh.pack(side="bottom", fill="x")
            log.pack(side="left", fill="both", expand=True)
            for clip_name, vid_label, color in clip_results:
                tag = "c{}".format(abs(hash(color)))
                log.tag_configure(tag, foreground=color)
                line = "  {:<50s}  →  {}\n".format(clip_name[:50], vid_label)
                log.insert("end", line, tag)
            log.configure(state="disabled")
