# -*- coding: utf-8 -*-
"""Episode screens: choose the project folder once, review what discovery
found, and launch each workflow already linked.

Mixed into main.App beside the AAF and Pull Quotes mixins; relies on the
App helpers (_btn, _section, _scroll_frame, _clear, _ui, _mark_saved) and
on episode.py for everything that is not a widget.
"""
import copy
import json
import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from config import *
from config import _SANS
from gui_components import _FlatDropdown, _token_color
import episode as EP
import gdocs
import script_normalize


class EpisodeWorkflowMixin:

    # ── Entry points ─────────────────────────────────────────────────────

    def _ep_enter(self):
        """Home card: continue the open episode, else choose a folder."""
        self._ep_amend_stage()
        if getattr(self, "_ep", None):
            self.workflow = "episode"
            self._ep_view()
        else:
            self._ep_start()

    def _ep_start(self):
        root = filedialog.askdirectory(title="Choose the episode's project folder")
        if not root:
            if not getattr(self, "_ep", None):
                self.workflow = None
            return
        existing = EP.find_episode_file(root)
        if existing:
            self._ep_open_file(existing)
            return
        self._ep = EP.new_episode(root)
        self.workflow = "episode"
        # A new project says where its recordings and footage are first.
        self._ep_folders()

    def _ep_open_project(self):
        """Open a project's own file, wherever it is."""
        last = self._prefs.get("last_project", "")
        path = filedialog.askopenfilename(
            title="Open project",
            initialdir=os.path.dirname(last) if last and os.path.isfile(last)
            else None,
            filetypes=[("PostBridge project", "*" + EP.EPISODE_EXT),
                       ("All files", "*.*")])
        if path:
            self._ep_open_file(os.path.normpath(path))

    # ── The audio and video folders ──────────────────────────────────────

    def _ep_folders(self):
        """Ask where the project's recordings and camera footage are.  A
        new project comes here before its folder is looked through; an
        open one from FOLDERS…, and is looked through again after."""
        ep = self._ep
        self._clear()
        self._section("PROJECT — {}".format(ep["title"]))
        tk.Label(self.body, text=ep["root"], font=FB, bg=BG, fg=SUB).pack(anchor="w")
        tk.Label(self.body, font=FB, bg=BG, fg=TEXT, justify="left", anchor="w",
                 wraplength=1000,
                 text="Where are this project's interview recordings and its "
                      "camera footage? Only those folders are looked through "
                      "for each, so music, bounces and exports elsewhere stay "
                      "out of the way. Leave one as the whole project folder "
                      "to look everywhere.").pack(anchor="w", pady=(14, 6))
        had = ep.get("folders")
        now = dict(had) if had else EP.guess_folders(ep["root"])
        self._ep_folder_vars = {}

        def _show(kind):
            r = self._ep_folder_vars[kind].get()
            labels[kind].config(text=r or "the whole project folder",
                                fg=TEXT if r else SUB)

        def _choose(kind):
            cur = self._ep_folder_vars[kind].get()
            start = os.path.join(ep["root"], cur) if cur else ep["root"]
            path = filedialog.askdirectory(
                title="The project's {} folder".format(kind), initialdir=start)
            if not path:
                return
            if not EP.inside(ep, path):
                messagebox.showwarning(
                    "Outside the project",
                    "Choose a folder inside the project folder:\n" + ep["root"])
                return
            r = EP.rel(ep, path).replace("\\", "/").strip("/")
            self._ep_folder_vars[kind].set("" if r == "." else r)
            _show(kind)

        def _whole(kind):
            self._ep_folder_vars[kind].set("")
            _show(kind)

        labels = {}
        for kind, title, note in (
                ("audio", "AUDIO FOLDER", "interview recordings"),
                ("video", "VIDEO FOLDER", "camera footage")):
            self._ep_folder_vars[kind] = tk.StringVar(value=now.get(kind) or "")
            card = tk.Frame(self.body, bg=SURF, highlightbackground=BORDER,
                            highlightthickness=1)
            card.pack(fill="x", pady=(10, 0))
            row = tk.Frame(card, bg=SURF)
            row.pack(fill="x", padx=20, pady=14)
            tk.Label(row, text=title, font=FBT, bg=SURF, fg=TEXT, width=14,
                     anchor="w").pack(side="left")
            self._btn(row, "CHOOSE…", lambda k=kind: _choose(k),
                      small=True).pack(side="right")
            self._btn(row, "WHOLE PROJECT", lambda k=kind: _whole(k),
                      small=True).pack(side="right", padx=(0, 6))
            labels[kind] = tk.Label(row, text="", font=FB, bg=SURF, fg=TEXT,
                                    anchor="w")
            labels[kind].pack(side="left", padx=(8, 0))
            tk.Label(row, text="·  " + note, font=FB, bg=SURF,
                     fg=SUB).pack(side="left", padx=(10, 0))
            _show(kind)
        if not had and any(now.values()):
            tk.Label(self.body, font=FB, bg=BG, fg=SUB, anchor="w",
                     text="Guessed from the folders' names: change either "
                          "if it is wrong.").pack(anchor="w", pady=(8, 0))

        nav = tk.Frame(self.body, bg=BG)
        nav.pack(fill="x", pady=(18, 0))
        self._btn(nav, "← BACK", self._ep_view if ep.get("media") or had
                  else self._ep_folders_cancel).pack(side="left")
        self._btn(nav, "LOOK THROUGH THE FOLDERS →", self._ep_folders_done,
                  color=ACCENT).pack(side="right")

    def _ep_folders_cancel(self):
        """Back out of a project that was never looked through."""
        self._ep = None
        self._home()

    def _ep_folders_done(self):
        ep = self._ep
        ep["folders"] = {k: v.get() for k, v in self._ep_folder_vars.items()}
        self._ep_scan()

    def _ep_open_file(self, path):
        try:
            self._ep = EP.load(path)
        except Exception as e:
            messagebox.showerror("Open episode failed", str(e))
            return
        # An older episode's stage files were just read in: the episode is
        # the one file from here on.  They stay on disk, untouched.
        if self._ep.get("_absorbed"):
            try:
                EP.save(self._ep)
            except Exception as e:
                messagebox.showerror("Save episode failed", str(e))
        self.workflow = "episode"
        self._prefs["last_project"] = path
        self._save_prefs()
        self._ep_links_note = None
        self._ep_view()
        self._mark_saved()
        self._ep_repoint_aafs()

    def _ep_repoint_aafs(self):
        """An AAF names its audio by full path, so an episode folder renamed
        or moved since an export leaves that AAF finding nothing in Pro
        Tools.  Opening the episode puts the links right, off the UI thread:
        the audio is still beside each AAF."""
        root = (getattr(self, "_ep", None) or {}).get("root")
        if not (root and os.path.isdir(root)):
            return

        def _work():
            try:
                import engines
                fixed = engines.repoint_aafs_under(root)
            except Exception as e:
                print("AAF links: check failed: {}".format(e))
                return
            for aaf, n in fixed:
                print("AAF links: {} — {} link{} now point{} at this "
                      "folder.".format(os.path.basename(aaf), n,
                                       "" if n == 1 else "s",
                                       "s" if n == 1 else ""))
            if fixed:
                self._ui(lambda: self._ep_links_repaired(root, fixed))

        threading.Thread(target=_work, daemon=True).start()

    def _ep_links_repaired(self, root, fixed):
        """Say on the episode page which exports were put right.  It stays
        there, and comes back with the page, until another episode opens."""
        if (getattr(self, "_ep", None) or {}).get("root") != root:
            return                        # another episode is open by now
        names = [os.path.basename(a) for a, _n in fixed]
        if len(fixed) == 1:
            n = fixed[0][1]
            what = "{} audio link{} in “{}”".format(
                n, "" if n == 1 else "s", names[0])
            it = "It"
        else:
            what = "the audio links in {} exported AAFs ({})".format(
                len(fixed), ", ".join(names))
            it = "They"
        self._ep_links_note = (
            "Repaired {}: this folder was renamed or moved since the export. "
            "{} will find the audio in Pro Tools now.".format(what, it))
        self._ep_links_show()

    def _ep_links_show(self):
        lbl = getattr(self, "_ep_links_lbl", None)
        try:
            if lbl is None or not lbl.winfo_exists():
                return
            note = getattr(self, "_ep_links_note", None)
            if note:
                lbl.config(text=note)
                lbl.pack(anchor="w", pady=(0, 8), after=self._ep_summary)
            else:
                lbl.pack_forget()
        except tk.TclError:
            pass

    def _ep_save(self, prompt=False):
        ep = getattr(self, "_ep", None)
        if not ep:
            return False
        self._ep_save_flush()
        path = ep.get("file_path")
        if not path and not prompt:
            # The episode file lives at the project root; no dialog needed.
            path = EP.episode_file_for(ep["root"], ep["title"])
        if prompt:
            path = filedialog.asksaveasfilename(
                title="Save episode", initialdir=ep["root"],
                initialfile=os.path.basename(EP.episode_file_for(ep["root"], ep["title"])),
                defaultextension=EP.EPISODE_EXT,
                filetypes=[("PostBridge episode", "*" + EP.EPISODE_EXT), ("All", "*.*")])
            if not path:
                return False
        try:
            EP.save(ep, path)
        except Exception as e:
            messagebox.showerror("Save episode failed", str(e))
            return False
        # Saved under a new name: Pull Quotes follows the episode there.
        proj = getattr(self, "_pq_project", None)
        if prompt and proj and proj.get("episode_file"):
            proj["episode_file"] = ep["file_path"]
        # The baseline belongs to the active workflow: saving the episode
        # from under a stage (closing from it) must not mark that stage's
        # own unsaved work clean.
        if self.workflow == "episode":
            self._mark_saved()
        return True

    @staticmethod
    def _ep_comparable(data):
        """What decides whether an episode is saved: everything save()
        writes but its root, which load() takes from where the file now is
        (a moved folder is not an unsaved change), and its stages, which only
        change by being written (_ep_store_stage)."""
        return {k: v for k, v in data.items()
                if k not in ("root", "file_path", "stages")}

    def _ep_saved_form(self):
        """The open episode as it would be saved, for _state_signature."""
        return self._ep_comparable(EP.disk_form(self._ep))

    def _ep_file_signature(self):
        """_state_signature of the open episode's file as it is on disk, or
        None when it has none yet."""
        ep = getattr(self, "_ep", None)
        path = ep.get("file_path") if ep else None
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        return self._signature_of(self._ep_comparable(data))

    def _ep_unsaved(self):
        """True when the open episode differs from its file -- or has never
        been saved -- whatever screen is showing."""
        if not getattr(self, "_ep", None):
            return False
        return self._signature_of(self._ep_saved_form()) != self._ep_file_signature()

    # ── Stages save into the episode ─────────────────────────────────────

    def _ep_holds(self, ep, key, path):
        """*path* is the episode's script or AAF: linked, or in its folder.
        One from anywhere else is unrelated work, with a file of its own."""
        return bool(path) and (self._ep_owns(ep, key, path) or EP.inside(ep, path))

    def _ep_stage_showing(self):
        """The stage of the open episode on screen (EP.STAGE_*), or None when
        the screen is the episode's own, or work that isn't this episode's."""
        ep = getattr(self, "_ep", None)
        if not ep:
            return None
        wf = getattr(self, "workflow", None)
        if wf == "pull_quotes":
            f = (getattr(self, "_pq_project", None) or {}).get("episode_file")
            mine = ep.get("file_path")
            if f and mine and os.path.normcase(f) == os.path.normcase(mine):
                return EP.STAGE_PQ
            return None
        if wf == "aaf_xml":
            aaf = getattr(self, "_aaf_path", None)
            return EP.STAGE_AAF if self._ep_holds(ep, "aaf", aaf) else None
        if wf in ("script_session", "script_aaf", "script_xml"):
            script = getattr(self, "_script_path", None)
            return EP.STAGE_S2S if self._ep_holds(ep, "script", script) else None
        return None

    def _ep_find_for_stage(self):
        """No episode open, and a first save of a script or AAF about to ask
        where to put it: when the project it sits in has an episode, that is
        where it goes."""
        if getattr(self, "_ep", None):
            return
        wf = getattr(self, "workflow", None)
        if wf == "aaf_xml":
            path = None if getattr(self, "_aaf_saved_path", None) \
                else getattr(self, "_aaf_path", None)
        elif wf in ("script_session", "script_aaf", "script_xml"):
            path = None if getattr(self, "_current_session_file", None) \
                else getattr(self, "_script_path", None)
        else:
            path = None
        found = EP.find_episode_above(path) if path else None
        if found:
            try:
                self._ep = EP.load(found)
            except Exception:
                self._ep = None

    def _ep_store_stage(self, quiet=False):
        """Amend the episode file with the stage on screen -- the one place a
        stage launched from an episode saves to.  True when it was written."""
        stage = self._ep_stage_showing()
        if stage is None:
            return False
        ep = self._ep
        try:
            if stage == EP.STAGE_PQ:
                return bool(self._pq_save_episode_project(prompt_path=False))
            if stage == EP.STAGE_AAF:
                data = self._aaf_build_setup_data()
                ep.setdefault("links", {}).update(
                    aaf=EP.rel(ep, self._aaf_path), converter="aaf")
                self._ep_absorb_aaf(data)
            else:
                data = self._build_full_session_data()
                ep.setdefault("links", {})["script"] = EP.rel(ep, self._script_path)
                self._ep_absorb_s2s()
            EP.set_stage(ep, stage, data)
            EP.save(ep)
        except Exception as e:
            if not quiet:
                messagebox.showerror("Save episode failed", str(e))
            return False
        self._mark_saved()
        return True

    def _ep_amend_stage(self):
        """Stepping on from a stage (back to the episode, to Home, a reconcile
        landing): its work goes into the episode without being asked for."""
        try:
            if self._ep_stage_showing() and self._is_dirty():
                self._ep_store_stage(quiet=True)
        except Exception:
            pass

    def _ep_embed_session(self, session, payload):
        """Pull Quotes saved an interview session: it goes into the episode,
        and the file follows shortly -- sessions save on every edit, and a
        transcript pass saves from its worker thread."""
        if threading.current_thread() is not threading.main_thread():
            self._ui(lambda: self._ep_embed_session(session, payload))
            return
        proj = getattr(self, "_pq_project", None) or {}
        ep = self._ep_bound(session.get("_ep_file") or proj.get("episode_file"))
        if not ep:
            return
        EP.pq_sessions(ep)[payload["id"]] = payload
        session.pop("_file_path", None)   # an added file now lives in here
        try:
            self._ep_register_session(session)
        except Exception:
            pass
        self._ep_save_pending = ep
        pending = getattr(self, "_ep_save_after", None)
        if pending is not None:
            self.after_cancel(pending)
        self._ep_save_after = self.after(800, self._ep_save_flush)

    def _ep_save_flush(self):
        """Write a pending session save now.  Safe when nothing is pending."""
        pending = getattr(self, "_ep_save_after", None)
        if pending is not None:
            try:
                self.after_cancel(pending)
            except Exception:
                pass
            self._ep_save_after = None
        ep = getattr(self, "_ep_save_pending", None)
        self._ep_save_pending = None
        if ep:
            try:
                EP.save(ep)
            except Exception as e:
                messagebox.showerror("Save episode failed", str(e))

    # ── Discovery ────────────────────────────────────────────────────────

    def _ep_scan(self):
        ep = self._ep
        self._clear()
        self._section("EPISODE — {}".format(ep["title"]))
        tk.Label(self.body, text=ep["root"], font=FB, bg=BG, fg=SUB).pack(anchor="w")
        tk.Frame(self.body, bg=BG, height=20).pack()
        status = tk.Label(self.body, text="Looking through the folder…",
                          font=FBT, bg=BG, fg=TEXT)
        status.pack(anchor="w")
        detail = tk.Label(self.body, text="", font=FB, bg=BG, fg=SUB)
        detail.pack(anchor="w", pady=(4, 0))

        def _progress(done, total, name):
            self._ui(lambda: detail.config(
                text="Measuring {} of {}: {}".format(done, total, name)))

        def _back():
            # Only if this screen is still up, or the project's own page
            # (Home goes there): the user may have moved on while it
            # looked, and this would wipe wherever they are now.
            def _up(w):
                try:
                    return w is not None and bool(w.winfo_exists())
                except tk.TclError:
                    return False
            if self._ep is ep and (_up(status) or _up(
                    getattr(self, "_ep_review_mark", None))):
                self._ep_view()

        def _run():
            try:
                res = EP.scan(ep["root"], progress=_progress,
                              excluded=ep.get("excluded"),
                              included=ep.get("included"),
                              folders=ep.get("folders"))
            except Exception as e:
                msg = str(e)    # `e` is unbound by the time the lambda runs
                self._ui(lambda: messagebox.showerror("Scan failed", msg))
                self._ui(_back)
                return
            def _done():
                EP.apply_scan(ep, res)
                _back()
            self._ui(_done)

        threading.Thread(target=_run, daemon=True).start()

    # ── Review / dashboard ───────────────────────────────────────────────

    def _ep_view(self):
        ep = self._ep
        self._clear()
        # This screen is the episode workflow: the header SAVE and Ctrl+S
        # (both _quick_save) save the episode from here.  It used to rebind
        # Ctrl+S to the episode for good, so every stage opened afterwards
        # saved the episode on Ctrl+S instead of its own file.
        self.workflow = "episode"
        # Unsaved means different from the file.  The stages write into the
        # episode as they save, so the file -- not the last Save pressed
        # here -- is what an edit is measured against.
        self._saved_signature = self._ep_file_signature()

        # Header: title, root, actions
        hdr = tk.Frame(self.body, bg=BG)
        hdr.pack(fill="x", pady=(20, 6))
        self._ep_review_mark = hdr          # the review is up while this is
        tk.Frame(hdr, bg=ACCENT, width=3, height=20).pack(side="left", padx=(0, 10))
        tk.Label(hdr, text="EPISODE", font=FL, bg=BG, fg=TEXT).pack(side="left")
        self._ep_title_var = tk.StringVar(value=ep["title"])
        ent = tk.Entry(hdr, textvariable=self._ep_title_var, font=FBT, bg=SURF2,
                       fg=TEXT, insertbackground=TEXT, relief="flat", width=40)
        ent.pack(side="left", padx=(12, 0))
        self._ep_title_var.trace_add(
            "write", lambda *_: ep.__setitem__("title", self._ep_title_var.get().strip() or ep["title"]))
        save_btn = [None]
        save_btn[0] = self._btn(hdr, "SAVE EPISODE",
                                lambda: self._quick_save(save_btn),
                                small=True, color=ACCENT)
        save_btn[0].pack(side="right")
        self._btn(hdr, "↻ RESCAN FOLDER", self._ep_scan, small=True
                  ).pack(side="right", padx=(0, 6))
        self._btn(hdr, "FOLDERS…", self._ep_folders, small=True
                  ).pack(side="right", padx=(0, 6))
        where = tk.Frame(self.body, bg=BG)
        where.pack(fill="x")
        tk.Label(where, text=ep["root"], font=FB, bg=BG, fg=SUB).pack(side="left")
        # Home is this page, so the way to another project is here.
        self._btn(where, "OPEN PROJECT\u2026", self._ep_open_project,
                  small=True).pack(side="right")
        self._btn(where, "LOAD PROJECT FOLDER\u2026", self._ep_start,
                  small=True).pack(side="right", padx=(0, 6))
        tk.Label(where, text="Another project:", font=FB, bg=BG,
                 fg=SUB).pack(side="right", padx=(0, 10))
        self._ep_summary = tk.Label(self.body, text=self._ep_summary_text(),
                                    font=FB, bg=BG, fg=SUB)
        self._ep_summary.pack(anchor="w", pady=(2, 8))
        # Exported AAFs whose links were just repaired (_ep_repoint_aafs).
        self._ep_links_lbl = tk.Label(self.body, text="", font=FB, bg=BG,
                                      fg=INFO, justify="left", anchor="w",
                                      wraplength=900)
        self._ep_links_show()

        sf = self._scroll_frame(self.body)
        self._ep_canvas = self._last_scroll_canvas     # for _ep_redraw
        self._ep_page = sf
        sf._ep_of = ep
        self._ep_fill(sf)

    def _ep_summary_text(self):
        sm = EP.summary(self._ep)
        return ("{} recording{}  ·  {} camera file{}  "
                "·  {} file{} put aside".format(
                    sm["audio"], "" if sm["audio"] == 1 else "s",
                    sm["video"], "" if sm["video"] == 1 else "s",
                    sm["aside"], "" if sm["aside"] == 1 else "s"))

    # -- drawing only what changed ------------------------------------------
    # Every label, button and row frame is a window of its own, and opening
    # one is what a screen's draw time is made of.  So an edit does not draw
    # the page again: each piece of it -- a card, a heading, a file's row --
    # says what it shows, and one that would show the same again is kept.
    # Assigning a file draws its row and the two headings it moved between.

    def _ep_sync(self, parent, blocks):
        """Bring *parent*'s packed pieces in line with *blocks*, in order:
        [(key, shows, build)].  A piece already there under its key that
        shows the same is kept; any other is made by build(parent), which
        packs it and returns it.  Returns {key: widget}."""
        have = parent.__dict__.setdefault("_ep_blocks", {})
        stale = self.__dict__.setdefault("_ep_stale", set())
        now = {}
        for key, shows, build in blocks:
            while key in now:                 # the same thing listed twice
                key = (key, "again")
            old = have.get(key)
            if old is not None and old[0] == shows and key not in stale \
                    and old[1].winfo_exists():
                now[key] = old
                continue
            if old is not None:
                old[1].destroy()
            now[key] = (shows, build(parent))
        for key in [k for k in have if k not in now]:
            have[key][1].destroy()
        order = [w for _shows, w in now.values()]
        if parent.pack_slaves() != order:
            for i, w in enumerate(order):
                if i:
                    w.pack_configure(after=order[i - 1])
                else:
                    first = parent.pack_slaves()[0]
                    if first is not w:
                        w.pack_configure(before=first)
        parent._ep_blocks = now
        return {k: w for k, (_shows, w) in now.items()}

    def _ep_fill(self, sf):
        """The page's cards, each brought up to date."""
        ep = self._ep
        aside = [(r, rec) for r, rec in ep["media"].items()
                 if rec["status"] not in ("source", "mix")]
        blocks = [
            ("stages", self._ep_stages_shows(), self._ep_render_stages),
            ("pool", None, lambda p: self._ep_card(
                p, "MEDIA POOL",
                "every recording and camera, and the token it is assigned to")),
        ]
        if aside:
            blocks.append(("aside", None, lambda p: self._ep_card(p, "PUT ASIDE", " ")))
        cards = self._ep_sync(sf, blocks)
        self._ep_render_pool(cards["pool"]._ep_body)
        if aside:
            cards["aside"]._ep_note.config(
                text="  {} files, with the reason; nothing here is deleted".format(len(aside)))
            self._ep_render_aside(cards["aside"]._ep_body, aside)
        self._ep_stale.clear()

    # -- cards ------------------------------------------------------------

    def _ep_card(self, parent, title, note=None):
        """A titled card, packed.  Its contents go in card._ep_body."""
        card = tk.Frame(parent, bg=SURF, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x", pady=(0, 8), padx=2)
        h = tk.Frame(card, bg=SURF)
        h.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(h, text=title, font=FL, bg=SURF, fg=ACCENT).pack(side="left")
        if note:
            card._ep_note = tk.Label(h, text="  " + note, font=FB, bg=SURF, fg=SUB)
            card._ep_note.pack(side="left")
        body = tk.Frame(card, bg=SURF)
        body.pack(fill="x", padx=12, pady=(0, 10))
        card._ep_body = body
        return card

    def _ep_stages_shows(self):
        """What the STAGES card says: it is drawn again when this changes."""
        ep = self._ep
        links = ep.get("links", {})
        gd = links.get("gdoc") or {}
        return (len(EP.pq_session_list(ep)), links.get("script"), links.get("aaf"),
                links.get("prproj"), links.get("converter"),
                gd.get("id"), gd.get("name"), gd.get("tab_name"),
                self._ep_script_state()
                if links.get("script") or gd.get("id") else None)

    def _ep_render_stages(self, parent):
        ep = self._ep
        card = self._ep_card(parent, "STAGES",
                             "each one opens with the pool below already assigned")
        body = card._ep_body
        links = ep.get("links", {})
        n_sessions = len(EP.pq_session_list(ep))
        rows = [
            ("PULL QUOTES", "{} interview session{}".format(
                n_sessions, "" if n_sessions == 1 else "s"),
             self._ep_launch_pq),
            ("SCRIPT → SESSION",
             os.path.basename(links.get("script") or "")
             or "choose the script when you open it",
             self._ep_launch_s2s),
            ("FORMAT SCRIPT",
             "build [PART], [VO] and [TOKEN in-out] blocks to copy into "
             "the script",
             self._script_formatter),
            ("SESSION CONVERTER",
             self._ep_converter_note(self._ep_converter_way()),
             self._ep_launch_converter),
            ("APM REPORT",
             "the APM tracks on the session or project saved last, as rows "
             "for APM's sheet",
             self._ep_launch_music),
        ]
        for label, note, cmd in rows:
            r = tk.Frame(body, bg=SURF)
            r.pack(fill="x", pady=2)
            b = self._btn(r, label, cmd, small=True, width=18)
            b.pack(side="left")
            tk.Label(r, text=note, font=FB, bg=SURF, fg=SUB).pack(side="left", padx=(12, 0))
            if cmd == self._ep_launch_converter:
                self._ep_aaf_btn = b      # says "opening" while it is read
                way = self._ep_converter_way()
                if way:
                    self._btn(r, "CHOOSE ANOTHER\u2026", self._ep_choose_converter,
                              small=True).pack(side="left", padx=(12, 0))
                    # The episode has been the other way too: that file is
                    # a click away, as it was left.
                    back, go = (("prproj", self._ep_launch_premiere) if way == "aaf"
                                else ("aaf", self._ep_launch_aaf))
                    if links.get(back):
                        tk.Label(r, text=self._ep_converter_note(back), font=FB,
                                 bg=SURF, fg=SUB).pack(side="left", padx=(28, 0))
                        self._btn(r, "OPEN", go, small=True
                                  ).pack(side="left", padx=(12, 0))
            if cmd == self._ep_launch_s2s:
                # The script can live in Google Docs: link it once, then
                # every launch fetches the latest text and checks it.
                gd = links.get("gdoc") or {}
                if gd.get("id"):
                    tk.Label(r, text="\u00b7  Google Doc: {}{}".format(
                                 gd.get("name", ""),
                                 "  \u203a  " + gd["tab_name"] if gd.get("tab_name") else ""),
                             font=FB, bg=SURF, fg=SUCCESS).pack(side="left", padx=(12, 0))
                    if gd.get("tab_name"):
                        self._btn(r, "CHANGE TAB\u2026", self._ep_gdoc_change_tab, small=True
                                  ).pack(side="right", padx=(6, 0))
                    self._btn(r, "CHANGE DOC\u2026", self._ep_gdoc_link, small=True
                              ).pack(side="left", padx=(6, 0))
                else:
                    self._btn(r, "LINK GOOGLE DOC\u2026", self._ep_gdoc_link, small=True
                              ).pack(side="left", padx=(12, 0))
                if not links.get("script"):
                    self._btn(r, "CHOOSE SCRIPT\u2026", self._ep_choose_script, small=True
                              ).pack(side="left", padx=(6, 0))
                if links.get("script") or gd.get("id"):
                    # Script Check, in a few words, without opening anything:
                    # a script with a blocking issue is worth reading first.
                    # VIEW SCRIPT is where it is read, fetched again from
                    # its Doc, checked and fixed.
                    state = self._ep_script_state()
                    if state:
                        tk.Label(r, text="\u00b7  " + state[0], font=FB, bg=SURF,
                                 fg=state[1]).pack(side="left", padx=(12, 0))
                    self._btn(r, "VIEW SCRIPT", self._ep_view_script, small=True
                              ).pack(side="left", padx=(12, 0))
        return card

    def _ep_script_names(self):
        """(tokens, part names) of the linked script, in script order;
        ([], []) with no script to read.  Read again only when it changes."""
        ep = self._ep
        path = EP.absp(ep, ep.get("links", {}).get("script"))
        try:
            key = (path, os.path.getmtime(path)) if path else None
        except OSError:
            key = None
        if key is None:
            return [], []
        cache = getattr(self, "_ep_script_cache", None)
        if cache and cache[0] == key:
            return cache[1]
        tokens, part_names = [], []
        try:
            from parsers import parse_script, is_plain_script
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            toks, parts, pulls, vo_blocks, _t, _w = parse_script(text)
            tokens = list(dict.fromkeys(toks or []))
            part_names = list(dict.fromkeys(p["name"] for p in parts))
            if not pulls and not vo_blocks and is_plain_script(text):
                import monolog
                part_names = [monolog.NARRATION["name"]]
        except Exception:
            pass
        self._ep_script_cache = (key, (tokens, part_names))
        return tokens, part_names

    def _ep_script_state(self):
        """(text, colour) of Script Check's verdict on the linked script, or
        None with no script to read.  Worked out again only when it changes."""
        ep = self._ep
        path = EP.absp(ep, ep.get("links", {}).get("script"))
        try:
            key = (path, os.path.getmtime(path)) if path else None
        except OSError:
            key = None
        if key is None:
            return None
        cache = getattr(self, "_ep_state_cache", None)
        if cache and cache[0] == key:
            return cache[1]
        try:
            import script_check, script_view
            with open(path, encoding="utf-8", errors="replace") as f:
                state = script_view.headline(
                    script_check.run_checks(f.read(), script_path=path))
            state = ("script: " + state[0], state[1])
        except Exception:
            state = None
        self._ep_state_cache = (key, state)
        return state

    def _ep_view_script(self):
        self._ep_script_window()

    def _ep_choose_script(self):
        """Link the episode's script from the review, so the sources can
        take its tokens before Script -> Session is ever opened."""
        ep = self._ep
        path = filedialog.askopenfilename(
            title="Open Script", initialdir=ep["root"],
            filetypes=[("Text", "*.txt"), ("All", "*.*")])
        if not path:
            return
        ep.setdefault("links", {})["script"] = EP.rel(ep, path)
        self._ep_redraw()

    @staticmethod
    def _ep_fmt_dur(d):
        if not d:
            return ""
        d = int(round(d))
        return "{}:{:02d}:{:02d}".format(d // 3600, (d % 3600) // 60, d % 60)

    # -- the media pool -----------------------------------------------------
    # Every recording and camera, each with the token it is assigned to --
    # the same thing Step 2 of Script -> Session shows, and what it opens
    # with.  Files are listed under their token; a file is moved by picking
    # another.  (episode.py's "pool" section says what is kept underneath.)

    _EP_NONE = "— unassigned —"
    _EP_NEW  = "new token…"
    _EP_ADD  = "+ token"

    def _ep_render_pool(self, body):
        """The pool card's contents, brought up to date."""
        ep = self._ep
        # With a script linked, the clear matches are filled in.
        tokens, part_names = self._ep_script_names()
        auto = self.__dict__.setdefault("_ep_auto_tokens", set())
        if tokens:
            auto.update(EP.assign_script_tokens(ep, tokens))
        rows = EP.pool_rows(ep)
        if not rows:
            self._ep_sync(body, [("empty", None, self._ep_pool_empty)])
            return

        # Headings: the script's tokens in script order, any others, the
        # narrated parts, then what nobody is assigned yet.
        in_use = {r["label"] for r in rows if r["label"]}
        vo_all = ["VO: " + p for p in part_names]
        other_tok = sorted(l for l in in_use if not l.startswith("VO: ") and l not in tokens)
        other_vo = sorted(l for l in in_use if l.startswith("VO: ") and l not in vo_all)
        headings = [t for t in tokens if t in in_use] + other_tok \
            + [v for v in vo_all if v in in_use] + other_vo
        if any(r["label"] is None for r in rows):
            headings.append(None)
        options = [self._EP_NONE] + list(tokens) + other_tok + vo_all + other_vo \
            + [self._EP_NEW]
        self._ep_headings = headings

        script = os.path.basename(ep.get("links", {}).get("script") or "")
        said = "tokens from {}".format(script) if tokens else (
            "No script linked yet: type tokens with “{}”, or link the "
            "script above to choose from its own.".format(self._EP_NEW))
        blocks = [("bar", said, lambda p: self._ep_pool_bar(p, said))]
        for label in headings:
            colour = _token_color(label)
            blocks.append((("card", label), colour,
                           lambda p, l=label, c=colour: self._ep_pool_card(p, l, c)))
        cards = self._ep_sync(body, blocks)

        opened = self.__dict__.setdefault("_ep_open", {})
        shared = EP.shared_files(ep)
        spans = {}
        # Files nobody has named yet that go together: numbered, so it shows
        # which follow each other when one is assigned.
        sets = {}
        for r in rows:
            if r["label"] is None and r["group"] and r["linked"] > 1:
                sets.setdefault(r["group"], len(sets) + 1)

        for label in headings:
            mine = sorted((r for r in rows if r["label"] == label),
                          key=lambda r: (r["group"] or "~", r["kind"] != "audio",
                                         os.path.basename(r["rel"]).lower()))
            card = cards[("card", label)]
            n_rec = sum(1 for r in mine if r["kind"] == "audio")
            groups = {r["group"] for r in mine if r["group"]}
            self._ep_pool_card_top(card, label, (
                n_rec, len(mine) - n_rec, bool(label and groups & auto),
                any(ep["sources"][g].get("session") for g in groups)))
            self._ep_pool_card_show(card, opened.setdefault(label, len(mine) <= 8))

            blocks = []
            for r in mine:
                if r["group"] and r["group"] not in spans:
                    spans[r["group"]] = EP.source_spans(ep, r["group"])
                parts = self._ep_pool_row_parts(r, options, shared,
                                                spans.get(r["group"], {}),
                                                sets.get(r["group"]))
                blocks.append(((r["rel"], r["kind"], r["group"]), parts,
                               lambda p, r=r, parts=parts: self._ep_pool_row(p, r, parts)))
            self._ep_sync(card._ep_det, blocks)

    def _ep_pool_empty(self, parent):
        lbl = tk.Label(parent, text="Nothing in the pool yet.  Files put aside below can "
                                    "be added to it.", font=FB, bg=SURF, fg=SUB)
        lbl.pack(anchor="w")
        return lbl

    def _ep_pool_bar(self, parent, said):
        bar = tk.Frame(parent, bg=SURF)
        bar.pack(fill="x", pady=(0, 2))
        tk.Label(bar, font=FB, bg=SURF, fg=SUB, text=said).pack(side="left")

        def _all(state):
            opened = self.__dict__.setdefault("_ep_open", {})
            for h in self._ep_headings:
                opened[h] = state
            self._ep_redraw()
        self._btn(bar, "COLLAPSE ALL", lambda: _all(False), small=True).pack(side="right")
        self._btn(bar, "EXPAND ALL", lambda: _all(True), small=True
                  ).pack(side="right", padx=(0, 6))
        return bar

    def _ep_pool_card(self, parent, label, colour):
        """A token's card, empty: its heading line and its files' rows are
        kept up to date by _ep_render_pool."""
        card = tk.Frame(parent, bg=SURF2, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x", pady=3)
        tk.Frame(card, bg=colour, width=5).pack(side="left", fill="y")
        inner = tk.Frame(card, bg=SURF2)
        inner.pack(side="left", fill="x", expand=True)
        card._ep_inner = inner
        card._ep_det = tk.Frame(inner, bg=SURF2)
        card._ep_top = card._ep_top_shows = card._ep_arrow = None
        return card

    def _ep_pool_card_top(self, card, label, shows):
        """The card's heading line, drawn again when what it says changed."""
        if card._ep_top_shows == shows:
            return
        if card._ep_top is not None:
            card._ep_top.destroy()
        n_rec, n_cam, from_script, transcribed = shows
        top = tk.Frame(card._ep_inner, bg=SURF2)
        card._ep_det.pack_forget()            # the heading goes above the rows
        top.pack(fill="x", padx=10, pady=(6, 6))
        arrow = tk.Label(top, text="▶", font=FB, bg=SURF2, fg=ACCENT, cursor="hand2")
        arrow.pack(side="left", padx=(0, 6))
        title = tk.Label(top, text=label or self._EP_NONE, font=FBT, bg=SURF2,
                         fg=TEXT if label else SUB, cursor="hand2")
        title.pack(side="left")
        count = tk.Label(top, text="   {} recording{} · {} camera{}".format(
                             n_rec, "" if n_rec == 1 else "s",
                             n_cam, "" if n_cam == 1 else "s"),
                         font=FB, bg=SURF2, fg=SUB, cursor="hand2")
        count.pack(side="left")
        if from_script:
            tk.Label(top, text="   from the script", font=FB, bg=SURF2, fg=SUB
                     ).pack(side="left")
        if transcribed:
            tk.Label(top, text="   transcribed", font=FB, bg=SURF2, fg=SUCCESS
                     ).pack(side="left")
        if label and not label.startswith("VO: "):
            self._btn(top, "RENAME", lambda l=label: self._ep_pool_rename(l),
                      small=True).pack(side="right")

        def _toggle(_e=None):
            opened = self.__dict__.setdefault("_ep_open", {})
            opened[label] = not opened.get(label)
            self._ep_pool_card_show(card, opened[label])
        for w in (arrow, title, count):
            w.bind("<Button-1>", _toggle)
        card._ep_top, card._ep_top_shows, card._ep_arrow = top, shows, arrow

    @staticmethod
    def _ep_pool_card_show(card, is_open):
        """Open or close a card's list of files."""
        det = card._ep_det
        if is_open and not det.winfo_manager():
            det.pack(fill="x", pady=(0, 4))
        elif not is_open and det.winfo_manager():
            det.pack_forget()
        card._ep_arrow.config(text="▼" if is_open else "▶")

    def _ep_pool_row_parts(self, row, options, shared, spans, linked_set):
        """Everything a file's row shows, worked out: the row is drawn again
        only when this changes."""
        ep = self._ep
        rel, label = row["rel"], row["label"]
        also = tuple(EP.label_of(ep["sources"][n]) or n
                     for n in shared.get(rel, []) if n != row["group"])
        start = more = None
        if also:
            import engines
            start = engines.format_start((spans.get(rel) or (0.0,))[0])
        if label:
            # The same file under another token as well: one side of a
            # session in one file while the other side came in parts.
            held = {EP.label_of(ep["sources"][n]) for n in shared.get(rel, [])} | {label}
            more = tuple(o for o in options[1:-1] if o not in held) + (self._EP_NEW,)
        opts = options if label in options or not label \
            else options[:-1] + [label, options[-1]]
        return {"label": label, "also": also, "start": start, "more": more,
                "opts": tuple(opts), "linked_set": linked_set,
                "dur": self._ep_fmt_dur((ep["media"].get(rel) or {}).get("duration_s"))}

    def _ep_pool_row(self, parent, row, parts):
        rel, kind, label = row["rel"], row["kind"], row["label"]
        also, linked_set = parts["also"], parts["linked_set"]
        r = tk.Frame(parent, bg=SURF2)
        r.pack(fill="x", padx=10, pady=1)
        cam = kind == "video"
        tk.Label(r, text="CAM" if cam else "REC", font=("Courier New", 9, "bold"),
                 bg="#2a3d2a" if cam else "#2a2a3d",
                 fg=SUCCESS if cam else "#8888ff", padx=5, pady=2).pack(side="left")
        tk.Label(r, text="{}   {}".format(os.path.basename(rel), parts["dur"]),
                 font=FB, bg=SURF2, fg=TEXT, anchor="w").pack(side="left", padx=(8, 0))
        if also:
            tk.Label(r, text="also {} · from {}".format(", ".join(also), parts["start"]),
                     font=FB, bg=SURF2, fg=ACCENT).pack(side="left", padx=(10, 0))
        if linked_set:
            # Assigning one of a numbered set assigns the rest with it.
            tk.Label(r, text="↔ {}".format(linked_set), font=FB, bg=SURF2, fg=ACCENT
                     ).pack(side="left", padx=(10, 0))
            # ...unless it is taken out of the set: the scan's guess at what
            # goes together is only a guess.
            self._btn(r, "UNLINK", lambda: self._ep_pool_unlink(row), small=True
                      ).pack(side="left", padx=(6, 0))
        tk.Label(r, text=os.path.dirname(rel), font=(_SANS, 10), bg=SURF2, fg=SUB
                 ).pack(side="left", padx=(10, 0))

        if also:
            self._btn(r, "REMOVE", lambda: self._ep_pool_remove(row), small=True, width=10
                      ).pack(side="right")
        else:
            self._btn(r, "PUT ASIDE", lambda: self._ep_exclude(rel), small=True, width=10
                      ).pack(side="right")
        if label:
            av = tk.StringVar(value=self._EP_ADD)
            _FlatDropdown(r, av, [self._EP_ADD] + list(parts["more"]), font=FB, width=9
                          ).pack(side="right", padx=(0, 8))
            av.trace_add("write", lambda *_a: self._ep_pool_set(row, av.get(), add=True))
        tv = tk.StringVar(value=label or self._EP_NONE)
        _FlatDropdown(r, tv, list(parts["opts"]), font=FB, width=22
                      ).pack(side="right", padx=(0, 8))
        tv.trace_add("write", lambda *_a: self._ep_pool_set(row, tv.get()))
        return r

    def _ep_ask_token(self, title="New token"):
        """A typed token, cleaned to capitals, digits and underscores; ""
        when nothing usable was typed."""
        return EP.clean_token(simpledialog.askstring(
            title, "Token name (capitals, digits and underscores):", parent=self))

    def _ep_pool_set(self, row, value, add=False):
        """A row's dropdown was used: assign its file to *value*, or with
        *add* put it under *value* as well."""
        ep = self._ep
        if value == self._EP_ADD:
            return
        # Its dropdown now reads what was picked: the row is drawn again
        # whatever comes of it, so the dropdown reads what the file has.
        self.__dict__.setdefault("_ep_stale", set()).add(
            (row["rel"], row["kind"], row["group"]))
        if value == self._EP_NEW:
            label = self._ep_ask_token()
            if not label:
                self._ep_redraw()               # put the dropdown back
                return
        else:
            label = None if value == self._EP_NONE else value
        if add:
            if label:
                EP.add_label(ep, row["rel"], row["kind"], label)
        elif label != row["label"]:
            if row["group"] is None and not label:
                return
            EP.assign_file(ep, row["rel"], row["kind"], label, row["group"])
            self.__dict__.setdefault("_ep_auto_tokens", set()).discard(row["group"])
        self._ep_redraw()

    def _ep_pool_rename(self, label):
        new = self._ep_ask_token("Rename {}".format(label))
        if new and new != label:
            EP.rename_label(self._ep, label, new)
            opened = self.__dict__.setdefault("_ep_open", {})
            if label in opened:
                opened[new] = opened.pop(label)
            self._ep_redraw()

    def _ep_pool_unlink(self, row):
        """Take a file out of the set it travels with."""
        EP.unlink_file(self._ep, row["rel"], row["kind"], row["group"])
        self._ep_redraw()

    def _ep_pool_remove(self, row):
        """Take a shared file out from under this token; it stays under its
        others."""
        EP._drop(self._ep, row["group"], row["kind"], row["rel"])
        self._ep_redraw()

    def _ep_redraw(self):
        """Bring the page up to date: in place when it is the one on screen
        (only what changed is drawn), else whole, where it was scrolled to."""
        sf = getattr(self, "_ep_page", None)
        try:
            if sf is not None and sf.winfo_exists() and sf._ep_of is self._ep:
                self._ep_summary.config(text=self._ep_summary_text())
                self._ep_fill(sf)
                return
        except tk.TclError:
            pass
        def _at():
            cv = getattr(self, "_ep_canvas", None)
            try:
                return cv, (cv.yview()[0] if cv is not None and cv.winfo_exists() else 0.0)
            except tk.TclError:
                return None, 0.0
        _cv, y = _at()
        self._ep_view()
        cv = getattr(self, "_ep_canvas", None)
        if cv is not None and y > 0:
            def _back():
                try:
                    cv.update_idletasks()
                    cv.yview_moveto(y)
                except tk.TclError:
                    pass
            self.after(30, _back)

    _EP_ASIDE_ORDER = {"excluded": 0, "pt_copy": 1, "duplicate": 2, "short": 3,
                       "outside": 4, "noise": 5}
    _EP_ASIDE_TITLES = {"excluded": "Put aside by you", "pt_copy": "Pro Tools session audio",
                        "duplicate": "Copies of a recording already listed",
                        "short": "Too short to be a recording",
                        "outside": "Outside the audio and video folders",
                        "noise": "Library, renders, caches"}

    def _ep_render_aside(self, body, aside):
        """The put-aside card's contents, brought up to date: a group per
        reason, each staying open or closed as it was left."""
        groups = {}
        for r, rec in aside:
            groups.setdefault(rec["status"], []).append((r, rec))
        order = sorted(groups, key=lambda s: self._EP_ASIDE_ORDER.get(s, 9))
        made = self._ep_sync(body, [
            (status, None, lambda p, s=status: self._ep_aside_group(p, s))
            for status in order])
        for status in order:
            g = made[status]
            g._ep_items = sorted(groups[status], key=lambda t: t[0].lower())
            g._ep_count.config(text="{}  ({})".format(
                self._EP_ASIDE_TITLES.get(status, status), len(g._ep_items)))
            if g._ep_new:
                g._ep_new = False
                if status == "excluded":
                    g._ep_toggle()
            elif g._ep_built:
                self._ep_aside_lines(g)

    def _ep_aside_group(self, parent, status):
        g = tk.Frame(parent, bg=SURF)
        g.pack(fill="x", pady=(6, 0))
        hdr = tk.Frame(g, bg=SURF, cursor="hand2")
        hdr.pack(fill="x")
        arrow = tk.Label(hdr, text="▶", font=FB, bg=SURF, fg=ACCENT)
        arrow.pack(side="left", padx=(0, 6))
        g._ep_count = tk.Label(hdr, text="", font=FBT, bg=SURF, fg=TEXT)
        g._ep_count.pack(side="left")
        lst = tk.Frame(g, bg=SURF)
        g._ep_lst, g._ep_status, g._ep_items = lst, status, []
        g._ep_new, g._ep_built, g._ep_shown = True, False, False

        def _toggle(_e=None):
            if g._ep_shown:
                lst.pack_forget(); arrow.config(text="▶"); g._ep_shown = False
                return
            # The lines are made the first time the group is opened.
            g._ep_built = True
            self._ep_aside_lines(g)
            lst.pack(fill="x", padx=(20, 0)); arrow.config(text="▼"); g._ep_shown = True
        g._ep_toggle = _toggle
        for w in (hdr, arrow, g._ep_count):
            w.bind("<Button-1>", _toggle)
        return g

    def _ep_aside_lines(self, g):
        items, status = g._ep_items, g._ep_status
        blocks = [(r, (rec.get("duration_s"), rec.get("reason", "")),
                   lambda p, r=r, rec=rec: self._ep_aside_line(p, r, rec, status))
                  for r, rec in items[:300]]
        if len(items) > 300:
            n = len(items) - 300
            blocks.append((("more",), n, lambda p: self._ep_aside_more(p, n)))
        self._ep_sync(g._ep_lst, blocks)

    def _ep_aside_more(self, parent, n):
        lbl = tk.Label(parent, text="… and {} more".format(n), font=FB, bg=SURF, fg=SUB)
        lbl.pack(anchor="w")
        return lbl

    def _ep_aside_line(self, parent, relpath, rec, status):
        r = tk.Frame(parent, bg=SURF)
        r.pack(fill="x", pady=1)
        d = rec.get("duration_s")
        txt = "{}   {}   {}".format(os.path.basename(relpath), self._ep_fmt_dur(d), rec.get("reason", ""))
        tk.Label(r, text=txt, font=FB, bg=SURF, fg=TEXT if status != "noise" else SUB,
                 anchor="w").pack(side="left")
        tk.Label(r, text=os.path.dirname(relpath), font=(_SANS, 10), bg=SURF, fg=SUB
                 ).pack(side="left", padx=(10, 0))
        # Whatever the reason it was put aside, it is the user's to bring
        # back: a copy of a recording may be the one wanted, a short clip
        # may be a real pickup.
        self._btn(r, "ADD TO POOL", lambda p=relpath: self._ep_include(p), small=True
                  ).pack(side="right")
        return r

    # -- edits ------------------------------------------------------------

    def _ep_free_media(self, kind):
        ep = self._ep
        used = set()
        for src in ep["sources"].values():
            used.update(src.get("audio", [])); used.update(src.get("video", []))
        return sorted(r for r, rec in ep["media"].items()
                      if rec["kind"] == kind and rec["status"] == "source" and r not in used)

    def _ep_include(self, relpath):
        """A put-aside file joins the pool, unassigned, and stays through a
        rescan.  One a scan never measured (a library folder is not probed)
        is measured now, off the UI thread."""
        ep = self._ep
        EP.include_file(ep, relpath)
        rec = ep["media"][relpath]
        if not rec.get("duration_s"):
            def _measure():
                d = EP._duration(EP.absp(ep, relpath))
                def _set():
                    rec["duration_s"] = round(d, 3)
                    if self._ep is ep:
                        self._ep_review_refresh()
                if d:
                    self._ui(_set)
            threading.Thread(target=_measure, daemon=True).start()
        self._ep_redraw()

    _ep_make_source = _ep_include        # what it used to be called

    def _ep_combine(self, name, other):
        """Two sources are one session (each mic was given its own): *other*
        folds into *name*."""
        EP.merge_sources(self._ep, name, other)
        self._ep_view()

    def _ep_remove_source(self, name):
        self._ep["sources"].pop(name, None)
        self._ep_view()

    def _ep_attach(self, name, kind, relpath):
        src = self._ep["sources"].get(name)
        if src is None:
            return
        for other in self._ep["sources"].values():
            if relpath in other.get(kind, []):
                other[kind].remove(relpath)
        src.setdefault(kind, []).append(relpath)
        src[kind].sort()
        src["user_made"] = True
        self._ep_view()

    def _ep_share(self, name, kind, relpath):
        """*relpath* joins source *name* and stays where it is."""
        EP.share_file(self._ep, name, kind, relpath)
        self._ep["sources"][name]["user_made"] = True
        self._ep_view()

    def _ep_detach(self, name, kind, relpath):
        src = self._ep["sources"].get(name)
        if src and relpath in src.get(kind, []):
            src[kind].remove(relpath)
            src["user_made"] = True
            if not src.get("audio") and not src.get("video"):
                self._ep["sources"].pop(name, None)
        self._ep_view()

    def _ep_exclude(self, relpath):
        ep = self._ep
        for src in ep["sources"].values():
            for kind in ("audio", "video"):
                if relpath in src.get(kind, []):
                    src[kind].remove(relpath)
        # A group left with nothing in it is nothing.
        for name in [n for n, s in ep["sources"].items()
                     if not s.get("audio") and not s.get("video")]:
            ep["sources"].pop(name)
        ep["media"][relpath]["status"] = "excluded"
        ep["media"][relpath]["reason"] = "put aside"
        if relpath not in ep["excluded"]:
            ep["excluded"].append(relpath)
        if relpath in ep.get("included", []):
            ep["included"].remove(relpath)
        self._ep_redraw()

    def _ep_restore(self, relpath):
        self._ep_include(relpath)

    # ── Google Docs ───────────────────────────────────────────────────────

    def _ep_launch_s2s_fetched(self):
        """Continue a Script -> Session launch after the Doc was fetched."""
        self._ep_s2s_fetched = True
        try:
            self._ep_launch_s2s()
        finally:
            self._ep_s2s_fetched = False

    def _ep_gdoc_script_path(self, name=None):
        ep = self._ep
        gd = ep.get("links", {}).get("gdoc") or {}
        stem = re.sub(r'[\\/:*?"<>|]+', "_", name or gd.get("name") or ep["title"]).strip() or "script"
        return os.path.join(ep["root"], stem + ".txt")

    def _ep_gdoc_bg(self, work, done):
        """Run *work()* off the UI thread (sign-in, network); hand its
        result to *done(result)* on the UI thread, or show the error."""
        def _run():
            try:
                res = work()
            except Exception as e:
                msg = str(e)
                self._ui(lambda: messagebox.showerror("Google Docs", msg))
                return
            self._ui(lambda: done(res))
        threading.Thread(target=_run, daemon=True).start()

    def _gdocs_ready(self):
        """True when Google Docs is set up on this machine; otherwise walk
        through choosing the two set-up files, once."""
        if gdocs.is_ready():
            return True
        need = [n for n, ok in (("the OAuth client file (a .json)", gdocs.is_configured()),
                                ("the Picker API key (a .txt)", bool(gdocs.picker_key())))
                if not ok]
        if not messagebox.askokcancel("Set up Google Docs", "\n".join(
                ["Google Docs needs your team's set-up files on this machine, once:", ""]
                + ["• " + n for n in need]
                + ["", "Whoever made the team's Google Cloud project has them. "
                   "Choose them now?"]), parent=self):
            return False
        client = key = None
        if not gdocs.is_configured():
            client = filedialog.askopenfilename(
                parent=self, title="Choose the OAuth client file",
                filetypes=[("Google client file", "*.json"), ("All files", "*.*")])
            if not client:
                return False
        if not gdocs.picker_key():
            key = filedialog.askopenfilename(
                parent=self, title="Choose the Picker API key file",
                filetypes=[("Text file", "*.txt"), ("All files", "*.*")])
            if not key:
                return False
        try:
            gdocs.install_setup(client, key)
        except (ValueError, OSError) as e:
            messagebox.showerror("Set up Google Docs", str(e), parent=self)
            return False
        return gdocs.is_ready()

    def _ep_gdoc_link(self):
        """Pick the episode's script Doc through Google's picker."""
        if not self._ep_ready():
            return
        if not self._gdocs_ready():
            return
        ep = self._ep

        def _work():
            creds = gdocs.get_credentials()
            return gdocs.pick_document(creds)

        def _done(pick):
            if not pick:
                return
            ep.setdefault("links", {})["gdoc"] = {"id": pick["id"], "name": pick["name"]}
            EP.save(ep)
            self._ep_gdoc_with_tab(ep, self._ep_view)
        self._ep_gdoc_bg(_work, _done)

    def _ep_gdoc_change_tab(self):
        gd = self._ep.get("links", {}).get("gdoc") or {}
        gd.pop("tab", None)
        gd.pop("tab_name", None)
        self._ep_gdoc_with_tab(self._ep, self._ep_view)

    def _ep_gdoc_with_tab(self, ep, then):
        """Run *then()* once it is known which tab of the linked Doc holds
        the script.  A Doc with several tabs (notes, dramatizations) asks,
        once; everything PostBridge reads or writes then uses only that tab."""
        gd = ep.get("links", {}).get("gdoc") or {}
        if "tab" in gd:
            then()
            return

        def _keep(tab_id, title=None):
            gd["tab"] = tab_id
            if title:
                gd["tab_name"] = title
            EP.save(ep)
            then()

        def _got(tabs):
            if len(tabs) <= 1:
                _keep(tabs[0][0] if tabs else None)
                return
            win = tk.Toplevel(self)
            win.title("Which tab is the script?")
            win.configure(bg=BG)
            win.transient(self)
            self._ep_tab_win = win
            tk.Label(win, text="Which tab holds the script?", font=FH, bg=BG, fg=TEXT
                     ).pack(anchor="w", padx=20, pady=(14, 2))
            tk.Label(win, text="{} has {} tabs. PostBridge reads, checks and writes only "
                     "this one.".format(gd.get("name", "The Doc"), len(tabs)),
                     font=FB, bg=BG, fg=SUB, wraplength=520, justify="left"
                     ).pack(anchor="w", padx=20, pady=(0, 10))
            likely = next((tid for tid, title in tabs if "script" in title.lower()), tabs[0][0])

            def _pick(tid, title):
                win.destroy()
                _keep(tid, title)
            for tid, title in tabs:
                self._btn(win, title, lambda i=tid, n=title: _pick(i, n), small=True,
                          color=ACCENT if tid == likely else None
                          ).pack(fill="x", padx=20, pady=2)
            self._btn(win, "CANCEL", win.destroy, small=True).pack(anchor="e", padx=20, pady=(10, 14))
            win.bind("<Escape>", lambda e: win.destroy())
            self._center_dialog(win, min_w=460, min_h=200)
        self._ep_gdoc_bg(lambda: gdocs.list_tabs(gdocs.get_credentials(), gd["id"]), _got)

    def _ep_gdoc_fetch(self, then=None):
        """Fetch the linked Doc as the episode's script, run Script Check,
        show the findings; *then()* runs when the user continues."""
        ep = self._ep
        gd = (ep.get("links", {}).get("gdoc") or {})
        if not gd.get("id"):
            return
        if not self._gdocs_ready():
            return
        if "tab" not in gd:
            # Linked before tabs were asked about: settle the tab first.
            self._ep_gdoc_with_tab(ep, lambda: self._ep_gdoc_fetch(then))
            return
        prev_text = ""
        prev_path = EP.absp(ep, ep["links"].get("script"))
        if prev_path and os.path.isfile(prev_path):
            try:
                with open(prev_path, encoding="utf-8", errors="replace") as f:
                    prev_text = f.read()
            except OSError:
                pass

        def _work():
            creds = gdocs.get_credentials()
            text, meta = gdocs.fetch_text(creds, gd["id"], gd.get("tab"))
            return text, meta

        def _done(res):
            text, meta = res
            # FIX FORMAT IN PROJECT COPY: for a Doc this account can't write,
            # Fix Format runs on what is saved here instead, on every fetch.
            # The Doc stays as it is.
            local_fixes = []
            if gd.get("fix_local"):
                text, local_fixes = script_normalize.normalize(text, title=meta.get("name"))
            path = self._ep_gdoc_script_path(meta.get("name"))
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            links = ep.setdefault("links", {})
            links["script"] = EP.rel(ep, path)
            links["gdoc"] = dict(gd, name=meta.get("name", gd.get("name", "")),
                                 version=meta.get("version"), modified=meta.get("modifiedTime"))
            EP.save(ep)
            import script_check
            findings = script_check.run_checks(text, script_path=path)
            diff = gdocs.diff_pulls(prev_text, text) if prev_text else None
            # The review's own line about the script was read before this.
            self._ep_review_refresh()
            self._ep_show_findings(findings, text, meta, diff, then, local_fixes)
        self._ep_gdoc_bg(_work, _done)

    def _ep_show_findings(self, findings, text, meta, diff, then=None, local_fixes=()):
        """A fetched Doc, shown: the script window on the project copy, with
        what the fetch found and what can be written back to the Doc.
        *local_fixes*: what Fix Format changed in the project copy."""
        self._ep_script_window(then, fetched={
            "findings": findings, "text": text, "meta": meta, "diff": diff,
            "local_fixes": list(local_fixes)})

    def _ep_review_refresh(self):
        """Redraw the review if it is what is on screen: its line about the
        script, and the tokens it offers, are read from the script."""
        mark = getattr(self, "_ep_review_mark", None)
        try:
            if mark is not None and mark.winfo_exists():
                self._ep_redraw()
        except tk.TclError:
            pass

    def _ep_script_window(self, then=None, fetched=None):
        """The episode's script in the script window, and everything done to
        it from there: fetch the Google Doc again, write Script Check's notes
        into it, fix its format.  *fetched* is what a fetch just brought
        (see _ep_show_findings); *then()* makes it a step on the way
        somewhere, with CONTINUE in place of CLOSE."""
        import script_view
        ep = self._ep
        links = ep.setdefault("links", {})
        gd = links.get("gdoc") or {}
        path = EP.absp(ep, links.get("script"))
        if not (path and os.path.isfile(path)):
            if gd.get("id"):
                self._ep_gdoc_fetch(then)       # nothing here yet: bring it in
            else:
                messagebox.showinfo("View script", "There is no script file to show yet.")
            return None
        win = script_view.show(self, path)
        self._ep_findings_win = win
        self._ep_fetch_count = getattr(self, "_ep_fetch_count", 0) + (1 if fetched else 0)
        win.on_change = self._ep_review_refresh

        def _close():
            try:
                win.destroy()
            except tk.TclError:
                pass
            if then is not None:
                then()
        right = [("CONTINUE  →", _close, True)] if then is not None \
            else [("CLOSE", _close, False)]

        if not gd.get("id"):
            win.set_actions([], right)
            return win

        doc = "Google Doc: {}{}".format(
            gd.get("name", ""), "  ›  " + gd["tab_name"] if gd.get("tab_name") else "")
        fetch = ("⟳ FETCH LATEST", lambda: self._ep_gdoc_fetch(then), fetched is None)
        if not fetched:
            # Opened to read: this is the copy from the last fetch.
            win.set_status(doc + "   ·   the project copy, as last fetched.  "
                           "FETCH LATEST brings in the Doc as it is now, and checks it.")
            win.set_actions([fetch], right)
            return win

        findings, text, meta = fetched["findings"], fetched["text"], fetched["meta"]
        status = doc + "   ·   fetched just now"
        if fetched["diff"]:
            a, r, c = fetched["diff"]
            status += "   ·   since the last fetch: {} pull{} added, {} removed, {} changed".format(
                a, "" if a == 1 else "s", r, c)
        if fetched["local_fixes"]:
            status += "\nFixed in the project copy (the Doc is unchanged):  " + \
                ";  ".join(fetched["local_fixes"])
        win.set_status(status)

        def _write():
            notes = gdocs.findings_to_notes(findings, text)
            def _work():
                return gdocs.write_notes(gdocs.get_credentials(), gd["id"], notes, tab=gd.get("tab"))
            def _done(res):
                placed, unplaced = res
                msg = "{} note{} written into the Doc.".format(placed, "" if placed == 1 else "s")
                if unplaced:
                    msg += "  {} could not find their line and sit at the top.".format(len(unplaced))
                messagebox.showinfo("Google Docs", msg)
            self._ep_gdoc_bg(_work, _done)

        def _clear():
            def _work():
                return gdocs.clear_notes(gdocs.get_credentials(), gd["id"], tab=gd.get("tab"))
            self._ep_gdoc_bg(_work, lambda n: messagebox.showinfo(
                "Google Docs", "{} note{} removed from the Doc.".format(n, "" if n == 1 else "s")))

        def _fix():
            title = meta.get("name")
            changes = script_normalize.normalize(text, title=title)[1]
            if not messagebox.askyesno("Fix format in the Doc", "\n".join(
                    ["This changes the Google Doc for everyone who has it open:", ""]
                    + ["• " + c for c in changes]
                    + ["• Removes PostBridge's notes", "",
                       "Wording and timecodes stay as they are. "
                       "File → Version history in the Doc can undo it."])):
                return
            def _work():
                return gdocs.fix_format(gdocs.get_credentials(), gd["id"], title=title, tab=gd.get("tab"))
            # Then check what the Doc says now.
            self._ep_gdoc_bg(_work, lambda _changes: self._ep_gdoc_fetch(then))

        name = meta.get("name", "the Doc")
        fix_local = bool(gd.get("fix_local"))
        local_changes = script_normalize.normalize(text, title=meta.get("name"))[1]

        def _set_fix_local(on):
            if on and not messagebox.askyesno("Fix format in the project copy", "\n".join(
                    ["“{}” is view only, so it stays as it is.  The script "
                     "saved in the project folder gets these fixes, now and every "
                     "time it is fetched:".format(name), ""]
                    + ["• " + c for c in local_changes]
                    + ["", "Wording and timecodes stay as they are."]), parent=win):
                return
            link = self._ep.setdefault("links", {}).setdefault("gdoc", {})
            if on:
                link["fix_local"] = True
            else:
                link.pop("fix_local", None)
            EP.save(self._ep)
            self._ep_gdoc_fetch(then)      # fetch again, fixed (or not) this time

        left, notice = [fetch], None
        if not gdocs.can_edit(meta):
            # Shared view-only: it fetches and checks, but nothing can be
            # written back -- say so instead of offering buttons Google
            # would refuse.  The project copy can still be fixed.
            owner = gdocs.owner_name(meta) or "its owner"
            notice = ("View only: “{}” belongs to {}, and this Google "
                      "account can't edit it, so nothing can be written into the "
                      "Doc.  Ask {} to share it with you as an Editor{}.").format(
                          name, owner, owner,
                          "" if fix_local or not local_changes
                          else ", or fix the format in the project copy")
            if not fix_local and local_changes:
                left.append(("FIX FORMAT IN PROJECT COPY", lambda: _set_fix_local(True), True))
        else:
            left.append(("CLEAR NOTES IN DOC", _clear, False))
            if findings:
                left.append(("WRITE NOTES INTO DOC", _write, True))
            if local_changes:
                left.append(("FIX FORMAT IN DOC", _fix, True))
        if fix_local:
            # Turned off, the next fetch saves the Doc exactly as it is.
            left.append(("STOP FIXING THE COPY", lambda: _set_fix_local(False), False))
        win.set_actions(left, right, notice)
        return win

    # ── Write-backs from the stages ───────────────────────────────────────

    def _ep_bound(self, ep_file):
        """The episode a stage was launched from: the open one when it is
        that file, else loaded fresh (and not made current)."""
        ep = getattr(self, "_ep", None)
        if ep and ep.get("file_path") and ep_file and \
                os.path.normcase(ep["file_path"]) == os.path.normcase(ep_file):
            return ep
        if ep_file and os.path.isfile(ep_file):
            try:
                return EP.load(ep_file)
            except Exception:
                return None
        return None

    def _ep_owns(self, ep, key, path):
        return bool(path) and ep.get("links", {}).get(key) == EP.rel(ep, path)

    @staticmethod
    def _ep_ensure_media(ep, r, kind):
        """A media record for a file a stage linked that the scan never saw
        (outside the root, or added since)."""
        if r in ep["media"]:
            return
        full = EP.absp(ep, r)
        try:
            size = os.path.getsize(full)
        except OSError:
            size = 0
        ep["media"][r] = {"kind": kind, "size": size, "duration_s": None,
                          "status": "source", "reason": "", "dup_of": None}

    @staticmethod
    def _ep_source_for(ep, rel_paths, kind="audio"):
        for name, src in ep["sources"].items():
            if set(src.get(kind, [])) & set(rel_paths):
                return name
        return None

    def _ep_register_session(self, session):
        """Pull Quotes saved an interview session while opened from an
        episode: its token and media become (or update) a source."""
        proj = getattr(self, "_pq_project", None) or {}
        ep = self._ep_bound(session.get("_ep_file") or proj.get("episode_file"))
        if not ep or not session.get("token"):
            return
        token = session["token"]
        media = [EP.rel(ep, m) for m in session.get("media", []) if m]
        name  = self._ep_source_for(ep, media)
        if name is None:
            for n, src in ep["sources"].items():
                if src.get("token") == token:
                    name = n
                    break
        if name is None:
            name, i = token, 2
            while name in ep["sources"]:
                name = "{} ({})".format(token, i); i += 1
            ep["sources"][name] = {"token": token, "audio": [], "video": [],
                                   "session": None, "user_made": True}
        src = ep["sources"][name]
        src["token"] = token
        src["session"] = session.get("id")
        for m in media:
            self._ep_ensure_media(ep, m, "audio")
            if m not in src["audio"]:
                src["audio"].append(m)
        src["audio"].sort()

    def _ep_absorb_s2s(self):
        """Script -> Session saving into the episode: take the pool's token
        assignments into the sources -- a camera assigned to a token joins
        that token's source (leaving any other), a recording assigned to a
        token gives its source that token."""
        ep = self._ep
        pool = getattr(self, "_pool", None)
        rows = [(r["path"], r["var"].get()) for r in getattr(pool, "_rows", [])]
        from utils import is_video
        # A file with more than one row is shared between tokens: it joins
        # each token's source and leaves none of them.
        _n = {}
        for path, tok in rows:
            if tok and not tok.startswith("\u2014"):
                _n[path] = _n.get(path, 0) + 1
        multi = {EP.rel(ep, p) for p, n in _n.items() if n > 1}
        # Recordings first: a camera assigned to a VO part follows the
        # recording that narrates it, so every part must be placed before
        # any camera looks for it.
        rows.sort(key=lambda row: is_video(row[0]))
        for path, tok in rows:
            if not tok or tok.startswith("\u2014"):
                continue
            r = EP.rel(ep, path)
            kind = "video" if is_video(path) else "audio"
            if tok.startswith("VO:"):
                # A narrator take: the source owning the file remembers the
                # part, so the next script version opens assigned.  A
                # camera for a part goes to the source narrating that part
                # -- never the other way round: the camera's current source
                # may be a scan's wrong guess, and stamping the part on it
                # relabelled that source's narration.
                part = tok[3:].strip()
                if kind == "video":
                    name = next((n for n, s in ep["sources"].items()
                                 if s.get("vo_part") == part), None)
                    if name is None:
                        continue
                else:
                    name = self._ep_source_for(ep, [r], kind)
                    if name is None:
                        name, i = EP._stem(r), 2
                        while name in ep["sources"]:
                            name = "{} ({})".format(EP._stem(r), i); i += 1
                        ep["sources"][name] = {"token": None, "audio": [], "video": [],
                                               "session": None, "user_made": True}
                    ep["sources"][name]["vo_part"] = part
                src = ep["sources"][name]
                self._ep_ensure_media(ep, r, kind)
                if r not in src.setdefault(kind, []):
                    for other_name, other in ep["sources"].items():
                        if other_name != name and r in other.get(kind, []) \
                                and r not in multi:
                            other[kind].remove(r)
                    src[kind].append(r)
                    src[kind].sort()
                    src["user_made"] = True     # the user placed it: a rescan keeps it
                continue
            name = None
            for n, src in ep["sources"].items():
                if src.get("token") == tok:
                    name = n
                    break
            if name is None:
                # No source carries this token yet: the recording's own
                # source takes it, or a new source is made for the file.
                name = self._ep_source_for(ep, [r], kind)
                if name is None:
                    name, i = tok, 2
                    while name in ep["sources"]:
                        name = "{} ({})".format(tok, i); i += 1
                    ep["sources"][name] = {"token": tok, "audio": [], "video": [],
                                           "session": None, "user_made": True}
                ep["sources"][name]["token"] = tok
            src = ep["sources"][name]
            self._ep_ensure_media(ep, r, kind)
            if r not in src.setdefault(kind, []):
                for other_name, other in ep["sources"].items():
                    if other_name != name and r in other.get(kind, []) \
                            and r not in multi:
                        other[kind].remove(r)
                src[kind].append(r)
                src[kind].sort()
                src["user_made"] = True         # the user placed it: a rescan keeps it

    def _ep_absorb_aaf(self, data):
        """AAF -> XML saving into the episode: keep each source's cameras,
        sync and track row with the source, so a fresh AAF export of the same
        session opens synced.  *data* is the setup being saved."""
        ep = self._ep
        by_label = {self._aaf_vid_label(p): p for p in self._aaf_video_paths}
        by_stem = {}
        for name, src in ep["sources"].items():
            for a in src.get("audio", []):
                by_stem[EP._stem_key(a)] = name
        # A source's cameras are those of ALL its recordings: a call has a
        # microphone and a camera per person, and each microphone names
        # only its own.
        _src_vids = {}
        for base in getattr(self, "_aaf_sources", []):
            name = by_stem.get(EP._stem_key(base + ".x"))
            if name is None:
                continue
            labels = [data["assignments"].get(base)] + list(
                data.get("extra_assignments", {}).get(base, []))
            _all = _src_vids.setdefault(name, [])
            for l in labels:
                if l in by_label and EP.rel(ep, by_label[l]) not in _all:
                    _all.append(EP.rel(ep, by_label[l]))
        for name, vids in _src_vids.items():
            src = ep["sources"][name]
            if vids:
                for v in vids:
                    self._ep_ensure_media(ep, v, "video")
                if set(vids) != set(src.get("video", [])):
                    # The user picked these cameras in Step 2: they
                    # leave any other source, and a rescan keeps them.
                    _both = EP.shared_files(ep)     # a shared camera stays shared
                    for other_name, other in ep["sources"].items():
                        if other_name != name:
                            other["video"] = [v for v in other.get("video", [])
                                              if v not in vids or v in _both]
                    src["user_made"] = True
                    src["video"] = vids
        for base in getattr(self, "_aaf_sources", []):
            name = by_stem.get(EP._stem_key(base + ".x"))
            if name is None:
                continue
            src = ep["sources"][name]
            labels = [data["assignments"].get(base)] + list(
                data.get("extra_assignments", {}).get(base, []))
            vids = [EP.rel(ep, by_label[l]) for l in labels if l in by_label]
            sd = data.get("sync", {}).get(base, {})
            src["aaf_sync"] = {
                "video":      vids[0] if vids else None,
                "audio":      EP.rel(ep, sd.get("audio_path")) if sd.get("audio_path") else None,
                "offset":     sd.get("offset", "0.000"),
                "enabled":    sd.get("enabled", False),
                "state":      sd.get("state", ""),
                "locked":     sd.get("locked", False),
                "label":      sd.get("label", ""),
                "needs_sync": sd.get("needs_sync", False),
                "drift":      sd.get("drift"),
            }
            tm = data.get("track_map", {}).get(base)
            if tm:
                src["track_map"] = tm
        if data.get("mix_path"):
            ep["links"]["mix"] = EP.rel(ep, data["mix_path"])

    # ── Stage launchers ───────────────────────────────────────────────────

    def _ep_ready(self):
        """The episode must be on disk before a workflow is launched from
        it, so links can be written back."""
        ep = self._ep
        if not ep.get("file_path"):
            if not self._ep_save():
                return False
        return True

    def _ep_launch_pq(self):
        if not self._ep_ready():
            return
        ep = self._ep
        self.workflow = "pull_quotes"
        # A session still transcribing comes back as itself, not as a copy
        # from the file: the run reports to that dict, and a copy would show
        # neither the run nor its transcript, then save over the result.
        running = {s.get("id"): s for s in self._pq_running_sessions()}
        sessions = [running.get(s.get("id"), s) for s in EP.pq_session_list(ep)]
        for s in sessions:
            s["_ep_file"] = ep["file_path"]
        # Saves go back into the episode file, not over it.
        self._pq_load_project({"title": ep["title"], "episode_file": ep["file_path"],
                               "sessions": sessions}, None)

    def _ep_launch_s2s(self):
        if not self._ep_ready():
            return
        ep = self._ep
        links = ep.setdefault("links", {})
        saved = EP.get_stage(ep, EP.STAGE_S2S)
        script = (saved or {}).get("script") or ""
        if saved and (os.path.isfile(script)
                      or self._is_foreign_platform_path(script)):
            # The saved Step 2 opens as it was left, except where a source
            # has since been given a token in the review: that is the newer
            # word on whose file it is.
            if os.path.isfile(script):
                self._ep_s2s_carry_tokens(saved, self._ep_source_tokens(script))
            self._open_session_data(saved)
            return
        # A linked Google Doc is fetched (and checked) first, so the script
        # that reconciles is the one Jordan has now.
        if (links.get("gdoc") or {}).get("id") and gdocs.is_configured() \
                and not getattr(self, "_ep_s2s_fetched", False):
            self._ep_gdoc_fetch(then=self._ep_launch_s2s_fetched)
            return
        self._ep_s2s_fetched = False
        script = EP.absp(ep, links.get("script"))
        if not (script and os.path.isfile(script)):
            script = filedialog.askopenfilename(
                title="Open Script", initialdir=ep["root"],
                filetypes=[("Text", "*.txt"), ("All", "*.*")])
            if not script:
                return
            links["script"] = EP.rel(ep, script)
            EP.save(ep)
        # Pre-fill Step 2: every source's recordings and cameras, assigned to
        # the source's token when the script knows it.
        assignments, shared = {}, []
        for val, _chosen, files in self._ep_source_tokens(script):
            for p in files:
                if p in assignments:
                    # A file more than one source holds: a second row for
                    # it in Step 2, under this source's token.
                    shared.append({"path": p, "token": val, "twin": True})
                else:
                    assignments[p] = val
        self._pending_setup = {"assignments": assignments, "shared": shared}
        self.workflow = "script_session"
        self._load_script(script)

    def _ep_source_tokens(self, script):
        """What Step 2 assigns each source's files to, for *script*:
        [(value, chosen, [files])] in source order.  value is a token, "VO:
        part" or unassigned; chosen is False when nobody picked it -- the
        source has no token the script knows, and the value is a default."""
        ep = self._ep
        known, part_names, vo_parts = set(), set(), set()
        try:
            from parsers import parse_script, is_plain_script
            with open(script, encoding="utf-8", errors="replace") as f:
                text = f.read()
            tokens, parts, _pulls, vo_blocks, _t, _w = parse_script(text)
            known = set(tokens or [])
            by_index = {p["index"]: p["name"] for p in parts}
            part_names = set(by_index.values())
            vo_parts = {by_index[v["part_index"]] for v in vo_blocks
                        if v.get("part_index") in by_index}
            if not _pulls and not vo_blocks and is_plain_script(text):
                # A plain narration script is cut as a monolog: its one
                # VO target takes every narrator recording.
                import monolog
                part_names = vo_parts = {monolog.NARRATION["name"]}
        except Exception:
            pass
        rows = []
        for _name in sorted(ep["sources"]):
            src = ep["sources"][_name]
            tok = src.get("token")
            vo = src.get("vo_part")
            chosen = True
            if tok and tok in known:
                val = tok
            elif vo and vo in part_names:
                # The part this narrator recording was assigned to last time.
                val = "VO: " + vo
            elif not tok and not src.get("session") and len(vo_parts) == 1:
                # No interview token, no transcript session: a narrator
                # recording.  With one narrated part there is no choice.
                val, chosen = "VO: " + next(iter(vo_parts)), False
            else:
                val, chosen = "— unassigned —", False
            rows.append((val, chosen, [EP.absp(ep, r) for r in
                                       src.get("audio", []) + src.get("video", [])]))
        return rows

    @staticmethod
    def _ep_s2s_carry_tokens(saved, rows):
        """Bring the sources' chosen tokens into a saved Step 2 setup, in
        place.  A file goes to its source's token; one that several sources
        hold goes to each of theirs (a second row per extra token), keeping
        any start typed for a token it already had.  Files of a source with
        no chosen token, and files in no source, stay as saved.  Returns
        the files whose assignment changed."""
        none = "— unassigned —"
        norm = lambda p: os.path.normcase(os.path.normpath(p))
        asg = saved.setdefault("assignments", {})
        key_of = {norm(p): p for p in asg}
        was = {}                     # file -> its saved tokens, own row first
        for p, t in asg.items():
            was.setdefault(norm(p), []).append(t)
        for it in saved.get("shared") or []:
            if it.get("twin") and it.get("path"):
                was.setdefault(norm(it["path"]), []).append(it.get("token"))
        want, holders, path_of = {}, {}, {}
        for val, chosen, files in rows:
            for p in files:
                if not p:
                    continue
                k = norm(p)
                holders[k] = holders.get(k, 0) + 1
                path_of.setdefault(k, p)
                if chosen:
                    want.setdefault(k, []).append(val)
        changed = []
        for k, toks in want.items():
            toks = list(dict.fromkeys(toks))
            old = [t for t in was.get(k, []) if t and t != none]
            # A source holding it that chose nothing keeps what was saved.
            target = toks + ([t for t in old if t not in toks]
                             if holders[k] > len(want[k]) else [])
            if set(target) == set(old):
                continue
            path = key_of.get(k, path_of[k])
            starts = {it.get("token"): it["start"] for it in saved.get("shared") or []
                      if it.get("path") and norm(it["path"]) == k
                      and it.get("start") is not None}
            asg[path] = target[0]
            shared = [it for it in saved.get("shared") or []
                      if not (it.get("path") and norm(it["path"]) == k)]
            if len(target) > 1:
                for i, t in enumerate(target):
                    item = {"path": path, "token": t, "twin": i > 0}
                    if t in starts:
                        item["start"] = starts[t]
                    shared.append(item)
            saved["shared"] = shared
            changed.append(path)
        return changed

    def _ep_paired_videos(self):
        """The cameras of every source that also has a recording, normcased:
        video Step 2 can leave out, since audio covers it, whatever the
        files are called."""
        ep = getattr(self, "_ep", None)
        out = set()
        for src in ((ep or {}).get("sources") or {}).values():
            if src.get("audio"):
                for r in src.get("video", []):
                    p = EP.absp(ep, r)
                    if p:
                        out.add(os.path.normcase(p))
        return out

    # -- Session Converter: one button, and the file says which way --------
    # links["aaf"] is the Pro Tools session (or AAF) last sent to Premiere,
    # links["prproj"] the Premiere project last sent to Pro Tools, and
    # links["converter"] which of the two was opened last.

    def _ep_converter_way(self):
        """"aaf" or "prproj", whichever link the button opens; None before
        either has been chosen."""
        links = self._ep.get("links", {})
        last = links.get("converter")
        if last in ("aaf", "prproj") and links.get(last):
            return last
        return next((k for k in ("aaf", "prproj") if links.get(k)), None)

    def _ep_converter_note(self, way):
        if not way:
            return ("choose a Pro Tools session (or AAF) or a Premiere project: "
                    "it becomes the other")
        return "{}   →   {}".format(
            os.path.basename(self._ep["links"][way]),
            "XML for Premiere" if way == "aaf" else "AAF for Pro Tools")

    def _ep_converter_used(self, way, path=None):
        """Remember what was opened, and that it was the last."""
        ep = self._ep
        links = ep.setdefault("links", {})
        now = {"converter": way}
        if path:
            now[way] = EP.rel(ep, path)
        if any(links.get(k) != v for k, v in now.items()):
            links.update(now)
            EP.save(ep)

    def _ep_launch_converter(self):
        ep = self._ep
        way = self._ep_converter_way()
        linked = EP.absp(ep, ep["links"][way]) if way else None
        if linked and os.path.isfile(linked):
            (self._ep_launch_aaf if way == "aaf" else self._ep_launch_premiere)()
        else:
            self._ep_choose_converter()

    def _ep_choose_converter(self):
        """Choose what to convert.  What it is decides the rest."""
        import music_report
        from session_converter_view import FILE_TYPES, direction_of
        if not self._ep_ready():
            return
        ep = self._ep
        way = self._ep_converter_way()
        start = EP.absp(ep, ep["links"][way]) if way else None
        if not (start and os.path.isfile(start)):
            start = music_report.find_session(ep["root"])
        path = filedialog.askopenfilename(
            title="Convert a Pro Tools session, an AAF or a Premiere project",
            initialdir=os.path.dirname(start) if start else ep["root"],
            initialfile=os.path.basename(start) if start else "",
            filetypes=FILE_TYPES)
        if not path:
            return
        path = os.path.normpath(path)
        kind = direction_of(path)
        if kind == "aaf":
            self._premiere_aaf(path, from_episode=True)
        elif kind == "xml":
            self._ep_launch_aaf(path)
        else:
            messagebox.showerror(
                "Session Converter",
                "{} is not a Pro Tools session, an AAF or a Premiere "
                "project.".format(os.path.basename(path)))

    def _ep_launch_premiere(self):
        if self._ep_ready():
            self._premiere_aaf(from_episode=True)

    def _ep_launch_music(self):
        self._music_report(from_episode=True)

    def _ep_launch_aaf(self, chosen=None):
        """Pro Tools -> Premiere on the episode's session: as it was left, or
        pre-filled from the sources.  *chosen*: a file just picked.  One that
        isn't the session the saved setup is for opens with that setup kept,
        as REIMPORT does."""
        if not self._ep_ready():
            return
        ep = self._ep
        links = ep.setdefault("links", {})
        same = lambda a, b: os.path.normcase(os.path.abspath(a)) == \
            os.path.normcase(os.path.abspath(b))
        saved = EP.get_stage(ep, EP.STAGE_AAF)
        was = (saved or {}).get("aaf") or ""
        linked = EP.absp(ep, links.get("aaf"))
        aaf = chosen or (linked if linked and os.path.isfile(linked) else None)
        if saved and os.path.isfile(was) and (aaf is None or same(aaf, was)):
            # A setup saved before each microphone of a call got its own
            # camera has every camera on every microphone: put that right.
            from parsers import give_each_mic_its_camera
            _fixed = give_each_mic_its_camera(saved)
            if _fixed:
                print("AAF setup: {} source(s) of a shared call now use their "
                      "own camera instead of every camera of the call.".format(
                          len(_fixed)))
            self._ep_converter_used("aaf", was)
            self._open_session_data(saved)
            return
        if not aaf:
            # The episode's own Pro Tools session is what gets read: the
            # dialog opens on the one saved last.
            from aaf_workflow import PT_SOURCE_TYPES
            import music_report
            ptx = music_report.find_session(ep["root"], kinds=(".ptx",))
            aaf = filedialog.askopenfilename(
                title="Open the Pro Tools session (or an AAF)",
                initialdir=os.path.dirname(ptx) if ptx else ep["root"],
                initialfile=os.path.basename(ptx) if ptx else "",
                filetypes=PT_SOURCE_TYPES)
            if not aaf:
                return
            aaf = os.path.normpath(aaf)
        self._ep_open_aaf(aaf, keep=saved)

    def _ep_open_aaf(self, aaf, keep=None):
        """Pre-fill the setup from the sources and open Step 2 on *aaf*.
        *keep*: the setup saved for another session of this episode, which
        wins wherever it has something to say.

        Both need the AAF read, and a large Pro Tools export takes a couple
        of seconds to read -- long enough for a frozen window to look hung.
        So the first read happens off the UI thread; it is cached, and the
        pre-fill and Step 2 then reuse it."""
        if getattr(self, "_ep_aaf_opening", False):
            return                        # already on its way
        self._ep_aaf_opening = True
        btn = getattr(self, "_ep_aaf_btn", None)
        try:
            label = btn.cget("text")
            btn.config(text="OPENING…")
        except (AttributeError, tk.TclError):
            btn = None

        def _read():
            from parsers import parse_aaf_session
            try:
                parse_aaf_session(aaf)
            except Exception:
                pass                      # _aaf_load reads it again and says why
            self._ui(_open)

        def _open():
            self._ep_aaf_opening = False
            if btn is not None:
                try:
                    if not btn.winfo_exists():
                        return            # the user left the episode meanwhile
                    btn.config(text=label)
                except tk.TclError:
                    return
            setup = self._ep_aaf_setup_for(aaf)
            if keep:
                setup = self._ep_aaf_setup_over(setup, keep)
                # Its tracks may differ: ask, with the ones in use ticked.
                from parsers import is_pt_session
                self._aaf_pt_ask = is_pt_session(aaf)
            self._pending_aaf_setup = setup
            self._pending_aaf_saved_path = None
            self._pending_mark_saved = False
            before = getattr(self, "_aaf_data", None)
            self._aaf_load(aaf)
            # Linked once it has opened: a file that couldn't be read, or
            # whose tracks were cancelled, leaves the episode as it was.
            if getattr(self, "_aaf_data", None) is not before:
                self._ep_converter_used("aaf", aaf)

        threading.Thread(target=_read, daemon=True).start()

    @staticmethod
    def _ep_aaf_setup_over(fresh, saved):
        """*saved*, a setup made on another session of the episode, laid over
        *fresh*, the one worked out for the session being opened: every
        source the saved one knows keeps its cameras and sync, and a source
        new to this session keeps what was worked out for it."""
        saved = copy.deepcopy(saved)
        out = dict(fresh)
        for k, v in saved.items():
            was = fresh.get(k)
            if isinstance(v, dict) and isinstance(was, dict):
                out[k] = {**was, **v}
            elif k in ("video_paths", "audio_paths"):
                out[k] = list(v) + [p for p in was or [] if p not in v]
            else:
                out[k] = v
        # One camera now where the fresh setup had guessed several.
        for b in saved.get("assignments") or {}:
            for k in ("slot_counts", "extra_assignments"):
                if b not in (saved.get(k) or {}):
                    (out.get(k) or {}).pop(b, None)
        out["aaf"] = fresh["aaf"]
        from parsers import give_each_mic_its_camera
        give_each_mic_its_camera(out)
        return out

    def _ep_aaf_setup_for(self, aaf_path):
        """An AAF setup built from the sources: each Pro Tools source (a clip
        base name, which is the recording's file stem) gets the cameras of
        the episode source that owns that recording, and that recording as
        its reference audio; the episode's mix is the stereo mix.

        The episode's video and audio folders come too, as they are on the
        disk now: every camera and recording in them is in the pools to
        choose from, whether or not a source has claimed it."""
        from parsers import parse_aaf_session, get_clip_base_name
        ep = self._ep
        bases = []
        try:
            parsed = parse_aaf_session(aaf_path)
            for tr in parsed.get("tracks", []):
                for cl in tr.get("clips", []):
                    b = get_clip_base_name(cl.get("clip_name", ""))
                    if b and b not in bases:
                        bases.append(b)
        except Exception:
            parsed = None
        by_stem = {}
        for name, src in ep["sources"].items():
            for a in src.get("audio", []):
                by_stem[EP._stem_key(a)] = (name, src, a)
        video_paths, audio_paths = [], []
        assignments, slot_counts, extra, sync, track_map = {}, {}, {}, {}, {}
        for b in bases:
            hit = by_stem.get(EP._stem_key(b + ".x"))
            if not hit:
                continue
            name, src, rec = hit
            vids = [EP.absp(ep, v) for v in src.get("video", [])]
            for v in vids:
                if v not in video_paths:
                    video_paths.append(v)
            ref = EP.absp(ep, rec)
            if ref not in audio_paths:
                audio_paths.append(ref)
            if vids:
                assignments[b] = os.path.basename(vids[0])
                if len(vids) > 1:
                    slot_counts[b] = len(vids)
                    extra[b] = [os.path.basename(v) for v in vids[1:]]
            sync[b] = {"enabled": False, "audio_path": ref, "offset": "0.000",
                       "label": "", "state": "", "needs_sync": True, "locked": False}
            # A sync measured on an earlier AAF of the same session still
            # holds when the same camera and the same recording are in
            # play: the offset is between those two files.
            st = src.get("aaf_sync") or {}
            same_cam = bool(vids) and st.get("video") == src.get("video", [None])[0]
            same_ref = st.get("audio") == rec
            if st and same_cam and same_ref and (st.get("state") or st.get("enabled")):
                sync[b].update({k: st.get(k, sync[b].get(k)) for k in
                                ("offset", "enabled", "state", "locked", "label",
                                 "needs_sync", "drift")})
            if src.get("track_map"):
                track_map[b] = list(src["track_map"])
        there = EP.folder_media(ep)
        claimed = {os.path.normcase(EP.absp(ep, v))
                   for src in ep["sources"].values() for v in src.get("video", [])}
        loose = [v for v in there["video"] if os.path.normcase(v) not in claimed]
        # One microphone in the whole episode, and it has no camera: the
        # cameras nobody has claimed can only be filming it.
        mics = [b for b in sync]
        if (len(ep["sources"]) == 1 and len(mics) == 1 and loose
                and mics[0] not in assignments):
            b = mics[0]
            assignments[b] = os.path.basename(loose[0])
            if len(loose) > 1:
                slot_counts[b] = len(loose)
                extra[b] = [os.path.basename(v) for v in loose[1:]]
        _have = {os.path.normcase(p) for p in video_paths}
        video_paths += [v for v in there["video"] if os.path.normcase(v) not in _have]
        _have = {os.path.normcase(p) for p in audio_paths}
        audio_paths += [a for a in there["audio"] if os.path.normcase(a) not in _have]
        mix = EP.absp(ep, ep.get("links", {}).get("mix"))
        if not (mix and os.path.isfile(mix)):
            mix = there["mix"]            # bounced since the episode was read
        if mix and os.path.isfile(mix) and os.path.normcase(mix) not in {
                os.path.normcase(p) for p in audio_paths}:
            audio_paths.append(mix)
        setup = {"version": 2, "aaf": os.path.abspath(aaf_path),
                 "video_paths": video_paths, "audio_paths": audio_paths,
                 "assignments": assignments, "slot_counts": slot_counts,
                 "extra_assignments": extra, "sync": sync,
                 "mix_path": mix if mix and os.path.isfile(mix) else "",
                 "track_map": track_map}
        # A call's microphones each get their own camera, not all of them.
        from parsers import give_each_mic_its_camera
        give_each_mic_its_camera(setup)
        setup["grouping"] = ("custom" if any(n > 1 for n in slot_counts.values())
                             else "by_source")
        return setup
