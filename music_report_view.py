"""The Music Report screen: the APM rows for an episode, read from its
Pro Tools session or Premiere project, ready to paste into APM's reporting
sheet.

The reading and the rows are music_report.py; this is the screen.
"""

import os
import threading
import webbrowser

import tkinter as tk
from tkinter import filedialog

from config import *
from config import _SANS

import music_report


class MusicReportMixin:

    def _music_report(self, ptx=None, from_episode=False):
        """The screen.  `ptx` is a Pro Tools session or a Premiere project.
        With none given, the open episode's newest
        one is read; with no episode either, the user chooses.
        `from_episode`: opened from the project's STAGES, and Back returns
        there."""
        self._clear()
        self._mr_report = None
        self._mr_ptx = ptx or ""

        hdr = tk.Frame(self.body, bg=BG)
        hdr.pack(fill="x", pady=(16, 4))
        # MusicReporter, the screen as an app of its own, has nowhere to
        # go back to and puts its own name up.
        alone = getattr(self, "_mr_standalone", False)
        if not alone:
            self._btn(hdr, "← Back",
                      self._ep_view if from_episode else self._home,
                      small=True).pack(side="left")
        tk.Label(hdr, text=getattr(self, "_mr_heading", "Music Report"),
                 font=FBT, bg=BG, fg=TEXT).pack(
                     side="left", padx=0 if alone else 20)
        if alone:
            tk.Label(hdr, text="APM music report from a Pro Tools session "
                     "or a Premiere project",
                     font=FB, bg=BG, fg=SUB).pack(side="left", padx=14)

        # ── The session ────────────────────────────────────────────────
        srow = tk.Frame(self.body, bg=BG)
        srow.pack(fill="x", pady=(10, 0))
        self._btn(srow, "CHOOSE SESSION OR PROJECT…", self._mr_choose,
                  small=True).pack(side="left", padx=(0, 8))
        self._btn(srow, "READ AGAIN", self._mr_again,
                  small=True).pack(side="left", padx=(0, 12))
        self._mr_session_lbl = tk.Label(srow, text="", font=FB, bg=BG, fg=SUB,
                                        anchor="w", justify="left")
        self._mr_session_lbl.pack(side="left", fill="x", expand=True)
        # A Premiere project's sequences, to choose the cut from: filled
        # in once a project is read, empty for a Pro Tools session.
        self._mr_seq_row = tk.Frame(self.body, bg=BG)
        self._mr_seq_row.pack(fill="x")

        # ── What the sheet asks of the production ──────────────────────
        card = tk.Frame(self.body, bg=SURF, highlightbackground=BORDER,
                        highlightthickness=1)
        card.pack(fill="x", pady=(12, 0))
        grid = tk.Frame(card, bg=SURF)
        grid.pack(fill="x", padx=18, pady=14)
        self._mr_title = tk.StringVar()
        self._mr_kind = tk.StringVar(value=self._prefs.get(
            "music_report_kind", music_report.DEFAULT_KIND))
        self._mr_length = tk.StringVar()
        self._mr_date = tk.StringVar()
        fields = [("Production Title", self._mr_title, 46),
                  ("Production Type", self._mr_kind, 22),
                  ("Length of Production", self._mr_length, 10),
                  ("Production Date", self._mr_date, 12)]
        for col, (label, var, width) in enumerate(fields):
            tk.Label(grid, text=label.upper(), font=("Courier New", 9, "bold"),
                     bg=SURF, fg=SUB).grid(row=0, column=col, sticky="w",
                                           padx=(0, 14))
            tk.Entry(grid, textvariable=var, font=FB, bg=SURF2, fg=TEXT,
                     insertbackground=TEXT, relief="flat", bd=4,
                     width=width).grid(row=1, column=col, sticky="w",
                                       padx=(0, 14), pady=(4, 0))
            var.trace_add("write", lambda *_a: self._mr_show_rows())
        self._mr_length_lbl = tk.Label(card, text="", font=FB, bg=SURF,
                                       fg=SUB, anchor="w")
        self._mr_length_lbl.pack(fill="x", padx=18, pady=(0, 12))
        # What was typed into the title or date stays when another session
        # or project OF THE SAME PRODUCTION is opened (one in the same
        # episode folder); a typed length stays for its own file only.  A
        # file from anywhere else starts the fields afresh.
        # _mr_fill is what the file last read put in each field, so a
        # field that differs from it was typed; _mr_kept holds those, and
        # outlives the screen so they are still there on coming back.
        self._mr_fill = {}
        self._mr_kept = dict(getattr(self, "_mr_kept", None) or {})
        self._mr_kept_row = tk.Frame(card, bg=SURF)
        self._mr_kept_lbl = tk.Label(self._mr_kept_row, text="", font=FB,
                                     bg=SURF, fg=WARN, anchor="w",
                                     justify="left")
        self._mr_kept_lbl.pack(side="left")
        self._btn(self._mr_kept_row, "USE THIS FILE'S", self._mr_unkeep,
                  small=True).pack(side="left", padx=(12, 0))
        for name, var in self._mr_typed_vars().items():
            if name in self._mr_kept:
                var.set(self._mr_kept[name])
            var.trace_add("write",
                          lambda *_a, n=name, v=var: self._mr_typed(n, v))

        # ── The buttons ─ packed before the list so they keep their room
        foot = tk.Frame(self.body, bg=BG)
        foot.pack(side="bottom", fill="x", pady=(10, 14))
        self._btn(foot, "COPY ROWS FOR THE SHEET", self._mr_copy,
                  color=ACCENT).pack(side="left", padx=(0, 8))
        self._btn(foot, "SAVE CSV…", self._mr_save).pack(
            side="left", padx=(0, 8))
        self._btn(foot, "OPEN THE SHEET", self._mr_open_sheet).pack(
            side="left", padx=(0, 12))
        self._mr_sheet = tk.StringVar(
            value=self._prefs.get("music_report_sheet", ""))
        tk.Entry(foot, textvariable=self._mr_sheet, font=FB, bg=SURF2,
                 fg=TEXT, insertbackground=TEXT, relief="flat", bd=4,
                 width=30).pack(side="left")
        tk.Label(foot, text="the sheet's link", font=FB, bg=BG,
                 fg=SUB).pack(side="left", padx=(6, 0))
        self._mr_status = tk.Label(self.body, text="", font=FB, bg=BG,
                                   fg=SUB, anchor="w", justify="left",
                                   wraplength=900)
        self._mr_status.pack(side="bottom", fill="x", pady=(8, 0))

        # ── The tracks ─────────────────────────────────────────────────
        self._mr_list = tk.Text(self.body, font=("Courier New", 11), bg=SURF,
                                fg=TEXT, relief="flat", bd=0, padx=14,
                                pady=10, wrap="none", height=12,
                                highlightbackground=BORDER,
                                highlightthickness=1)
        self._mr_list.tag_configure("sub", foreground=SUB)
        self._mr_list.pack(fill="both", expand=True, pady=(12, 0))
        self._mr_list.config(state="disabled")

        if self._mr_ptx:
            self._mr_read(self._mr_ptx)
        else:
            root = (getattr(self, "_ep", None) or {}).get("root")
            if root and os.path.isdir(root):
                self._mr_say("Looking for the episode's Pro Tools session "
                             "or Premiere project…", SUB)
                self._mr_read(None, folder=root)
            else:
                self._mr_say(self._MR_CHOOSE, SUB)

    # ── Reading ────────────────────────────────────────────────────────
    _MR_CHOOSE = ("Choose the episode's Pro Tools session or Premiere "
                  "project.")

    def _mr_say(self, text, colour=None):
        lbl = getattr(self, "_mr_status", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.config(text=text, fg=colour or SUB)

    def _mr_choose(self):
        start = os.path.dirname(self._mr_ptx) if self._mr_ptx else (
            (getattr(self, "_ep", None) or {}).get("root")
            or self._prefs.get("music_report_dir") or None)
        ptx = filedialog.askopenfilename(
            title="The episode's Pro Tools session or Premiere project",
            initialdir=start if start and os.path.isdir(start) else None,
            filetypes=music_report.FILE_TYPES)
        if ptx:
            self._mr_read(os.path.normpath(ptx))

    def _mr_again(self):
        """Read the same file again, and the same sequence of it."""
        rep = getattr(self, "_mr_report", None)
        self._mr_read(self._mr_ptx,
                      sequence=rep.sequence if rep is not None else None)

    def _mr_read(self, ptx, folder=None, sequence=None):
        """Read the session or project off the UI thread, then show it.
        `sequence`: the Premiere sequence to read, the fullest if None."""
        if not ptx and not folder:
            self._mr_say(self._MR_CHOOSE, SUB)
            return
        if ptx:
            self._mr_say("Reading the Premiere project…"
                         if ptx.lower().endswith(".prproj") else
                         "Reading the Pro Tools session…", SUB)
        ticket = self._mr_ticket = object()

        def _worker():
            path = ptx
            try:
                if not path:
                    path = music_report.find_session(folder)
                    if not path:
                        self._ui(lambda: self._mr_ticket is ticket and
                                 self._mr_say(
                                     "No Pro Tools session or Premiere "
                                     "project was found in the episode's "
                                     "folder. Choose it.", WARN))
                        return
                rep = music_report.read(path, sequence=sequence)
            except music_report.ReadError as exc:
                msg = "That file couldn't be read: {}".format(exc)
                self._ui(lambda: self._mr_ticket is ticket and
                         self._mr_say(msg, ERR))
                return
            except Exception as exc:
                msg = "The report failed: {}".format(exc)
                self._ui(lambda: self._mr_ticket is ticket and
                         self._mr_say(msg, ERR))
                return
            self._ui(lambda: self._mr_ticket is ticket and
                     self._mr_loaded(path, rep))

        threading.Thread(target=_worker, daemon=True).start()

    # ── What was typed stays ───────────────────────────────────────────
    def _mr_typed_vars(self):
        return {"title": self._mr_title, "length": self._mr_length,
                "date": self._mr_date}

    def _mr_typed(self, name, var):
        """A field changed: it is kept if it no longer says what the file
        read put there."""
        now = var.get().strip()
        if now and now != self._mr_fill.get(name, ""):
            self._mr_kept[name] = now
            if self._mr_fill and self._mr_ptx:
                self._mr_kept_at = (music_report.production(self._mr_ptx),
                                    self._mr_ptx)
        else:
            self._mr_kept.pop(name, None)
        self._mr_show_kept()

    def _mr_show_kept(self):
        row = getattr(self, "_mr_kept_row", None)
        if row is None or not row.winfo_exists():
            return
        # Only once a file has been read is there anything to set it
        # against.
        kept = [n for n in ("title", "length", "date")
                if n in self._mr_kept and n in self._mr_fill]
        if not kept:
            row.pack_forget()
            return
        self._mr_kept_lbl.config(
            text="Kept as you typed {}: the {}. This file gives {}.".format(
                "it" if len(kept) == 1 else "them", ", ".join(kept),
                ", ".join(self._mr_fill[n] for n in kept)))
        row.pack(fill="x", padx=18, pady=(0, 12))

    def _mr_unkeep(self):
        """Put back what the file read gives for every field."""
        self._mr_kept.clear()
        for name, var in self._mr_typed_vars().items():
            if name in self._mr_fill:
                var.set(self._mr_fill[name])
        self._mr_show_kept()

    def _mr_loaded(self, path, rep):
        if not self._mr_list.winfo_exists():
            return
        # Typed for another production: none of it is this file's.  Typed
        # for another file of this one: its length is not this file's.
        where, was = getattr(self, "_mr_kept_at", (None, None))
        if where != music_report.production(path):
            self._mr_kept.clear()
        elif was != path:
            self._mr_kept.pop("length", None)
        self._mr_ptx, self._mr_report = path, rep
        self._prefs["music_report_dir"] = os.path.dirname(path)
        self._save_prefs()
        try:
            import time
            saved = time.strftime("%b %d %H:%M",
                                  time.localtime(os.path.getmtime(path)))
        except OSError:
            saved = "?"
        self._mr_session_lbl.config(
            text="{}  (saved {})".format(os.path.basename(path), saved))
        self._mr_show_sequences(rep)
        # A field as the last file left it takes this file's; a field
        # that was typed over stays.
        self._mr_fill = {"title": rep.title,
                         "length": music_report.fmt_length(rep.length),
                         "date": rep.date}
        for name, var in self._mr_typed_vars().items():
            if self._mr_kept.get(name) == self._mr_fill[name]:
                del self._mr_kept[name]
            if name not in self._mr_kept:
                var.set(self._mr_fill[name])
        self._mr_show_kept()
        where = "sequence" if rep.kind == "Premiere" else "session"
        if rep.kind == "Premiere":
            note = ("The length is the sequence's, from its first clip to "
                    "its last.")
        elif rep.length_from:
            note = "Length from the mix {}.".format(rep.length_from)
        else:
            note = ("No mix was found: the length is from the session's "
                    "first clip to its last. Correct it if the episode runs "
                    "differently.")
        self._mr_length_lbl.config(text=note)
        self._mr_show_rows()
        if rep.cues:
            self._mr_say(
                "{} APM track{} on the {}'s tracks. Check the title "
                "and date, then copy the rows and paste them into the "
                "sheet.".format(len(rep.cues),
                                "" if len(rep.cues) == 1 else "s", where),
                SUCCESS)
        else:
            self._mr_say("No clip on this {}'s tracks carries an APM "
                         "track number.".format(where), WARN)

    def _mr_show_sequences(self, rep):
        """A Premiere project with more than one sequence: say which was
        read and let another be chosen."""
        row = self._mr_seq_row
        for w in row.winfo_children():
            w.destroy()
        # An empty frame keeps the height of what it held: give it none.
        row.config(height=1)
        if len(rep.sequences) < 2:
            return
        tk.Label(row, text="SEQUENCE", font=("Courier New", 9, "bold"),
                 bg=BG, fg=SUB).pack(side="left", pady=(10, 0), padx=(0, 10))
        self._mr_seq = tk.StringVar(value=rep.sequence)
        pick = tk.OptionMenu(
            row, self._mr_seq, *rep.sequences,
            command=lambda name: self._mr_read(self._mr_ptx, sequence=name))
        pick.config(font=FB, bg=SURF2, fg=TEXT, activebackground=ACCENT,
                    activeforeground=TEXT, relief="flat", bd=0,
                    highlightthickness=1, highlightbackground=BORDER,
                    anchor="w")
        pick["menu"].config(font=FB, bg=SURF2, fg=TEXT,
                            activebackground=ACCENT, activeforeground=TEXT)
        pick.pack(side="left", pady=(10, 0))
        tk.Label(row, text="the one with the most sound is read first",
                 font=FB, bg=BG, fg=SUB).pack(side="left", pady=(10, 0),
                                              padx=(10, 0))

    def _mr_show_rows(self):
        rep = getattr(self, "_mr_report", None)
        box = getattr(self, "_mr_list", None)
        if rep is None or box is None or not box.winfo_exists():
            return
        box.config(state="normal")
        box.delete("1.0", "end")
        box.insert("end", "FIRST HEARD   PLAYS      TRACK I.D.\n", "sub")
        for c in rep.cues:
            box.insert("end", "{:>11}   {:>7}    {}\n".format(
                music_report.fmt_length(c.first),
                music_report.fmt_length(c.used), c.track_id))
        if rep.muted:
            box.insert("end", "\nMuted (not reported):\n",
                       "sub")
            for n in rep.muted:
                box.insert("end", "    {}\n".format(n), "sub")
        if rep.others:
            box.insert("end", "\nOn the same tracks, without an APM track "
                       "number (not reported):\n", "sub")
            for n in rep.others[:40]:
                box.insert("end", "    {}\n".format(n), "sub")
            if len(rep.others) > 40:
                box.insert("end", "    … and {} more\n".format(
                    len(rep.others) - 40), "sub")
        box.config(state="disabled")

    # ── What leaves the screen ─────────────────────────────────────────
    def _mr_rows(self):
        rep = getattr(self, "_mr_report", None)
        if rep is None or not rep.cues:
            self._mr_say("There are no rows yet: read a session or project first.", WARN)
            return None
        kind = self._mr_kind.get().strip()
        self._prefs["music_report_kind"] = kind
        self._save_prefs()
        return music_report.rows(
            rep, self._mr_title.get().strip(), kind,
            self._mr_length.get().strip(), self._mr_date.get().strip())

    def _mr_copy(self):
        rws = self._mr_rows()
        if not rws:
            return
        self.clipboard_clear()
        self.clipboard_append(music_report.as_tsv(rws))
        self._mr_say("✓ {} row{} copied. In the sheet, click the first "
                     "empty cell under Production Title and paste.".format(
                         len(rws), "" if len(rws) == 1 else "s"), SUCCESS)

    def _mr_save(self):
        rws = self._mr_rows()
        if not rws:
            return
        stem = os.path.splitext(os.path.basename(self._mr_ptx))[0]
        path = filedialog.asksaveasfilename(
            title="Save the music report",
            initialdir=os.path.dirname(self._mr_ptx) or None,
            initialfile="{} APM music report.csv".format(stem),
            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            music_report.write_csv(path, rws)
        except OSError as exc:
            self._mr_say("The file couldn't be written: {}".format(exc), ERR)
            return
        self._mr_say("✓ Saved {}.".format(os.path.normpath(path)),
                     SUCCESS)

    def _mr_open_sheet(self):
        url = self._mr_sheet.get().strip()
        if not url.lower().startswith(("https://", "http://")):
            self._mr_say("Paste the reporting sheet's link into the box "
                         "beside the button once; it is remembered.", WARN)
            return
        self._prefs["music_report_sheet"] = url
        self._save_prefs()
        webbrowser.open(url)
