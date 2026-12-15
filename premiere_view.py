"""The Premiere → AAF screen: a Premiere sequence as an AAF for Pro Tools.

The reading is premiere_reader.py, what goes across is premiere_aaf.py,
the file is engines.build_aaf_from_clips; this is the screen.
"""

import os
import threading

import tkinter as tk
from tkinter import filedialog

from config import *

import premiere_aaf
import premiere_reader


class PremiereAafMixin:

    def _premiere_aaf(self, prproj=None, from_episode=False,
                      from_converter=False):
        """The screen.  With no project given, the open episode's newest one
        is read; with no episode either, the user chooses."""
        self._clear()
        self._pa_from_ep = from_episode
        self._pa_from_converter = from_converter
        self._pa_project = None
        self._pa_plan = None
        self._pa_path = prproj or ""
        self._pa_building = None

        hdr = tk.Frame(self.body, bg=BG)
        hdr.pack(fill="x", pady=(16, 4))
        self._btn(hdr, "← Back", self._pa_back, small=True).pack(side="left")
        tk.Label(hdr, text="Premiere → AAF", font=FBT, bg=BG,
                 fg=TEXT).pack(side="left", padx=20)
        tk.Label(hdr, text="a Premiere sequence's audio, for Pro Tools",
                 font=FB, bg=BG, fg=SUB).pack(side="left")

        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        self._btn(row, "CHOOSE PROJECT…", self._pa_choose,
                  small=True).pack(side="left", padx=(0, 8))
        self._btn(row, "READ AGAIN", lambda: self._pa_read(self._pa_path),
                  small=True).pack(side="left", padx=(0, 12))
        self._pa_project_lbl = tk.Label(row, text="", font=FB, bg=BG, fg=SUB,
                                        anchor="w", justify="left")
        self._pa_project_lbl.pack(side="left", fill="x", expand=True)

        # The sequence: a project carries its template sequences too.
        srow = tk.Frame(self.body, bg=BG)
        srow.pack(fill="x", pady=(10, 0))
        tk.Label(srow, text="SEQUENCE", font=("Courier New", 9, "bold"),
                 bg=BG, fg=SUB).pack(side="left", padx=(0, 10))
        self._pa_seq = tk.StringVar()
        self._pa_seq_menu = tk.OptionMenu(srow, self._pa_seq, "")
        self._pa_seq_menu.config(font=FB, bg=SURF2, fg=TEXT, relief="flat",
                                 activebackground=SURF2, highlightthickness=0,
                                 activeforeground=TEXT)
        self._pa_seq_menu.pack(side="left")
        # A muted track is left out.  A sequence that keeps its recordings
        # muted under the mix needs them: this sends them.
        self._pa_with_muted = tk.BooleanVar(value=False)
        tk.Checkbutton(srow, text="Include muted tracks",
                       variable=self._pa_with_muted, font=FB, bg=BG, fg=TEXT,
                       selectcolor=SURF2, activebackground=BG,
                       activeforeground=TEXT,
                       command=lambda: self._pa_seq.get() and
                       self._pa_pick(self._pa_seq.get())).pack(
                           side="left", padx=(18, 0))

        foot = tk.Frame(self.body, bg=BG)
        foot.pack(side="bottom", fill="x", pady=(10, 14))
        self._pa_build_btn = self._btn(foot, "BUILD AAF…", self._pa_build,
                                       color=ACCENT)
        self._pa_build_btn.pack(side="left", padx=(0, 8))
        self._pa_status = tk.Label(self.body, text="", font=FB, bg=BG, fg=SUB,
                                   anchor="w", justify="left", wraplength=900)
        self._pa_status.pack(side="bottom", fill="x", pady=(8, 0))

        self._pa_list = tk.Text(self.body, font=("Courier New", 11), bg=SURF,
                                fg=TEXT, relief="flat", bd=0, padx=14, pady=10,
                                wrap="word", height=12,
                                highlightbackground=BORDER,
                                highlightthickness=1)
        self._pa_list.tag_configure("sub", foreground=SUB)
        self._pa_list.pack(fill="both", expand=True, pady=(12, 0))
        self._pa_list.config(state="disabled")

        if self._pa_path:
            self._pa_read(self._pa_path)
            return
        ep = getattr(self, "_ep", None) or {}
        root = ep.get("root")
        linked = (ep.get("links") or {}).get("prproj")
        if linked and root:
            import episode as EP
            linked = EP.absp(ep, linked)
        if linked and os.path.isfile(linked):
            self._pa_read(linked)
        elif root and os.path.isdir(root):
            self._pa_say("Looking for the episode's Premiere project…")
            self._pa_read(None, folder=root)
        else:
            self._pa_say("Choose the Premiere project.")

    def _pa_back(self):
        if self._pa_from_ep and getattr(self, "_ep", None):
            self._ep_view()
        elif self._pa_from_converter:
            self._session_converter()
        else:
            self._home()

    def _pa_say(self, text, colour=None):
        lbl = getattr(self, "_pa_status", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.config(text=text, fg=colour or SUB)

    def _pa_choose(self):
        start = os.path.dirname(self._pa_path) if self._pa_path else (
            (getattr(self, "_ep", None) or {}).get("root") or None)
        path = filedialog.askopenfilename(
            title="The Premiere project",
            initialdir=start if start and os.path.isdir(start) else None,
            filetypes=[("Premiere project", "*.prproj")])
        if path:
            self._pa_read(os.path.normpath(path))

    # ── Reading ────────────────────────────────────────────────────────
    def _pa_read(self, path, folder=None):
        """Read the project off the UI thread, then show it."""
        if not path and not folder:
            self._pa_say("Choose the Premiere project.")
            return
        if path:
            self._pa_say("Reading the Premiere project…")
        ticket = self._pa_ticket = object()

        def _show(fn):
            self._ui(lambda: self._pa_ticket is ticket and fn())

        def _worker():
            p = path
            try:
                if not p:
                    p = premiere_reader.find_project(folder)
                    if not p:
                        _show(lambda: self._pa_say(
                            "No Premiere project was found in the episode's "
                            "folder. Choose it.", WARN))
                        return
                project = premiere_reader.read_project(p)
            except premiere_reader.PrprojError as exc:
                msg = str(exc)
                _show(lambda: self._pa_say(msg, ERR))
                return
            except Exception as exc:
                msg = "That project couldn't be read: {}".format(exc)
                _show(lambda: self._pa_say(msg, ERR))
                return
            _show(lambda: self._pa_loaded(p, project))

        threading.Thread(target=_worker, daemon=True).start()

    def _pa_loaded(self, path, project):
        self._pa_path, self._pa_project = path, project
        self._pa_project_lbl.config(text=path)
        ep = getattr(self, "_ep", None)
        if ep:
            # The episode remembers its project, as it does its session.
            import episode as EP
            if EP.inside(ep, path):
                r = EP.rel(ep, path)
                if ep.setdefault("links", {}).get("prproj") != r:
                    ep["links"]["prproj"] = r
                    EP.save(ep)
        live = [s for s in project.sequences if s.audio_clips()]
        menu = self._pa_seq_menu["menu"]
        menu.delete(0, "end")
        for s in live:
            menu.add_command(label=s.name,
                             command=lambda n=s.name: self._pa_pick(n))
        main = project.main()
        if main is None:
            self._pa_seq.set("")
            self._pa_plan = None
            self._pa_show(["No sequence in this project has audio clips."])
            self._pa_say("Nothing to send.", WARN)
            return
        self._pa_pick(main.name)

    def _pa_pick(self, name):
        """Work out what *name* sends: probing its files' channels can take
        a moment on a cold drive, so off the UI thread."""
        self._pa_seq.set(name)
        seq = self._pa_project.sequence(name)
        ep = getattr(self, "_ep", None)
        with_muted = bool(self._pa_with_muted.get())
        self._pa_plan = None
        self._pa_say("Reading the sequence's files…")
        ticket = self._pa_ticket = object()

        def _worker():
            try:
                plan = premiere_aaf.plan_sequence(seq, ep,
                                                  include_muted_tracks=with_muted)
            except Exception as exc:
                msg = "That sequence couldn't be worked out: {}".format(exc)
                self._ui(lambda: self._pa_ticket is ticket and
                         self._pa_say(msg, ERR))
                return
            self._ui(lambda: self._pa_ticket is ticket and
                     self._pa_planned(plan))

        threading.Thread(target=_worker, daemon=True).start()

    def _pa_planned(self, plan):
        self._pa_plan = plan
        self._pa_show(plan.summary(), None if getattr(self, "_ep", None) else
                      "No episode is open, so every clip goes across as it "
                      "is: open the episode first to have camera sound "
                      "replaced by its recording.")
        if plan.clips:
            self._pa_say("Ready to build.")
        elif plan.muted_only:
            self._pa_say("Nothing to send: everything that would go across "
                         "is on muted tracks. Tick Include muted tracks to "
                         "send them.", WARN)
        else:
            self._pa_say("Nothing to send.", WARN)

    def _pa_show(self, lines, sub=None):
        t = self._pa_list
        if not t.winfo_exists():
            return
        t.config(state="normal")
        t.delete("1.0", "end")
        t.insert("end", lines[0] + "\n")
        for line in lines[1:]:
            t.insert("end", "\n" + line, "sub")
        if sub:
            t.insert("end", "\n\n" + sub, "sub")
        t.config(state="disabled")

    # ── Building ───────────────────────────────────────────────────────
    def _pa_build(self):
        import engines
        plan = self._pa_plan
        if self._pa_building is not None:
            return
        if plan is None or not plan.clips:
            self._pa_say("Nothing to send yet.", WARN)
            return
        here = os.path.dirname(self._pa_path)
        want = engines.fresh_aaf_path(os.path.join(
            here, "{} from Premiere.aaf".format(plan.name)))
        out = filedialog.asksaveasfilename(
            title="Save the AAF", initialdir=os.path.dirname(want),
            initialfile=os.path.basename(want), defaultextension=".aaf",
            filetypes=[("AAF", "*.aaf")])
        if not out:
            return
        # Pro Tools remembers an AAF by where it is: never write over one.
        out = engines.fresh_aaf_path(os.path.normpath(out))
        cancel = self._pa_building = threading.Event()
        self._pa_say("Building…")

        def _prog(msg):
            first = str(msg).splitlines()[0]
            self._ui(lambda: self._pa_building is cancel and
                     self._pa_say(first))

        def _done(text, colour):
            if self._pa_building is cancel:
                self._pa_building = None
                self._pa_say(text, colour)

        def _worker():
            try:
                engines.build_aaf_from_clips(
                    plan.slots, plan.track_order, plan.name,
                    plan.sample_rate, out, progress_cb=_prog,
                    cancel_event=cancel)
            except Exception as exc:
                msg = "The AAF wasn't built: {}".format(exc)
                self._ui(lambda: _done(msg, ERR))
                return
            msg = "Built {} ({} clips). Import it into Pro Tools.".format(
                out, plan.clips)
            self._ui(lambda: (_done(msg, SUCCESS),
                              self._pt_check_remember(out)))

        threading.Thread(target=_worker, daemon=True).start()
