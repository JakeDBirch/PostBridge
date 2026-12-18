"""The Session Converter screen: one door for both directions.

A Pro Tools session (or an AAF from it) becomes an XML for Premiere --
aaf_workflow.py; a Premiere project becomes an AAF for Pro Tools --
premiere_view.py.  This screen only asks which, or takes a dropped file
and goes by what it is.  It also holds the check of a Pro Tools import
against the AAF that was sent (main._pt_check_card).
"""

import os

import tkinter as tk
from tkinter import filedialog

try:
    from tkinterdnd2 import DND_FILES
    HAS_DND = True
except Exception:
    HAS_DND = False

from config import *

PT_KINDS = (".ptx", ".aaf")
PREMIERE_KINDS = (".prproj",)
FILE_TYPES = [("Pro Tools session, AAF or Premiere project",
               "*.ptx *.aaf *.prproj"),
              ("Pro Tools session", "*.ptx"), ("AAF", "*.aaf"),
              ("Premiere project", "*.prproj"), ("All", "*.*")]


def direction_of(path):
    """"xml" for a file that goes to Premiere, "aaf" for one that goes to
    Pro Tools, None for anything else."""
    ext = os.path.splitext(path or "")[1].lower()
    if ext in PT_KINDS:
        return "xml"
    if ext in PREMIERE_KINDS:
        return "aaf"
    return None


class SessionConverterMixin:

    def _session_converter(self):
        self._clear()
        self.workflow = None

        hdr = tk.Frame(self.body, bg=BG)
        hdr.pack(fill="x", pady=(16, 4))
        self._btn(hdr, "← Back", self._home, small=True).pack(side="left")
        tk.Label(hdr, text="Session Converter", font=FBT, bg=BG,
                 fg=TEXT).pack(side="left", padx=20)
        tk.Label(hdr, text="between Pro Tools and Premiere", font=FB, bg=BG,
                 fg=SUB).pack(side="left")

        ep = getattr(self, "_ep", None)
        cards = [
            ("Pro Tools → Premiere",
             "Read a Pro Tools session (or an AAF from it), match its clips "
             "to video files by source name, and write an XML.",
             "OPEN THE PROJECT'S SESSION" if ep else "OPEN SESSION OR AAF…",
             self._sc_open_pt),
            ("Premiere → Pro Tools",
             "Read a Premiere project and send a sequence's audio across as "
             "an AAF." + (" The open episode's project is read, and camera "
                          "sound is replaced by its recording." if ep else
                          " Open an episode first to have camera sound "
                          "replaced by its recording."),
             "READ THE EPISODE'S PROJECT" if ep else "OPEN PREMIERE PROJECT…",
             self._sc_open_premiere),
        ]
        for title, desc, label, command in cards:
            card = tk.Frame(self.body, bg=SURF, highlightbackground=BORDER,
                            highlightthickness=1)
            card.pack(fill="x", pady=(14, 0))
            inner = tk.Frame(card, bg=SURF)
            inner.pack(fill="x", padx=24, pady=18)
            self._btn(inner, label, command).pack(side="right", padx=(20, 0))
            tk.Label(inner, text=title, font=FBT, bg=SURF, fg=TEXT,
                     anchor="w").pack(fill="x")
            tk.Label(inner, text=desc, font=FB, bg=SURF, fg=SUB, anchor="w",
                     justify="left", wraplength=1150).pack(fill="x", pady=(4, 0))

        # Did Pro Tools make what an AAF asked for?  Either direction's
        # AAF, once it has been imported and the session saved.
        self._pt_check_card(self.body)

        self._sc_status = tk.Label(
            self.body, font=FB, bg=BG, fg=SUB, anchor="w", justify="left",
            text="Or drop a .ptx, .aaf or .prproj anywhere here."
            if HAS_DND else "")
        self._sc_status.pack(fill="x", pady=(14, 0))
        if HAS_DND:
            try:
                self.body.drop_target_register(DND_FILES)
                self.body.dnd_bind(
                    "<<Drop>>",
                    lambda e: self._sc_take(e.data.strip().strip("{}")))
            except Exception:
                pass

    def _sc_take(self, path):
        """Go by what the file is."""
        way = direction_of(path)
        if way == "xml":
            ep = getattr(self, "_ep", None)
            if ep:
                import episode as EP
                if EP.inside(ep, path):
                    # The open project's session: with its pool assigned.
                    self._ep_launch_aaf(os.path.normpath(path))
                    return
            self.workflow = "pt_xml"
            self._aaf_load(path)
        elif way == "aaf":
            self._premiere_aaf(os.path.normpath(path), from_converter=True)
        elif self._sc_status.winfo_exists():
            self._sc_status.config(
                fg=ERR, text="{} is not a Pro Tools session, an AAF or a "
                "Premiere project.".format(os.path.basename(path)))

    def _sc_open_pt(self):
        from aaf_workflow import PT_SOURCE_TYPES
        if getattr(self, "_ep", None):
            # The open project's own session and setup, its pool assigned.
            self._ep_launch_aaf()
            return
        path = filedialog.askopenfilename(
            title="Open a Pro Tools session or an AAF",
            filetypes=PT_SOURCE_TYPES)
        if path:
            self._sc_take(path)

    def _sc_open_premiere(self):
        # With an episode open its own project is read; with none, the
        # Premiere screen asks for one.
        if getattr(self, "_ep", None) and not self._ep_ready():
            return
        self._premiere_aaf(from_converter=True)
