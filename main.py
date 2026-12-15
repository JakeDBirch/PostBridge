import os
import difflib
import keys
import script_check
import script_normalize
from utils import app_state_dir as _app_state_dir
import sys
import re
import json
import bisect
import hashlib
import threading
import queue
import subprocess
import tempfile
import time
from concurrent.futures import (ThreadPoolExecutor,
                                wait as _fut_wait, FIRST_COMPLETED,
                                as_completed as _fut_as_completed)

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# Check for dependencies
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except ImportError:
    HAS_DND = False

# Availability only — main.py never references WhisperModel, it just gates
# UI on the flag.  Importing the symbol here dragged in ctranslate2 -> torch
# (~2.5 s) as the 27th line of the entry-point module, i.e. before config,
# utils, parsers, gui_components or engines, and long before Tk existed.
# find_spec locates the module without executing it.  engines.py owns the
# real (lazy) import; see the note there.
import importlib.util as _importlib_util
HAS_WHISPER = _importlib_util.find_spec("faster_whisper") is not None

try:
    import aaf2
    HAS_AAF = True
except ImportError:
    HAS_AAF = False

# Streaming-merge diagnostics — when True, each Whisper segment emit
# and each render tick is logged as a JSON line to _pq_stream.log next
# to main.py.  Off by default; flip to True locally to inspect what
# the tiny/main streaming buffers and user-edit spans are doing.
# Never commit this set to True.
_PQ_STREAM_DIAG = False

# Import our custom modules!
from config import *
from config import _SANS
from utils import (basename, secs_tc, tc_secs, is_video, is_audio, is_media,
                   MEDIA_EXTS, VIDEO_EXTS, parse_dnd, run_hidden)
from parsers import (parse_script, DEFAULT_DOC_TITLE, parse_pt_session_text, dedupe_pt_tracks,
                     match_pt_clip_to_media, get_clip_base_name,
                     parse_aaf_session, match_source_to_video,
                     detect_sync_offset, verify_sync_at_offset,
                     is_plain_script, parse_plain_script)
from gui_components import VoBin, MediaPool, _SlimScrollbar, _FlatDropdown, _FlatProgressBar
import engines
import monolog
from sync_preview import SyncPreviewDialog
from aaf_workflow import AafWorkflowMixin
from pq_workflow import PqWorkflowMixin
from episode import read_pq_session
from episode_workflow import EpisodeWorkflowMixin
from music_report_view import MusicReportMixin
from premiere_view import PremiereAafMixin
from session_converter_view import SessionConverterMixin
from refine import RefineMixin, DraftLine, lines_past, pulls_past


def _tx_count_chars(tx, a, b):
    """Wrap Text.count(a, b, 'chars') so callers always get an int.

    Python 3.14's Tk shipped a behaviour change: Text.count() returns
    None instead of (0,) when the two indices are equal (empty range).
    Older releases returned a 1-tuple unconditionally.  Treat None as
    zero and unwrap the tuple form."""
    try:
        r = tx.count(a, b, "chars")
    except tk.TclError:
        return 0
    if r is None:
        return 0
    if isinstance(r, (tuple, list)):
        return int(r[0]) if r else 0
    return int(r)

def _tx_count_displaylines(tx, a, b):
    """Same wrapper as _tx_count_chars but for display lines (post
    word-wrap).  Used by the streaming render's scroll preservation:
    capture the number of display lines above the viewport, restore
    with yview_scroll so the user stays the same DISTANCE from the
    top regardless of how much content gets appended below.  Returns
    0 on any failure or for empty ranges (e.g. caller was at top)."""
    try:
        r = tx.count(a, b, "displaylines")
    except tk.TclError:
        return 0
    if r is None:
        return 0
    if isinstance(r, (tuple, list)):
        return int(r[0]) if r else 0
    return int(r)


class App(EpisodeWorkflowMixin, AafWorkflowMixin, PqWorkflowMixin, RefineMixin,
          MusicReportMixin, PremiereAafMixin, SessionConverterMixin,
          TkinterDnD.Tk if HAS_DND else tk.Tk):

    # ── Status display maps (single source of truth) ────────────────
    # Class-level so any code path that renders a status label uses
    # THE SAME copy — no risk of surgical-patch helpers drifting out
    # of sync with _step4's build-time copy.  Colour aliases (SUCCESS,
    # WARN, etc.) live at module scope, imported when this class is
    # defined, so the maps here can reference them safely.
    STATUS_COLOR = {
        "ok":             SUCCESS,
        "direct":         SUCCESS,
        "manual":         SUCCESS,
        "low_confidence": WARN,
        "no_match":       ERR,
        "no_quote":       SUB,
        "error":          ERR,
        "no_file":        ERR,
        "not_run":        SUB,
        "cancelled":      SUB,
        "provisional":    INFO,
        "transcribing":   INFO,
    }
    STATUS_LABEL = {
        "ok":             "✓  matched",
        "direct":         "✓  matched",
        "manual":         "✓  adjusted",
        "low_confidence": "⚠  low confidence",
        "no_match":       "✗  no match",
        "no_quote":       "–  no quote text",
        "error":          "✗  error",
        "no_file":        "✗  no file assigned",
        "not_run":        "–  not run",
        "cancelled":      "–  cancelled",
        "provisional":    "…  provisional",
        "transcribing":   "⧗  transcribing…",
    }

    # ── Status-bucket sets (single source of truth) ─────────────────
    # OK_STATUSES: auto-matched by the pipeline — count in the OK
    #   bucket at the top of Step 4.  Excludes "manual" because the
    #   user's edit changed it from an auto match to a hand-adjusted
    #   one; the OK bucket tracks the pipeline's own hit rate.
    # REVIEW_STATUSES: rows the user needs to look at (matched
    #   nothing, low confidence, errored out, not yet run).
    # SUCCESS_STATUSES: any status representing a resolved row —
    #   used by _make_status_popup to decide whether a right-click
    #   status change should also un-accept the row.  Includes
    #   "manual" because a hand-adjusted row is still resolved.
    # Semantically distinct — keep both.  Previously they were
    # inline tuples that drifted:  _decrement_confirmed included
    # "manual" in the OK bucket while _increment_confirmed didn't,
    # so un-accepting a "manual" row was inflating _ok_count.
    OK_STATUSES      = ("ok", "direct")
    REVIEW_STATUSES  = ("no_match", "error", "low_confidence", "not_run")
    SUCCESS_STATUSES = frozenset(("ok", "direct", "manual"))

    def __init__(self):
        super().__init__()
        self.title("PostBridge")
        self.configure(bg=BG)
        # Window / taskbar icon.  The packaged .app and .exe carry their own
        # (PostBridge.spec); this covers dialogs and runs from source.
        try:
            _icon = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "assets", "icon", "PostBridge.png")
            if os.path.isfile(_icon):
                self._app_icon = tk.PhotoImage(file=_icon)
                self.iconphoto(True, self._app_icon)
        except tk.TclError:
            pass
        self.resizable(True, True)
        self.minsize(960, 700)
        # Windows starts maximised, which throws away whatever geometry
        # _center computed — so on that path we skip _center entirely to
        # avoid its update_idletasks(), which used to MAP an empty
        # 200x200 window and force a paint before the header, home, etc.
        # were built.  User saw ~250 ms of blank window at every launch.
        if sys.platform == "win32":
            self.state("zoomed")
        else:
            self._center(1440, 1000)

        self._init_styles()

        # State
        self.workflow              = None
        self._export_fmt           = None   # "aaf" or "xml", chosen at Step 5 for script_session
        self._current_session_file = None   # path of the last Save / Save As target
        self._restore_s4           = False  # True only when explicitly opened via OPEN
        self._assembly             = None   # open AssemblyWindow, if any
        self.tokens     = []
        self.parts      = []
        self.pulls      = []
        self.vo_blocks  = []
        self._monolog   = False   # plain script: one raw read, cut by monolog.py
        self.doc_title  = ""
        self.bins       = {}    
        self.vo_bins    = {}    
        self.results    = []    
        self._cancel    = threading.Event()
        self._aaf_data  = None

        # Thread-safe UI queue — Python 3.14 no longer allows self.after() from
        # background threads, so workers post callbacks here and the main thread
        # drains the queue every 20 ms via _pump_ui().
        self._ui_q = queue.Queue()
        self._pump_ui()

        self.seq_name   = tk.StringVar()
        self.out_path   = tk.StringVar()
        self.gap_var    = tk.DoubleVar(value=DEFAULT_GAP)
        # Default fades, seconds: fade_var the crossfade where two clips
        # butt, the other two a fade in after silence and out before it.
        self.fade_var     = tk.DoubleVar(value=DEFAULT_FADE)
        self.fade_in_var  = tk.DoubleVar(value=DEFAULT_FADE)
        self.fade_out_var = tk.DoubleVar(value=DEFAULT_FADE)
        self.pad_var    = tk.IntVar(value=PAD_SECS)

        self._load_prefs()
        # Apply the user's saved Whisper model preference (if any) before
        # any transcription kicks off.  Without this, the engine would
        # fall back to the WHISPER_MODEL config default and ignore the
        # choice the user made in Settings on the previous session.
        _saved_model = self._prefs.get("whisper_model")
        if _saved_model:
            engines.set_active_model(_saved_model)
        # Seed bundled tiny into the persistent cache and kick off a
        # background download of base + small.  The installer ships
        # only tiny to stay slim; this populates the practical CPU
        # choices the user can pick from the dropdown without the
        # user paying a wait on their first selection.  Failures
        # (offline, partial download) are silent — faster-whisper
        # will simply retry the next time the user picks one.
        try:
            engines._seed_bundled_models()
        except Exception:
            pass
        # No background prefetch: only tiny is bundled / seeded.
        # Any other model size downloads on demand the first time
        # the user actually picks it in the model picker.
        self._header()
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True, padx=44, pady=(0, 14))

        # Global keyboard shortcuts — active on every screen
        self.bind_all(keys.seq("<Control-s>"),       lambda e: self._quick_save(self._footer_save_btn))
        # Caps Lock turns Ctrl+s into Ctrl+S: Save As only with Shift held.
        self.bind_all(keys.seq("<Control-S>"),       lambda e: self._save_as()
                      if e.state & 0x0001 else
                      self._quick_save(self._footer_save_btn))
        self.bind_all(keys.seq("<Control-o>"),       lambda e: self._open_session())
        self.bind_all(keys.seq("<Control-O>"),       lambda e: self._open_session())
        # Quit, from any window: the same path as the title bar's X, so
        # the unsaved-work and running-transcription prompts still ask.
        self.bind_all(keys.seq("<Control-q>"),       self._quit_key)
        self.bind_all(keys.seq("<Control-Q>"),       self._quit_key)
        if keys.IS_MAC:
            # The application menu's Quit (and the Dock's) take the same
            # path, so they ask about unsaved work too.
            try:
                self.createcommand("tk::mac::Quit", self._quit_key)
            except tk.TclError:
                pass
        # Step 4 <-> Assembly, like Pro Tools' Edit / Mix toggle (the
        # Assembly window handles its own Ctrl+= to come back here).
        self.bind_all(keys.seq("<Control-equal>"),   lambda e: self._step4_to_assembly())

        # Unsaved-work guard — signature of the last-saved (or freshly
        # loaded) state.  _on_app_close compares it to the live state and
        # prompts to save when they differ.
        self._saved_signature = None
        self.protocol("WM_DELETE_WINDOW", self._on_app_close)

        self._home()

    def _ui(self, cb):
        """Post cb onto the main-thread UI queue. Safe to call from any thread."""
        self._ui_q.put(cb)

    def _pump_ui(self):
        """Drain up to 20 queued callbacks per tick to avoid blocking the event loop."""
        try:
            for _ in range(20):
                cb = self._ui_q.get_nowait()
                try:
                    cb()
                except Exception as e:
                    # Background work can outlast its screen, and a widget that
                    # went with it is no fault.  Anything else is reported as Tk
                    # reports its own callbacks' errors: dropped here, a crash
                    # building a screen left it blank, with no word why.
                    if not (isinstance(e, tk.TclError) and (
                            "invalid command name" in str(e)
                            or "bad window path name" in str(e))):
                        self.report_callback_exception(*sys.exc_info())
        except queue.Empty:
            pass
        self.after(20, self._pump_ui)

    def _center(self, w, h):
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        # Use requested size or 85% of screen, whichever is smaller
        w = min(w, int(sw * 0.85))
        h = min(h, int(sh * 0.85))
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.geometry("{}x{}+{}+{}".format(w, h, x, y))

    def _init_styles(self):
        """Configure ttk styles for dark-theme widgets."""
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Dark.TCombobox",
            fieldbackground=SURF2,
            background=SURF2,
            foreground=TEXT,
            bordercolor=BORDER,
            arrowcolor=TEXT,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", SURF2), ("!disabled", SURF2)],
            foreground=[("readonly", TEXT), ("!disabled", TEXT)],
            arrowcolor=[("readonly", TEXT), ("!disabled", TEXT)],
        )
        # Modern slim scrollbars (dark theme, no chunky 90s look)
        style.configure(
            "Dark.Vertical.TScrollbar",
            background=SURF2,
            troughcolor=SURF3,
            bordercolor=BORDER,
            arrowcolor=SUB,
            width=10,
        )
        style.configure(
            "Dark.Horizontal.TScrollbar",
            background=SURF2,
            troughcolor=SURF3,
            bordercolor=BORDER,
            arrowcolor=SUB,
        )
        style.map(
            "Dark.Vertical.TScrollbar",
            background=[("active", SURF2), ("pressed", ACCENT)],
        )
        style.map(
            "Dark.Horizontal.TScrollbar",
            background=[("active", SURF2), ("pressed", ACCENT)],
        )

    def _header(self):
        tk.Frame(self, bg=ACCENT, height=6).pack(fill="x")
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=36, pady=(10, 8))

        # ── Left: persistent action buttons (Home / Save / Save As / Open) ─────
        btn_frame = tk.Frame(bar, bg=BG)
        btn_frame.pack(side="left")
        self._btn(btn_frame, "\u2302 HOME", self._home,
                  small=True).pack(side="left", padx=(0, 10))
        self._footer_save_btn = [None]
        def _hdr_save():
            self._quick_save(self._footer_save_btn)
        _fsb = self._btn(btn_frame, "SAVE", _hdr_save, small=True)
        _fsb.pack(side="left", padx=(0, 4))
        self._footer_save_btn[0] = _fsb
        self._btn(btn_frame, "SAVE AS", self._save_as,
                  small=True).pack(side="left", padx=(0, 4))
        self._btn(btn_frame, "OPEN",    self._open_session,
                  small=True).pack(side="left")

        # ── Right: MeatEater logo ─────────────────────────────────────────────
        # Must be packed before the expanding center frame.
        self._logo_photo = None
        _script_dir = os.path.dirname(os.path.abspath(__file__))
        _assets = os.path.join(_script_dir, "assets")
        logo_frame = tk.Frame(bar, bg=BG)
        logo_frame.pack(side="right")
        # Cached pre-sized logo — the source PNG is ~35 KB @ 2000x375;
        # loading the full thing into a PhotoImage and then subsampling
        # it 7x down measured 68 ms on this machine, purely to throw
        # away 7/8 of the pixels.  Cache the already-subsampled image
        # (~1.7 KB) once per source-mtime and reload that instead:
        # 3.3 ms cold, ~20x cheaper.  Uses only tkinter — no PIL
        # dependency.  Cache lives beside the user's other PostBridge
        # temp state.
        _cache_dir = os.path.join(tempfile.gettempdir(), "postbridge_ui")
        try:
            os.makedirs(_cache_dir, exist_ok=True)
        except Exception:
            _cache_dir = None
        from tkinter import PhotoImage
        for _name in ("ME_HortLogo_OrgWht.png",
                      "meateater_logo.png",
                      "channels4_profile-d0f26706-7f7c-46be-b8be-cd47fd3401bf.png"):
            _path = os.path.join(_assets, _name)
            if not os.path.isfile(_path):
                continue
            try:
                _cache_path = None
                if _cache_dir:
                    _mt = int(os.path.getmtime(_path))
                    _cache_path = os.path.join(
                        _cache_dir,
                        "{}_h50_mt{}.png".format(
                            os.path.splitext(_name)[0], _mt))
                # Fast path: load the pre-sized cache if it exists.
                if _cache_path and os.path.isfile(_cache_path):
                    try:
                        self._logo_photo = PhotoImage(file=_cache_path)
                        tk.Label(logo_frame, image=self._logo_photo,
                                 bg=BG).pack()
                        break
                    except Exception:
                        # fall through to full decode
                        self._logo_photo = None
                # Slow path: decode full image, subsample, write cache.
                self._logo_photo = PhotoImage(file=_path)
                _h = self._logo_photo.height()
                if _h > 50:
                    div = max(1, _h // 50)
                    self._logo_photo = self._logo_photo.subsample(div, div)
                if _cache_path:
                    try:
                        self._logo_photo.write(_cache_path, format="png")
                    except Exception:
                        pass
                tk.Label(logo_frame, image=self._logo_photo, bg=BG).pack()
                break
            except Exception:
                pass
        if self._logo_photo is None:
            tk.Label(logo_frame, text="MEATEATER",
                     font=("Courier New", 9, "bold"),
                     bg=BG, fg=ACCENT).pack()

        # ── Center: PostBridge title + subtitle ───────────────────────────────
        brand_frame = tk.Frame(bar, bg=BG)
        brand_frame.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(brand_frame, bg=BG)
        inner.pack(expand=True)   # centers within the remaining space

        # "POST" orange + "BRIDGE" white, mirroring the MEAT/EATER split
        title_row = tk.Frame(inner, bg=BG)
        title_row.pack()
        tk.Label(title_row, text="POST",
                 font=(_SANS, 18, "bold"), bg=BG, fg=ACCENT, padx=0).pack(side="left")
        tk.Label(title_row, text="BRIDGE",
                 font=(_SANS, 18, "bold"), bg=BG, fg=TEXT, padx=0).pack(side="left")

        tk.Label(inner, text="audio/video post-production bridge",
                 font=(_SANS, 9, "italic"), bg=BG, fg=SUB, pady=0).pack()

        _dep_warnings = []
        if not HAS_WHISPER:
            _dep_warnings.append("pip install faster-whisper")
        if not HAS_DND:
            _dep_warnings.append("pip install tkinterdnd2")
        if _dep_warnings:
            tk.Label(inner,
                     text="  [" + "  \u00b7  ".join(_dep_warnings) + "]",
                     font=("Courier New", 9), bg=BG, fg=WARN).pack(pady=(3, 0))

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=36)

    def _clear(self, keep_assembly=False):
        """Take the screen down for the next one.  `keep_assembly`: Step 4
        rebuilding its own cards, which the Assembly window stays open
        across (it is told to refresh once they are built)."""
        # Flush any pending Step 4 state write before the screen goes
        # away.  _s4_save coalesces rapid edits behind a short timer;
        # every navigation lands here, so this is the universal
        # commit point.
        try:
            self._s4_save_flush()
            self._ep_save_flush()
        except Exception:
            pass
        # The Assembly window is a view of Step 4's cards, which go with
        # the screen -- unless Step 4 is only rebuilding them.
        if self._assembly is not None and not keep_assembly:
            self._assembly.close()
        # The wheel's handler stays (see _wheel_route): it finds the
        # scrolling frame under the pointer, and another window's frame
        # -- the script window's -- outlives this screen.
        # <x>/<X> are Step 4's "toggle IGNORE on the active card"
        # shortcut (bound via bind_all in _step4).  They were never
        # unbound here, so after visiting Step 4 once they stayed live
        # on every later screen, firing a stale _s4_active_toggle
        # against a card the user can no longer see.
        for key in ("<Control-z>", "<Control-Z>",
                    "<Control-Shift-z>", "<Control-Shift-Z>",
                    "<x>", "<X>"):
            try:
                self.unbind_all(keys.seq(key))
            except Exception:
                pass
        self._s4_active_toggle = None
        # Cancel debounced callbacks owned by the outgoing screen so a
        # pending after() can't fire against widgets we're about to
        # destroy.
        for _attr in ("_pq_search_after_id", "_pq_layout_resize_after"):
            _id = getattr(self, _attr, None)
            if _id is not None:
                try: self.after_cancel(_id)
                except Exception: pass
                setattr(self, _attr, None)
        for w in self.body.winfo_children(): w.destroy()

    # ── Model picker (inline dropdown widgets) ─────────────────────────────

    # Static description of every Whisper model.  Surfaced via the "?"
    # button next to each inline picker; previously lived in the modal
    # Settings dialog.  Keeping it here so all three pickers stay in
    # sync — every workflow shows the same table.
    _MODEL_INFO = [
        ("tiny",
         "39 M",   "~32× real-time", "~150 MB",
         "Draft quality.  Useful for fast first-pass on slow CPUs."),
        ("base",
         "74 M",   "~16× real-time", "~250 MB",
         "Fast and reasonably accurate.  Strong CPU choice."),
        ("small",
         "244 M",  "~6× real-time",  "~600 MB",
         "Default.  Balanced speed and accuracy on most hardware."),
        ("medium",
         "769 M",  "~2× real-time",  "~1.5 GB",
         "Higher accuracy.  Slow on CPU; comfortable on GPU."),
        ("large-v3",
         "1.55 B", "~1× real-time",  "~3 GB",
         "Best accuracy.  Practical mainly with GPU acceleration."),
    ]
    _MODEL_SIZES = [m[0] for m in _MODEL_INFO]

    def _build_model_picker(self, parent, bg=None):
        """Return a Frame containing 'Model:' + dropdown + '?' button.

        Wires the dropdown to apply the choice immediately (with the
        busy-transcription gate) and registers the resulting widget on
        self so _refresh_model_indicators() can update it after an
        external change.  Used in PQ project view, PQ session view and
        Script -> Session step 2.
        """
        if bg is None:
            bg = BG
        row = tk.Frame(parent, bg=bg)
        tk.Label(row, text="Model:", font=FB, bg=bg, fg=SUB
                 ).pack(side="left", padx=(0, 4))
        var = tk.StringVar(value=engines.get_active_model_size())
        opt = tk.OptionMenu(row, var, *self._MODEL_SIZES)
        # Fix the dropdown to a single width regardless of which model
        # is selected — without this the picker shrinks for "tiny" and
        # grows for "large-v3", causing the whole row to jitter on
        # change.  9 chars comfortably fits "large-v3" plus the chevron.
        opt.config(font=FB, bg=SURF2, fg=TEXT,
                    activebackground=ACCENT, activeforeground=TEXT,
                    highlightthickness=0, bd=0, padx=8, pady=2,
                    cursor="hand2", width=9, anchor="w",
                    indicatoron=True)
        opt["menu"].config(font=FB, bg=SURF2, fg=TEXT,
                            activebackground=ACCENT,
                            activeforeground=TEXT, bd=0)
        opt.pack(side="left")

        help_lbl = tk.Label(row, text="?", font=FBT,
                             bg=bg, fg=SUB, cursor="hand2",
                             padx=6, pady=2)
        help_lbl.pack(side="left")
        help_lbl.bind("<Enter>",
                       lambda e, w=help_lbl: w.config(fg=ACCENT))
        help_lbl.bind("<Leave>",
                       lambda e, w=help_lbl: w.config(fg=SUB))
        help_lbl.bind("<Button-1>",
                       lambda e: self._show_model_help())

        # Trace the dropdown — every user change runs through the gate.
        # We use a flag to prevent the trace re-firing when we revert
        # the var (e.g. user clicked BACK on the busy-swap dialog).
        guard = {"in_revert": False}

        def _on_change(*_):
            if guard["in_revert"]:
                return
            new_choice = var.get()
            if not new_choice or new_choice == engines.get_active_model_size():
                return
            old_choice = engines.get_active_model_size()
            if self._is_transcription_running():
                decision = self._prompt_busy_model_swap(
                    self, new_choice, old_choice)
                if decision == "back":
                    # Revert dropdown to the still-active model.
                    guard["in_revert"] = True
                    try:
                        var.set(old_choice)
                    finally:
                        guard["in_revert"] = False
                    return
                if decision == "cancel_current":
                    self._request_cancel_active_transcriptions()
            engines.set_active_model(new_choice)
            self._prefs["whisper_model"] = new_choice
            self._save_prefs()
            self._refresh_model_indicators()
            self._refine_model_changed()

        var.trace_add("write", _on_change)

        # Register the var on self so _refresh_model_indicators can
        # sync it after an external change (currently no external
        # changers, but future progressive-transcribe code may flip
        # the model briefly to tiny).
        if not hasattr(self, "_model_picker_vars"):
            self._model_picker_vars = []
        self._model_picker_vars.append(var)
        return row

    def _show_model_help(self):
        """Pop a non-modal-feeling help dialog explaining each Whisper
        model size.  Triggered by the '?' button on every inline picker."""
        win = tk.Toplevel(self)
        win.title("Whisper Models")
        win.configure(bg=BG)
        win.transient(self); win.grab_set()
        win.resizable(False, False)

        hdr = tk.Frame(win, bg=ACCENT, padx=16, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Whisper Model Sizes",
                 font=FBT, bg=ACCENT, fg="#1c1c1c").pack(anchor="w")

        body = tk.Frame(win, bg=BG, padx=20, pady=14)
        body.pack(fill="both", expand=True)

        tk.Label(body,
                 text=("Larger = more accurate but slower.  "
                       "Speeds are CPU; GPU is ~5–15× faster."),
                 font=FB, bg=BG, fg=SUB,
                 justify="left", wraplength=900
                 ).pack(anchor="w", pady=(0, 14))

        tbl = tk.Frame(body, bg=BG)
        tbl.pack(fill="x", pady=(0, 8))
        for col, txt in enumerate(
                ["Model", "Params", "Speed (CPU)",
                 "RAM / VRAM", "Notes"]):
            tk.Label(tbl, text=txt,
                     font=("Courier New", 10, "bold"),
                     bg=BG, fg=SUB, anchor="w"
                     ).grid(row=0, column=col, sticky="w",
                            padx=(0, 14), pady=(0, 6))
        # Generous row padding (10 px each side) keeps the wrapped
        # 2-line notes visually separated from the next row's notes.
        # Without this they butt right against each other and read as
        # one continuous block of text.
        _row_pady = (10, 10)
        for r, (sz, p, sp, mem, note) in enumerate(
                self._MODEL_INFO, start=1):
            tk.Label(tbl, text=sz,
                     font=("Courier New", 11, "bold"),
                     bg=BG, fg=ACCENT, anchor="nw"
                     ).grid(row=r, column=0, sticky="nw",
                            padx=(0, 14), pady=_row_pady)
            for i, val in enumerate([p, sp, mem], start=1):
                tk.Label(tbl, text=val, font=FB, bg=BG, fg=TEXT,
                         anchor="nw"
                         ).grid(row=r, column=i, sticky="nw",
                                padx=(0, 14), pady=_row_pady)
            tk.Label(tbl, text=note, font=FB, bg=BG, fg=SUB,
                     anchor="nw", justify="left", wraplength=480
                     ).grid(row=r, column=4, sticky="nw",
                            pady=_row_pady)

        tk.Label(body,
                 text=("Bundled: tiny, base, small.  "
                       "Medium and large-v3 download on first use."),
                 font=FB, bg=BG, fg=SUB,
                 justify="left", wraplength=900
                 ).pack(anchor="w", pady=(8, 0))

        nav = tk.Frame(win, bg=BG)
        nav.pack(fill="x", padx=20, pady=(0, 14))
        self._btn(nav, "CLOSE", win.destroy, width=14
                  ).pack(side="right")
        win.bind("<Escape>", lambda e: win.destroy())

        # Wider default so the notes column has room to breathe instead
        # of wrapping every line.  Caller can drag tighter if they want.
        self._center_dialog(win, 1080, 420)

    def _is_transcription_running(self, refine=True):
        """Return True if any transcription is currently in flight.
        Used to gate the Settings dialog model swap — applying a new
        model mid-transcription can segfault the CTranslate2 backend
        (confirmed crash with small -> tiny swap on GPU).  `refine=False`
        leaves out the second pass, whose draft stands if it is stopped."""
        # Pull Quotes: wherever its sessions are now -- a run outlives the
        # project view it was started from.
        if self._pq_running_sessions():
            return True
        # Script -> Session: tracked by the global busy flag the
        # reconcile launcher sets (see _start_reconcile / _finish_reconcile).
        if getattr(self, "_reconcile_busy", False):
            return True
        if refine and self._refine_running():
            return True
        return False

    def _prompt_busy_model_swap(self, parent, new_choice, current_choice):
        """Three-button modal shown when the user applies a model change
        while a transcription is in flight.  Returns one of:

            "back"           — don't change anything; close settings
            "apply_next"     — apply on next transcription only; let
                                the current one keep using its model
            "cancel_current" — request cancellation of in-flight work,
                                then apply the new model now
        """
        win = tk.Toplevel(parent)
        win.title("Transcription in Progress")
        win.configure(bg=BG)
        win.transient(parent); win.grab_set()
        win.resizable(False, False)

        hdr = tk.Frame(win, bg=WARN, padx=16, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="⚠   Transcription in Progress",
                 font=FBT, bg=WARN, fg="#1c1c1c").pack(anchor="w")

        body = tk.Frame(win, bg=BG, padx=20, pady=14)
        body.pack(fill="both", expand=True)
        tk.Label(body,
                 text=("A transcription is running with '{}'.\n"
                       "How do you want to switch to '{}'?".format(
                           current_choice, new_choice)),
                 font=FB, bg=BG, fg=TEXT, justify="left",
                 wraplength=540).pack(anchor="w", pady=(0, 12))

        result = {"choice": "back"}

        def _pick(c):
            result["choice"] = c
            win.destroy()

        # All three buttons pack right-aligned in one tight group with
        # uniform 8 px gaps.  Reading from left to right:
        #   BACK   APPLY ON NEXT RUN   CANCEL & APPLY NOW
        nav = tk.Frame(win, bg=BG)
        nav.pack(fill="x", padx=20, pady=(0, 14))
        _W = 18
        self._btn(nav, "CANCEL & APPLY NOW",
                  lambda: _pick("cancel_current"),
                  color=ERR, width=_W
                  ).pack(side="right")
        self._btn(nav, "APPLY ON NEXT RUN",
                  lambda: _pick("apply_next"),
                  color=ACCENT, width=_W
                  ).pack(side="right", padx=(0, 8))
        self._btn(nav, "BACK", lambda: _pick("back"),
                  width=_W).pack(side="right", padx=(0, 8))
        win.bind("<Escape>", lambda e: _pick("back"))

        win.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        ww = max(620, win.winfo_reqwidth())
        wh = max(320, win.winfo_reqheight())
        win.geometry("{}x{}+{}+{}".format(
            ww, wh,
            px + max(0, (pw - ww) // 2),
            py + max(0, (ph - wh) // 2)))
        self.wait_window(win)
        return result["choice"]

    def _request_cancel_active_transcriptions(self):
        """Best-effort cancellation of every in-flight transcription.

        Script -> Session: signals self._cancel, which the reconcile
        workers poll regularly and bail out within seconds.

        Pull Quotes: sets a per-session threading.Event that's polled
        between Whisper segments inside engines.transcribe_clip_verbatim
        and transcribe_session_per_track.  CTranslate2's C++ decode
        can't be interrupted mid-segment, so the user sees up to ~5-15 s
        of lag (one segment) on cancel — but the GPU is freed and the
        worker exits cleanly with no transcript saved.
        """
        for s in self._pq_running_sessions():
            self._pq_cancel_transcription(s)
        if getattr(self, "_reconcile_busy", False):
            try:
                self._cancel.set()
            except Exception:
                pass
        self._refine_stop()

    def _refresh_model_indicators(self):
        """Push the active model name into every visible picker dropdown.
        Safe to call when none exist."""
        name = engines.get_active_model_size()
        for var in getattr(self, "_model_picker_vars", []):
            try:
                if var.get() != name:
                    var.set(name)
            except tk.TclError:
                pass

    def _show_settings_dialog(self):
        """Backwards-compat shim — kept in case anything still calls
        the old modal entry point.  The inline dropdown pickers
        replaced it; this just opens the help popup instead."""
        self._show_model_help()

    def _home(self):
        # A stage of the open episode keeps what was done on it.
        self._ep_amend_stage()
        # Reset session-specific state so a new workflow starts clean.
        # Halt any Pull Quotes playback before tearing down.
        try:
            self._pq_stop_playback()
        except Exception:
            pass
        self._current_session_file = None
        self._export_fmt           = None
        self._restore_s4           = False
        self.workflow              = None
        self._pending_results      = None
        # Clear AAF pool so re-entering the workflow starts blank
        self._aaf_video_paths = []
        self._aaf_audio_paths = []
        self._clear()
        tk.Frame(self.body, bg=BG, height=30).pack()

        tk.Label(self.body, text="Choose a workflow"
                 if getattr(self, "_ep", None) else "Start with a project",
                 font=FBT, bg=BG, fg=SUB).pack(pady=(0, 16))

        # The "Resume last project" row that used to sit here is gone.  It
        # opened the remembered script but always forced
        # workflow="script_session", so a project that was AAF or XML came
        # back as the wrong workflow.  Owner's call was to drop it rather
        # than fix it — OPEN in the header does the same job and takes the
        # workflow from the session file instead of assuming one.
        #
        # The `last_script` preference is still written, and still used by
        # _select_workflow to start the file dialog in the right folder.

        cards_frame = tk.Frame(self.body, bg=BG)
        cards_frame.pack(fill="x", padx=20)

        _TITLE_FONT = (_SANS, 15, "bold")
        _DESC_FONT  = (_SANS, 11)
        _ARR_FONT   = (_SANS, 20, "bold")
        hover_bg    = "#303030"

        # With no project loaded the home page is two doors into one; the
        # workflows follow once a project is open, and run on it.
        _ep = getattr(self, "_ep", None)
        if not _ep:
            workflows = [
                ("Load project folder",
                 "episode",
                 "Choose an episode's folder and say where its audio and "
                 "video are. PostBridge finds the interview recordings and "
                 "camera footage and carries them into every workflow. A "
                 "folder that already holds a project opens as it was left.",
                 True),
                ("Open project",
                 "open_project",
                 "Open a project's file (.pb_episode.json): its folders, "
                 "sources and every stage's saved work.",
                 True),
            ]
        else:
            workflows = [
                ("Project  \u2014  {}".format(_ep.get("title", "")),
                 "episode",
                 "The open project: its sources, cameras, folders and stages.",
                 True),
                ("Pull Quotes",
                 "pull_quotes",
                 "Transcribe interview sessions, browse the transcripts, and "
                 "copy passages as ready-to-paste [TOKEN in-out] blocks for "
                 "your script.",
                 HAS_WHISPER),
                ("Format Script",
                 "script_formatter",
                 "Build [PART], [VO] and [TOKEN in-out] blocks and copy them "
                 "into your script.",
                 True),
                ("Reconcile Script \u2192 Session",
                 "script_session",
                 "Whisper-reconcile a script and export as AAF or XML \u2014 "
                 "format is chosen at the export step.",
                 HAS_WHISPER),
                ("Session Converter",
                 "session_converter",
                 "Between Pro Tools and Premiere, either way: a Pro Tools "
                 "session (or an AAF from it) becomes an XML with its video "
                 "matched underneath, and a Premiere project becomes an AAF "
                 "of a sequence's audio.",
                 HAS_AAF),
                ("Music Report",
                 "music_report",
                 "Read the project's Pro Tools session or Premiere project "
                 "and list every APM track on its tracks, stems folded into "
                 "one, as rows ready to paste into APM's reporting sheet.",
                 True),
            ]
            other = tk.Frame(cards_frame, bg=BG)
            other.pack(fill="x", pady=(0, 10))
            tk.Label(other, text="Another project:", font=_DESC_FONT, bg=BG,
                     fg=SUB).pack(side="left", padx=(0, 10))
            self._btn(other, "LOAD PROJECT FOLDER\u2026", self._ep_start,
                      small=True).pack(side="left", padx=(0, 6))
            self._btn(other, "OPEN PROJECT\u2026", self._ep_open_project,
                      small=True).pack(side="left")
        _compact = bool(_ep)

        for title, wf_key, desc, available in workflows:
            card = tk.Frame(cards_frame, bg=SURF,
                            highlightbackground=BORDER, highlightthickness=1)
            card.pack(fill="x", pady=(0, 8 if _compact else 12))

            # Left accent stripe (always shown; brighter when available)
            stripe_color = ACCENT if available else BORDER
            tk.Frame(card, bg=stripe_color, width=4).pack(side="left", fill="y")

            inner = tk.Frame(card, bg=SURF)
            inner.pack(fill="x", padx=24, pady=11 if _compact else 20)

            left = tk.Frame(inner, bg=SURF)
            left.pack(side="left", fill="both", expand=True)

            title_lbl = tk.Label(left, text=title, font=_TITLE_FONT,
                                 bg=SURF, fg=TEXT if available else SUB, anchor="w")
            title_lbl.pack(anchor="w")

            desc_lbl = tk.Label(left, text=desc, font=_DESC_FONT,
                                bg=SURF, fg=SUB, justify="left",
                                wraplength=1150, anchor="w")
            desc_lbl.pack(anchor="w", pady=(5,0))

            arr_lbl = tk.Label(inner, text="\u2192", font=_ARR_FONT,
                               bg=SURF, fg=BORDER, padx=8)
            arr_lbl.pack(side="right", anchor="center")

            all_widgets = [card, inner, left, title_lbl, desc_lbl, arr_lbl]

            if not available:
                dep_lbl = tk.Label(left,
                                   text="\u26a0  missing dependencies \u2014 see header",
                                   font=_DESC_FONT, bg=SURF, fg=ERR, anchor="w")
                dep_lbl.pack(anchor="w", pady=(4,0))
                all_widgets.append(dep_lbl)
            else:
                def _enter(e, ws=all_widgets, c=card, a=arr_lbl):
                    for w in ws: w.config(bg=hover_bg)
                    c.config(highlightbackground=ACCENT)
                    a.config(fg=ACCENT)

                def _leave(e, ws=all_widgets, c=card, a=arr_lbl):
                    for w in ws: w.config(bg=SURF)
                    c.config(highlightbackground=BORDER)
                    a.config(fg=BORDER)

                def _click(e, k=wf_key):
                    self._select_workflow(k)

                for w in all_widgets:
                    w.bind("<Enter>", _enter)
                    w.bind("<Leave>", _leave)
                    w.bind("<Button-1>", _click)

        # Script Format Reference has moved to the Script Formatter workflow

    def _ai_prompt_text(self):
        """Return the AI reformatting prompt as a string (used by Script Formatter)."""
        return (
            "Reformat the following script for PostBridge.  Follow these "
            "rules exactly.\n\n"
            "ALL HEADERS USE BRACKETS AT COLUMN 0.  THREE TYPES:\n\n"
            "  [PART <name>]                          ← section marker\n"
            "  [VO <vo_id>]                           ← voice-over block\n"
            "  [<TOKEN> HH:MM:SS-HH:MM:SS]            ← interview pull\n\n"
            "OPTIONAL TOKEN DECLARATION BLOCK at the top of the script:\n\n"
            "  [TOKENS]\n"
            "  JENA\n"
            "  DON\n"
            "  [/TOKENS]\n\n"
            "  • Token names: UPPERCASE letters, digits, underscores "
            "(e.g. JOHN_SMITH).\n"
            "  • Tokens are auto-registered the first time they "
            "appear in a `[…]` header — the [TOKENS] block is optional.\n"
            "  • VO ids: PART_N_NARRATOR (e.g. PART_0_NARRATOR, "
            "PART_1_NARRATOR).\n\n"
            "BODY RULES:\n\n"
            "  • Header lines (anything in `[…]`) sit on a line of their own.\n"
            "  • The text under each header is the block's content.\n"
            "  • BLANK LINES inside a block ARE preserved as paragraph "
            "breaks — feel free to use them.\n"
            "  • The next block starts only when another `[…]` header "
            "appears.  Any other text is body.\n"
            "  • EVERY stretch of narration needs its own [VO] header, "
            "including narration that comes right after a pull.  Without "
            "one, it reads as more of the quote above it.\n"
            "  • A section heading like `Part 1: The Lake` becomes "
            "[PART Part 1: The Lake].  Keep the number in the name.\n"
            "  • VO ids follow the part: PART_1_NARRATOR throughout Part 1.  "
            "Do not leave `—` dividers or other rule lines; a [PART] or [VO] "
            "header replaces them.\n"
            "  • Every clip needs a pull header with timecodes.  If a clip has "
            "no timecodes, leave a line starting `// NEEDS TIMECODES:` and "
            "say so in your reply.  Never invent timecodes.\n"
            "  • Do not change the wording of any quote or narration, and do "
            "not put two different quotes on the same timecodes.\n"
            "  • Timecodes must be HH:MM:SS (zero-padded).  Use a "
            "single hyphen between in/out (no space).\n"
            "  • Comments: `// comment` from a whitespace-prefixed "
            "`//` to end-of-line is ignored.\n"
            "  • Speaker prefixes like `JORDAN:` inside a pull's body "
            "are decorative — they don't change parsing.\n\n"
            "EXAMPLE:\n\n"
            "Episode Title\n\n"
            "[PART Cold Open]\n\n"
            "[VO PART_0_NARRATOR]\n"
            "Narrator's lead-in.  Standard prose.\n\n"
            "Second paragraph still in the same VO block.\n\n"
            "[JENA 00:01:23-00:01:45]\n"
            "JORDAN: Tell me about the trip.\n"
            "JENA: We went out at four in the morning.  The water was glass.\n\n"
            "Second paragraph still in the same pull, separated by a blank "
            "line.\n\n"
            "[JENA 00:02:14-00:02:30]\n"
            "Next pull from the same session.\n\n"
            "[VO PART_0_NARRATOR]\n"
            "Narration after a pull gets a new [VO] header.\n\n"
            "[PART Part 1: The Trip]\n\n"
            "[VO PART_1_NARRATOR]\n"
            "The next section's narration.\n\n"
            "Please reformat the following script:\n\n"
            "[PASTE YOUR SCRIPT HERE]"
        )

    def _home_copy_ai_prompt(self):
        self.clipboard_clear()
        self.clipboard_append(self._ai_prompt_text())

    def _is_aaf_mode(self):
        """Return True when the current workflow/format requires AAF output."""
        if self.workflow == "script_aaf":
            return True
        if self.workflow == "script_session":
            return self._export_fmt == "aaf"
        return False

    def _select_workflow(self, key):
        self.workflow = key
        self._export_fmt = None   # reset any previous format choice
        if key == "open_project":
            self.workflow = None
            self._ep_open_project()
            return
        # With a project open, the workflows that have a place in it run
        # on it: its sessions, its script, its pool.
        if getattr(self, "_ep", None) and key in ("pull_quotes",
                                                  "script_session"):
            self.workflow = None
            (self._ep_launch_pq if key == "pull_quotes"
             else self._ep_launch_s2s)()
            return
        if key in ("script_aaf", "script_xml", "script_session"):
            _last = self._prefs.get("last_script", "")
            _init_dir = os.path.dirname(_last) if _last and os.path.isfile(_last) else None
            path = filedialog.askopenfilename(
                title="Open Script",
                initialdir=_init_dir,
                filetypes=[("Text", "*.txt"), ("All", "*.*")])
            if not path:
                self.workflow = None   # user cancelled — stay on home
                return
            self._load_script(path)
        elif key == "pt_xml":
            from aaf_workflow import PT_SOURCE_TYPES
            path = filedialog.askopenfilename(
                title="Open a Pro Tools session or an AAF",
                filetypes=PT_SOURCE_TYPES)
            if not path:
                self.workflow = None   # user cancelled — stay on home
                return
            self._aaf_load(path)
        elif key == "script_formatter":
            self._script_formatter()
        elif key == "pull_quotes":
            self._pq_open_home()
        elif key == "episode":
            self._ep_enter()
        elif key == "music_report":
            self._music_report()
        elif key == "session_converter":
            self._session_converter()

    def _tooltip(self, widget, text):
        """Attach a hover tooltip showing full text to any widget."""
        tip = [None]
        def _show(e):
            tip[0] = tk.Toplevel(widget)
            tip[0].overrideredirect(True)
            tip[0].geometry("+{}+{}".format(e.x_root + 14, e.y_root + 14))
            tk.Label(tip[0], text=text, font=FB,
                     bg=SURF3, fg=TEXT, padx=10, pady=5,
                     bd=0, highlightbackground=BORDER,
                     highlightthickness=1).pack()
        def _hide(e):
            if tip[0]:
                tip[0].destroy()
                tip[0] = None
        widget.bind("<Enter>", _show, add="+")
        widget.bind("<Leave>", _hide, add="+")

    def _btn(self, parent, label, cmd, small=False, color=None,
              width=None):
        # `width` is in characters and gives all buttons in a row the
        # same visual width when their labels differ.  Use it whenever
        # several buttons appear together so they align cleanly instead
        # of each sizing to its own label.
        bg  = color or SURF3
        pad = (8,4) if small else (16,8)
        kw  = dict(text=label,
                    font=FB if small else FBT,
                    bg=bg, fg=TEXT,
                    cursor="arrow", padx=pad[0], pady=pad[1],
                    bd=0, highlightbackground=BORDER, highlightthickness=1,
                    anchor="center")
        if width is not None:
            kw["width"] = width
        w   = tk.Label(parent, **kw)
        w._pb_cmd = cmd      # the action, reachable without a mouse (tests)
        w.bind("<Enter>", lambda e, w=w: w.config(bg=ACCENT, fg=TEXT))
        w.bind("<Leave>", lambda e, w=w, c=bg: w.config(bg=c, fg=TEXT))
        def _press(e, w=w, f=cmd):
            # Immediate visual feedback: darken to a pressed shade, then restore.
            w.config(bg="#a84400")
            # No forced update_idletasks() — that was an APP-WIDE layout+paint
            # flush before every single button click, purely to guarantee the
            # colour change was visible.  On Step 4 (200+ cards with pending
            # scrollregion work) that was a real hitch on every navigation
            # click.  Deferring the command by one event-loop tick with
            # after(0, ...) lets Tk paint the colour change naturally first,
            # then run f.  Same visual, no forced flush.
            def _restore():
                try: w.config(bg=ACCENT)   # cursor likely still over the button
                except Exception: pass
            # Both timers belong to the app, not the button.  f usually
            # rebuilds the screen, destroying the button mid-call; a timer
            # the button owned would then finish by deleting its command
            # by name -- a name Tk may have just handed to a widget on the
            # new screen, whose next teardown fails ("can't delete Tcl
            # command").
            self.after(130, _restore)
            self.after(0, f)
        w.bind("<Button-1>", _press)
        return w

    def _center_dialog(self, win, min_w=560, min_h=420):
        """Size a Toplevel to its requested size (no smaller than
        min_w × min_h) and centre it over the main window."""
        win.update_idletasks()
        pw = self.winfo_width();  ph = self.winfo_height()
        px = self.winfo_rootx();  py = self.winfo_rooty()
        ww = max(min_w, win.winfo_reqwidth())
        wh = max(min_h, win.winfo_reqheight())
        win.geometry("{}x{}+{}+{}".format(
            ww, wh,
            px + max(0, (pw - ww) // 2),
            py + max(0, (ph - wh) // 2)))

    def _section(self, text):
        f = tk.Frame(self.body, bg=BG)
        f.pack(fill="x", pady=(20, 6))
        tk.Frame(f, bg=ACCENT, width=3, height=20).pack(side="left", padx=(0, 10))
        tk.Label(f, text=text, font=FL, bg=BG, fg=TEXT).pack(side="left", anchor="w")

    def _scroll_frame(self, parent, height=420):
        outer  = tk.Frame(parent, bg=BG)
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, bg=BG, bd=0, highlightthickness=0)
        sb     = _SlimScrollbar(outer, command=canvas.yview)
        sf     = tk.Frame(canvas, bg=BG)

        # Both Configure handlers below are edge-triggered: they only
        # touch the canvas when the value actually CHANGED.  Tk fires
        # <Configure> liberally (and each of these handlers can provoke
        # the other — setting the item width resizes the frame, which
        # re-fires the frame's Configure, which sets scrollregion), so
        # unguarded they ping-pong through redundant relayouts.
        _last_sr = [None]
        def _sync_scrollregion(_e=None):
            bb = canvas.bbox("all")
            if bb != _last_sr[0]:
                _last_sr[0] = bb
                canvas.configure(scrollregion=bb)

        _last_w = [None]
        def _sync_item_width(e):
            if e.width != _last_w[0]:
                _last_w[0] = e.width
                canvas.itemconfigure(win_id, width=e.width)

        sf.bind("<Configure>", _sync_scrollregion)
        canvas.bind("<Configure>", _sync_item_width)
        win_id = canvas.create_window((0,0), window=sf, anchor="nw")
        # Published on the frame so the freeze/unfreeze dance around bulk
        # repacks (Step 4 filter/sort) can REBIND THIS handler instead of
        # writing its own lambda.  It used to write
        #     lambda e, c=cv: c.configure(scrollregion=c.bbox("all"))
        # which silently replaced the guarded version above, so the
        # de-duplication was lost after the first filter click.
        sf._pb_sync_scrollregion = _sync_scrollregion
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # Store so callers can access for programmatic scroll
        self._last_scroll_canvas = canvas

        self._wheel_register(canvas)
        return sf

    # ── The mouse wheel ──────────────────────────────────────────────────
    # One handler for the whole app, on the "all" tag: the wheel scrolls
    # the scrolling frame the POINTER is over, whichever window that is in.
    # It used to be one handler per _scroll_frame call, each replacing the
    # last -- so a second scrolling frame (the script window's list of
    # findings) took the wheel away from the screen behind it until that
    # screen was rebuilt -- and it went by keyboard focus, so a screen
    # under the pointer would not scroll while another window had focus.
    def _wheel_register(self, canvas):
        frames = self.__dict__.setdefault("_wheel_frames", {})
        for name in [n for n, st in frames.items()
                     if not st["canvas"].winfo_exists()]:
            del frames[name]
        frames[str(canvas)] = {"canvas": canvas, "accum": 0, "pending": False}
        self.bind_all("<MouseWheel>", self._wheel_route)

    def _wheel_frame_at(self, x_root, y_root):
        """The registered scrolling frame under a point on the screen:
        the nearest one the widget there sits in, or None."""
        frames = self.__dict__.get("_wheel_frames") or {}
        if not frames:
            return None
        try:
            # A raw path, not a widget: Tk has helper windows (a combobox's
            # popdown list) Python never made and cannot look up.
            path = str(self.tk.call("winfo", "containing", x_root, y_root))
        except tk.TclError:
            return None
        return self._wheel_frame_of(path)

    def _wheel_frame_of(self, path):
        """The nearest registered scrolling frame a widget (by its Tk
        path) sits in, or None."""
        frames = self.__dict__.get("_wheel_frames") or {}
        if ".popdown" in path:
            return None                  # a dropdown list scrolls itself
        # A pop-up window is its opener's child, so its path runs through
        # the scrolling frame the opener sits in -- but it is not IN that
        # frame.  The app's own dropdown lists are such windows: the wheel
        # over an open list scrolled the page behind it as well as the list.
        try:
            window = str(self.tk.call("winfo", "toplevel", path))
        except tk.TclError:
            return None
        while path and path != ".":
            st = frames.get(path)
            if st is not None:
                try:
                    same = str(st["canvas"].winfo_toplevel()) == window
                except tk.TclError:
                    same = False
                return st if same else None
            path = path.rsplit(".", 1)[0]
        return None

    def _wheel_route(self, e):
        st = self._wheel_frame_at(e.x_root, e.y_root)
        if st is None:
            return
        # macOS uses delta 1/-1 per notch; Windows uses 120/-120
        units = int(-1 * e.delta) if sys.platform == "darwin" \
            else int(-1 * (e.delta / 120))
        # COALESCE.  Windows delivers a wheel event per notch, and a flick
        # of the wheel lands 5-10 of them in the queue at once.  Scrolling
        # on each made Tk shift the canvas and repaint the embedded frame
        # that many times for one gesture -- on a Step 4 with hundreds of
        # cards, visibly out of step with the pointer.  One yview_scroll
        # per idle cycle turns a flick into a single shift and repaint.
        # (And no update_idletasks() here: it repainted mid-scroll, which
        # is the "ghosts of previous things" artefact.)
        st["accum"] += units
        if st["pending"]:
            return
        st["pending"] = True

        def _flush(st=st):
            st["pending"] = False
            n, st["accum"] = st["accum"], 0
            if not n:
                return
            try:
                st["canvas"].yview_scroll(n, "units")
            except tk.TclError:
                pass          # canvas destroyed between the notch and the flush
        try:
            st["canvas"].after_idle(_flush)
        except tk.TclError:
            st["pending"] = False

    def _make_prefetch_panel(self, parent, paths_list,
                             title="MEDIA FILES",
                             hint="Drop audio/video files here — they'll be pre-loaded into Step 2  (optional)"):
        """
        Compact file-add panel that appends validated media paths to paths_list.
        Supports DnD, Browse Files, and Browse Folder.
        Returns (panel_frame, file_list_frame, count_label).
        """
        panel = tk.Frame(parent, bg=SURF,
                         highlightbackground=BORDER, highlightthickness=1)
        panel.pack(fill="x", pady=(10, 0))

        hdr = tk.Frame(panel, bg=SURF)
        hdr.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(hdr, text=title, font=FL, bg=SURF, fg=ACCENT).pack(side="left")
        count_lbl = tk.Label(hdr, text="0 files", font=FB, bg=SURF, fg=SUB)
        count_lbl.pack(side="right")

        tk.Label(panel, text=hint, font=FB, bg=SURF, fg=SUB,
                 wraplength=700, justify="left").pack(padx=12, anchor="w", pady=(0, 4))

        file_list = tk.Frame(panel, bg=SURF)
        file_list.pack(fill="x", padx=12)

        def _update_count():
            n = len(paths_list)
            count_lbl.config(text="{} file{}".format(n, "s" if n != 1 else ""))

        def _add_file_row(p):
            """Add a single media file and create its display row."""
            p = str(p).strip().strip("{}")
            if not p or not os.path.isfile(p): return
            if os.path.basename(p).startswith("._"): return
            if not is_media(p): return
            if p in paths_list: return
            paths_list.append(p)
            is_v = is_video(p)
            row = tk.Frame(file_list, bg=SURF2,
                           highlightbackground=BORDER, highlightthickness=1)
            row.pack(fill="x", pady=1)
            tk.Label(row, text="VIDEO" if is_v else "AUDIO",
                     font=("Courier New", 9, "bold"),
                     bg="#2a3d2a" if is_v else "#1e2a3a",
                     fg=SUCCESS if is_v else "#7a9fff",
                     padx=5, pady=2).pack(side="left")
            tk.Label(row, text=basename(p), font=FB, bg=SURF2, fg=TEXT,
                     padx=6, anchor="w").pack(side="left", fill="x", expand=True)
            rm = tk.Label(row, text=" × ", font=FB, bg=SURF2, fg=SUB,
                          cursor="hand2", padx=4)
            rm.pack(side="right")
            def _rm(e, p=p, r=row):
                if p in paths_list: paths_list.remove(p)
                r.destroy()
                _update_count()
            rm.bind("<Button-1>", _rm)
            _update_count()

        def _add_folder_row(folder, folder_paths):
            """Bulk-add all media files from a folder as a single display row."""
            added = [p for p in folder_paths if p not in paths_list]
            if not added: return
            for p in added:
                paths_list.append(p)
            row = tk.Frame(file_list, bg=SURF2,
                           highlightbackground=BORDER, highlightthickness=1)
            row.pack(fill="x", pady=1)
            tk.Label(row, text="FOLDER",
                     font=("Courier New", 9, "bold"),
                     bg="#2a2a3d", fg="#aaaaff",
                     padx=5, pady=2).pack(side="left")
            tk.Label(row,
                     text="{}  ({} files)".format(os.path.basename(folder), len(added)),
                     font=FB, bg=SURF2, fg=TEXT,
                     padx=6, anchor="w").pack(side="left", fill="x", expand=True)
            rm = tk.Label(row, text=" × ", font=FB, bg=SURF2, fg=SUB,
                          cursor="hand2", padx=4)
            rm.pack(side="right")
            def _rm(e, ps=added, r=row):
                for p in ps:
                    if p in paths_list: paths_list.remove(p)
                r.destroy()
                _update_count()
            rm.bind("<Button-1>", _rm)
            _update_count()

        def _add_media(raw):
            """Handle DnD drops — supports both individual files and folders."""
            paths = parse_dnd(raw) if isinstance(raw, str) else raw
            for p in paths:
                p = str(p).strip().strip("{}")
                if not p: continue
                if os.path.isdir(p):
                    fps = []
                    for root, _, files in os.walk(p):
                        for fn in sorted(files):
                            fp = os.path.join(root, fn)
                            if is_media(fp): fps.append(fp)
                    if fps: _add_folder_row(p, fps)
                else:
                    _add_file_row(p)

        btn_row = tk.Frame(panel, bg=SURF)
        btn_row.pack(anchor="w", padx=12, pady=(4, 10))

        def _browse_f():
            exts = sorted(MEDIA_EXTS)
            ext_glob = (" ".join("*" + e for e in exts) + " " +
                        " ".join("*" + e.upper() for e in exts))
            ps = filedialog.askopenfilenames(
                title="Select audio/video files",
                filetypes=[("Media", ext_glob), ("All files", "*.*")])
            if ps:
                for p in list(ps): _add_file_row(p)

        def _browse_d():
            folder = filedialog.askdirectory(title="Select media folder")
            if not folder: return
            fps = []
            for root, _, files in os.walk(folder):
                for fn in sorted(files):
                    fp = os.path.join(root, fn)
                    if is_media(fp): fps.append(fp)
            if fps: _add_folder_row(folder, fps)

        self._btn(btn_row, "+ BROWSE FILES",  _browse_f, small=True).pack(side="left", padx=(0, 8))
        self._btn(btn_row, "+ BROWSE FOLDER", _browse_d, small=True).pack(side="left")

        if HAS_DND:
            panel.drop_target_register(DND_FILES)
            panel.dnd_bind("<<Drop>>", lambda e: _add_media(e.data))

        return panel, file_list, count_lbl

    def _step1(self):
        self._clear()
        self._step1_next_added   = False
        wf_label = ("Session" if self.workflow == "script_session"
                    else ("AAF" if self.workflow == "script_aaf" else "XML"))
        self._section("LOAD SCRIPT  (Script → {})".format(wf_label))

        # ── Nav pinned to bottom first so it's always visible ─────────────────
        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8,0))
        self._btn(nav, "← HOME", self._home).pack(side="left")
        self._step1_nav = nav   # NEXT button appended here once script is loaded

        # ── Scrollable content area fills remaining space ─────────────────────
        sf = self._scroll_frame(self.body)

        card = tk.Frame(sf, bg=SURF,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x")
        if HAS_DND:
            card.drop_target_register(DND_FILES)
            card.dnd_bind("<<Drop>>",
                          lambda e: self._load_script(e.data.strip().strip("{}")))

        inner = tk.Frame(card, bg=SURF)
        inner.pack(padx=40, pady=30)
        self._s1 = tk.Label(inner,
                             text="Drop script here  or  click below" if HAS_DND
                                  else "Click below to open script",
                             font=FB, bg=SURF, fg=SUB,
                             wraplength=720, justify="center")
        self._s1.pack(pady=(0,14))
        self._btn(inner, "OPEN SCRIPT (.txt)",
                  lambda: self._load_script(
                      filedialog.askopenfilename(
                          filetypes=[("Text","*.txt"),("All","*.*")]))).pack()

    # ── Persistent user prefs (last script dir, etc.) ─────────────────────────
    def _prefs_path(self):
        return os.path.join(os.path.expanduser("~"), ".postbridge_prefs.json")

    def _load_prefs(self):
        try:
            with open(self._prefs_path(), encoding="utf-8") as f:
                self._prefs = json.load(f)
        except Exception:
            self._prefs = {}

    def _save_prefs(self):
        try:
            with open(self._prefs_path(), "w", encoding="utf-8") as f:
                json.dump(self._prefs, f, indent=2)
        except Exception:
            pass

    def _load_script(self, path, navigate=True):
        def _clear_pending_restore():
            # _open_session arms these for THIS load.  Every early-return
            # path below MUST clear them, or they survive into the next
            # script the user opens — restoring AAF#1's saved setup onto
            # AAF#2, or marking the next freshly-opened file falsely
            # clean (mirrors the _aaf_load failure-path fix).
            self._pending_setup       = None
            self._pending_results     = None
            self._pending_s4_state    = None
            self._pending_mark_saved  = False
            # _confirmed_carryover / _rereconcile_src_override are
            # mutating session state — leaving them populated would
            # corrupt the next session's reconcile.
            self._confirmed_carryover     = {}
            self._rereconcile_src_override = {}

        if not path or not os.path.isfile(path):
            _clear_pending_restore()
            return
        self._script_path = os.path.abspath(path)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except Exception as e:
            _clear_pending_restore()
            messagebox.showerror("Error", str(e)); return

        tokens, parts, pulls, vo_blocks, doc_title, warnings = parse_script(text)
        # No markers at all: a finished narration script (Gunfighters),
        # cut from one raw read by monolog.reconcile instead of from pulls.
        self._monolog = (not pulls and not vo_blocks and is_plain_script(text)
                         and not script_normalize.has_loose_pulls(text))
        if self._monolog:
            tokens, parts, pulls, vo_blocks, doc_title, warnings =                 parse_plain_script(text)
            if not vo_blocks:
                _clear_pending_restore()
                messagebox.showerror("Nothing Found",
                    "The script has no text to match against a recording.")
                return

        if not pulls and not self._monolog:
            _clear_pending_restore()
            messagebox.showerror("Nothing Found",
                "No interview pulls found.\n\n"
                "PostBridge expects bracketed headers, each on its own line:\n"
                "    [PART <name>]\n"
                "    [VO <vo_id>]\n"
                "    [<TOKEN> HH:MM:SS-HH:MM:SS]\n\n"
                "The older @PULL / @VO / @PART markers are no longer read.\n"
                "Use Script Formatter \u2192 Copy AI Prompt to convert a script.")
            return

        if doc_title == DEFAULT_DOC_TITLE:
            doc_title = os.path.splitext(os.path.basename(path))[0]

        no_quote = sum(1 for p in pulls if not p["quote_text"])
        self.tokens    = tokens
        self.parts     = parts
        self.pulls     = pulls
        self.vo_blocks = vo_blocks
        self.doc_title  = doc_title
        self._script_text = text

        # Set cache dir next to the script file inside the engines module
        engines._cache_dir = os.path.join(os.path.dirname(os.path.abspath(path)), ".pb_cache")

        # Remember this script so the next file-dialog opens in the right place
        # and the home screen can offer a one-click resume.
        self._prefs["last_script"] = self._script_path
        self._save_prefs()

        self.seq_name.set("{} (AUTO)".format(self._export_base_name()))

        # Step 1's label and nav exist only while Step 1 is on screen.  A
        # launch from an episode loads with no Step 1 showing, maybe after one
        # has come and gone, and configuring the dead label stopped the launch.
        on_step1 = self._s1_alive("_s1")
        if on_step1 and self._monolog:
            self._s1.config(
                text="✓  {}  ·  plain script, cut as a monolog  ·  {} paragraphs".format(
                    doc_title, len(vo_blocks)),
                fg=SUCCESS)
        elif on_step1:
            _titles = sum(1 for v in vo_blocks if v.get("part_title"))
            self._s1.config(
                text="✓  {}  ·  {} pulls  ·  {} VO{}  ·  {} parts  ·  {} tokens: {}{}".format(
                    doc_title, len(pulls), len(vo_blocks) - _titles,
                    "  ·  {} part titles read".format(_titles) if _titles else "",
                    len(parts), len(tokens),
                    "  ".join(tokens),
                    "  ·  {} pulls missing quote text".format(no_quote) if no_quote else ""),
                fg=SUCCESS if not no_quote else WARN)

        if warnings:
            messagebox.showwarning("Warnings", "\n".join(warnings[:10]))
        if not navigate:
            return

        # If we're on the step-1 screen, add the NEXT button; otherwise advance directly.
        if self._s1_alive("_step1_nav") and not getattr(self, "_step1_next_added", False):
            # Script Check reads the bracketed markers a plain script has none of.
            if self._monolog:
                self._btn(self._step1_nav, "NEXT  →  ASSIGN MEDIA",
                          self._step2, color=ACCENT).pack(side="right")
            else:
                self._btn(self._step1_nav, "NEXT  →  SCRIPT CHECK",
                          self._step_check, color=ACCENT).pack(side="right")
            self._step1_next_added = True
        else:
            self._ui(self._step2)

    def _view_script(self, path=None):
        """Show the script in its own window (script_view): the text, what
        Script Check makes of it, and its parts."""
        import script_view
        path = path or getattr(self, "_script_path", None)
        if not path or not os.path.isfile(path):
            messagebox.showinfo("View script", "There is no script file to show yet.")
            return None
        return script_view.show(self, path)

    def _s1_alive(self, attr):
        """True when Step 1's widget `attr` exists and is still on screen."""
        w = getattr(self, attr, None)
        try:
            return w is not None and bool(w.winfo_exists())
        except tk.TclError:
            return False

    def _step_check(self):
        """STEP 1 — Script Check.

        Deterministic pre-flight on the script alone: structure, tokens and
        assets.  Runs before any media is loaded, because every defect it
        reports is one the later pipeline either cannot see or only surfaces
        after a full transcribe-and-reconcile.
        """
        self._clear()
        self._section("STEP 1 — SCRIPT CHECK")

        findings = script_check.run_checks(
            getattr(self, "_script_text", "") or "",
            script_path=getattr(self, "_script_path", None))
        n_err, n_warn, n_info = script_check.summarize(findings)

        # ── Nav pinned to the bottom so it survives a long report ────────────
        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8, 0))
        self._btn(nav, "← BACK", self._step1).pack(side="left")

        def _recheck():
            path = getattr(self, "_script_path", None)
            if path and os.path.isfile(path):
                # Re-read from disk so an external edit is picked up, but do
                # not let the loader navigate out from under us.
                self._load_script(path, navigate=False)
            self._ui(self._step_check)

        self._btn(nav, "RE-CHECK", _recheck, small=True).pack(side="left", padx=(8, 0))
        self._btn(nav, "VIEW SCRIPT", self._view_script, small=True
                  ).pack(side="left", padx=(8, 0))
        self._btn(nav, "NEXT  →  ASSIGN MEDIA",
                  self._step2, color=ACCENT).pack(side="right")

        # What Fix Format would do, worked out now so the button only shows
        # when there is something for it to repair.
        _stem = os.path.splitext(os.path.basename(
            getattr(self, "_script_path", "") or "Episode"))[0]
        _fixed, _changes = script_normalize.normalize(
            getattr(self, "_script_text", "") or "", title=_stem)
        if _changes:
            self._btn(nav, "FIX FORMAT",
                      lambda: self._fix_format_dialog(_fixed, _changes),
                      small=True, color=ACCENT).pack(side="left", padx=(8, 0))

        # ── Headline ────────────────────────────────────────────────────────
        if n_err:
            head, head_fg = "%d blocking issue%s found" % (n_err, "" if n_err == 1 else "s"), ERR
        elif n_warn:
            head, head_fg = "%d thing%s worth checking" % (n_warn, "" if n_warn == 1 else "s"), WARN
        else:
            head, head_fg = "No structural or asset problems found", SUCCESS

        bar = tk.Frame(self.body, bg=SURF, highlightbackground=BORDER,
                       highlightthickness=1)
        bar.pack(fill="x", pady=(0, 10))
        tk.Label(bar, text=head, font=FBT, bg=SURF, fg=head_fg).pack(
            anchor="w", padx=12, pady=(10, 2))
        tk.Label(bar,
                 text="{}  ·  {} pulls  ·  {} VO  ·  {} parts"
                      "        {} error / {} warning / {} note".format(
                          self.doc_title, len(self.pulls),
                          sum(1 for v in self.vo_blocks if not v.get("part_title")),
                          len(self.parts), n_err, n_warn, n_info),
                 font=FB, bg=SURF, fg=SUB).pack(anchor="w", padx=12, pady=(0, 10))

        if n_err:
            tk.Label(self.body,
                     text="Blocking issues mean content is dropped or mis-timed. "
                          "You can continue, but the timeline will be wrong — "
                          "fix the script, then press RE-CHECK.",
                     font=FB, bg=BG, fg=SUB, wraplength=860,
                     justify="left").pack(anchor="w", pady=(0, 8))

        # ── Findings ────────────────────────────────────────────────────────
        sf = self._scroll_frame(self.body)
        if not findings:
            tk.Label(sf, text="Nothing to report.", font=FB, bg=BG, fg=SUB).pack(
                anchor="w", pady=8)
            return

        chip = {script_check.ERROR: ("ERROR", ERR),
                script_check.WARN:  ("WARN",  WARN),
                script_check.INFO:  ("NOTE",  SUB)}
        for f in findings:
            label, colour = chip[f.severity]
            card = tk.Frame(sf, bg=SURF, highlightbackground=BORDER,
                            highlightthickness=1)
            card.pack(fill="x", pady=(0, 6))

            head_row = tk.Frame(card, bg=SURF)
            head_row.pack(fill="x", padx=10, pady=(8, 0))
            tk.Label(head_row, text=label, font=FBT, bg=SURF, fg=colour,
                     width=6, anchor="w").pack(side="left")
            tk.Label(head_row, text=f.category, font=FB, bg=SURF, fg=SUB,
                     width=10, anchor="w").pack(side="left")
            tk.Label(head_row, text=f.title, font=FBT, bg=SURF, fg=TEXT,
                     anchor="w", justify="left", wraplength=640).pack(
                         side="left", fill="x", expand=True)
            if f.line:
                tk.Label(head_row, text="line %d" % f.line, font=FB,
                         bg=SURF, fg=SUB).pack(side="right")

            if f.detail:
                tk.Label(card, text=f.detail, font=FB, bg=SURF, fg=SUB,
                         anchor="w", justify="left", wraplength=820).pack(
                             anchor="w", padx=10, pady=(2, 8))
            else:
                tk.Frame(card, bg=SURF, height=6).pack()

    def _fix_format_save(self, fixed):
        """Write a repaired script beside the original, never over it, and
        load it.  Returns the new path."""
        base, _ext = os.path.splitext(self._script_path)
        path, k = base + "_fixed.txt", 2
        while os.path.exists(path):
            path, k = "{}_fixed{}.txt".format(base, k), k + 1
        with open(path, "w", encoding="utf-8") as f:
            f.write(fixed)
        self._load_script(path, navigate=False)
        return path

    def _fix_format_dialog(self, fixed, changes):
        """Show what Fix Format would change before anything is written."""
        win = tk.Toplevel(self)
        win.title("Fix Format")
        win.configure(bg=BG)
        win.geometry("980x680")
        win.transient(self)

        tk.Label(win, text="Fix Format", font=FBT, bg=BG, fg=TEXT).pack(
            anchor="w", padx=14, pady=(12, 2))
        tk.Label(win,
                 text="Headers only.  Quote text, narration and timecodes are not "
                      "changed.  This saves a new copy and leaves your script as it is.",
                 font=FB, bg=BG, fg=SUB, wraplength=940, justify="left").pack(
                     anchor="w", padx=14)
        tk.Label(win, text="\n".join("• " + c for c in changes),
                 font=FB, bg=BG, fg=TEXT, wraplength=940, justify="left").pack(
                     anchor="w", padx=14, pady=(8, 8))

        nav = tk.Frame(win, bg=BG)
        nav.pack(side="bottom", fill="x", padx=14, pady=10)

        frame = tk.Frame(win, bg=SURF, highlightbackground=BORDER, highlightthickness=1)
        frame.pack(fill="both", expand=True, padx=14)
        sb = tk.Scrollbar(frame)
        sb.pack(side="right", fill="y")
        txt = tk.Text(frame, font=("Courier New", 10), bg=SURF, fg=SUB, bd=0,
                      wrap="none", yscrollcommand=sb.set)
        txt.pack(fill="both", expand=True)
        sb.config(command=txt.yview)
        txt.tag_config("add", foreground=SUCCESS)
        txt.tag_config("del", foreground=ERR)

        old = (getattr(self, "_script_text", "") or "").lstrip("﻿").replace(
            "\r\n", "\n").split("\n")
        for ln in difflib.unified_diff(old, fixed.split("\n"), lineterm="", n=0):
            if ln.startswith(("---", "+++")):
                continue
            tag = {"+": "add", "-": "del"}.get(ln[:1], "")
            txt.insert("end", ln[:150] + "\n", tag)
        txt.config(state="disabled")

        def _save():
            win.destroy()
            self._fix_format_save(fixed)
            self._ui(self._step_check)

        self._btn(nav, "CANCEL", win.destroy, small=True).pack(side="left")
        self._btn(nav, "SAVE FIXED COPY", _save, color=ACCENT).pack(side="right")
        return win

    def _step2(self):
        self._clear()
        self.bins    = {}
        self.vo_bins = {}
        self._section("STEP 2 — ASSIGN MEDIA")
        tk.Label(self.body,
                 text=("Drop the raw narration recordings — every take, in "
                       "recording order by filename.  PostBridge finds each "
                       "paragraph of the script in them and keeps its last "
                       "full reading; false starts, retakes and talk between "
                       "reads are cut." if self._monolog else
                       "Drop all episode files at once — or browse a folder.  "
                       "The app guesses speaker assignments from Riverside filenames.  "
                       "Adjust any incorrect assignments via the dropdown on each row."),
                 font=FB, bg=BG, fg=SUB, wraplength=860).pack(anchor="w", pady=(0,10))

        # ── Confirmed-carryover banner (shown when coming back via ← BACK) ────
        _carryover = getattr(self, "_confirmed_carryover", None) or {}
        if _carryover:
            _n = len(_carryover)
            _co_frm = tk.Frame(self.body, bg=SURF, pady=6, padx=10)
            _co_frm.pack(fill="x", pady=(0, 10))
            tk.Label(_co_frm,
                     text="ℹ  {} approved edit{} from the previous run will be "
                          "preserved — only untouched rows will be re-reconciled.".format(
                              _n, "s" if _n != 1 else ""),
                     font=FB, bg=SURF, fg=INFO,
                     wraplength=760, justify="left").pack(side="left",
                                                          fill="x", expand=True)
            def _clear_carryover(frm=_co_frm):
                self._confirmed_carryover = {}
                frm.destroy()
            tk.Button(_co_frm, text="Run All Fresh", command=_clear_carryover,
                      bg=SURF3, fg=SUB, font=FB, relief="flat",
                      padx=8, pady=2, cursor="hand2").pack(side="right")

        # ── Nav pinned to bottom first so it's always visible ─────────────────
        cache_row = tk.Frame(self.body, bg=BG)
        cache_row.pack(side="bottom", fill="x", pady=(4,0))
        self._btn(cache_row, "CLEAR TRANSCRIPTS", lambda: self._clear_cache("transcripts"),
                  small=True).pack(side="right", padx=(0, 4))
        # Pre-flight: which tokens will reuse an existing transcript and
        # which will spend Whisper time — answered BEFORE the run, with a
        # way to point PostBridge at transcripts it isn't finding.
        self._btn(cache_row, "CHECK TRANSCRIPTS", self._check_transcripts,
                  small=True).pack(side="left")
        self._btn(cache_row, "CLEAR RESULTS", lambda: self._clear_cache("results"),
                  small=True).pack(side="right", padx=(0, 8))

        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8,0))

        # Consistent prev/next everywhere.  BACK to Step 1 on the left.
        # NEXT → REVIEW on the right; jumps into Step 4 IF results
        # already exist from a prior reconcile — otherwise nudges the
        # user to click RECONCILE first instead of silently doing
        # nothing.  RECONCILE stays as its own separate action so
        # peeking at Step 2 between reviews doesn't require re-running
        # a 20-minute pipeline.
        self._btn(nav, "← BACK", self._step1).pack(side="left")

        def _step2_next():
            if getattr(self, "results", None):
                self._step4()
            else:
                messagebox.showinfo(
                    "No results yet",
                    "There are no reconciled results to review.  "
                    "Click RECONCILE first to run the pipeline, then "
                    "come back and click NEXT.",
                    parent=self)
        self._btn(nav, "NEXT  →  REVIEW", _step2_next,
                  color=ACCENT).pack(side="right")

        self._btn(nav, "RECONCILE", self._start_reconcile
                  ).pack(side="right", padx=(0, 8))

        # Inline model picker just left of RECONCILE so the user can
        # change the Whisper size before kicking off the reconcile.
        self._build_model_picker(nav, bg=BG).pack(side="right",
                                                   padx=(0, 12))

        # ── Background mode toggle ────────────────────────────────────────────
        if not hasattr(self, "_reconcile_bg_mode"):
            self._reconcile_bg_mode = tk.BooleanVar(value=False)
        bg_ck2 = tk.Label(nav,
                          text="\u2611" if self._reconcile_bg_mode.get() else "\u2610",
                          font=(_SANS, 15), bg=BG,
                          fg=ACCENT if self._reconcile_bg_mode.get() else SUB,
                          cursor="hand2", padx=4)
        bg_ck2.pack(side="right", padx=(0, 6))
        bg_lbl2 = tk.Label(nav, text="Background mode", font=FB, bg=BG, fg=SUB,
                           cursor="hand2")
        bg_lbl2.pack(side="right", padx=(0, 2))

        def _toggle_reconcile_bg(lbl=bg_ck2):
            self._reconcile_bg_mode.set(not self._reconcile_bg_mode.get())
            _on = self._reconcile_bg_mode.get()
            lbl.config(text="\u2611" if _on else "\u2610",
                       fg=ACCENT if _on else SUB)

        bg_ck2.bind("<Button-1>",  lambda e: _toggle_reconcile_bg())
        bg_lbl2.bind("<Button-1>", lambda e: _toggle_reconcile_bg())

        # ── Scrollable content area fills remaining space ─────────────────────
        sf = self._scroll_frame(self.body)
        _prev_pool = getattr(self, "_pool", None)

        if self._monolog:
            # One narration target for the whole script: every recording is
            # searched for every paragraph, whatever part it falls in.
            self._pool = MediaPool(sf, [], [monolog.NARRATION],
                                   aaf_mode=(self.workflow in ("script_aaf", "script_session")),
                                   default_vo="VO: " + monolog.NARRATION["name"])
        else:
            self._pool = MediaPool(sf, self.tokens, self.parts,
                                  aaf_mode=(self.workflow in ("script_aaf", "script_session")))
        self._pool.pack(fill="x", pady=(0,10), padx=2)
        # Coming back to this screen keeps the order the rows were sorted in.
        if _prev_pool is not None:
            self._pool._sort_col = _prev_pool._sort_col
            self._pool._sort_dir = _prev_pool._sort_dir
        self._btn(self._pool._hdr, "\u27f3 REFRESH", self._refresh_pool,
                  small=True).pack(side="left", padx=(10, 0))
        self._btn(self._pool._hdr, "VIEW SCRIPT", self._view_script,
                  small=True).pack(side="left", padx=(6, 0))
        # Video in or out: the last choice made, until a saved session
        # brings its own (MediaPool.restore_video).
        _paired = getattr(self, "_ep_paired_videos", None)
        self._pool.paired_videos = _paired() if _paired else set()
        self._pool.set_video_off(self._prefs.get("pool_video_off", False))
        self._pool.on_video_toggle = self._pool_video_toggled

        # Pre-load any files dropped at Step 1
        for p in getattr(self, "_prefetch_media", []):
            self._pool._add(p)

        # Restore setup if user came back via "Redo" from step 4
        if getattr(self, "_redo_setup", None):
            redo = self._redo_setup
            self._pool._bulk_loading = True
            try:
                for path, token in redo.get("assignments", []):
                    if os.path.isfile(path):
                        self._pool._add(path)
                        self._pool._rows[-1]["var"].set(token)
                self._pool.apply_shared(redo.get("shared"))
            finally:
                self._pool._bulk_loading = False
            self._pool._refresh_count()
            del self._redo_setup

        # Apply pending setup from _open_session (home page "Open Session" card)
        # The rest of this screen's setup waits for every row: it reads them
        # all, and a jump to Step 4 takes the pool away.
        if getattr(self, "_pending_setup", None):
            _setup = self._pending_setup
            del self._pending_setup
            self._apply_setup_data(_setup, then=self._step2_pool_ready)
        else:
            self._step2_pool_ready()

    def _pool_video_toggled(self, off):
        """Video went in or out of the pool (a click on INCLUDE VIDEO, or a
        saved session's own choice): the next Step 2 opens the same way --
        Back from Step 4 rebuilds the pool, and it must come back as it was."""
        if self._prefs.get("pool_video_off", False) != bool(off):
            self._prefs["pool_video_off"] = bool(off)
            self._save_prefs()

    def _step2_pool_ready(self):
        """Step 2's pool holds everything it is going to."""
        # Snapshot the freshly-applied assignments into _redo_setup so that a
        # future ← BACK from Step 4 can restore them — without this, opening
        # a session that has cached results would jump straight to Step 4,
        # bypass the usual reconcile-time snapshot at line 2622, and lose
        # every token/asset assignment on BACK.
        if (self._pool and self._pool._rows
                and not getattr(self, "_redo_setup", None)):
            self._redo_setup = {
                "assignments": self._pool.assignment_pairs(),
                "shared":      self._pool.get_shared(),
            }

        # If results were saved and loaded, skip straight to Step 4
        if getattr(self, "_pending_results", None) is not None:
            self.results = self._with_part_titles(self._pending_results)
            del self._pending_results
            if self._monolog:
                # Saved before monolog.reconcile stopped one paragraph's
                # tail running over the next one's start: those words were
                # heard twice.  Ending it where the next comes in is all.
                _n = monolog._no_overlap(self.results)
                if _n:
                    self._log_line("Monolog: {} pull{} ended where the next "
                                   "comes in -- {} tail ran over the next "
                                   "one's first words".format(
                                       _n, "" if _n == 1 else "s",
                                       "its" if _n == 1 else "their"))
            self.after(50, self._step4)
        elif getattr(self, "_pending_mark_saved", False):
            # Opened a session that lands at Step 2 (no saved Step 4
            # state).  The restore is now complete and unchanged, so
            # capture it as the clean baseline for the close prompt.
            self._pending_mark_saved = False
            self._mark_saved()

    def _with_part_titles(self, results):
        """Saved results from before the script's part titles were lines of
        narration (parsers._settle_part_titles): renumbered to make room for
        them, and each title matched in its part's narrator recording, so
        an episode already in Step 4 gets them without being matched again.

        Renumbered only when the saved rows line up one for one with the
        script's other lines (the same token or narrator id at each place);
        otherwise left exactly as saved, and Step 3 matches the titles."""
        titles = [v for v in (self.vo_blocks or []) if v.get("part_title")]
        if not titles or not results or self._monolog or \
                any(r.get("part_title") for r in results):
            return results
        items = sorted(list(self.pulls or []) + list(self.vo_blocks or []),
                       key=lambda x: x["order"])
        others = [x for x in items if not x.get("part_title")]
        saved = sorted(results, key=lambda r: r.get("order", 0))
        if len(saved) != len(others) or \
                [r.get("order") for r in saved] != list(range(1, len(saved) + 1)):
            return results
        for r, x in zip(saved, others):
            same = (r.get("vo_id") == x.get("id") if "id" in x
                    else r.get("token") == x.get("token"))
            if not same:
                self._log_line("Part titles: the saved results don't line up "
                               "with the script at #{}; left as saved, and "
                               "Step 3 will match the titles".format(r.get("order")))
                return results
        out = [dict(r, order=x["order"]) for r, x in zip(saved, others)]
        for t in titles:
            res = engines._vo_base_result(t)
            res["status"] = "no_match"
            # The part's narrator recording, from its other narration.
            near = next((r for r in out if r.get("is_vo")
                         and r.get("part_index") == t["part_index"]
                         and (r.get("source_audio") or r.get("takes_data"))), None)
            apath = None
            if near is not None:
                td = near.get("takes_data") or []
                bi = near.get("best_take_index") or 0
                apath = (td[bi].get("apath") if bi < len(td) and
                         isinstance(td[bi], dict) else None) or near.get("source_audio")
            words, blobs = engines.pb_transcript_load(apath) if apath \
                else (None, None)
            if not words and apath:
                words, blobs = engines.cache_load(apath), None
            if words:
                try:
                    self._s4_reconcile_vo_row(res, apath, words, blobs)
                except Exception:
                    pass             # stays no_match: Step 3 finds it
            out.append(res)
        out.sort(key=lambda r: r["order"])
        self._log_line("Part titles: {} read by the narrator, added to the "
                       "cut".format(len(titles)))
        return out

    def _setup_sidecar_path(self):
        if not hasattr(self, '_script_path') or not self._script_path:
            return None
        base = os.path.splitext(self._script_path)[0]
        return base + "_setup.json"

    def _pb_cache_dir(self):
        """Return the .pb_cache directory next to the script, creating it if needed."""
        if not hasattr(self, '_script_path') or not self._script_path:
            return None
        d = os.path.join(os.path.dirname(self._script_path), ".pb_cache")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return d

    def _step4_state_path(self):
        cache = self._pb_cache_dir()
        if not cache:
            return None
        script_name = os.path.splitext(os.path.basename(self._script_path))[0]
        return os.path.join(cache, script_name + "_step4state.json")

    def _conform_baseline_path(self):
        """Sidecar that captures the conform output exactly as it was
        the moment reconcile finished — before any user edits.  Pairs
        with _s4_snapshot() (current state) to produce the user-edits
        diff in _user_edits_diff_path()."""
        cache = self._pb_cache_dir()
        if not cache:
            return None
        script_name = os.path.splitext(
            os.path.basename(self._script_path))[0]
        return os.path.join(cache, script_name + "_conform_baseline.json")

    def _user_edits_diff_path(self):
        """Sidecar holding the per-pull diff between the conform
        baseline (above) and the current Step 4 state.  Regenerated on
        every _s4_save() so a post-session audit shows exactly where
        the editor disagreed with the algorithm."""
        cache = self._pb_cache_dir()
        if not cache:
            return None
        script_name = os.path.splitext(
            os.path.basename(self._script_path))[0]
        return os.path.join(cache, script_name + "_user_edits.json")

    def _write_conform_baseline(self):
        """Snapshot self.results into the conform-baseline sidecar.
        Called exactly once per fresh reconcile, immediately after the
        worker finishes and BEFORE the user has any opportunity to
        edit anything — this is the algorithm's output as ground truth
        for the subsequent diff."""
        path = self._conform_baseline_path()
        if not path:
            return
        snap = {}
        for r in getattr(self, "results", []) or []:
            order = r.get("order")
            if order is None:
                continue
            snap[str(order)] = self._conform_baseline_entry(r)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snap, f, indent=2)
        except Exception:
            pass

    @staticmethod
    def _conform_baseline_entry(r):
        entry = {
            "segments":   r.get("segments", []),
            "rec_in_tc":  r.get("rec_in_tc",  ""),
            "rec_out_tc": r.get("rec_out_tc", ""),
            "rec_in_s":   r.get("rec_in_s",   0.0),
            "rec_out_s":  r.get("rec_out_s",  0.0),
            "status":     r.get("status",     ""),
            "token":      r.get("token",      ""),
            "source_audio": r.get("source_audio", ""),
            "is_vo":      bool(r.get("is_vo", False)),
            "confidence": r.get("confidence", None),
            # Fresh reconcile output starts unflagged on both axes.
            "ignored":    False,
            "accepted":   False,
        }
        if "gap_after_s" in r:
            entry["gap_after_s"] = r["gap_after_s"]
        return entry

    def _conform_baseline_patch(self, rows):
        """The second pass's new matches ({order: row}) are the algorithm's
        output now, so a change they made is not an edit of the user's."""
        path = self._conform_baseline_path()
        if not path or not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                snap = json.load(f)
            for order, r in rows.items():
                snap[str(order)] = self._conform_baseline_entry(r)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snap, f, indent=2)
        except Exception:
            pass

    def _compute_user_edits_diff(self):
        """Compare the current _s4_snapshot() to the conform baseline
        and write a structured diff sidecar.  Each pull where the user
        touched anything (segment boundaries, accept/ignore toggle,
        rec_in/rec_out adjustment) gets a per-field delta entry.

        Also computes summary counters so a quick read shows the
        aggregate scope of editor intervention (how many pulls touched,
        net seconds added/removed via segment edits, etc.).
        """
        bl_path   = self._conform_baseline_path()
        diff_path = self._user_edits_diff_path()
        if not bl_path or not diff_path:
            return
        if not os.path.isfile(bl_path):
            return
        try:
            with open(bl_path, "r", encoding="utf-8") as f:
                baseline = json.load(f)
        except Exception:
            return
        try:
            current = self._s4_snapshot()
        except Exception:
            return

        def _segs_total_dur(segs):
            try:
                return sum(max(0.0, float(s[1]) - float(s[0]))
                           for s in segs)
            except Exception:
                return 0.0

        pulls_changed = []
        for order, cur in current.items():
            base = baseline.get(order)
            if not base:
                continue
            deltas = []
            base_segs = base.get("segments") or []
            cur_segs  = cur.get("segments")  or []
            if base_segs != cur_segs:
                base_dur = _segs_total_dur(base_segs)
                cur_dur  = _segs_total_dur(cur_segs)
                deltas.append({
                    "field":            "segments",
                    "before":           base_segs,
                    "after":            cur_segs,
                    "n_segs_delta":     len(cur_segs) - len(base_segs),
                    "duration_delta_s": round(cur_dur - base_dur, 3),
                })
            for k in ("rec_in_s", "rec_out_s"):
                try:
                    delta_s = float(cur.get(k, 0.0)) - float(
                        base.get(k, 0.0))
                except Exception:
                    delta_s = 0.0
                # Ignore sub-50 ms wiggle (numeric noise from save/load
                # round-trips); only real human-noticeable boundary
                # adjustments count.
                if abs(delta_s) > 0.05:
                    deltas.append({
                        "field":   k,
                        "before":  base.get(k),
                        "after":   cur.get(k),
                        "delta_s": round(delta_s, 3),
                    })
            if cur.get("reassigned"):
                deltas.append({
                    "field":  "source",
                    "before": {"token": base.get("token", ""),
                               "source_audio": base.get("source_audio", "")},
                    "after":  {"token": cur.get("token", ""),
                               "source_audio": cur.get("source_audio", "")},
                })
            for k in ("accepted", "ignored"):
                if cur.get(k) != base.get(k):
                    deltas.append({
                        "field":  k,
                        "before": base.get(k),
                        "after":  cur.get(k),
                    })
            if deltas:
                pulls_changed.append({
                    "order":      int(order),
                    "token":      base.get("token", ""),
                    "is_vo":      base.get("is_vo", False),
                    "status":     base.get("status", ""),
                    "confidence": base.get("confidence"),
                    "deltas":     deltas,
                })

        summary = {
            "n_pulls_total":   len(baseline),
            "n_pulls_changed": len(pulls_changed),
            "n_segment_edits": sum(
                1 for p in pulls_changed for d in p["deltas"]
                if d["field"] == "segments"),
            "n_boundary_edits": sum(
                1 for p in pulls_changed for d in p["deltas"]
                if d["field"] in ("rec_in_s", "rec_out_s")),
            "n_accepts": sum(
                1 for p in pulls_changed for d in p["deltas"]
                if d["field"] == "accepted" and d.get("after")),
            "n_ignores": sum(
                1 for p in pulls_changed for d in p["deltas"]
                if d["field"] == "ignored" and d.get("after")),
            "net_duration_delta_s": round(sum(
                d.get("duration_delta_s", 0)
                for p in pulls_changed for d in p["deltas"]
                if d["field"] == "segments"), 3),
        }
        out = {"summary": summary, "pulls": pulls_changed}
        try:
            with open(diff_path, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=2)
        except Exception:
            pass

    def _results_sidecar_path(self):
        cache = self._pb_cache_dir()
        if not cache:
            return None
        script_name = os.path.splitext(os.path.basename(self._script_path))[0]
        return os.path.join(cache, script_name + "_results.json")

    def _save_results(self):
        """Persist self.results to a sidecar JSON so open can restore to Step 4."""
        path = self._results_sidecar_path()
        if not path or not getattr(self, 'results', None):
            return
        try:
            import json as _json
            class _Enc(_json.JSONEncoder):
                def default(self, obj):
                    try:
                        import numpy as _np
                        if isinstance(obj, _np.integer):  return int(obj)
                        if isinstance(obj, _np.floating): return float(obj)
                        if isinstance(obj, _np.ndarray):  return obj.tolist()
                    except ImportError:
                        pass
                    return super().default(obj)
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(self.results, f, cls=_Enc, indent=2)
        except Exception:
            pass

    # ── Diagnostic ────────────────────────────────────────────────────────────

    def _diagnostic_path(self):
        cache = self._pb_cache_dir()
        if not cache:
            return None
        stem = os.path.splitext(os.path.basename(self._script_path))[0]
        return os.path.join(cache, stem + "_diagnostic.json")

    def _build_diagnostic(self, results=None):
        """Compute a diagnostic dict from the current (or supplied) results list.

        Returns a dict with per-clip rows and aggregate summary statistics useful
        for algorithm tuning — what the algo decided vs. what the user actually did.
        """
        import datetime
        results = results or getattr(self, "results", None) or []

        clips = []
        for r in results:
            algo_status  = r.get("_original_status") or r.get("status", "")
            final_status = r.get("status", "")
            accepted     = bool(r.get("_s4_accepted"))
            ignored      = bool(r.get("_s4_ignored"))

            if ignored:
                user_action = "ignored"
            elif accepted and final_status == "manual":
                user_action = "adjusted"   # opened editor and changed IN/OUT
            elif accepted:
                user_action = "accepted"   # accepted algo result as-is
            else:
                user_action = "unreviewed"

            _mt = (r.get("matched_text") or "").strip()
            clips.append({
                "order":        r.get("order", 0),
                "token":        r.get("token", ""),
                "is_vo":        bool(r.get("is_vo")),
                "algo_status":  algo_status,
                "final_status": final_status,
                "confidence":   round(float(r.get("confidence") or 0), 4),
                "user_action":  user_action,
                "delta_in_s":   round(float(r.get("delta_in")  or 0), 3),
                "delta_out_s":  round(float(r.get("delta_out") or 0), 3),
                "rec_in_s":     round(float(r.get("rec_in_s")  or 0), 3),
                "rec_out_s":    round(float(r.get("rec_out_s") or 0), 3),
                "matched_text": _mt[:120] if _mt else "",
                "n_segments":   len(r.get("segments") or []),
            })

        # ── Cross-table: algo_status × user_action ────────────────────────────
        ALGO_STATUSES = ["ok", "direct", "low_confidence", "no_match",
                         "error", "no_file", "not_run", "cancelled"]
        ACTIONS = ["accepted", "adjusted", "ignored", "unreviewed"]
        cross = {}
        for st in ALGO_STATUSES:
            cross[st] = {a: 0 for a in ACTIONS}
        cross["_other"] = {a: 0 for a in ACTIONS}
        for c in clips:
            bucket = c["algo_status"] if c["algo_status"] in ALGO_STATUSES else "_other"
            cross[bucket][c["user_action"]] += 1

        # ── Confidence calibration ────────────────────────────────────────────
        buckets = [
            ("90-100%", 0.90, 1.01),
            ("70-89%",  0.70, 0.90),
            ("50-69%",  0.50, 0.70),
            ("<50%",    0.00, 0.50),
        ]
        conf_cal = {}
        for label, lo, hi in buckets:
            group = [c for c in clips if lo <= c["confidence"] < hi
                     and c["algo_status"] not in ("no_file", "not_run", "cancelled")]
            n = len(group)
            used = sum(1 for c in group if c["user_action"] in ("accepted", "adjusted"))
            conf_cal[label] = {
                "n": n,
                "used": used,
                "rate": round(used / n, 3) if n else None,
            }

        # ── Position accuracy (clips where algo found a match) ────────────────
        matched_clips = [c for c in clips
                         if c["algo_status"] in ("ok", "direct", "low_confidence")
                         and c["user_action"] in ("accepted", "adjusted")]
        if matched_clips:
            abs_di = [abs(c["delta_in_s"])  for c in matched_clips]
            abs_do = [abs(c["delta_out_s"]) for c in matched_clips]
            pos_acc = {
                "n":                   len(matched_clips),
                "mean_abs_delta_in_s": round(sum(abs_di) / len(abs_di), 3),
                "mean_abs_delta_out_s":round(sum(abs_do) / len(abs_do), 3),
                "clips_over_1s_off":   sum(1 for d in abs_di if d > 1.0),
                "clips_over_2s_off":   sum(1 for d in abs_di if d > 2.0),
            }
        else:
            pos_acc = {}

        # ── Ordering violations — rec_in_s going backward within a token ────────
        # When the matched interview position decreases across consecutive script
        # pulls from the same speaker, it almost always means the algo picked the
        # wrong instance of a repeated phrase.
        ordering_violations = []
        _tok_seq = {}   # token → list of (order, rec_in_s)
        for c in clips:
            if c["rec_in_s"] > 0 and c["algo_status"] in (
                    "ok", "direct", "low_confidence", "manual"):
                _tok_seq.setdefault(c["token"], []).append(
                    (c["order"], c["rec_in_s"], c["matched_text"]))
        for tok, seq in _tok_seq.items():
            seq.sort(key=lambda x: x[0])   # sort by script order
            prev_in = -1.0
            for order, rec_in, mtext in seq:
                if rec_in < prev_in:
                    ordering_violations.append({
                        "token":        tok,
                        "order":        order,
                        "rec_in_s":     rec_in,
                        "prev_rec_in_s": round(prev_in, 3),
                        "went_back_s":  round(prev_in - rec_in, 3),
                        "matched_text": mtext[:80],
                    })
                prev_in = rec_in

        # ── Per-token breakdown ───────────────────────────────────────────────
        by_tok = {}
        for c in clips:
            tok = c["token"] or "(unassigned)"
            if tok not in by_tok:
                by_tok[tok] = {"total": 0, "accepted": 0, "adjusted": 0,
                               "ignored": 0, "unreviewed": 0,
                               "algo_ok": 0, "algo_low": 0, "algo_miss": 0,
                               "ordering_violations": 0}
            e = by_tok[tok]
            e["total"]      += 1
            e[c["user_action"]] += 1
            if c["algo_status"] in self.OK_STATUSES:   e["algo_ok"]  += 1
            elif c["algo_status"] == "low_confidence": e["algo_low"] += 1
            elif c["algo_status"] in ("no_match", "error"): e["algo_miss"] += 1
        for ov in ordering_violations:
            if ov["token"] in by_tok:
                by_tok[ov["token"]]["ordering_violations"] += 1

        # ── Per-token sync offsets (AAF workflow only) ────────────────────────
        # _aaf_source_offset_vars maps basename → StringVar with detected offset.
        # Map source files back to tokens via pool assignments where possible.
        aaf_offsets = {}
        _offset_vars = getattr(self, "_aaf_source_offset_vars", {})
        _pool = getattr(self, "_pool", None)
        if _offset_vars and _pool:
            try:
                assignments = _pool.get_assignments()   # {token: [paths]}
                for tok, paths in assignments.items():
                    for p in paths:
                        base = os.path.splitext(os.path.basename(p))[0]
                        ov = _offset_vars.get(base)
                        if ov:
                            try:
                                aaf_offsets.setdefault(tok, []).append(
                                    float(ov.get()))
                            except (ValueError, TypeError):
                                pass
            except Exception:
                pass

        total  = len(clips)
        n_acc  = sum(1 for c in clips if c["user_action"] == "accepted")
        n_adj  = sum(1 for c in clips if c["user_action"] == "adjusted")
        n_ign  = sum(1 for c in clips if c["user_action"] == "ignored")
        n_unr  = sum(1 for c in clips if c["user_action"] == "unreviewed")

        return {
            "generated":  datetime.datetime.now().isoformat(timespec="seconds"),
            "script":     getattr(self, "_script_path", ""),
            "clips":      clips,
            "summary": {
                "total":          total,
                "by_user_action": {
                    "accepted":   n_acc,
                    "adjusted":   n_adj,
                    "ignored":    n_ign,
                    "unreviewed": n_unr,
                },
                "automation_rate":        round((n_acc + n_adj) / total, 3) if total else 0,
                "cross_table":            cross,
                "confidence_calibration": conf_cal,
                "position_accuracy":      pos_acc,
                "ordering_violations":    ordering_violations,
                "by_token":               by_tok,
                "aaf_sync_offsets":       aaf_offsets,
            },
        }

    def _write_diagnostic(self):
        """Write diagnostic JSON to .pb_cache/. Called after export."""
        path = self._diagnostic_path()
        if not path:
            return
        try:
            diag = self._build_diagnostic()
            with open(path, "w", encoding="utf-8") as f:
                json.dump(diag, f, indent=2)
        except Exception:
            pass

    def _show_diagnostic(self):
        """Pop up a human-readable diagnostic summary for algorithm tuning."""
        try:
            diag = self._build_diagnostic()
        except Exception as ex:
            messagebox.showerror("Diagnostic error", str(ex))
            return

        s     = diag["summary"]
        total = s["total"]
        ba    = s["by_user_action"]
        ct    = s["cross_table"]
        cc    = s["confidence_calibration"]
        pa    = s.get("position_accuracy", {})
        bt    = s["by_token"]

        dlg = tk.Toplevel(self)
        dlg.title("Session Diagnostic")
        dlg.configure(bg=BG)
        dlg.resizable(True, True)

        # ── Scrollable body ───────────────────────────────────────────────────
        outer = tk.Frame(dlg, bg=BG)
        outer.pack(fill="both", expand=True, padx=16, pady=12)

        def _section(txt):
            tk.Frame(outer, bg=ACCENT, height=1).pack(fill="x", pady=(14, 4))
            tk.Label(outer, text=txt, font=FL, bg=BG, fg=ACCENT).pack(anchor="w")

        def _row(label, value, fg=TEXT):
            f = tk.Frame(outer, bg=BG)
            f.pack(fill="x", pady=1)
            tk.Label(f, text=label, font=FB, bg=BG, fg=SUB,
                     width=34, anchor="w").pack(side="left")
            tk.Label(f, text=str(value), font=FB, bg=BG, fg=fg).pack(side="left")

        def _table(headers, rows, col_widths):
            f = tk.Frame(outer, bg=SURF,
                         highlightbackground=BORDER, highlightthickness=1)
            f.pack(fill="x", pady=(4, 0))
            hf = tk.Frame(f, bg=SURF2)
            hf.pack(fill="x")
            for h, w in zip(headers, col_widths):
                tk.Label(hf, text=h, font=FL, bg=SURF2, fg=ACCENT,
                         width=w, anchor="w", padx=6).pack(side="left")
            for ri, row_vals in enumerate(rows):
                rf = tk.Frame(f, bg=SURF if ri % 2 == 0 else SURF2)
                rf.pack(fill="x")
                for val, w in zip(row_vals, col_widths):
                    tk.Label(rf, text=str(val), font=FB, bg=rf["bg"], fg=TEXT,
                             width=w, anchor="w", padx=6).pack(side="left")

        # ── Overview ──────────────────────────────────────────────────────────
        _section("OVERVIEW")
        _row("Total clips:", total)
        _row("Accepted as-is:",
             "{} ({:.0%})".format(ba["accepted"], ba["accepted"]/total if total else 0),
             SUCCESS)
        _row("Accepted with edits:",
             "{} ({:.0%})".format(ba["adjusted"], ba["adjusted"]/total if total else 0),
             WARN)
        _row("Ignored:",
             "{} ({:.0%})".format(ba["ignored"],  ba["ignored"] /total if total else 0),
             ERR)
        _row("Unreviewed:",
             "{} ({:.0%})".format(ba["unreviewed"], ba["unreviewed"]/total if total else 0),
             SUB)
        automation = s.get("automation_rate", 0)
        _row("Automation rate (used without edits):",
             "{:.0%}".format(ba["accepted"]/total if total else 0),
             SUCCESS if ba["accepted"]/total >= 0.7 else WARN)

        # ── Cross-table ───────────────────────────────────────────────────────
        _section("ALGO VERDICT  →  USER ACTION")
        DISPLAY_STATUSES = [
            ("ok / direct",      ["ok", "direct"]),
            ("low confidence",   ["low_confidence"]),
            ("no match",         ["no_match"]),
            ("error / no file",  ["error", "no_file", "not_run"]),
        ]
        ACTIONS = ["accepted", "adjusted", "ignored", "unreviewed"]
        ct_rows = []
        for label, statuses in DISPLAY_STATUSES:
            acc = sum(ct.get(st, {}).get("accepted",   0) for st in statuses)
            adj = sum(ct.get(st, {}).get("adjusted",   0) for st in statuses)
            ign = sum(ct.get(st, {}).get("ignored",    0) for st in statuses)
            unr = sum(ct.get(st, {}).get("unreviewed", 0) for st in statuses)
            row_tot = acc + adj + ign + unr
            ct_rows.append((label, row_tot, acc, adj, ign, unr))
        _table(
            ["ALGO VERDICT", "TOTAL", "ACCEPTED", "ADJUSTED", "IGNORED", "UNREVIEWED"],
            ct_rows,
            [18,  7,  10,  10,  9,  12],
        )

        # ── Confidence calibration ────────────────────────────────────────────
        _section("CONFIDENCE CALIBRATION")
        cc_rows = []
        for label, data in cc.items():
            n    = data["n"]
            used = data["used"]
            rate = data["rate"]
            bar  = ("█" * int((rate or 0) * 10)).ljust(10)
            cc_rows.append((label, n, used,
                            "{:.0%}  {}".format(rate, bar) if rate is not None else "—"))
        _table(
            ["CONFIDENCE", "CLIPS", "USED", "USAGE RATE"],
            cc_rows,
            [12, 7, 6, 22],
        )

        # ── Position accuracy ─────────────────────────────────────────────────
        if pa:
            _section("POSITION ACCURACY  (algo vs script timecode, accepted clips)")
            _row("Mean |Δ IN|:",  "{:.2f}s".format(pa["mean_abs_delta_in_s"]))
            _row("Mean |Δ OUT|:", "{:.2f}s".format(pa["mean_abs_delta_out_s"]))
            _row("Clips >1s off on IN:", str(pa["clips_over_1s_off"]))
            _row("Clips >2s off on IN:", str(pa["clips_over_2s_off"]), ERR if pa["clips_over_2s_off"] > 0 else TEXT)

        # ── Ordering violations ───────────────────────────────────────────────
        ovs = s.get("ordering_violations", [])
        if ovs:
            _section("ORDERING VIOLATIONS  ({} clips matched out of sequence)".format(len(ovs)))
            tk.Label(outer,
                     text="These clips matched a position in the interview earlier than the "
                          "previous pull from the same speaker — likely a wrong instance of "
                          "a repeated phrase.",
                     font=FB, bg=BG, fg=SUB,
                     wraplength=660, justify="left").pack(anchor="w", pady=(0, 4))
            ov_rows = []
            for ov in ovs:
                ov_rows.append((
                    ov["token"],
                    "#{:03d}".format(ov["order"]),
                    "{:.1f}s".format(ov["rec_in_s"]),
                    "-{:.1f}s".format(ov["went_back_s"]),
                    (ov.get("matched_text") or "")[:40],
                ))
            _table(
                ["TOKEN", "ORDER", "MATCHED AT", "WENT BACK", "MATCHED TEXT"],
                ov_rows,
                [14, 7, 11, 10, 42],
            )

        # ── Per-token ─────────────────────────────────────────────────────────
        _section("PER TOKEN")
        tok_rows = []
        for tok, e in sorted(bt.items(), key=lambda x: -x[1]["total"]):
            n   = e["total"]
            ok  = e["accepted"] + e["adjusted"]
            pct = "{:.0%}".format(ok/n) if n else "—"
            n_ov = e.get("ordering_violations", 0)
            tok_rows.append((
                tok, n,
                "{}/{}".format(e["algo_ok"], e["total"]),
                e["accepted"], e["adjusted"], e["ignored"], pct,
                n_ov if n_ov else "—",
            ))
        _table(
            ["TOKEN", "CLIPS", "ALGO OK/TOTAL", "ACCEPTED", "ADJUSTED", "IGNORED", "USED%", "SEQ?"],
            tok_rows,
            [16, 6, 14, 10, 10, 8, 7, 5],
        )

        # ── Footer ────────────────────────────────────────────────────────────
        dp = self._diagnostic_path()
        if dp:
            tk.Frame(outer, bg=BORDER, height=1).pack(fill="x", pady=(14, 4))
            tk.Label(outer, text="JSON: {}".format(dp),
                     font=("Courier New", 8), bg=BG, fg=SUB,
                     wraplength=700, justify="left").pack(anchor="w")

        self._btn(outer, "CLOSE", dlg.destroy, small=True).pack(pady=(12, 0))

        # ── Size and centre ───────────────────────────────────────────────────
        dlg.update_idletasks()
        w, h = max(680, dlg.winfo_reqwidth()), min(820, dlg.winfo_reqheight() + 20)
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        dlg.geometry("{}x{}+{}+{}".format(w, h, (sw-w)//2, (sh-h)//2))

    def _s4_snapshot(self):
        """Return a serialisable snapshot of the current Step 4 card states."""
        snap = {}
        for e in getattr(self, "_rv", []):
            order = e["res"]["order"]
            r = e["res"]
            entry = {
                "segments":   r.get("segments", []),
                "rec_in_tc":  r.get("rec_in_tc",  ""),
                "rec_out_tc": r.get("rec_out_tc", ""),
                "rec_in_s":   r.get("rec_in_s",   0.0),
                "rec_out_s":  r.get("rec_out_s",  0.0),
                "status":     r.get("status", ""),
                "ignored":    e["skip_var"].get(),
                "accepted":   e.get("accepted_flag", [False])[0],
                "token":        r.get("token", ""),
                "source_audio": r.get("source_audio", ""),
            }
            if r.get("_s4_reassigned"):
                entry["reassigned"]    = True
                entry["export_source"] = r.get("export_source", "")
            if "gap_after_s" in r:
                entry["gap_after_s"] = r["gap_after_s"]
            # Spotting markers from the Assembly view (see engines.place_markers)
            if r.get("markers"):
                entry["markers"] = list(r["markers"])
            # Silence at the joins of regions split off and moved on the
            # Assembly track (see engines.kept_segments)
            if r.get("seg_gaps"):
                entry["seg_gaps"] = list(r["seg_gaps"])
            # Fades set on the pull's own edges (see engines.edge_fade)
            if r.get("fades"):
                entry["fades"] = [dict(m) for m in r["fades"]]
            # What the pull says -- a merge (_assembly_merge_pulls) changes it
            for _k in ("quote_text", "matched_text", "script_span"):
                if r.get(_k) is not None:
                    entry[_k] = list(r[_k]) if _k == "script_span" else r[_k]
            if r.get("_merged_into") is not None:
                entry["merged_into"] = r["_merged_into"]
            # Persist VO takes_data so edited segments survive save/load cycles
            if r.get("is_vo") and r.get("takes_data"):
                entry["takes_data"] = r["takes_data"]
                entry["best_take_index"] = r.get("best_take_index", 0)
            snap[str(order)] = entry
        return snap

    # Coalescing window for Step 4 state writes, in ms.  Short enough
    # that a crash loses nothing a user would notice, long enough that
    # holding X to burn through a run of cards writes once, not once
    # per card.
    _S4_SAVE_DEBOUNCE_MS = 400

    def _s4_save(self):
        """Schedule a Step 4 state write (coalescing rapid edits).

        The actual work is _s4_save_flush.  It writes the state sidecar,
        re-reads the conform baseline, takes a SECOND full snapshot and
        writes the user-edits diff sidecar — ~25 ms of blocking
        main-thread I/O measured on a real 212-pull project, and it used
        to run synchronously on every accept, ignore-toggle, X keypress,
        status change, undo and redo.

        Every navigation away from Step 4 goes through _clear, and app
        close goes through _on_app_close; both flush synchronously, so
        nothing is ever lost by deferring.
        """
        # Every Step 4 change comes through here, so this is where the
        # Assembly view hears about it.
        if self._assembly is not None:
            self._assembly.schedule_refresh()
        # ...and where a narrator's script is checked against the cut again.
        _cov = getattr(self, "_coverage_changed", None)
        if _cov is not None:
            _cov()
        if not self._step4_state_path():
            return
        self._s4_save_pending = True
        _prev = getattr(self, "_s4_save_after_id", None)
        if _prev is not None:
            try: self.after_cancel(_prev)
            except Exception: pass
        self._s4_save_after_id = self.after(
            self._S4_SAVE_DEBOUNCE_MS, self._s4_save_flush)

    def _s4_save_flush(self):
        """Persist the current Step 4 state to a sidecar JSON file.

        Safe to call when nothing is pending — it just no-ops.
        """
        _prev = getattr(self, "_s4_save_after_id", None)
        if _prev is not None:
            try: self.after_cancel(_prev)
            except Exception: pass
            self._s4_save_after_id = None
        if not getattr(self, "_s4_save_pending", False):
            return
        self._s4_save_pending = False
        path = self._step4_state_path()
        if not path:
            return
        try:
            import json as _json
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(self._s4_snapshot(), f, indent=2)
        except Exception:
            pass
        # Refresh the user-edits diff sidecar so a post-session audit
        # has the latest snapshot of where the editor adjusted the
        # algorithm's output.  Wrapped because we don't want a diff
        # failure to block the primary state save.
        try:
            self._compute_user_edits_diff()
        except Exception:
            pass

    def _s4_load(self):
        """Return saved Step 4 state dict, or {} if none exists."""
        path = self._step4_state_path()
        if path and not os.path.isfile(path):
            # Legacy fallback: sidecar was written beside the script before this change
            if hasattr(self, '_script_path') and self._script_path:
                legacy = os.path.splitext(self._script_path)[0] + "_step4state.json"
                if os.path.isfile(legacy):
                    path = legacy
        if not path or not os.path.isfile(path):
            return {}
        try:
            import json as _json
            with open(path, "r", encoding="utf-8") as f:
                return _json.load(f)
        except Exception:
            return {}

    def _s4_apply_state(self, snap):
        """Apply a snapshot dict to the live _rv card list.

        Bulk operation: undo, redo, and the selective-re-reconcile
        restore all land here and drive the same per-row tally callbacks
        the card-build loop does.  Suppress the per-row UNCONFIRMED
        re-filter for the duration and re-sync once at the end —
        otherwise a single Ctrl+Z over a 212-row list runs a full
        unpack/re-sort/repack/flush cycle per changed row.
        """
        if "_default_gap" in snap:
            self.gap_var.set(snap["_default_gap"])
        if "_default_fade" in snap:
            self.fade_var.set(snap["_default_fade"])
        if "_default_fade_in" in snap:
            self.fade_in_var.set(snap["_default_fade_in"])
        if "_default_fade_out" in snap:
            self.fade_out_var.set(snap["_default_fade_out"])
        inc = getattr(self, "_s4_increment_confirmed", lambda s="": None)
        dec = getattr(self, "_s4_decrement_confirmed", lambda s="": None)
        _was_building     = getattr(self, "_s4_building", False)
        self._s4_building = True
        try:
            self._s4_apply_state_rows(snap, inc, dec)
        finally:
            self._s4_building = _was_building
        if not _was_building:
            _sync = getattr(self, "_s4_sync_unconfirmed", None)
            if _sync is not None:
                _sync()

    def _s4_apply_state_rows(self, snap, inc, dec):
        """Row-by-row body of _s4_apply_state (see the latch there)."""
        for e in getattr(self, "_rv", []):
            order = str(e["res"]["order"])
            if order not in snap:
                continue
            entry = snap[order]
            r = e["res"]

            # Restore segment data directly into the result dict
            if "segments" in entry:
                r["segments"]  = entry["segments"]
            if "rec_in_tc"  in entry:
                r["rec_in_tc"]  = entry["rec_in_tc"]
            if "rec_out_tc" in entry:
                r["rec_out_tc"] = entry["rec_out_tc"]
            if "rec_in_s"  in entry:
                r["rec_in_s"]  = entry["rec_in_s"]
            if "rec_out_s" in entry:
                r["rec_out_s"] = entry["rec_out_s"]
            if "status" in entry:
                r["status"] = entry["status"]
            if "gap_after_s" in entry:
                r["gap_after_s"] = entry["gap_after_s"]
            elif "gap_after_s" in r:
                del r["gap_after_s"]   # restore to "use global default"
            if "markers" in entry:
                r["markers"] = entry["markers"]
            elif "markers" in r:
                del r["markers"]
            if "seg_gaps" in entry:
                r["seg_gaps"] = entry["seg_gaps"]
            elif "seg_gaps" in r:
                del r["seg_gaps"]
            if "fades" in entry:
                r["fades"] = [dict(m) for m in entry["fades"]]
            elif "fades" in r:
                del r["fades"]
            for _k in ("quote_text", "matched_text"):
                if _k in entry:
                    r[_k] = entry[_k]
            if "script_span" in entry:
                r["script_span"] = tuple(entry["script_span"])
            if "merged_into" in entry:
                r["_merged_into"] = entry["merged_into"]
            else:
                r.pop("_merged_into", None)
            # Restore VO takes_data (keeps edited per-take segments in sync)
            if "takes_data" in entry and r.get("is_vo"):
                r["takes_data"] = entry["takes_data"]
                if "best_take_index" in entry:
                    r["best_take_index"] = entry["best_take_index"]

            was_ignored  = e["skip_var"].get()
            was_accepted = e.get("accepted_flag", [False])[0]
            snap_ignored  = entry.get("ignored",  False)
            snap_accepted = entry.get("accepted", False)

            # Apply ignore state (toggle_ignore_fn toggles, so only call when mismatch)
            if snap_ignored != was_ignored:
                e.get("toggle_ignore_fn", lambda **kw: None)(from_restore=True)

            # Apply accepted state and update tally counters
            if snap_accepted and not was_accepted:
                e["accepted_flag"][0] = True
                e.get("set_accepted_fn", lambda: None)()
                inc(r.get("status", ""))
            elif not snap_accepted and was_accepted:
                e["accepted_flag"][0] = False
                r["_s4_accepted"] = False   # the card's own flag, as un-accepting does
                e.get("set_normal_fn", lambda: None)()
                dec(r.get("status", ""))

    def _s4_undo_snapshot(self):
        """A snapshot for the undo history: the cards, plus the cut's
        default gap (set from the Assembly view), which isn't any one
        card's.  Kept out of _s4_snapshot itself -- its other readers (the
        state sidecar, the edits diff) expect one entry per pull."""
        snap = dict(self._s4_snapshot())
        snap["_default_gap"] = float(self.gap_var.get())
        snap["_default_fade"] = float(self.fade_var.get())
        if hasattr(self, "fade_in_var"):
            snap["_default_fade_in"] = float(self.fade_in_var.get())
            snap["_default_fade_out"] = float(self.fade_out_var.get())
        return snap

    def _s4_push_undo(self):
        """Save current state onto the undo stack before a mutation."""
        if getattr(self, "_s4_undo_hold", False):
            return                       # inside one step (_assembly_edit_many)
        stack = getattr(self, "_s4_undo_stack", None)
        if stack is None:
            self._s4_undo_stack = []
            self._s4_redo_stack = []
            stack = self._s4_undo_stack
        stack.append(self._s4_undo_snapshot())
        self._s4_redo_stack.clear()
        # Keep undo history bounded
        if len(stack) > 80:
            stack.pop(0)

    def _s4_undo(self, event=None):
        stack = getattr(self, "_s4_undo_stack", [])
        if not stack:
            return
        self._s4_redo_stack.append(self._s4_undo_snapshot())
        self._s4_apply_state(stack.pop())
        self._s4_save()
        self._s4_editor_markers_changed()

    def _s4_redo(self, event=None):
        stack = getattr(self, "_s4_redo_stack", [])
        if not stack:
            return
        self._s4_undo_stack.append(self._s4_undo_snapshot())
        self._s4_apply_state(stack.pop())
        self._s4_save()
        self._s4_editor_markers_changed()

    def _s4_x_toggle_ignore(self, event=None):
        """X key — toggle IGNORE on the most-recently-clicked Step 4 card."""
        # Ignore key presses that originate inside a text-entry widget so
        # that typing 'x' in a search box or entry field is never hijacked.
        # focus_get() can raise KeyError on Tk internal subwidgets (e.g. a
        # ttk.Combobox popdown); treat that as "no entry focused".
        try:
            focused = self.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if isinstance(focused, (tk.Entry, tk.Text)):
            return
        fn = getattr(self, "_s4_active_toggle", None)
        if fn is not None:
            fn()

    def _s4_reassign_dialog(self, res):
        """Open a picker letting the user swap this row's source file
        (and, for interview pulls, its token) from Step 4.  Covers the
        case the cross-token phrase search can't reach — the quote
        isn't findable in any other sidecar (typo, contraction drift,
        or the correct file was never transcribed).

        Interview pulls (default):
          Scope choice — "This pull only" or "Every pull in token".
          On apply: source_audio / token swapped; rec_in/out and segments
          reset to the script's authored TCs; _s4_accepted / _s4_ignored
          cleared; status → "provisional".

        VO blocks:
          No token dropdown (VO is bound to a script part), no scope
          (each VO block is independent).  On apply: takes_data is
          rebuilt as a single-entry list pointing at the new file,
          best_take_index reset to 0, segments cleared so the user
          defines the new range in the waveform editor.
        """
        if res.get("is_vo"):
            self._s4_reassign_vo(res)
            return

        cur_tok  = res.get("token", "")
        cur_file = res.get("source_audio", "") or res.get("source_video", "") or ""

        # ── Collect available tokens and the WHOLE pool of files ───────
        # The file picker shows every audio file in the pool prefixed
        # with its currently-assigned token so the user can pick any of
        # them regardless of what's in the token dropdown — the two
        # controls are independent.  Was previously filtered to the
        # selected token's files only, which hid most of the pool.
        tokens = list(getattr(self, "tokens", []) or [])
        if cur_tok and cur_tok not in tokens:
            tokens = [cur_tok] + tokens
        _pool_entries = []          # (display_str, path) — assigned files first
        _path_by_display = {}       # display_str → path
        for row in getattr(self._pool, "_rows", []) or []:
            _t = row.get("var").get() if row.get("var") else ""
            _p = row.get("path") or ""
            if not _p or is_video(_p):
                continue            # audio-only for interview reassign
            _tok_lbl = _t if (_t and _t != "— unassigned —") else "unassigned"
            _display = "[{}]  {}".format(_tok_lbl, os.path.basename(_p))
            # Disambiguate collisions on basename by tacking on a
            # short parent-dir hint (rare but real for card_A/C0001.wav
            # + card_B/C0001.wav multicam pools).
            if _display in _path_by_display and _path_by_display[_display] != _p:
                _display = "[{}]  {}  ({})".format(
                    _tok_lbl, os.path.basename(_p),
                    os.path.basename(os.path.dirname(_p)))
            _pool_entries.append((_display, _p))
            _path_by_display[_display] = _p
        # Sort: assigned tokens A→Z first, then unassigned; within
        # each group, by filename.
        _pool_entries.sort(key=lambda e: (
            e[0].startswith("[unassigned]"),
            e[0].lower(),
        ))

        dlg = tk.Toplevel(self)
        dlg.title("Reassign source")
        dlg.configure(bg=BG)
        dlg.transient(self); dlg.grab_set()
        dlg.resizable(True, True)
        dlg.minsize(1280, 480)

        tk.Label(dlg, text="Reassign this pull's source file and/or token.",
                 font=FB, bg=BG, fg=SUB, justify="left").pack(
                     anchor="w", padx=20, pady=(18, 4))
        _quote = (res.get("quote_text", "") or "").strip()
        if _quote:
            tk.Label(dlg, text="Quote: “{}”".format(
                        _quote if len(_quote) < 80 else _quote[:77] + "…"),
                     font=FB, bg=BG, fg=TEXT, justify="left",
                     wraplength=520).pack(anchor="w", padx=20, pady=(0, 12))

        # Token dropdown
        tk.Label(dlg, text="Token:", font=FB, bg=BG, fg=TEXT).pack(
            anchor="w", padx=20)
        tok_var = tk.StringVar(value=cur_tok)
        tok_cb  = ttk.Combobox(dlg, textvariable=tok_var, values=tokens,
                               state="readonly", font=FB, width=48)
        tok_cb.pack(padx=20, pady=(2, 12), fill="x")

        # File picker — a proper scrollable Listbox instead of a Combobox
        # so long basenames don't get clipped by widget width, and so it
        # visually resembles the pool's row-per-file layout Jordan sees
        # in Step 2.  Two-column-ish rendering (basename left, token
        # right) via space-padding on a fixed-width font.
        _BROWSE = "📁  Browse for a file not in the pool…"
        tk.Label(dlg, text="Source file  (all audio in the pool):",
                 font=FB, bg=BG, fg=TEXT).pack(anchor="w", padx=20)

        # Compute the pad width so basenames align in a "column".
        _bn_max = max([len(os.path.basename(_p)) for _d, _p in _pool_entries]
                       + [len(os.path.basename(cur_file)) if cur_file else 0,
                          20])
        _bn_pad = min(_bn_max, 60)   # cap so extreme names don't blow layout

        def _fmt_row(path, tok_lbl):
            bn  = os.path.basename(path)
            pad = " " * max(2, _bn_pad + 2 - len(bn))
            return "{}{}[{}]".format(bn, pad, tok_lbl)

        # Rebuild display strings using the two-column format; keep the
        # same _path_by_display mapping (regenerate to match new format).
        _path_by_display = {}
        _display_rows = []
        for _old_disp, _p in _pool_entries:
            # Recover the token label from the old "[TOK]  bn" prefix.
            _tok_lbl = _old_disp.split("]", 1)[0].lstrip("[") if _old_disp.startswith("[") else "?"
            _disp = _fmt_row(_p, _tok_lbl)
            # Disambiguate rare basename collisions by tacking parent-dir
            # onto the token-label side so the basename column stays clean.
            while _disp in _path_by_display and _path_by_display[_disp] != _p:
                _disp += "  · " + os.path.basename(os.path.dirname(_p))
            _display_rows.append((_disp, _p))
            _path_by_display[_disp] = _p

        # Alphabetize by basename so the list is scannable — display
        # strings already start with the basename, so a lower-case
        # sort of the display string sorts by filename directly.
        _display_rows.sort(key=lambda e: e[0].lower())

        # Current file: hoist to the top so Apply just works if the
        # user opened the dialog by accident.
        _cur_display = ""
        for i, (_disp, _p) in enumerate(_display_rows):
            if _p == cur_file:
                _cur_display = _disp
                _display_rows.insert(0, _display_rows.pop(i))
                break
        if cur_file and not _cur_display:
            _cur_display = _fmt_row(cur_file, "external")
            _display_rows.insert(0, (_cur_display, cur_file))
            _path_by_display[_cur_display] = cur_file

        # Scrollable Listbox.  Fixed-width font so the [TOK] column aligns.
        _lb_frame = tk.Frame(dlg, bg=BG)
        _lb_frame.pack(fill="both", expand=True, padx=20, pady=(2, 6))
        _lb = tk.Listbox(_lb_frame, font=("Consolas", 10),
                         activestyle="dotbox", height=12,
                         bg=SURF, fg=TEXT,
                         selectbackground=ACCENT, selectforeground=BG,
                         highlightthickness=1, highlightbackground=BORDER,
                         exportselection=False)
        _lb.pack(side="left", fill="both", expand=True)
        _lb_sb = tk.Scrollbar(_lb_frame, orient="vertical", command=_lb.yview)
        _lb_sb.pack(side="right", fill="y")
        _lb.configure(yscrollcommand=_lb_sb.set)
        for _disp, _p in _display_rows:
            _lb.insert("end", _disp)
        _lb.insert("end", _BROWSE)
        # Consume the mousewheel over the Listbox so it doesn't bubble
        # up to the Step 4 scroll canvas behind the dialog — otherwise
        # scrolling here scrolls the Step 4 review under the modal.
        def _lb_wheel(event, lb=_lb):
            lb.yview_scroll(int(-1 * (event.delta / 120)), "units")
            return "break"
        _lb.bind("<MouseWheel>", _lb_wheel)
        # Preselect the current file's row so Apply just works.
        if _cur_display:
            _lb.selection_set(0)
            _lb.activate(0); _lb.see(0)

        # file_var holds the CURRENTLY-SELECTED display string so the
        # existing apply logic (below) can look it up via _path_by_display.
        file_var = tk.StringVar(value=_cur_display or "")

        def _on_lb_select(_e=None):
            sel = _lb.curselection()
            if not sel:
                return
            v = _lb.get(sel[0])
            if v == _BROWSE:
                from tkinter.filedialog import askopenfilename
                p = askopenfilename(
                    parent=dlg, title="Source file",
                    filetypes=[("Audio", "*.wav *.mp3 *.aif *.aiff *.flac *.m4a"),
                               ("Video", "*.mov *.mp4 *.mkv"),
                               ("All", "*.*")])
                if not p:
                    return
                _disp = _fmt_row(p, "browsed")
                _path_by_display[_disp] = p
                _lb.insert(0, _disp)
                _lb.selection_clear(0, "end")
                _lb.selection_set(0)
                _lb.activate(0)
                file_var.set(_disp)
            else:
                file_var.set(v)
        _lb.bind("<<ListboxSelect>>", _on_lb_select)
        _lb.bind("<Double-Button-1>", lambda e: (_on_lb_select(), _apply()))

        # Scope
        scope_var = tk.StringVar(value="pull")
        sf = tk.Frame(dlg, bg=BG); sf.pack(anchor="w", padx=20, pady=(0, 4))
        tk.Label(sf, text="Scope:", font=FB, bg=BG, fg=TEXT).pack(side="left")
        for _v, _lbl in (("pull",  "This pull only"),
                         ("token", "Every pull in token “{}”".format(cur_tok))):
            tk.Radiobutton(sf, text=_lbl, variable=scope_var, value=_v,
                           font=FB, bg=BG, fg=TEXT, selectcolor=SURF2,
                           activebackground=BG, activeforeground=TEXT
                           ).pack(side="left", padx=(10, 0))
        # Honest note about export vs. review-only reach.  Token-scope
        # reassign registers _rereconcile_src_override so build_aaf uses
        # the new file; pull-scope stops at playback / the waveform
        # editor.  If you need per-pull export overrides, use token
        # scope after moving the pull to its own single-pull token.
        tk.Label(dlg,
                 text="Pull scope affects review/playback only.  "
                      "Token scope also updates the AAF/XML export source.",
                 font=FB, bg=BG, fg=SUB, justify="left",
                 wraplength=520).pack(anchor="w", padx=20, pady=(0, 12))

        result = {"ok": False}
        def _apply():
            _sel = file_var.get()
            if not _sel or _sel == _BROWSE:
                messagebox.showwarning("Pick a file",
                                       "Choose a source file first.",
                                       parent=dlg)
                return
            result["ok"] = True
            dlg.destroy()
        def _cancel():
            dlg.destroy()

        br = tk.Frame(dlg, bg=BG); br.pack(fill="x", padx=20, pady=(0, 16))
        self._btn(br, "Cancel", _cancel, small=True).pack(side="right")
        self._btn(br, "Apply", _apply, color=ACCENT,
                  small=True).pack(side="right", padx=(0, 8))

        dlg.update_idletasks()
        _px, _py = self.winfo_rootx(), self.winfo_rooty()
        _pw, _ph = self.winfo_width(), self.winfo_height()
        _dw, _dh = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        dlg.geometry("+{}+{}".format(_px + (_pw - _dw) // 2,
                                      _py + (_ph - _dh) // 2))
        self.wait_window(dlg)
        if not result["ok"]:
            return

        new_tok  = tok_var.get()
        # Display strings map back to real paths via _path_by_display.
        new_file = _path_by_display.get(file_var.get(), file_var.get())
        scope    = scope_var.get()

        # Identify affected rows
        if scope == "token":
            targets = [r for r in self.results if r.get("token") == cur_tok]
        else:
            targets = [res]

        # No undo push: _s4_snapshot captures TCs/accept-flags but not
        # token/source_audio/matched_text/words, so undoing a reassign
        # would leave the row half-restored and worse than the current
        # state.  Reassigns are terminal for now — a follow-up can
        # widen the snapshot if we want them undoable.

        # Token-scope reassigns propagate to the AAF/XML export via
        # _rereconcile_src_override: the export code pushes that file
        # to the front of int_assets[tok] at build time (main.py:6713)
        # so it becomes the token's primary track.  Pull-scope reassigns
        # only affect playback / the waveform editor — see the note in
        # the dialog when adding per-pull export overrides.
        if scope == "token" and new_tok == cur_tok:
            if not hasattr(self, "_rereconcile_src_override"):
                self._rereconcile_src_override = {}
            self._rereconcile_src_override[cur_tok] = new_file

        for r in targets:
            r["token"]         = new_tok
            r["source_audio"]  = new_file
            # Export reads this, not source_audio (which may point at a
            # transcript mix or a pool fallback) — see _collect_export_inputs.
            r["export_source"] = new_file
            r["_s4_reassigned"] = True   # user-owned: never re-matched over
            r.pop("source_video", None)
            if is_video(new_file):
                r["source_video"] = new_file
            # Reset to script-authored TCs — the previous reconciled
            # window was against a different file and can't be trusted.
            _oi = r.get("orig_in_s",  r.get("rec_in_s",  0.0))
            _oo = r.get("orig_out_s", r.get("rec_out_s", 0.0))
            r["rec_in_s"]  = _oi
            r["rec_out_s"] = _oo
            r["rec_in_tc"]  = r.get("in_tc",  "")
            r["rec_out_tc"] = r.get("out_tc", "")
            r["segments"]  = [(_oi, _oo)]
            r["words"]     = []
            r["matched_text"]  = r.get("quote_text", "")
            r["confidence"]    = 0.0
            r["status"]        = "provisional"
            r.pop("_s4_accepted",   None)
            r.pop("_s4_ignored",    None)
            r.pop("_original_status", None)

        self._s4_save()
        self._step4()

    def _s4_reassign_vo(self, res):
        """Reassign a VO block's source audio file.

        Unlike interview pulls, VO isn't a token-scoped concept — each
        VO block is bound to a specific script part and identified by
        its VO id.  The pool tracks VO audio under "VO: <part name>"
        tokens (see gui_components.py:1419), so the file picker is
        filtered to those rows for the block's part_index.

        On apply the block's takes_data is rebuilt as a single-entry
        list pointing at the new file, best_take_index reset to 0,
        source_audio + segments cleared so the waveform editor opens
        clean and the user defines the new range from scratch.  Flags
        and status reset the same way interview reassigns do.
        """
        if res.get("monolog"):
            # A monolog pull is a stretch of the narration read, not a part's
            # own file: change it by choosing another reading of its lines.
            messagebox.showinfo(
                "Choose another reading",
                "This pull is cut from the narration recordings.  To use a "
                "different delivery of these lines, open the Assembly view, "
                "select the pull and press ↑ / ↓.  To widen or "
                "narrow it, trim its edges there or open it in the editor.",
                parent=self)
            return
        pi = res.get("part_index", -1)
        # Look up the human-readable part name from the pool so the
        # dialog can label WHICH VO we're editing.  Falls back to the
        # numeric part_index if pool state isn't queryable.
        part_name = None
        try:
            for _p in getattr(self._pool, "_parts", []) or []:
                if _p.get("index") == pi:
                    part_name = _p.get("name")
                    break
        except Exception:
            pass
        part_label = part_name or ("Part {}".format(pi))

        # Gather EVERY audio file in the pool, labelled by its current
        # assignment.  Files already assigned to this VO part are
        # bubbled to the top, but the user can pick any file — VO
        # blocks that were mis-assigned in the pool need access to the
        # full list.
        _pool_entries = []
        _path_by_display = {}
        _this_vo_key = "VO: " + (part_name or "")
        for row in getattr(self._pool, "_rows", []) or []:
            _t = row.get("var").get() if row.get("var") else ""
            _p = row.get("path") or ""
            if not _p or is_video(_p):
                continue
            _tok_lbl = _t if (_t and _t != "— unassigned —") else "unassigned"
            _display = "[{}]  {}".format(_tok_lbl, os.path.basename(_p))
            if _display in _path_by_display and _path_by_display[_display] != _p:
                _display = "[{}]  {}  ({})".format(
                    _tok_lbl, os.path.basename(_p),
                    os.path.basename(os.path.dirname(_p)))
            _pool_entries.append((_display, _p, _t == _this_vo_key))
            _path_by_display[_display] = _p
        # Files assigned to THIS VO part first, then the rest alpha.
        _pool_entries.sort(key=lambda e: (not e[2], e[0].lower()))

        # Current audio for this VO — takes_data[best_i]["apath"] wins
        # if present; fall back to source_audio; then to nothing.
        _td = res.get("takes_data") or []
        _bi = res.get("best_take_index", 0) or 0
        cur_file = ""
        if 0 <= _bi < len(_td) and isinstance(_td[_bi], dict):
            cur_file = _td[_bi].get("apath", "") or ""
        if not cur_file:
            cur_file = res.get("source_audio", "") or ""

        dlg = tk.Toplevel(self)
        dlg.title("Reassign VO source")
        dlg.configure(bg=BG)
        dlg.transient(self); dlg.grab_set()
        dlg.resizable(True, True)
        dlg.minsize(1280, 480)

        tk.Label(dlg, text="Reassign this VO block's source audio file.",
                 font=FB, bg=BG, fg=SUB, justify="left").pack(
                     anchor="w", padx=20, pady=(18, 4))
        _quote = (res.get("quote_text", "") or "").strip()
        if _quote:
            tk.Label(dlg, text="VO ({}): “{}”".format(
                        part_label,
                        _quote if len(_quote) < 80 else _quote[:77] + "…"),
                     font=FB, bg=BG, fg=TEXT, justify="left",
                     wraplength=520).pack(anchor="w", padx=20, pady=(0, 12))

        _BROWSE = "📁  Browse for a file not in the pool…"
        tk.Label(dlg, text="Source file  (all audio in the pool):",
                 font=FB, bg=BG, fg=TEXT).pack(anchor="w", padx=20)

        # Two-column row layout (basename left, [TOK] right) matching
        # the interview dialog + the Step-2 pool visual.  See the same
        # comment in _s4_reassign_dialog for why we use a Listbox
        # instead of a Combobox.
        _bn_max = max([len(os.path.basename(_p)) for _d, _p, _m in _pool_entries]
                       + [len(os.path.basename(cur_file)) if cur_file else 0,
                          20])
        _bn_pad = min(_bn_max, 60)

        def _fmt_row(path, tok_lbl):
            bn  = os.path.basename(path)
            pad = " " * max(2, _bn_pad + 2 - len(bn))
            return "{}{}[{}]".format(bn, pad, tok_lbl)

        _path_by_display = {}
        _display_rows = []
        for _old_disp, _p, _mine in _pool_entries:
            _tok_lbl = _old_disp.split("]", 1)[0].lstrip("[") if _old_disp.startswith("[") else "?"
            _disp = _fmt_row(_p, _tok_lbl)
            while _disp in _path_by_display and _path_by_display[_disp] != _p:
                _disp += "  · " + os.path.basename(os.path.dirname(_p))
            _display_rows.append((_disp, _p))
            _path_by_display[_disp] = _p

        # Alphabetize by basename.  Display strings start with basename,
        # so a lower-case sort of the display sorts by filename.
        _display_rows.sort(key=lambda e: e[0].lower())

        _cur_display = ""
        for i, (_disp, _p) in enumerate(_display_rows):
            if _p == cur_file:
                _cur_display = _disp
                _display_rows.insert(0, _display_rows.pop(i))
                break
        if cur_file and not _cur_display:
            _cur_display = _fmt_row(cur_file, "external")
            _display_rows.insert(0, (_cur_display, cur_file))
            _path_by_display[_cur_display] = cur_file

        _lb_frame = tk.Frame(dlg, bg=BG)
        _lb_frame.pack(fill="both", expand=True, padx=20, pady=(2, 6))
        _lb = tk.Listbox(_lb_frame, font=("Consolas", 10),
                         activestyle="dotbox", height=12,
                         bg=SURF, fg=TEXT,
                         selectbackground=ACCENT, selectforeground=BG,
                         highlightthickness=1, highlightbackground=BORDER,
                         exportselection=False)
        _lb.pack(side="left", fill="both", expand=True)
        _lb_sb = tk.Scrollbar(_lb_frame, orient="vertical", command=_lb.yview)
        _lb_sb.pack(side="right", fill="y")
        _lb.configure(yscrollcommand=_lb_sb.set)
        for _disp, _p in _display_rows:
            _lb.insert("end", _disp)
        _lb.insert("end", _BROWSE)
        # Consume mousewheel so the Step-4 canvas behind the modal
        # doesn't scroll along with the Listbox.
        def _vo_lb_wheel(event, lb=_lb):
            lb.yview_scroll(int(-1 * (event.delta / 120)), "units")
            return "break"
        _lb.bind("<MouseWheel>", _vo_lb_wheel)
        if _cur_display:
            _lb.selection_set(0)
            _lb.activate(0); _lb.see(0)

        file_var = tk.StringVar(value=_cur_display or "")

        def _on_lb_select(_e=None):
            sel = _lb.curselection()
            if not sel:
                return
            v = _lb.get(sel[0])
            if v == _BROWSE:
                from tkinter.filedialog import askopenfilename
                p = askopenfilename(
                    parent=dlg, title="VO source file",
                    filetypes=[("Audio", "*.wav *.mp3 *.aif *.aiff *.flac *.m4a"),
                               ("All", "*.*")])
                if not p:
                    return
                _disp = _fmt_row(p, "browsed")
                _path_by_display[_disp] = p
                _lb.insert(0, _disp)
                _lb.selection_clear(0, "end")
                _lb.selection_set(0)
                _lb.activate(0)
                file_var.set(_disp)
            else:
                file_var.set(v)
        _lb.bind("<<ListboxSelect>>", _on_lb_select)
        _lb.bind("<Double-Button-1>", lambda e: (_on_lb_select(), _apply()))

        tk.Label(dlg,
                 text="VO segments will be cleared — set the new IN/OUT "
                      "in the waveform editor after applying.",
                 font=FB, bg=BG, fg=SUB, justify="left",
                 wraplength=520).pack(anchor="w", padx=20, pady=(0, 12))

        result = {"ok": False}
        def _apply():
            if not file_var.get() or file_var.get() == _BROWSE:
                messagebox.showwarning("Pick a file",
                                       "Choose a source file first.",
                                       parent=dlg)
                return
            result["ok"] = True
            dlg.destroy()
        def _cancel():
            dlg.destroy()

        br = tk.Frame(dlg, bg=BG); br.pack(fill="x", padx=20, pady=(0, 16))
        self._btn(br, "Cancel", _cancel, small=True).pack(side="right")
        self._btn(br, "Apply", _apply, color=ACCENT,
                  small=True).pack(side="right", padx=(0, 8))

        dlg.update_idletasks()
        _px, _py = self.winfo_rootx(), self.winfo_rooty()
        _pw, _ph = self.winfo_width(), self.winfo_height()
        _dw, _dh = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        dlg.geometry("+{}+{}".format(_px + (_pw - _dw) // 2,
                                      _py + (_ph - _dh) // 2))
        self.wait_window(dlg)
        if not result["ok"]:
            return

        new_file = _path_by_display.get(file_var.get(), file_var.get())

        # Rebuild takes_data with the new single-entry take.  Segments
        # cleared so build_aaf's takes_data[best_i]["segments"] read at
        # engines.py:build_aaf-time skips this clip until the user
        # opens the waveform editor and sets a range.  source_audio
        # also updated because the Step-4 card + editor both read that
        # field first before takes_data (main.py:5860).
        res["takes_data"]      = [{"apath": new_file, "segments": []}]
        res["best_take_index"] = 0
        res["source_audio"]    = new_file
        res.pop("source_video", None)
        if is_video(new_file):
            res["source_video"] = new_file
        res["segments"]        = []
        res["rec_in_s"]        = 0.0
        res["rec_out_s"]       = 0.0
        res["rec_in_tc"]       = "00:00:00"
        res["rec_out_tc"]      = "00:00:00"
        res["matched_text"]    = ""
        res["confidence"]      = 0.0
        res["_s4_reassigned"]  = True   # user-owned: never re-matched over
        res.pop("_s4_accepted",   None)
        res.pop("_s4_ignored",    None)
        res.pop("_original_status", None)

        # Try to reconcile immediately against the new file's cached
        # transcript.  If none exists, kick off a background transcribe
        # + reconcile and mark the row "transcribing" so the user has
        # a visible indicator that work is happening.
        _cached_words, _blobs = engines.pb_transcript_load(new_file)
        if _cached_words is None:
            _cached_words = engines.cache_load(new_file)
            _blobs = None

        if _cached_words:
            # Cache hit — reconcile completes synchronously, and
            # results change enough (TCs, segments, status) that a
            # full rebuild is the honest way to reflect them.
            self._s4_reconcile_vo_row(res, new_file, _cached_words, _blobs)
            res.setdefault("status", "provisional")
            self._s4_save()
            try:
                _cv = getattr(self, "_s4_scroll_canvas", None)
                if _cv is not None:
                    self._s4_pending_scroll_frac = float(_cv.yview()[0])
            except Exception:
                pass
            self._step4()
        else:
            # Bg transcribe path — SKIP the full rebuild here.  A full
            # _step4() at this point produced the "screen blanks and
            # cycles through each row before returning" jitter Jordan
            # reported, because packing 200+ cards is not free.
            # Instead patch this ONE card's status label surgically
            # to "transcribing…"; the eventual completion callback in
            # _s4_transcribe_and_reconcile_vo will do the full rebuild
            # ONCE, when the results actually change.
            res["status"] = "transcribing"
            self._s4_patch_card_status(res)
            self._s4_save()
            threading.Thread(
                target=self._s4_transcribe_and_reconcile_vo,
                args=(res, new_file), daemon=True).start()

    # ── Live merge of background reconcile results into Step 4 ─────────────
    #
    # REVIEW NOW lets the user work on provisional rows (script timecodes)
    # while matching runs.  Real results arrive one token / VO part at a
    # time and are merged INTO the existing row dicts rather than swapping
    # self.results for a new list: every card closure and any open
    # waveform editor holds a reference to the old dict, so a swap left
    # them editing an orphan the export never saw.

    _PRE_MATCH_STATUSES = ("provisional", "not_run")
    # Keys Step 4 owns on a row; a fresh reconcile result never overwrites them.
    _S4_OWNED_KEYS = ("_s4_accepted", "_s4_ignored", "_bg_note", "_prov_segs")

    def _s4_is_live(self):
        rv = getattr(self, "_rv", None)
        try:
            return bool(rv) and bool(rv[0]["card"].winfo_exists())
        except Exception:
            return False

    @staticmethod
    def _segs_same(a, b, tol=0.05):
        a = list(a or [])
        b = list(b or [])
        if len(a) != len(b):
            return False
        return all(abs(float(x[0]) - float(y[0])) <= tol
                   and abs(float(x[1]) - float(y[1])) <= tol
                   for x, y in zip(a, b))

    def _bg_merge_row(self, cur, fresh):
        """Fold one reconciled result into its existing row dict (data only).

        Returns "upgraded" (row now carries the real match), "reopened"
        (row was accepted with untouched script timecodes — it takes the
        real match and goes back to unconfirmed), "kept" (hand-edited or
        reassigned — the user's version stays), or None (nothing to do).
        """
        if fresh.get("_refined"):
            return self._refine_merge_row(cur, fresh)
        if cur.get("_bg_matched"):
            return None
        cur["_bg_matched"] = True
        pre = (cur.get("_original_status") or cur.get("status", "")) \
            in self._PRE_MATCH_STATUSES
        if not pre:
            # Already resolved against real data (carried over from a
            # previous run) or its status was set by hand.
            return None

        # Reassigned while provisional: the fresh result was matched
        # against the OLD audio, so it is wrong for this row now — even
        # when the token stayed the same and only the file changed.
        if cur.get("_s4_reassigned") or (
                fresh.get("token") and cur.get("token")
                and fresh.get("token") != cur.get("token")):
            cur["_bg_note"] = "reassigned before matching finished — kept"
            return "kept"

        accepted = bool(cur.get("_s4_accepted"))
        if accepted and not self._segs_same(cur.get("segments"),
                                            cur.get("_prov_segs")):
            # Hand-edited: their cut wins.  Re-point the bucket bookkeeping
            # at the real status so a later un-accept lands correctly.
            cur["_original_status"] = fresh.get("status", "")
            _i, _o = fresh.get("rec_in_tc", ""), fresh.get("rec_out_tc", "")
            cur["_bg_note"] = ("kept your edit — matcher found {} → {}".format(_i, _o)
                               if _i and _o else "kept your edit")
            return "kept"

        keep = {k: cur[k] for k in self._S4_OWNED_KEYS if k in cur}
        cur.clear()
        cur.update(fresh)
        cur.update(keep)
        cur["_bg_matched"] = True
        # The cut as the matcher made it: what tells an accepted row that
        # was never touched from one trimmed by hand, when a better match
        # arrives later (refine._refine_merge_row).
        cur["_match_segs"] = [list(s) for s in cur.get("segments") or []]
        if accepted:
            cur["_s4_accepted"] = False
            cur["_bg_note"] = ("real match arrived after you accepted the "
                               "script timecodes — check again")
            return "reopened"
        return "upgraded"

    def _bg_apply_batch(self, batch, final=False, _tries=0):
        """Main thread.  Merge a batch of reconciled rows and patch Step 4."""
        if getattr(self, "_s4_building", False) and _tries < 120:
            # Cards half-built — try again once the build finishes.  Capped:
            # a build that raised leaves the latch set (see _step4).
            self.after(250, lambda: self._bg_apply_batch(batch, final, _tries + 1))
            return
        if self.results is None:
            self.results = []
        by_order = {r.get("order"): r for r in self.results}
        editing  = getattr(self, "_s4_editing_row", None)
        deferred = self.__dict__.setdefault("_bg_deferred", {})
        stats    = self.__dict__.setdefault(
            "_bg_stats", {"upgraded": 0, "reopened": 0, "kept": 0})
        touched  = []
        added    = False
        for fresh in batch:
            order = fresh.get("order")
            cur = by_order.get(order)
            if cur is None:
                self.results.append(fresh)      # no card; export still sees it
                by_order[order] = fresh
                added = True
                continue
            if cur is fresh:
                continue
            if editing is not None and cur is editing:
                deferred[order] = fresh         # applied when the editor closes
                continue
            deferred.pop(order, None)
            action = self._bg_merge_row(cur, fresh)
            if action:
                stats[action] += 1
                touched.append((cur, action))
        if added:
            self.results.sort(key=lambda r: r.get("order", 0))
        if touched:
            self._bg_patch_undo(touched)
        if self._s4_is_live():
            self._bg_patch_cards(touched)
            if touched:
                self._s4_save()
        self._bg_strip_refresh()
        if final:
            self._bg_finish_live()

    def _bg_flush_deferred(self, row):
        """Editor on `row` closed — apply the match that waited for it."""
        if getattr(self, "_s4_editing_row", None) is row:
            self._s4_editing_row = None
        fresh = (getattr(self, "_bg_deferred", None) or {}).pop(row.get("order"), None)
        if fresh is None:
            self._bg_strip_refresh()
            return
        self._bg_apply_batch([fresh])
        if not getattr(self, "_bg_reconcile_active", False):
            self._bg_finish_live()

    def _bg_patch_undo(self, touched):
        """Undo must not put a replaced row back to its script timecodes."""
        stacks = [getattr(self, "_s4_undo_stack", None) or [],
                  getattr(self, "_s4_redo_stack", None) or []]
        for r, action in touched:
            if action == "kept":
                continue
            key = str(r.get("order"))
            for stack in stacks:
                for snap in stack:
                    ent = snap.get(key)
                    if ent is None:
                        continue
                    ent.update(segments=r.get("segments", []),
                               rec_in_tc=r.get("rec_in_tc", ""),
                               rec_out_tc=r.get("rec_out_tc", ""),
                               rec_in_s=r.get("rec_in_s", 0.0),
                               rec_out_s=r.get("rec_out_s", 0.0),
                               status=r.get("status", ""))
                    if action == "reopened":
                        ent["accepted"] = False
                    if r.get("is_vo") and r.get("takes_data"):
                        ent["takes_data"] = r["takes_data"]

    def _bg_patch_cards(self, touched):
        rv = {id(e["res"]): e for e in (getattr(self, "_rv", None) or [])}
        for r, action in touched:
            e = rv.get(id(r))
            if e is None:
                continue
            try:
                if e["accepted_flag"][0] and not r.get("_s4_accepted"):
                    e["accepted_flag"][0] = False
                    e["set_normal_fn"]()
                self._s4_patch_card_status(r)
                fn = e.get("refresh_detail_fn")
                if fn:
                    fn()
            except tk.TclError:
                pass
        _rc = getattr(self, "_s4_recount_tallies", None)
        if _rc and touched:
            _rc()

    def _bg_strip_refresh(self):
        """Say what the background reconcile is actually doing right now."""
        if not getattr(self, "_bg_reconcile_active", False) \
                and not getattr(self, "_bg_deferred", None):
            return
        lbl = getattr(self, "_bg_strip_msg_lbl", None)
        cnt = getattr(self, "_bg_strip_count_lbl", None)
        try:
            if lbl is None or not lbl.winfo_exists():
                return
        except tk.TclError:
            return
        rows    = self.results or []
        total   = len(rows)
        pending = sum(1 for r in rows
                      if not r.get("_bg_matched")
                      and (r.get("_original_status") or r.get("status"))
                      in self._PRE_MATCH_STATUSES)
        matched = total - pending
        stats   = getattr(self, "_bg_stats", None) or {}
        waiting = len(getattr(self, "_bg_deferred", None) or {})
        if not getattr(self, "_bg_reconcile_active", False):
            msg = "Matching finished"
        elif matched == 0:
            msg = ("Transcribing in background from the top of the script — "
                   "nothing matched yet.  Clips show script timecodes until "
                   "the first pass reaches them.")
        elif self._monolog:
            msg = ("Hearing the read — {} of {} paragraphs in.  The read is cut "
                   "properly once it has all been heard.".format(matched, total))
        else:
            msg = ("Matching in background — {} of {} clips have real matches; "
                   "the rest still show script timecodes.".format(matched, total))
        extra = []
        if stats.get("reopened"):
            extra.append("{} accepted clip{} reopened to re-check".format(
                stats["reopened"], "" if stats["reopened"] == 1 else "s"))
        if waiting:
            extra.append("{} match{} waiting for the editor to close".format(
                waiting, "" if waiting == 1 else "es"))
        if extra:
            msg += "   ·   " + "   ·   ".join(extra)
        try:
            lbl.config(text=msg)
            if cnt is not None:
                cnt.config(text="{} still provisional".format(pending))
        except tk.TclError:
            pass

    def _bg_finish_live(self):
        """Reconcile done while the user is on Step 4: settle in place, no rebuild."""
        if getattr(self, "_bg_deferred", None):
            self._bg_strip_refresh()        # still waiting on an open editor
            return
        _af = getattr(self, "_s4_apply_filter", None)
        if _af and self._s4_is_live():
            try:
                _af()                        # re-sort now statuses are real
            except Exception:
                pass
        frm = getattr(self, "_bg_strip_frame", None)
        lbl = getattr(self, "_bg_strip_msg_lbl", None)
        cnt = getattr(self, "_bg_strip_count_lbl", None)
        stats = getattr(self, "_bg_stats", None) or {}
        try:
            if frm is None or not frm.winfo_exists():
                return
            n = stats.get("upgraded", 0) + stats.get("reopened", 0)
            bits = ["Matching finished — {} clip{} updated".format(
                n, "" if n == 1 else "s")]
            if stats.get("reopened"):
                bits.append("{} reopened to re-check".format(stats["reopened"]))
            if stats.get("kept"):
                bits.append("{} hand-edited clip{} kept".format(
                    stats["kept"], "" if stats["kept"] == 1 else "s"))
            frm.config(highlightbackground=SUCCESS)
            lbl.config(text="   ·   ".join(bits))
            if cnt is not None:
                cnt.config(text="")
            self.after(10000, lambda f=frm: f.winfo_exists() and f.destroy())
        except tk.TclError:
            pass

    def _s4_patch_card_status(self, res):
        """Surgical single-card status refresh — avoids a full _step4
        rebuild when only ONE row's status changed.  Looks up the
        res in self._rv and updates that entry's stat_lbl text +
        color using the class-level STATUS_LABEL / STATUS_COLOR
        maps (App.STATUS_*) — single source of truth so this can't
        drift out of sync with _step4's build-time rendering."""
        _rv = getattr(self, "_rv", None)
        if not _rv:
            return
        _new_st = res.get("status", "")
        for e in _rv:
            if e.get("res") is res:
                _lbl = e.get("stat_lbl")
                if _lbl:
                    try:
                        _lbl.config(
                            text=self.STATUS_LABEL.get(_new_st, _new_st),
                            fg=self.STATUS_COLOR.get(_new_st, SUB))
                    except tk.TclError:
                        pass
                break

    def _s4_reconcile_vo_row(self, res, audio_file, words, blobs=None):
        """Reconcile a single VO block against a cached transcript.

        Rebuilds a minimal `takes` list with one entry, calls
        engines.reconcile_vo_part on this block alone, then merges the
        winning take's segments / TCs / matched_text back onto `res`.
        Silent on error — the row just stays in whatever pre-call
        state it was in.
        """
        # Find the original VO block dict from self.vo_blocks so the
        # reconciler has the script text + gap flag to match against.
        if res.get("monolog"):
            return          # numbered by the cut, not the script's blocks
        vo_block = None
        _order = res.get("order")
        for vb in getattr(self, "vo_blocks", []) or []:
            if vb.get("order") == _order:
                vo_block = vb
                break
        if vo_block is None:
            return
        # Take tuple shape mirrors engines.reconcile_vo_part's unpack
        # at engines.py:3044 — (audio_words, v_offset, vpath, apath[, blobs]).
        take = (words, 0.0, None, audio_file,
                blobs if blobs is not None else [])
        try:
            new_results = engines.reconcile_vo_part([vo_block], [take])
        except Exception:
            return
        if not new_results:
            return
        nr = new_results[0]
        # Merge non-underscore keys onto res so _s4_accepted /
        # _s4_ignored / _original_status stay owned by Step 4 state.
        for k, v in nr.items():
            if not k.startswith("_"):
                res[k] = v
        # Guarantee status reflects success; reconcile_vo_part will
        # have already set it to ok / low_confidence / no_match.

    def _s4_transcribe_and_reconcile_vo(self, res, audio_file):
        """Background: transcribe `audio_file` (writing the sidecar so
        future runs are cache-hits), then reconcile this VO row against
        it.  Runs off the main thread; all UI updates route through
        self._ui() so Tk stays single-threaded."""
        try:
            # A first pass like any other: Step 4's next look at the session
            # (_refine_resume) gives it the second.
            words, blobs = engines.transcribe_file(
                audio_file, model_size=engines.draft_model())
        except Exception:
            def _fail():
                res["status"] = "error"
                res["matched_text"] = "transcription failed"
                # Surgical status patch — no full rebuild for an
                # error state change on a single row.
                self._s4_patch_card_status(res)
                self._s4_save()
            self._ui(_fail)
            return
        if not words:
            def _empty():
                res["status"] = "no_match"
                res["matched_text"] = "transcription empty"
                self._s4_patch_card_status(res)
                self._s4_save()
            self._ui(_empty)
            return
        # Persist so subsequent opens hit the sidecar cache.
        try:
            engines.pb_transcript_save(audio_file, words, blobs=blobs)
        except Exception:
            pass

        def _finish():
            self._s4_reconcile_vo_row(res, audio_file, words, blobs)
            self._s4_save()
            self._step4()
        self._ui(_finish)

    def _s4_redo_to_step2(self):
        """Go BACK to Step 2 while preserving user-approved Step 4 edits.

        Rows the user confirmed, ignored OR reassigned are stashed in
        _confirmed_carryover so that _run_reconcile can pass them
        through untouched — both interview pulls (via
        process_token_pulls) and VO blocks (via process_vo_part).
        Only untouched rows will be re-reconciled, letting the user
        fix file assignments for problem tokens without losing any
        approved work.
        """
        carryover = {
            r["order"]: r
            for r in getattr(self, "results", [])
            if r.get("_s4_accepted") or r.get("_s4_ignored")
                or r.get("_s4_reassigned")
        }
        self._confirmed_carryover = carryover
        # Spotting markers belong to the cut, not to an approval: rows that
        # get re-reconciled come back without them, so they ride along
        # separately and are put back when Step 4 rebuilds.
        self._marker_carryover = {
            r["order"]: r["markers"]
            for r in getattr(self, "results", []) if r.get("markers")}
        self._step2()

    def _build_setup_data(self):
        """Return a serialisable setup dict for the current state."""
        d = {
            "version":   1,
            "workflow":  getattr(self, "workflow", "script_xml"),
            "script":    getattr(self, "_script_path", ""),
            "assignments": dict(self._pool.assignment_pairs()) if self._pool else {},
            # Files more than one token holds: their second rows and starts.
            "shared":    self._pool.get_shared() if self._pool else [],
            # Video left out of Step 2 (all but a token's only media).
            "video_off": self._pool.video_off() if self._pool else False,
            "pad":       self.pad_var.get(),
            "gap":       self.gap_var.get(),
            "fade":      self.fade_var.get(),        # the crossfade
            "fade_in":   self.fade_in_var.get(),
            "fade_out":  self.fade_out_var.get(),
        }
        # Embed match results so the file is self-contained and restores to Step 4
        if getattr(self, "results", None):
            d["results"] = self.results
        return d

    def _numpy_safe_encoder(self):
        """Return a JSONEncoder subclass that converts numpy scalars/arrays."""
        class _Enc(json.JSONEncoder):
            def default(self, obj):
                try:
                    import numpy as _np
                    if isinstance(obj, _np.integer):  return int(obj)
                    if isinstance(obj, _np.floating): return float(obj)
                    if isinstance(obj, _np.ndarray):  return obj.tolist()
                except ImportError:
                    pass
                return super().default(obj)
        return _Enc

    def _save_setup(self):
        """Save setup to the default sidecar location (no dialog)."""
        if not getattr(self, '_script_path', None) or not getattr(self, '_pool', None):
            return
        path = self._setup_sidecar_path()
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._build_setup_data(), f, cls=self._numpy_safe_encoder(), indent=2)
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    # ── Unsaved-work guard ─────────────────────────────────────────────
    def _state_signature(self):
        """Hash of the meaningful, savable state for the active workflow,
        or None when a close could lose nothing (home screen, or a
        workflow that already auto-saves everything).

        Comparing this hash to the one captured at the last save/load is
        more robust than scattering dirty-flag updates through every
        mutation site — it can't drift out of sync with the real state.
        """
        wf = getattr(self, "workflow", None)
        try:
            if wf in ("script_session", "script_aaf"):
                if not getattr(self, "_script_path", None):
                    return None
                data = self._build_full_session_data()
            elif wf == "aaf_xml":
                if getattr(self, "_aaf_data", None) is None:
                    return None
                data = self._aaf_build_setup_data()
            elif wf == "episode":
                if not getattr(self, "_ep", None):
                    return None
                data = self._ep_saved_form()
            elif wf == "pull_quotes":
                proj = getattr(self, "_pq_project", None)
                if not proj:
                    return None
                # Interview sessions auto-save their own JSON files on
                # every edit, so transcript/notes changes are never lost.
                # Only project-level membership (which sessions belong to
                # the project + the title) can be lost on close, so the
                # signature tracks just that — otherwise every transcript
                # keystroke would falsely read as "unsaved project".
                data = {
                    "title": proj.get("title", ""),
                    "sessions": sorted(
                        s.get("_file_path") or s.get("id") or s.get("token", "")
                        for s in proj.get("sessions", [])),
                    "file_path": proj.get("file_path"),
                }
            else:
                return None
            return self._signature_of(data)
        except Exception:
            # Never let a signature failure block the close path; treat
            # an un-hashable state as "not dirty" so close still works.
            return None

    @staticmethod
    def _signature_of(data):
        """The hash _state_signature compares: of anything JSON can hold."""
        blob = json.dumps(data, sort_keys=True, default=str)
        return hashlib.md5(blob.encode("utf-8", "ignore")).hexdigest()

    def _mark_saved(self):
        """Capture the current state as the clean baseline.  Call after
        any successful save or load."""
        self._saved_signature = self._state_signature()

    def _is_dirty(self):
        """True when there is meaningful state that differs from the last
        saved/loaded baseline."""
        sig = self._state_signature()
        if sig is None:
            return False
        return sig != getattr(self, "_saved_signature", None)

    def _quit_key(self, _e=None):
        """Ctrl+Q, app-wide: quit exactly as the main window's X does."""
        self._on_app_close()
        return "break"

    def _on_app_close(self):
        """WM_DELETE_WINDOW handler — prompt to save unsaved work."""
        # Commit any coalesced Step 4 state write before anything else,
        # so the sidecar on disk reflects the user's last edit even if
        # they close within the debounce window.
        try:
            self._s4_save_flush()
            self._ep_save_flush()
        except Exception:
            pass
        # In-flight work guard.  Transcription / reconcile run on worker
        # threads whose results aren't part of _state_signature until
        # they land, so the dirty-check below can't see them — closing
        # now would silently kill the worker and lose the run.  Warn
        # first.  (Checked before the dirty prompt so the user isn't
        # asked two questions when both apply — abandoning the run is
        # the bigger decision.)
        try:
            running = self._is_transcription_running(refine=False)
        except Exception:
            running = False
        if running:
            if not messagebox.askyesno(
                    "Work in progress",
                    "A transcription is still running.\n\nClosing now will "
                    "abandon it and lose any results not yet saved.\n\n"
                    "Close anyway?",
                    default="no", icon="warning"):
                return
        try:
            dirty = self._is_dirty()
        except Exception:
            dirty = False
        # An open episode stays open under the stages launched from it and
        # under Home, where it is not the active workflow, so it is checked
        # on its own: closing from there lost its edits without a word.
        try:
            ep_dirty = self.workflow != "episode" and self._ep_unsaved()
        except Exception:
            ep_dirty = False
        if not dirty and not ep_dirty:
            self._keep_assembly_for_next_time()
            self.destroy()
            return
        # Save / Don't Save / Cancel via the native yes/no/cancel box.
        resp = messagebox.askyesnocancel(
            "Unsaved changes",
            "The episode has unsaved changes.\n\nSave before closing?"
            if ep_dirty and not dirty else
            "You have unsaved changes.\n\nSave before closing?",
            default="yes", icon="warning")
        if resp is None:
            return                      # Cancel — keep the app open
        if resp:                        # Yes — save first
            try:
                if dirty:
                    self._quick_save()
                if ep_dirty:
                    self._ep_save()
            except Exception as e:
                messagebox.showerror("Save failed", str(e))
                return                  # stay open so work isn't lost
            # If the save was itself cancelled (e.g. user dismissed a
            # first-time Save As dialog), the state is still dirty —
            # don't close and discard the work.
            if self._is_dirty() or (ep_dirty and self._ep_unsaved()):
                return
        self._keep_assembly_for_next_time()
        self.destroy()                  # No — discard and close

    def _build_full_session_data(self):
        """Return a complete session dict: setup + results + Step 4 state."""
        data = self._build_setup_data() if getattr(self, '_pool', None) else {}
        data["script"]   = getattr(self, "_script_path", "")
        data["workflow"] = getattr(self, "workflow", "script_xml")
        if getattr(self, '_rv', None):
            data["step4_state"] = self._s4_snapshot()
        # Persist any per-token source overrides set by re-reconcile so that
        # re-opening the session exports against the correct file automatically.
        _rr_ov = getattr(self, "_rereconcile_src_override", None)
        if _rr_ov:
            data["rereconcile_src_override"] = dict(_rr_ov)
        return data

    def _save_as(self):
        """Prompt for a file path, write a complete session JSON, and remember the path."""
        if getattr(self, 'workflow', None) == 'episode':
            self._ep_save(prompt=True)
            return
        # A stage of the open episode is part of that one file.
        if self._ep_stage_showing():
            if self._ep_store_stage():
                self._ep_save(prompt=True)
            return
        if getattr(self, 'workflow', None) == 'aaf_xml':
            self._aaf_save_setup()
            return
        if getattr(self, 'workflow', None) == 'pull_quotes':
            self._pq_save_episode_project(prompt_path=True)
            return
        if not getattr(self, '_script_path', None):
            messagebox.showinfo("Nothing to save", "No session is open yet.")
            return
        init_dir  = (os.path.dirname(self._current_session_file)
                     if self._current_session_file else
                     os.path.dirname(getattr(self, "_script_path", "") or ""))
        init_file = (os.path.basename(self._current_session_file)
                     if self._current_session_file else "session.json")
        path = filedialog.asksaveasfilename(
            title="Save Session As",
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
            initialdir=init_dir,
            initialfile=init_file)
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._build_full_session_data(), f,
                          cls=self._numpy_safe_encoder(), indent=2)
            self._current_session_file = path
            self._mark_saved()
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def _flash_saved(self, btn_ref):
        """Show SAVED \u2713 on the button that saved, then put its own label
        back (the header's SAVE, the episode's SAVE EPISODE)."""
        b = btn_ref[0] if btn_ref else None
        if not b:
            return
        try:
            label = getattr(b, "_pb_label", None) or b.cget("text")
            b._pb_label = label     # a second save mid-flash restores this, not "SAVED"
            b.config(text="SAVED \u2713")
        except tk.TclError:
            return
        def _restore():
            try:
                b.config(text=label)
            except tk.TclError:
                pass                # the screen changed meanwhile
        self.after(1800, _restore)

    def _quick_save(self, btn_ref=None):
        """Save to the current session file; prompt for a path on the first save."""
        def _flash_saved():
            # Show SAVED \u2713 only when a save actually happened \u2014 a
            # cancelled Save-As dialog must not read as success.
            self._flash_saved(btn_ref)

        if getattr(self, 'workflow', None) == 'episode':
            if self._ep_save():
                _flash_saved()
            return
        # A stage of the open episode saves into the episode file: the
        # project's one file, with no dialog and no file of its own.
        self._ep_find_for_stage()
        if self._ep_stage_showing():
            if self._ep_store_stage():
                _flash_saved()
            return
        if getattr(self, 'workflow', None) == 'aaf_xml':
            if self._aaf_save_setup(prompt=False):
                _flash_saved()
            return
        if getattr(self, 'workflow', None) == 'pull_quotes':
            # Standalone-session view: opened a .pb_session.json directly
            # rather than a .pb_episode.json project, so the wrapper
            # project has no file_path of its own.  Ctrl+S should save
            # the session itself (which already has a _file_path) rather
            # than prompting for a brand-new project file every press.
            _proj = getattr(self, "_pq_project", None) or {}
            _sessions = _proj.get("sessions") or []
            ok = False
            if (not _proj.get("file_path")
                    and len(_sessions) == 1
                    and _sessions[0].get("_file_path")):
                try:
                    ok = bool(self._pq_save_session_file(_sessions[0]))
                except Exception:
                    ok = False
            else:
                ok = bool(self._pq_save_episode_project(prompt_path=False))
            if ok:
                _flash_saved()
            return
        if not getattr(self, '_script_path', None):
            messagebox.showinfo("Nothing to save", "No session is open yet.")
            return
        # First save of this session — behave like Save As
        if not self._current_session_file:
            self._save_as()
            return
        try:
            with open(self._current_session_file, "w", encoding="utf-8") as f:
                json.dump(self._build_full_session_data(), f,
                          cls=self._numpy_safe_encoder(), indent=2)
            self._mark_saved()
            _flash_saved()
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def _load_setup(self):
        path = filedialog.askopenfilename(
            title="Load Setup — choose a saved JSON file",
            filetypes=[("JSON setup files", "*.json"), ("All files", "*.*")])
        if not path or not os.path.exists(path): return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Load failed", str(e)); return

        assignments = data.get("assignments", {})
        missing = []
        for fpath, token in assignments.items():
            if os.path.exists(fpath):
                self._pool._add(fpath)
            else:
                missing.append(fpath)
        for r in self._pool._rows:
            saved_tok = assignments.get(r["path"])
            if saved_tok:
                r["var"].set(saved_tok)
        self._pool.apply_shared(data.get("shared"))
        self._pool.restore_video(data)
        self._pool._refresh_count()
        if missing:
            messagebox.showwarning("Missing files",
                "{} file(s) from the saved setup were not found:\n{}".format(
                    len(missing), "\n".join(basename(p) for p in missing[:5])))

    def _scroll_card_to_top(self, card):
        """After a card expands, scroll so its top is at the top of the Step 4 list."""
        cv = getattr(self, "_s4_scroll_canvas", None)
        if not cv:
            return
        def _do(c=card, canvas=cv):
            try:
                c.update_idletasks()
                bbox = canvas.bbox("all")
                if not bbox or bbox[3] <= 0:
                    return
                # Scroll so that ~2 collapsed cards remain visible above the
                # expanded card for context (each ~44 px when collapsed).
                y = c.winfo_y()
                scroll_y = max(0, y - 88)
                canvas.yview_moveto(scroll_y / bbox[3])
            except Exception:
                pass
        self.after(20, _do)

    def _apply_setup_data(self, data, then=None):
        """Apply a setup dict (from _save_setup) to the current pool, then
        call `then` once every row is in.

        Two-phase, screen-early construction:

          1. Build the first _APPLY_SETUP_FIRST_BATCH rows synchronously.
             That's enough to fill the visible area of the pool at a
             typical window height; the user sees a fully populated
             pool the instant Step 2 paints.

          2. Schedule the rest in batches of _APPLY_SETUP_BATCH via
             self.after(0), which yields to the Tk event loop between
             batches so the app stays responsive.  On a 43-file session
             that means the fold-of-screen appears in one paint and the
             rest fill in over ~2-3 idle ticks (~30-60 ms total wall
             clock, but the main thread is free between them).

        Trade-off: rows below the fold arrive a couple of frames after
        the first paint, so _rows is a partial list until `then` runs.
        Anything that needs them all, or takes the screen away, goes there.
        """
        assignments = list(data.get("assignments", {}).items())
        pool = self._pool
        pool._bulk_loading = True

        def _finish():
            pool.apply_shared(data.get("shared"))
            pool._bulk_loading = False
            pool.restore_video(data)
            pool._refresh_count()
            if missing:
                self._report_missing_setup_files(missing)
            if then is not None:
                then()

        # Filter existence up front so the two-phase loop below doesn't
        # need to re-stat.  os.path.exists is a network hazard on Mac
        # shares — bounded by _safe_exists.
        existing, missing = [], []
        for fpath, token in assignments:
            if engines._safe_exists(fpath):
                existing.append((fpath, token))
            else:
                missing.append(fpath)

        FIRST = self._APPLY_SETUP_FIRST_BATCH
        BATCH = self._APPLY_SETUP_BATCH

        # Phase 1: synchronous first batch — this is what paints.
        for fpath, _ in existing[:FIRST]:
            pool._add(fpath)

        # Restore tokens for what we built in phase 1 so those rows
        # arrive already assigned.  The remaining rows get their token
        # applied as they're built in phase 2.
        assign_map = dict(assignments)
        for r in pool._rows:
            saved_tok = assign_map.get(r["path"])
            if saved_tok:
                r["var"].set(saved_tok)

        # If everything fit in the first batch, we're done synchronously.
        if len(existing) <= FIRST:
            _finish()
            return

        # Phase 2: stream the rest.  Closure over assign_map + missing so
        # the tail can finish the same _bulk_loading epoch and pop the
        # missing dialog when it's done.
        _remaining = existing[FIRST:]
        _idx = [0]

        def _build_batch():
            if not pool.winfo_exists():    # the screen went away part way
                return
            end = min(_idx[0] + BATCH, len(_remaining))
            for fpath, _ in _remaining[_idx[0]:end]:
                pool._add(fpath)
                tok = assign_map.get(fpath)
                if tok and pool._rows:
                    # The row we just added is the last one in _rows —
                    # assign directly rather than re-scanning.
                    pool._rows[-1]["var"].set(tok)
            _idx[0] = end
            if _idx[0] < len(_remaining):
                self.after(0, _build_batch)
            else:
                _finish()

        self.after(0, _build_batch)

    # Tunables — how many pool rows to build synchronously and per idle
    # tick during a session-load bulk restore.  FIRST is sized so that a
    # typical 900x700 window shows a fully populated pool on first paint
    # (rows are ~24 px tall, so ~20 fit above the fold); BATCH is small
    # enough that the main loop stays responsive between ticks (each row
    # is ~9 ms of Tk widget creation, so a batch of 8 is ~72 ms —
    # imperceptible, and the user can scroll / interact between them).
    _APPLY_SETUP_FIRST_BATCH = 20
    _APPLY_SETUP_BATCH       = 8

    def _report_missing_setup_files(self, missing):
        messagebox.showwarning("Missing files",
            "{} file(s) from the saved session were not found:\n{}".format(
                len(missing), "\n".join(basename(p) for p in missing[:5])))

    # ── Cross-machine session path remapping ──────────────────────────────────

    @staticmethod
    def _collect_session_paths(data):
        """Return every file path stored in a session dict, as a flat set."""
        paths = set()
        sp = data.get("script", "")
        if sp: paths.add(sp)
        for p in data.get("assignments", {}).keys():
            paths.add(p)
        for r in data.get("results", []):
            for key in ("source_audio", "source_video"):
                p = r.get(key, "")
                if p: paths.add(p)
        return paths

    @staticmethod
    def _is_foreign_platform_path(path):
        """Return True if path looks like it was saved on a different OS platform.
        Windows paths (C:\\, F:\\, etc.) look foreign on Mac/Linux, and vice-versa."""
        import re
        if not path:
            return False
        if sys.platform == "win32":
            # On Windows, a Unix-style absolute path is foreign
            return path.startswith("/")
        else:
            # On Mac/Linux, a Windows drive-letter path is foreign
            return bool(re.match(r'^[A-Za-z]:[/\\]', path))

    @staticmethod
    def _build_remap_index(folder):
        """Walk folder recursively and return {lowercase_filename: [absolute_path, …]}.
        Skips hidden directories (.pb_cache, .git, etc).

        Returns a LIST per basename instead of a single path so that
        multicam folders (where CARD_A/CLIP.MP4 and CARD_B/CLIP.MP4
        coexist) don't get silently collapsed by 'first match wins'.
        _remap_path then picks the best candidate by parent-folder
        suffix similarity to the saved old path."""
        index = {}
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                key = fn.lower()
                index.setdefault(key, []).append(os.path.join(root, fn))
        return index

    @staticmethod
    def _pick_best_remap(old_path, candidates):
        """Choose the candidate whose parent-folder tail best matches
        old_path's parent-folder tail.  Saved old paths carry enough
        identity (parent dirs) to disambiguate twin basenames; without
        this scoring, basename-only lookup silently mapped two saved
        references to the same physical file (reported when a foreign
        session was opened against a multicam root)."""
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        old_dirs = [d.lower() for d in os.path.normpath(old_path).split(os.sep) if d]
        best_path, best_score = None, -1
        for c in candidates:
            cdirs = [d.lower() for d in os.path.normpath(c).split(os.sep) if d]
            # Longest matching suffix among the *parent* directories
            # (drop the basename — every candidate shares it).
            old_parents = old_dirs[:-1]
            new_parents = cdirs[:-1]
            score = 0
            for a, b in zip(reversed(old_parents), reversed(new_parents)):
                if a == b:
                    score += 1
                else:
                    break
            if score > best_score:
                best_path, best_score = c, score
        return best_path

    @classmethod
    def _remap_path(cls, old_path, video_index, audio_index):
        """Return the remapped path for old_path, routing to the correct
        index by file type, with parent-folder disambiguation when
        multiple candidates share a basename."""
        fn  = os.path.basename(old_path).lower()
        ext = os.path.splitext(fn)[1]
        primary, secondary = (video_index, audio_index) \
            if ext in VIDEO_EXTS else (audio_index, video_index)
        return (cls._pick_best_remap(old_path, primary.get(fn) or [])
                or cls._pick_best_remap(old_path, secondary.get(fn) or [])
                or old_path)

    @classmethod
    def _remap_session_data(cls, data, video_index, audio_index):
        """Rewrite all path fields in data in-place using separate video/audio indexes."""
        if data.get("script"):
            data["script"] = cls._remap_path(data["script"], video_index, audio_index)

        old_assignments = data.get("assignments", {})
        if old_assignments:
            data["assignments"] = {
                cls._remap_path(p, video_index, audio_index): tok
                for p, tok in old_assignments.items()
            }
        for it in data.get("shared") or []:
            if it.get("path"):
                it["path"] = cls._remap_path(it["path"], video_index, audio_index)

        for r in data.get("results", []):
            for key in ("source_audio", "source_video"):
                p = r.get(key, "")
                if p: r[key] = cls._remap_path(p, video_index, audio_index)

    def _open_session(self, path=None):
        """Open a saved *_setup.json and jump straight to Step 2 with everything restored.

        When *path* is None (the default), prompt the user with a file dialog.
        When *path* is provided (e.g. from a CLI arg / Windows file association),
        load that file directly without prompting.
        """
        if path is None:
            path = filedialog.askopenfilename(
                title="Open Session",
                filetypes=[("JSON files", "*.json"),
                           ("All files", "*.*")])
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Load failed", str(e))
            return
        self._open_session_data(data, path)

    def _open_session_data(self, data, path=None):
        """Open saved work: a file's contents (*path*), or with no path a
        stage's own state from the open episode, whose saves go back there."""
        # ── Episode file — the hub for every workflow ─────────────────────
        if data.get("workflow") == "episode":
            self._ep_open_file(path)
            return

        # ── AAF→XML setup file — route to the AAF workflow ───────────────────
        if "aaf" in data and "script" not in data:
            aaf_path = data.get("aaf", "")
            if not aaf_path or not os.path.isfile(aaf_path):
                messagebox.showerror(
                    "Session or AAF not found",
                    "The Pro Tools session or AAF this setup reads could "
                    "not be found:\n\n"
                    "{}".format(aaf_path or "(none)"))
                return
            self._pending_aaf_setup = data   # _aaf_step2 will restore after init
            self._pending_mark_saved = True  # clean baseline after restore
            self._pending_aaf_saved_path = path  # quick-saves return here
            self._aaf_load(aaf_path)
            return

        # ── Pull Quotes — Episode Project / Interview Session ────────────────
        wf = data.get("workflow", "")
        if wf == "episode_project":
            self.workflow = "pull_quotes"
            self._pq_load_project(data, file_path=path)
            return
        if wf == "interview_session":
            self.workflow = "pull_quotes"
            self._pq_open_standalone_session(data, file_path=path)
            return

        script_path = data.get("script", "")

        # ── Cross-machine path remapping ──────────────────────────────────────
        # Only offer path remapping when the session was created on a different OS
        # (i.e. the saved paths look foreign to the current platform).  If the
        # paths are native-format but the files are simply missing, show a plain
        # error instead — the user just needs to find the files themselves.
        if not script_path or not os.path.isfile(script_path):
            if not self._is_foreign_platform_path(script_path or ""):
                # Same-platform session with missing file — plain error, no remap.
                messagebox.showerror(
                    "Script not found",
                    "The script file referenced by this session could not be found:\n\n"
                    "{}".format(script_path or "(none)"))
                return

            # Foreign-platform session — offer to remap paths.
            all_paths  = self._collect_session_paths(data)
            n_missing  = sum(1 for p in all_paths if p and not os.path.isfile(p))
            n_total    = len([p for p in all_paths if p])

            ans = messagebox.askyesno(
                "Media not found",
                "{} of {} file reference(s) in this session could not be found "
                "at their saved locations.\n\n"
                "This usually means the session was created on a different machine. "
                "Would you like to locate your media folders so PostBridge can "
                "remap all paths automatically?".format(n_missing, n_total))
            if not ans:
                return

            video_folder = filedialog.askdirectory(
                title="Select your VIDEO folder (PostBridge will search subfolders)")
            if not video_folder:
                return

            audio_folder = filedialog.askdirectory(
                title="Select your AUDIO folder (PostBridge will search subfolders)")
            if not audio_folder:
                return

            video_index = self._build_remap_index(video_folder)
            audio_index = self._build_remap_index(audio_folder)
            self._remap_session_data(data, video_index, audio_index)
            script_path = data.get("script", "")

            # Verify the script resolved — it's the one non-negotiable path.
            if not script_path or not os.path.isfile(script_path):
                messagebox.showerror(
                    "Script not found",
                    "Could not find the script file '{}' inside the selected folders.\n\n"
                    "Make sure the script is somewhere inside the Video or Audio "
                    "folder you selected.".format(
                        os.path.basename(data.get("script", "(none)"))))
                return

            # Report how many paths resolved
            all_paths_after = self._collect_session_paths(data)
            still_missing   = [p for p in all_paths_after if p and not os.path.isfile(p)]
            if still_missing:
                messagebox.showwarning(
                    "Some files not found",
                    "{} file(s) could not be matched inside the selected folders "
                    "and will be skipped:\n\n{}".format(
                        len(still_missing),
                        "\n".join(os.path.basename(p) for p in still_missing[:8])
                        + ("\n…" if len(still_missing) > 8 else "")))

        # Migrate legacy workflow keys to the unified script_session workflow.
        # Preserve the old format preference so it pre-selects at Step 5.
        _raw_wf = data.get("workflow", "script_xml")
        if _raw_wf in ("script_aaf", "script_xml"):
            self.workflow    = "script_session"
            self._export_fmt = "aaf" if _raw_wf == "script_aaf" else "xml"
        else:
            self.workflow    = _raw_wf
            self._export_fmt = None
        self._current_session_file = path   # future saves go back to this file
        self._restore_s4           = True   # signal _step4 to restore saved state
        # One-shot: capture a clean baseline once the (deferred) restore
        # finishes, so opening + closing an unchanged session doesn't
        # falsely prompt "unsaved changes".  Honored at the Step 2 or
        # Step 4 restore-completion point, then cleared.
        self._pending_mark_saved   = True

        # Stash setup data — _step2 will pick it up after the pool is built
        self._pending_setup = data

        # Stash Step 4 state if embedded in the session file
        self._pending_s4_state = data.get("step4_state") or None

        # Restore any re-reconcile source overrides so Step 5 uses the right files
        self._rereconcile_src_override = data.get("rereconcile_src_override") or {}

        # Only auto-jump to Step 4 when the session was explicitly saved there.
        # step4_state is written by _build_full_session_data only when _rv exists
        # (i.e. Step 4 is the current screen).  Sessions saved at Step 2 never
        # carry step4_state, so stale sidecar result files won't cause a jump.
        # Clear any stale carryover from a previous session so it can't
        # bleed into this freshly opened one.
        self._confirmed_carryover = {}

        if data.get("step4_state"):
            if data.get("results"):
                self._pending_results = data["results"]
            else:
                _cache_dir   = os.path.join(os.path.dirname(script_path), ".pb_cache")
                _script_stem = os.path.splitext(os.path.basename(script_path))[0]
                results_path = os.path.join(_cache_dir, _script_stem + "_results.json")
                if not os.path.isfile(results_path):
                    results_path = os.path.splitext(script_path)[0] + "_results.json"
                if os.path.isfile(results_path):
                    try:
                        with open(results_path, encoding="utf-8") as f:
                            self._pending_results = json.load(f)
                    except Exception:
                        self._pending_results = None
                else:
                    self._pending_results = None
        else:
            self._pending_results = None

        # Restore pad/gap global values if saved
        if "pad" in data:
            self.pad_var.set(data["pad"])
        if "gap" in data:
            self.gap_var.set(data["gap"])
        # A session from before fades keeps the cuts it was checked with.
        self.fade_var.set(data.get(
            "fade", 0.0 if data.get("results") else DEFAULT_FADE))
        # One default for all three before they were set apart.
        self.fade_in_var.set(data.get("fade_in", self.fade_var.get()))
        self.fade_out_var.set(data.get("fade_out", self.fade_var.get()))

        self._load_script(script_path)

    def _clear_cache(self, kind="all"):
        """Delete cached files from the .pb_cache directory next to the script.

        kind="transcripts" — Whisper word-list files  ({md5}.json)
        kind="results"     — pull reconciliation files (pull_{md5}.json)
        kind="all"         — everything
        """
        cache_dir = engines._cache_dir
        if not cache_dir or not os.path.isdir(cache_dir):
            messagebox.showinfo("Clear Cache", "No cache found — nothing to clear.")
            return

        all_files = [f for f in os.listdir(cache_dir) if f.endswith(".json")]

        if kind == "transcripts":
            targets  = [f for f in all_files if not f.startswith("pull_")]
            label    = "Whisper transcript"
            warning  = "Re-transcription will be needed on next reconcile."
        elif kind == "results":
            targets  = [f for f in all_files if f.startswith("pull_")]
            label    = "reconciliation result"
            warning  = "Pulls will be re-matched on next reconcile (transcripts kept)."
        else:
            targets  = all_files
            label    = "cache"
            warning  = "Full re-transcription and re-matching on next reconcile."

        if not targets:
            messagebox.showinfo("Clear Cache",
                                "No {} files found.".format(label))
            return

        if not messagebox.askyesno(
                "Clear Cache",
                "Delete {} {} file{}?\n\n{}".format(
                    len(targets), label, "s" if len(targets) != 1 else "",
                    warning)):
            return

        removed = 0
        for fname in targets:
            try:
                os.unlink(os.path.join(cache_dir, fname))
                removed += 1
            except Exception:
                pass

        messagebox.showinfo("Clear Cache",
                            "Cleared {} file{}.".format(
                                removed, "s" if removed != 1 else ""))

    def _refresh_pool(self):
        """Sync the pool with disk: offer to drop entries whose file is gone
        and to add media found in the folders the pool's files are in.

        Nothing changes until the user says so, and what is added comes in
        unassigned: the pool's assignments are what the export carries, and
        a whole folder auto-assigned by name once flooded a session with
        tracks it was never meant to have."""
        if not self._pool:
            return

        MEDIA_EXTS = {
            # Professional / camera formats
            ".mp4", ".mov", ".mxf", ".avi", ".mkv", ".m4v", ".webm",
            ".wmv", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts",
            ".flv", ".ogv", ".3gp", ".dv", ".r3d", ".braw", ".ari", ".vob",
            # Broadcast / studio audio
            ".wav", ".aif", ".aiff",
            # Consumer / archival audio
            ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus",
            ".wma", ".caf",
        }
        pool = self._pool
        UNASSIGNED = "— unassigned —"

        # Collect source directories BEFORE removing anything so we don't
        # lose track of folders if all their files happened to be stale.
        source_dirs = {os.path.dirname(r["path"]) for r in pool._rows}
        stale = [r for r in pool._rows if not os.path.isfile(r["path"])]
        have = {os.path.normcase(r["path"]) for r in pool._rows}
        found = []
        for d in sorted(source_dirs):
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if os.path.splitext(fn)[1].lower() not in MEDIA_EXTS                         or fn.startswith("._"):
                    continue
                fp = os.path.join(d, fn)
                if os.path.normcase(fp) not in have and os.path.isfile(fp):
                    found.append(fp)

        if not stale and not found:
            messagebox.showinfo("Pool Refresh",
                                "Pool is current — nothing to add or remove.")
            return
        def _names(paths):
            shown = [os.path.basename(p) for p in paths[:8]]
            more = len(paths) - len(shown)
            return "\n".join("   " + n for n in shown) + (
                "\n   … and {} more".format(more) if more > 0 else "")
        what = []
        if stale:
            what.append("Remove {} file{} no longer on disk, with {} assignment{}:\n{}".format(
                len(stale), "s" if len(stale) != 1 else "",
                "its" if len(stale) == 1 else "their",
                "" if len(stale) == 1 else "s", _names([r["path"] for r in stale])))
        if found:
            what.append("Add {} file{} found in the same folders, unassigned:\n{}".format(
                len(found), "s" if len(found) != 1 else "", _names(found)))
        if not messagebox.askyesno("Pool Refresh", "\n\n".join(what) + "\n\nGo ahead?",
                                   default="no", parent=self):
            return

        for rec in stale:
            pool._remove(rec)
        added = 0
        pool._bulk_loading = True        # no re-pairing by name as they land
        try:
            for fp in found:
                before = len(pool._rows)
                pool._add(fp)
                if len(pool._rows) > before:
                    rec = pool._rows[-1]
                    pool._auto_assigned.discard(fp)
                    if rec["var"].get() != UNASSIGNED:
                        rec["var"].set(UNASSIGNED)
                    added += 1
        finally:
            pool._bulk_loading = False
        pool._refresh_count()

        # For AAF, prune video rows that now have audio counterparts
        if self.workflow in ("script_aaf", "script_session"):
            pool.prune_redundant_videos()

    def _preflight_memory_check(self):
        """Return True to proceed, False to abort.

        Checks the smaller of (physical RAM free, commit charge headroom)
        and warns the user when allocations are likely to fail.  On
        Windows, commit charge (physical + page file) is the actual
        ceiling for new allocations — it's common to have 15 GB physical
        free while the page file is full and a 300 MB malloc fails."""
        budget = self._available_alloc_bytes()
        if budget is None:
            return True   # can't measure — don't block the user
        budget_gb = budget / (1024 ** 3)
        # 4 GB is the empirically derived "danger zone" — below this,
        # Whisper feature buffers or parallel ffmpeg subprocesses start
        # hitting MemoryError on contiguous allocations.
        if budget_gb >= 4.0:
            return True

        # Build a diagnostic that distinguishes "physical full" from
        # "commit charge exhausted" — they call for different fixes.
        phys = self._available_ram_bytes()
        page = self._available_pagefile_bytes()
        diag = []
        if phys is not None:
            diag.append("Physical RAM free: {:.1f} GB".format(
                phys / (1024 ** 3)))
        if page is not None:
            diag.append("Commit headroom:   {:.1f} GB".format(
                page / (1024 ** 3)))
            if page < 2 * (1024 ** 3):
                diag.append("(commit charge near limit — Windows will "
                            "refuse allocations regardless of physical "
                            "RAM free)")

        msg = (
            "Memory budget is tight — only {:.1f} GB available for new "
            "allocations.\n\n"
            "{}\n\n"
            "Whisper + ffmpeg need contiguous blocks of several hundred "
            "MB at a time.  When commit charge or physical RAM runs low, "
            "those allocations fail with MemoryError mid-run.\n\n"
            "Recommended:\n"
            "  •  Quit other memory-hungry apps (Pro Tools, browsers, "
            "Premiere, Photoshop)\n"
            "  •  If commit charge is the bottleneck, a Windows restart "
            "is the quickest fix\n"
            "  •  Toggle Background mode on the next screen to serialise "
            "the workload\n\n"
            "Continue anyway?"
        ).format(budget_gb, "\n".join("  " + d for d in diag))
        return messagebox.askyesno(
            "Low Memory Warning", msg, icon="warning")

    def _show_resource_help(self):
        """Open a small popup explaining what the resource-monitor numbers
        mean and how to act on them.  Triggered by the ⓘ icon in Step 3."""
        win = tk.Toplevel(self)
        win.title("Resource Monitor — Key")
        win.configure(bg=BG)
        win.transient(self); win.grab_set()
        win.resizable(False, False)

        hdr = tk.Frame(win, bg=ACCENT, padx=16, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Resource Monitor — Key",
                 font=FBT, bg=ACCENT, fg="#1c1c1c").pack(anchor="w")

        body = tk.Frame(win, bg=BG, padx=20, pady=14)
        body.pack(fill="both", expand=True)

        rows = [
            ("GPU 0–5% (steady)",
             "CUDA isn't engaged.  faster-whisper has fallen back to "
             "CPU mode — usually means torch isn't installed or the "
             "CUDA build is wrong for your GPU.  Reconcile still works "
             "but is 5–15× slower."),
            ("GPU 30–100%",
             "Whisper is actively transcribing on the GPU.  The number "
             "tracks how busy the compute units are.  Higher = better "
             "throughput."),
            ("GPU jumps between idle and 90%",
             "Normal.  Audio decoding / chunk boundary work happens "
             "between Whisper calls.  Average matters more than any "
             "single tick."),
            ("VRAM ~600 MB",
             "One Whisper transcribe in flight (small model)."),
            ("VRAM ~1.2 GB",
             "Two parallel transcribes "
             "(FULL_TRANSCRIBE_CONCURRENCY=2)."),
            ("VRAM near total",
             "Out of GPU memory.  Drop FULL_TRANSCRIBE_CONCURRENCY in "
             "config.py, or switch to a smaller Whisper model."),
            ("RAM (amber, <4 GB free)",
             "Memory pressure.  Reconcile + Pro Tools / browser / "
             "Premiere together can crash ffmpeg subprocesses with "
             "MemoryError.  Close something heavy or toggle Background "
             "mode."),
            ("RAM stays high & steady",
             "Fine.  Whisper holds the model + audio buffers in RAM "
             "throughout — total RAM doesn't drop until the run ends."),
        ]
        for sig, meaning in rows:
            row = tk.Frame(body, bg=BG, pady=4)
            row.pack(fill="x")
            tk.Label(row, text=sig, font=FBT, bg=BG, fg=ACCENT,
                     width=30, anchor="nw", justify="left"
                     ).pack(side="left", anchor="n")
            tk.Label(row, text=meaning, font=FB, bg=BG, fg=TEXT,
                     anchor="w", justify="left", wraplength=420
                     ).pack(side="left", anchor="n")

        # Tuning footnote
        foot = tk.Label(body,
            text=("\nTuning: bump FULL_TRANSCRIBE_CONCURRENCY in "
                  "config.py if the GPU sits below ~60% during long "
                  "transcribes.  Drop it if VRAM is tight or you see "
                  "contention warnings."),
            font=FB, bg=BG, fg=SUB, justify="left", wraplength=720)
        foot.pack(anchor="w", pady=(8, 0))

        nav = tk.Frame(win, bg=BG)
        nav.pack(fill="x", padx=20, pady=(0, 14))
        self._btn(nav, "CLOSE", win.destroy, width=10
                  ).pack(side="right")
        win.bind("<Escape>", lambda e: win.destroy())

        self._center_dialog(win, 760, 480)

    def _get_gpu_stats(self):
        """Return (utilization_pct, vram_used_gb, vram_total_gb) for the
        primary NVIDIA GPU, or None if unavailable.

        Shells out to nvidia-smi (always present with the driver).  The
        call typically completes in 50-200 ms — fine for a 2 s poll."""
        try:
            out = run_hidden(
                ["nvidia-smi",
                 "--query-gpu=utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, timeout=2.0,
            ).stdout.decode("utf-8", errors="ignore").strip()
            # nvidia-smi can emit multiple lines for multi-GPU boxes — take
            # the first line (primary GPU).
            first = out.splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 3:
                util       = int(parts[0])
                used_mb    = int(parts[1])
                total_mb   = int(parts[2])
                return util, used_mb / 1024.0, total_mb / 1024.0
        except Exception:
            return None
        return None

    def _memory_status(self):
        """Return a Windows MEMORYSTATUSEX struct or None.  Used by the
        physical-RAM, commit-charge, and combined-budget helpers below."""
        if sys.platform != "win32":
            return None
        try:
            import ctypes
            class _MEMSTATUS(ctypes.Structure):
                _fields_ = [
                    ("dwLength",                ctypes.c_ulong),
                    ("dwMemoryLoad",            ctypes.c_ulong),
                    ("ullTotalPhys",            ctypes.c_ulonglong),
                    ("ullAvailPhys",            ctypes.c_ulonglong),
                    ("ullTotalPageFile",        ctypes.c_ulonglong),
                    ("ullAvailPageFile",        ctypes.c_ulonglong),
                    ("ullTotalVirtual",         ctypes.c_ulonglong),
                    ("ullAvailVirtual",         ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = _MEMSTATUS()
            stat.dwLength = ctypes.sizeof(_MEMSTATUS)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(stat)):
                return None
            return stat
        except Exception:
            return None

    def _available_ram_bytes(self):
        """Physical RAM available (idle) in bytes, or None.
        NOTE: physical RAM free is NOT the cap on new allocations — the
        commit charge ceiling is.  Use _available_alloc_bytes() to know
        whether an allocation will actually succeed."""
        stat = self._memory_status()
        return int(stat.ullAvailPhys) if stat else None

    def _available_pagefile_bytes(self):
        """Commit charge headroom in bytes (physical + page file backed),
        or None.  This is the real cap on new allocations on Windows."""
        stat = self._memory_status()
        return int(stat.ullAvailPageFile) if stat else None

    def _available_alloc_bytes(self):
        """Minimum of physical-free and commit-headroom — the largest
        contiguous block that could plausibly succeed.  Returns None if
        memory state can't be measured."""
        phys = self._available_ram_bytes()
        page = self._available_pagefile_bytes()
        if phys is None and page is None:
            return None
        if phys is None:
            return page
        if page is None:
            return phys
        return min(phys, page)

    def _warn_large_windows(self, suspicious):
        """Pre-flight modal for pulls whose extraction window exceeds MAX_EXTRACT_S.

        Per-pull controls:
          • Editable IN and OUT timecodes — corrections are written back to the
            pull dict before reconcile starts so Whisper uses the fixed window.
          • IGNORE toggle — removes the pull from self.pulls entirely so it is
            skipped during reconcile (it will not appear in the output).

        Returns True to continue (edits/ignores applied), False to go back.
        """
        result = {"proceed": False}
        rows   = []   # one dict per suspicious pull, holds all widget refs

        dlg = tk.Toplevel(self)
        dlg.title("Large Pull Windows Detected")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.grab_set()

        # ── Amber header bar ──────────────────────────────────────────────────
        hdr = tk.Frame(dlg, bg=WARN, padx=16, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="⚠   Large Pull Windows Detected",
                 font=FBT, bg=WARN, fg="#1c1c1c").pack(anchor="w")

        # ── Explanation ───────────────────────────────────────────────────────
        body = tk.Frame(dlg, bg=BG, padx=20, pady=14)
        body.pack(fill="both", expand=True)

        cap_tc = secs_tc(MAX_EXTRACT_S)
        n    = len(suspicious)
        noun = "pull" if n == 1 else "pulls"
        tk.Label(
            body,
            text=(
                "{} {} below {} an extraction window larger than {:.0f}s ({}).\n"
                "This usually means a sentinel out-point (e.g. 99:59:59) was left\n"
                "in the script by mistake.  Fix the timecodes or ignore the clip."
            ).format(n, noun, "has" if n == 1 else "have", MAX_EXTRACT_S, cap_tc),
            font=FB, bg=BG, fg=TEXT, justify="left",
        ).pack(anchor="w", pady=(0, 12))

        # ── One editable row per suspicious pull ──────────────────────────────
        for p in suspicious:
            window_s = p["out_seconds"] - p["in_seconds"]

            rf = tk.Frame(body, bg=SURF, padx=12, pady=10,
                          highlightbackground=WARN, highlightthickness=1)
            rf.pack(fill="x", pady=3)

            # Top line: token + window size + IGNORE toggle
            top = tk.Frame(rf, bg=SURF)
            top.pack(fill="x")

            ignore_var = tk.BooleanVar(value=False)
            ignore_lbl = tk.Label(top, text="IGNORE", font=FS,
                                  bg=SURF, fg=SUB, cursor="hand2")
            ignore_lbl.pack(side="right")

            tk.Label(top, text=p["token"],
                     font=FL, bg=SURF, fg=WARN).pack(side="left")
            tk.Label(top, text="   ({:.0f}s window)".format(window_s),
                     font=FB, bg=SURF, fg=SUB).pack(side="left")

            # Editable IN / OUT entries
            tc_row = tk.Frame(rf, bg=SURF)
            tc_row.pack(fill="x", pady=(8, 0))

            in_var  = tk.StringVar(value=p["in_tc"])
            out_var = tk.StringVar(value=p["out_tc"])

            entries = {}
            for lbl_text, var, key in [("IN ", in_var, "in"), ("OUT", out_var, "out")]:
                tk.Label(tc_row, text=lbl_text, font=FB,
                         bg=SURF, fg=SUB, width=3, anchor="w").pack(side="left")
                e = tk.Entry(tc_row, textvariable=var, font=FB,
                             bg=SURF2, fg=TEXT, insertbackground=TEXT,
                             relief="flat", bd=4, width=11)
                e.pack(side="left", padx=(0, 14))
                entries[key] = e

            err_lbl = tk.Label(tc_row, text="", font=FB, bg=SURF, fg=ERR)
            err_lbl.pack(side="left")

            # Quote snippet
            preview = p.get("quote_text", "")
            if preview:
                snippet = preview[:90] + ("…" if len(preview) > 90 else "")
                tk.Label(rf, text=snippet, font=FB, bg=SURF, fg=SUB,
                         wraplength=480, justify="left").pack(anchor="w", pady=(6, 0))

            row = dict(p=p, in_var=in_var, out_var=out_var,
                       ignore_var=ignore_var, frame=rf,
                       err_lbl=err_lbl, entries=entries, ignore_lbl=ignore_lbl)
            rows.append(row)

            # IGNORE toggle — dims entries while active
            def _toggle(r=row):
                r["ignore_var"].set(not r["ignore_var"].get())
                ign   = r["ignore_var"].get()
                state = "disabled" if ign else "normal"
                r["ignore_lbl"].config(text="⊘ IGNORED" if ign else "IGNORE",
                                       fg=ERR if ign else SUB)
                r["frame"].config(highlightbackground=SURF3 if ign else WARN)
                for e in r["entries"].values():
                    e.config(state=state,
                             bg=SURF3 if ign else SURF2,
                             fg=SUB   if ign else TEXT)
                r["err_lbl"].config(text="")

            ignore_lbl.bind("<Button-1>", lambda e, f=_toggle: f())

        # ── Buttons ───────────────────────────────────────────────────────────
        btn_row = tk.Frame(dlg, bg=SURF, padx=20, pady=14,
                           highlightbackground=BORDER, highlightthickness=1)
        btn_row.pack(fill="x", side="bottom")

        def _go_back():
            result["proceed"] = False
            dlg.destroy()

        def _apply_and_continue():
            valid = True
            for row in rows:
                row["err_lbl"].config(text="")
                if row["ignore_var"].get():
                    continue
                try:
                    in_s = tc_secs(row["in_var"].get().strip())
                except Exception:
                    row["err_lbl"].config(text="invalid IN timecode")
                    valid = False; continue
                try:
                    out_s = tc_secs(row["out_var"].get().strip())
                except Exception:
                    row["err_lbl"].config(text="invalid OUT timecode")
                    valid = False; continue
                if out_s <= in_s:
                    row["err_lbl"].config(text="out must be after in")
                    valid = False; continue
                # Write corrections back to the pull dict before reconcile runs
                row["p"]["in_tc"]       = secs_tc(in_s)
                row["p"]["in_seconds"]  = float(in_s)
                row["p"]["out_tc"]      = secs_tc(out_s)
                row["p"]["out_seconds"] = float(out_s)

            if not valid:
                return

            # Drop ignored pulls so they are skipped entirely
            ignore_ids = {id(r["p"]) for r in rows if r["ignore_var"].get()}
            if ignore_ids:
                self.pulls = [p for p in self.pulls if id(p) not in ignore_ids]

            result["proceed"] = True
            dlg.destroy()

        self._btn(btn_row, "← GO BACK",  _go_back).pack(side="left")
        self._btn(btn_row, "▶  CONTINUE", _apply_and_continue,
                  color=ACCENT).pack(side="right")

        # ── Centre on parent ──────────────────────────────────────────────────
        self.update_idletasks()
        dlg.update_idletasks()
        pw = self.winfo_width()
        ph = self.winfo_height()
        px = self.winfo_rootx()
        py = self.winfo_rooty()
        dw = dlg.winfo_reqwidth()
        dh = dlg.winfo_reqheight()
        dlg.geometry("+{}+{}".format(px + (pw - dw) // 2, py + (ph - dh) // 2))

        self.wait_window(dlg)
        return result["proceed"]

    def _build_provisional_results(self, int_assets):
        """Seed Step-4 result rows from the script's authored timecodes
        so the user can start reviewing before Whisper runs.

        For each interview pull, produce a `_base_result` with the
        pull's `[in..out]` copied verbatim from the script bracket
        and `source_audio` pointing at the first non-video pool file
        for that token — enough for single-side playback in the
        waveform editor.  When reconcile eventually finishes, these
        provisional rows are replaced by the reconciled results,
        UNLESS the user already marked the row confirmed/ignored
        (see the merge in _run_reconcile).

        VO blocks are NOT seeded — they have no authored TC in the
        script and can't be provisionally placed.  They appear in
        Step 4 with status "not_run" until reconcile hands them
        real matches.
        """
        results = []
        for pull in getattr(self, "pulls", []):
            r = engines._base_result(pull)
            r["status"] = "provisional"
            r["confidence"] = 0.0
            r["matched_text"] = pull.get("quote_text", "")
            # What the row looked like before any match — lets the live
            # merge tell "accepted the script TCs as-is" from "hand-edited".
            r["_prov_segs"] = [tuple(sg) for sg in (r.get("segments") or [])]
            tok = pull.get("token", "")
            files = [p for p in int_assets.get(tok, []) if not is_video(p)]
            # The token's own recording, not one it shares from part way in:
            # the script's timecodes are on the token's own clock.
            _sp = (getattr(self, "_tok_spans", None) or {}).get(tok)
            files.sort(key=lambda p: engines.span_of(_sp, p)[0] > 0)
            if files:
                r["source_audio"] = files[0]
            results.append(r)
        for vo in getattr(self, "vo_blocks", []) or []:
            results.append(engines._vo_base_result(vo))
        results.sort(key=lambda r: r.get("order", 0))
        return results

    def _start_reconcile(self):
        if getattr(self, "_reconcile_busy", False):
            self._reconcile_wait_then_start()
            return
        # A fresh reconcile always produces new results — discard any loaded results.
        self._pending_results = None
        # ...and picks up any draft still waiting for its second pass.
        self._refine_stop()

        if not HAS_WHISPER:
            messagebox.showerror("Not Installed",
                "faster-whisper is not installed.\n\nRun:\n  pip install faster-whisper")
            return

        # Ensure ffmpeg/ffprobe are available (uses system or auto-downloads once)
        ffmpeg_ok, ffmpeg_err = engines.check_ffmpeg()
        if not ffmpeg_ok:
            messagebox.showerror("ffmpeg unavailable", ffmpeg_err or "Could not use or install ffmpeg.")
            return

        # Save setup so "Redo" can restore it (pool is destroyed by _clear below)
        self._redo_setup = {
            "assignments": self._pool.assignment_pairs(),
            "shared":      self._pool.get_shared(),
        }

        int_assets = self._pool.get_interview_assets()
        vo_assets  = self._pool.get_vo_assets()
        # Where a recording shared between tokens starts in each (read here,
        # on the main thread: the pool's rows are Tk variables).
        self._tok_spans = self._pool.get_spans()

        # AAF → Pro Tools only needs audio.  Drop video files for any token /
        # VO part that already has a matching audio file.  Fall back to video
        # only when there is no audio at all (so we can still extract audio
        # from a video-only source).
        if self.workflow in ("script_aaf", "script_session"):
            int_assets = {
                tok: ([p for p in paths if not is_video(p)]
                      or [p for p in paths if is_video(p)])
                for tok, paths in int_assets.items()
            }
            for pi in vo_assets:
                if vo_assets[pi]["audios"]:
                    vo_assets[pi]["videos"] = []   # audio present → skip video

        class _VoBinProxy:
            def __init__(self, d):
                self._audios = d.get("audios", [])
                self._videos = d.get("videos", [])
            def get_audio(self):
                return self._audios[0] if self._audios else None
            def get_video(self):
                return self._videos[0] if self._videos else None
            def get_paths(self):
                return self._videos + self._audios

        self.vo_bins = {pi: _VoBinProxy(d) for pi, d in vo_assets.items()}

        missing = [tok for tok in self.tokens
                   if tok not in int_assets
                   and any(p["token"]==tok for p in self.pulls)]

        if missing:
            msg = (
                "The following session tokens appear in the script but have "
                "no media assigned in the pool:\n\n"
                + "\n".join("  •  {}".format(t) for t in sorted(missing))
                + "\n\nPulls for these tokens will be skipped.  Continue anyway?"
            )
            if not messagebox.askyesno("Missing Media", msg, icon="warning"):
                return

        # ── Pre-flight: warn if any VO audio has no pre-transcribed file ─────────
        def _cache_miss_reason(ap):
            """Return a short string explaining why both VO caches missed for ap."""
            # Check .pb_cache/
            _cp = engines._cache_path(ap) if engines._cache_dir else None
            if not engines._cache_dir:
                pb_reason = "no cache dir"
            elif not _cp or not os.path.exists(_cp):
                pb_reason = "not in .pb_cache"
            else:
                try:
                    with open(_cp, encoding="utf-8") as _f:
                        _d = json.load(_f)
                    if _d.get("path") != os.path.abspath(ap):
                        pb_reason = "path mismatch in cache"
                    elif abs(_d.get("mtime", 0) - os.path.getmtime(ap)) > 1:
                        pb_reason = "mtime changed ({:.0f}s drift)".format(
                            abs(_d.get("mtime", 0) - os.path.getmtime(ap)))
                    elif _d.get("version") != CACHE_VERSION:
                        pb_reason = "cache version mismatch"
                    else:
                        pb_reason = "cache read error"
                except Exception:
                    pb_reason = "cache read error"
            # Check .pb_transcript.json
            _pbt = engines.pb_transcript_path(ap)
            if not os.path.isfile(_pbt):
                pbt_reason = "no .pb_transcript.json"
            else:
                try:
                    with open(_pbt, encoding="utf-8") as _f:
                        _d = json.load(_f)
                    if abs(_d.get("mtime", 0) - os.path.getmtime(ap)) > 2:
                        pbt_reason = ("pb_transcript mtime changed"
                                      + ("" if _d.get("audio_signature")
                                         else " (no signature to fall back on)"))
                    elif not _d.get("words"):
                        pbt_reason = "pb_transcript empty"
                    else:
                        pbt_reason = "pb_transcript load error"
                except Exception:
                    pbt_reason = "pb_transcript read error"
            return "{}  ·  {}".format(pb_reason, pbt_reason)

        _vo_uncached = []   # list of (basename, reason) tuples
        for pi, vb in self.vo_bins.items():
            paths = vb.get_paths()
            takes = engines.pair_takes(paths)
            for _vp, ap in takes:
                if ap:
                    _pb_words, _ = engines.pb_transcript_load(ap)
                    if _pb_words is None and engines.cache_load(ap) is None:
                        _vo_uncached.append((os.path.basename(ap),
                                             _cache_miss_reason(ap)))
        if _vo_uncached:
            _names = "\n".join(
                "  •  {}  ({})".format(n, r) for n, r in _vo_uncached[:6])
            if len(_vo_uncached) > 6:
                _names += "\n  …and {} more".format(len(_vo_uncached) - 6)
            _msg = (
                "{} VO audio file{} have no usable transcription cache:\n\n{}\n\n"
                "{}".format(
                    len(_vo_uncached),
                    "s" if len(_vo_uncached) != 1 else "",
                    _names,
                    ("PostBridge will transcribe them now, which may take "
                     "several minutes." if engines.draft_model() is None else
                     "PostBridge will make a quick draft with the tiny model "
                     "now, then refine it with {} in the background while you "
                     "work.".format(engines.get_active_model_size())))
            )
            if not messagebox.askyesno("VO Transcription Cache Missing", _msg,
                                       icon="warning"):
                return

        # ── Pre-flight: warn about oversized pull windows ──────────────────────
        suspicious = [p for p in self.pulls
                      if p.get("out_seconds", 0) - p.get("in_seconds", 0) > MAX_EXTRACT_S]
        if suspicious and not self._warn_large_windows(suspicious):
            return

        # ── Pre-flight: warn about low available memory ──────────────────────
        # Reconcile spins up Whisper (~1 GB) plus per-token ffmpeg processes
        # and audio buffers; a parallel Pro Tools session can easily push the
        # box past its RAM ceiling and crash subprocess output readers with
        # MemoryError.  Surface this BEFORE the long-running run starts.
        if not self._preflight_memory_check():
            return

        # ── Provisional-first review: seed self.results with the script's
        # authored timecodes so a → REVIEW NOW jump into Step 4 has
        # something to render before Whisper starts producing real
        # reconciled TCs.  _run_reconcile's final merge preserves any
        # row the user confirmed/ignored while transcription was
        # still running in the background.
        if self._monolog:
            # A monolog's pulls only exist once the whole read is matched, so
            # until then its paragraphs stand in for them.
            self.results = monolog.pending_rows(self.vo_blocks)
        else:
            self.results = self._build_provisional_results(int_assets)
        self._bg_reconcile_active = True
        self._bg_stats      = {"upgraded": 0, "reopened": 0, "kept": 0}
        self._bg_deferred   = {}
        self._final_results = None

        self._clear()
        self._section("STEP 3 — RECONCILING")

        _desc = tk.Label(self.body,
                         text=("Transcribing from the top of the script and matching "
                               "as it goes. Step 4 opens as soon as the first lines "
                               "are in; the rest arrive while you work."
                               if not self._monolog else
                               "Transcribing the read from the top. Step 4 opens as "
                               "soon as the first paragraph is in; the rest arrive while "
                               "you work, and the read is cut properly once it's all heard."),
                         font=FB, bg=BG, fg=SUB, justify="left", anchor="w")
        _desc.pack(fill="x", pady=(0, 10))
        _desc.bind("<Configure>", lambda e: _desc.config(wraplength=e.width))

        prog_outer = tk.Frame(self.body, bg=SURF,
                              highlightbackground=BORDER, highlightthickness=1)
        prog_outer.pack(fill="x", pady=(0,8))

        # Elapsed-time clock — top row of the progress card
        _clock_row = tk.Frame(prog_outer, bg=SURF)
        _clock_row.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(_clock_row, text="ELAPSED", font=FB, bg=SURF, fg=SUB).pack(side="left")
        self._elapsed_lbl = tk.Label(_clock_row, text="0:00",
                                     font=FL, bg=SURF, fg=TEXT)
        self._elapsed_lbl.pack(side="left", padx=(6, 0))
        self._elapsed_running = True
        _t_clock_start = time.perf_counter()

        def _tick_elapsed(t0=_t_clock_start):
            if not self._elapsed_running:
                return
            elapsed = int(time.perf_counter() - t0)
            m, s = divmod(elapsed, 60)
            try:
                self._elapsed_lbl.config(text="{}:{:02d}".format(m, s))
            except Exception:
                return
            self.after(1000, _tick_elapsed, t0)

        self.after(1000, _tick_elapsed)

        prog_row = tk.Frame(prog_outer, bg=SURF)
        prog_row.pack(fill="x", padx=12, pady=(6, 4))
        _total_items = len(self.pulls) + len(self.vo_blocks)
        self._prog_lbl = tk.Label(prog_row, text="Starting…",
                                  font=FL, bg=SURF, fg=TEXT, anchor="w")
        self._prog_lbl.pack(side="left")
        self._prog_bar = _FlatProgressBar(prog_row, height=6)
        self._prog_bar.pack(side="left", fill="x", expand=True, padx=(12, 0))
        self._prog_bar.set(0, max(_total_items, 1))

        # Animated liveness dots — cycles independently of clip-level progress
        self._dot_lbl = tk.Label(prog_outer, text="", font=FL, bg=SURF, fg=ACCENT,
                                 anchor="w", padx=12)
        self._dot_lbl.pack(anchor="w", pady=(0, 6))
        self._dot_running = True

        def _pulse_dots(step=0):
            if not self._dot_running:
                return
            dots = ["·  ", "·· ", "···", " ··", "  ·", "   "]
            try:
                self._dot_lbl.config(text=dots[step % len(dots)])
            except Exception:
                return
            self.after(300, _pulse_dots, step + 1)

        self._ui(_pulse_dots)

        # ── Live resource monitor ──────────────────────────────────────────
        # Polls GPU utilisation/VRAM via nvidia-smi and available RAM via
        # the Windows GlobalMemoryStatusEx API every 2 seconds.  Surfaces
        # whether CUDA is actually engaged, whether the GPU is saturated,
        # and whether RAM pressure is climbing — all the things a user
        # would otherwise have to alt-tab to Task Manager to learn.
        res_row = tk.Frame(prog_outer, bg=SURF)
        res_row.pack(fill="x", padx=12, pady=(0, 2))
        tk.Label(res_row, text="RESOURCES", font=FB,
                 bg=SURF, fg=SUB).pack(side="left")
        self._res_lbl = tk.Label(res_row, text="…", font=FL,
                                  bg=SURF, fg=TEXT, anchor="w")
        self._res_lbl.pack(side="left", padx=(6, 0))

        # "?" help affordance sits inline next to the values it
        # explains — packed left so it stays close to the readout
        # instead of floating off at the far edge of the row.
        help_lbl = tk.Label(res_row, text=" ⓘ ", font=FB,
                             bg=SURF, fg=SUB, cursor="hand2")
        help_lbl.pack(side="left", padx=(4, 0))
        help_lbl.bind("<Enter>",
                       lambda e, w=help_lbl: w.config(fg=ACCENT))
        help_lbl.bind("<Leave>",
                       lambda e, w=help_lbl: w.config(fg=SUB))
        help_lbl.bind("<Button-1>", lambda e: self._show_resource_help())

        # One-line interpretive hint below the readout — keeps the meaning
        # of the headline numbers visible at a glance without burying the
        # reading itself.  Tap the ⓘ for the full reference.
        hint_lbl = tk.Label(
            prog_outer,
            text=("GPU >30% = CUDA active  ·  "
                  "RAM turns amber below 4 GB free  ·  "
                  "tap ⓘ for full key"),
            font=FB, bg=SURF, fg=SUB, anchor="w", padx=12)
        hint_lbl.pack(fill="x", pady=(0, 8))

        self._res_monitor_running = True
        # Wall-clock anchor so each log sample has an elapsed-seconds
        # stamp.  Lets you correlate utilisation dips with specific
        # transcribe-start / transcribe-done events in the same file.
        self._res_monitor_t0 = time.perf_counter()

        # Single worker so samples can never overlap and thread churn is
        # zero for the life of the screen.
        self._res_monitor_ex      = ThreadPoolExecutor(max_workers=1)
        self._res_sample_inflight = [False]

        def _sample_resources():
            """BG THREAD — probe GPU/RAM and append the debug-log line.

            _get_gpu_stats shells out to nvidia-smi.  Measured on this
            box: 52-70 ms idle, but 279-646 ms once the reconcile
            saturates the CPU — which is exactly when this screen is
            up.  On the main thread at a 2 s cadence that was a visible
            hitch 30 times a minute for the whole multi-minute run.

            Returns (text, fg) for the label; the caller marshals the
            actual widget update back to the main thread.
            """
            parts = []
            # Raw sample values for the file log (separate from the
            # styled UI text below).
            log_gpu  = None
            log_vu   = None
            log_vt   = None
            log_ram  = None

            gpu = self._get_gpu_stats()
            if gpu is not None:
                util, vused, vtotal = gpu
                log_gpu, log_vu, log_vt = util, vused, vtotal
                # Highlight in ACCENT when GPU is engaged so the user can
                # see at a glance that CUDA is working.
                gpu_color = ACCENT if util >= 30 else SUB
                parts.append(("GPU {}%".format(util), gpu_color))
                parts.append((" · VRAM {:.1f} / {:.1f} GB".format(
                    vused, vtotal), TEXT))
            else:
                parts.append(("GPU n/a", SUB))

            ram = self._available_ram_bytes()
            if ram is not None:
                ram_gb = ram / (1024 ** 3)
                log_ram = ram_gb
                ram_color = WARN if ram_gb < 4.0 else TEXT
                parts.append(("  ·  RAM {:.1f} GB free".format(ram_gb),
                              ram_color))

            # Single label, multi-color via... actually we can't mix colors
            # in one Label.  Render as plain text with the first segment
            # color (GPU) since that's the most diagnostic.
            text = "".join(p[0] for p in parts)
            fg   = parts[0][1] if parts else SUB

            # Mirror to _debug_run.log so a post-run audit can see the
            # whole utilisation timeline.  Direct file write — bypasses
            # the UI log so we don't spam Jordan with hundreds of [res]
            # lines while she watches a run.
            try:
                bits = ["[res]",
                        "t={:.0f}s".format(
                            time.perf_counter() - self._res_monitor_t0)]
                if log_gpu is not None:
                    bits.append("GPU={}%".format(log_gpu))
                    bits.append("VRAM={:.1f}/{:.1f}GB".format(
                        log_vu, log_vt))
                else:
                    bits.append("GPU=n/a")
                if log_ram is not None:
                    bits.append("RAM={:.1f}GBfree".format(log_ram))
                # Live worker counts come off self — same refs the gate
                # uses inside _run_reconcile, so the readout is accurate
                # whether the user toggles fast/background mid-run.
                _act_ref = getattr(self,
                    "_reconcile_live_active", None)
                _lw_ref  = getattr(self,
                    "_reconcile_live_workers", None)
                bits.append("workers={}/{}".format(
                    _act_ref[0] if _act_ref else "?",
                    _lw_ref[0]  if _lw_ref  else "?"))
                line = "  ".join(bits)
                with self._DEBUG_LOG_LOCK:
                    with open(self._DEBUG_LOG, "a",
                              encoding="utf-8") as _f:
                        _f.write(line + "\n")
            except Exception:
                pass

            return text, fg

        def _tick_resources():
            """MAIN THREAD — schedule a sample, apply the previous one.

            Does no probing itself: submit, reschedule, done.  The only
            main-thread work left is a single label.config().
            """
            if not self._res_monitor_running:
                return
            try:
                if not self._res_lbl.winfo_exists():
                    return
            except tk.TclError:
                return

            # Skip if the previous sample is still running (nvidia-smi
            # can stall under heavy load).  Without this the executor
            # queue would grow without bound at 2 s per tick.
            if not self._res_sample_inflight[0]:
                self._res_sample_inflight[0] = True

                def _done(fut):
                    self._res_sample_inflight[0] = False
                    try:
                        text, fg = fut.result()
                    except Exception:
                        return

                    def _apply():
                        if not self._res_monitor_running:
                            return
                        try:
                            self._res_lbl.config(text=text, fg=fg)
                        except tk.TclError:
                            pass
                    self._ui(_apply)

                try:
                    self._res_monitor_ex.submit(
                        _sample_resources).add_done_callback(_done)
                except Exception:
                    self._res_sample_inflight[0] = False

            self.after(2000, _tick_resources)

        # First tick fires immediately so the user doesn't see "..." for
        # 2 seconds; subsequent ticks fire every 2s via the after loop.
        self.after(100, _tick_resources)

        # ── Transcription tasks panel ─────────────────────────────────
        # Top panel: one row per transcription task (interview token's
        # full-audio pass OR a single VO take).  Rows appear as their
        # task starts, update in place as progress comes in, and freeze
        # with a ✓ once done.  Whole panel collapses (pack_forget) when
        # every task has reached a terminal state, giving the reconcile
        # log all the remaining vertical space.
        xc_hdr = tk.Frame(self.body, bg=BG)
        xc_hdr.pack(fill="x", pady=(0, 2))
        tk.Label(xc_hdr, text="TRANSCRIPTION", font=FL,
                 bg=BG, fg=SUB).pack(side="left", padx=12)
        self._xc_tasks_count_lbl = tk.Label(
            xc_hdr, text="", font=FL, bg=BG, fg=SUB)
        self._xc_tasks_count_lbl.pack(side="left", padx=(8, 0))

        self._xc_tasks_frame = tk.Frame(
            self.body, bg=SURF,
            highlightbackground=BORDER, highlightthickness=1)
        self._xc_tasks_frame.pack(fill="x", pady=(0, 8))
        # Per-task widget refs live here so updates are surgical.
        self._xc_tasks         = {}     # task_id -> state dict
        self._xc_task_order    = []     # insertion order for stable layout
        self._xc_task_widgets  = {}     # task_id -> widget dict
        # Reset on each entry into Step 3.
        self._xc_tasks_header  = xc_hdr
        self._xc_tasks_visible = True

        log_frame = tk.Frame(self.body, bg=SURF3,
                             highlightbackground=BORDER, highlightthickness=1)
        log_frame.pack(fill="both", expand=True)
        tk.Label(log_frame, text="RECONCILIATION", font=FL,
                 bg=SURF3, fg=SUB, anchor="w", padx=8, pady=4
                 ).pack(fill="x")
        log_inner = tk.Frame(log_frame, bg=SURF3)
        log_inner.pack(fill="both", expand=True)
        self._log = tk.Text(log_inner, bg=SURF3, fg=SUB, font=FB,
                            relief="flat", bd=8, state="disabled",
                            height=20, wrap="word")
        sb = _SlimScrollbar(log_inner, command=self._log.yview)
        self._log.configure(yscrollcommand=sb.set)
        self._log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self._cancel.clear()
        # Pin the nav to the BOTTOM of the parent so the log_frame
        # (packed above with fill=both+expand=True) can't push it off
        # the visible window.  Without side="bottom" the nav lands
        # below the expanding log — invisible on any window smaller
        # than the log's minimum height + all its siblings.  Which is
        # every window Jordan's seeing.
        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8, 0))
        self._btn(nav, "CANCEL", self._cancel_reconcile).pack(side="left")

        # Provisional-first jump: user can enter Step 4 review while the
        # background transcribe keeps running.  Rows appear with script-
        # authored TCs and single-side playback; confirms made here are
        # preserved when reconcile finishes and merges its real results.
        self._btn(nav, "REVIEW NOW  →", self._step4,
                  color=ACCENT).pack(side="left", padx=(8, 0))

        # Background-mode toggle — works on the fly via shared live-workers ref
        _cpu    = os.cpu_count() or 2
        _n_fast = max(1, _cpu - 1)
        _is_bg  = getattr(self, "_reconcile_bg_mode", tk.BooleanVar()).get()
        if not hasattr(self, "_reconcile_bg_mode"):
            self._reconcile_bg_mode = tk.BooleanVar(value=False)
        _lw     = [1 if _is_bg else _n_fast]
        _cond   = threading.Condition()
        _active = [0]
        self._reconcile_live_workers = _lw
        self._reconcile_live_cond    = _cond
        self._reconcile_live_active  = _active
        self._reconcile_n_fast       = _n_fast

        bg_s3_frame = tk.Frame(nav, bg=BG)
        bg_s3_frame.pack(side="right")
        bg_s3_ck = tk.Label(bg_s3_frame,
                            text="\u2611" if _is_bg else "\u2610",
                            font=(_SANS, 15), bg=BG,
                            fg=ACCENT if _is_bg else SUB,
                            cursor="hand2", padx=4)
        bg_s3_ck.pack(side="left")
        bg_s3_lbl = tk.Label(bg_s3_frame, text="Background mode",
                             font=FB, bg=BG, fg=SUB, cursor="hand2")
        bg_s3_lbl.pack(side="left")

        def _toggle_s3_bg():
            self._reconcile_bg_mode.set(not self._reconcile_bg_mode.get())
            _on = self._reconcile_bg_mode.get()
            bg_s3_ck.config(text="\u2611" if _on else "\u2610",
                            fg=ACCENT if _on else SUB)
            _lw[0] = 1 if _on else _n_fast
            with _cond:
                _cond.notify_all()

        bg_s3_ck.bind("<Button-1>",  lambda e: _toggle_s3_bg())
        bg_s3_lbl.bind("<Button-1>", lambda e: _toggle_s3_bg())

        # Collect all tkinter variable values here on the main thread.
        # IntVar/DoubleVar/StringVar.get() is not thread-safe and must not be
        # called from the reconcile thread (causes deadlocks on Python 3.14+).
        asgn = self._pool.get_assignments()
        token_audio_paths = {
            tok: [p for p in asgn.get(tok, []) if not is_video(p)]
            for tok in self.tokens
        }
        pad_secs = self.pad_var.get()

        # Flag the reconcile as busy so _is_transcription_running()
        # (used by the Settings dialog model-swap gate) reports True.
        self._reconcile_busy = True
        threading.Thread(
            target=self._run_reconcile,
            args=(int_assets, token_audio_paths, pad_secs),
            daemon=True).start()

    @staticmethod
    def _fmt_duration(secs):
        """Return a string like '2m 14s  (134.2s)' for log output."""
        m = int(secs) // 60
        s = secs - m * 60
        if m:
            return "{:d}m {:.0f}s  ({:.1f}s)".format(m, s, secs)
        return "{:.1f}s".format(secs)

    # Fixed-path debug mirror — readable by the dev without knowing the script location.
    _DEBUG_LOG      = os.path.join(_app_state_dir(), "_debug_run.log")
    _DEBUG_LOG_LOCK = threading.Lock()   # serialise concurrent thread writes to the log file

    # ── Step 3 transcription-tasks routing ────────────────────────────
    # Regex patterns matched against every _log_line() message.  When
    # a pattern matches, the message is consumed (kept out of the
    # bottom reconciliation log) and routed into the top transcription
    # tasks panel as a structured update.  Engines.py keeps emitting
    # the same human-readable strings; this is purely a UI-side
    # transformation, so engine code stays unchanged.
    _XC_TOKEN_START_RE = re.compile(
        r"^\s*\[(\w+)\]\s+starting\s+(\d+)\s+pull")
    _XC_TOKEN_MIXED_RE = re.compile(
        r"^\s*\[(\w+)\]\s+mixed\s+(\d+)\s+tracks?")
    _XC_TOKEN_CACHED_RE = re.compile(
        r"^\s*\[(\w+)\]\s+using cached full-audio transcript "
        r"\((\d+)\s+words\)")
    _XC_TOKEN_FULL_RE = re.compile(
        r"^\s*\[(\w+)\]\s+\d+\s+pulls\s+\+\s+no cached transcript")
    _XC_TOKEN_SILENCE_RE = re.compile(
        r"^\s*\[(\w+)\]\s+Detecting silence splits")
    _XC_TOKEN_PROG_RE = re.compile(
        r"^\s*\[(\w+)\]\s+Transcribing\s+—\s+"
        r"(\d+)s\s+of\s+(\d+)s\s+\((\d+)%\)")
    _XC_TOKEN_DONE_RE = re.compile(
        r"^\s*\[(\w+)\]\s+full transcript ready\s+"
        r"\((\d+)\s+words,\s+([\d.]+)s\)")
    _XC_TOKEN_PULL_DONE_RE = re.compile(
        r"^\s*\[(\w+)\]\s+done\s+—\s+(\d+)\s+pull")
    _XC_VO_HEADER_RE = re.compile(
        r"^\s*Transcribing VO Part\s+(\d+)\s+—\s+(\d+)\s+take")
    _XC_VO_FRESH_RE = re.compile(
        r"^\s*Part\s+(\d+)\s+Take\s+(\d+):\s+cache miss")
    _XC_VO_CACHED_RE = re.compile(
        r"^\s*Part\s+(\d+)\s+Take\s+(\d+):\s+(\d+)\s+words\s+\[cached\]")
    _XC_VO_CHUNKS_RE = re.compile(
        r"^\s*Part\s+(\d+)\s+Take\s+(\d+):\s+(\d+)\s+chunks\s+—\s+"
        r"transcribing")
    _XC_VO_DONE_RE = re.compile(
        r"^\s*Part\s+(\d+)\s+Take\s+(\d+):\s+chunked done in\s+"
        r"([\d.]+)s\s+\((\d+)\s+words\)")
    # Noise: blob/save/no-video lines that follow VO_DONE — drop entirely.
    _XC_VO_NOISE_RE = re.compile(
        r"^\s*Part\s+\d+\s+Take\s+\d+:\s+(?:\d+\s+blobs|"
        r"\d+\s+words\s+\[saved to cache\]|"
        r"\d+\s+words\s+\(no video\))")

    @staticmethod
    def _xc_phase_icon(phase):
        return {
            "pending":          "⋯",
            "mixing":           "⋯",
            "silence-detect":   "⋯",
            "transcribing":     "▸",
            "done":             "✓",
            "cached":           "⚡",
            "error":            "⚠",
        }.get(phase, "·")

    @staticmethod
    def _xc_phase_color(phase):
        return {
            "pending":          SUB,
            "mixing":           SUB,
            "silence-detect":   SUB,
            "transcribing":     ACCENT,
            "done":             SUCCESS,
            "cached":           SUCCESS,
            "error":            ERR,
        }.get(phase, TEXT)

    def _xc_task_ensure(self, task_id, label, category):
        """Create the row for `task_id` if it doesn't already exist.
        Returns the widget dict.  Idempotent."""
        if task_id in self._xc_task_widgets:
            return self._xc_task_widgets[task_id]
        body = getattr(self, "_xc_tasks_frame", None)
        if body is None:
            return None
        # Panel may have been collapsed after a prior all-done state;
        # re-show it if a new task is starting.  Re-pack frame BEFORE
        # the log container, then header BEFORE the frame, so layout
        # ends up: header → tasks → log (top to bottom).
        if not getattr(self, "_xc_tasks_visible", True):
            try:
                _log_outer = self._log.master.master
                self._xc_tasks_frame.pack(fill="x", pady=(0, 8),
                                          before=_log_outer)
                self._xc_tasks_header.pack(fill="x", pady=(0, 2),
                                           before=self._xc_tasks_frame)
                self._xc_tasks_visible = True
            except tk.TclError:
                pass

        row = tk.Frame(body, bg=SURF)
        row.pack(fill="x", padx=8, pady=2)

        icon_lbl = tk.Label(row, text="⋯", font=FBT,
                             bg=SURF, fg=SUB, width=2, anchor="center")
        icon_lbl.pack(side="left")

        lbl_lbl = tk.Label(row, text=label, font=FBT,
                            bg=SURF, fg=ACCENT,
                            anchor="w", width=16, padx=4)
        lbl_lbl.pack(side="left")

        status_lbl = tk.Label(row, text="queued", font=FB,
                               bg=SURF, fg=SUB, anchor="w")
        status_lbl.pack(side="left", fill="x", expand=True)

        pct_lbl = tk.Label(row, text="", font=FB,
                            bg=SURF, fg=SUB, width=5, anchor="e")
        pct_lbl.pack(side="right", padx=(4, 8))

        bar_holder = tk.Frame(row, bg=SURF, width=120, height=6)
        bar_holder.pack_propagate(False)
        bar_holder.pack(side="right", padx=4)
        bar = _FlatProgressBar(bar_holder, height=6,
                                fill=ACCENT, bg=SURF2)
        bar.pack(fill="both", expand=True)

        widgets = {
            "row":        row,
            "icon_lbl":   icon_lbl,
            "lbl_lbl":    lbl_lbl,
            "status_lbl": status_lbl,
            "pct_lbl":    pct_lbl,
            "bar":        bar,
            "category":   category,
        }
        self._xc_task_widgets[task_id] = widgets
        self._xc_task_order.append(task_id)
        self._xc_tasks[task_id] = {
            "phase":  "pending",
            "pct":    0,
            "detail": "queued",
        }
        self._xc_update_count_label()
        return widgets

    def _xc_task_update(self, task_id, **updates):
        """Update one task's phase / pct / detail and refresh its row."""
        state = self._xc_tasks.get(task_id)
        if state is None:
            return
        state.update(updates)
        w = self._xc_task_widgets.get(task_id)
        if w is None:
            return
        phase  = state.get("phase",  "pending")
        pct    = state.get("pct",    0)
        detail = state.get("detail", "")
        try:
            w["icon_lbl"].config(text=self._xc_phase_icon(phase),
                                  fg=self._xc_phase_color(phase))
            w["status_lbl"].config(text=detail,
                                    fg=self._xc_phase_color(phase))
            if phase in ("done", "cached"):
                w["pct_lbl"].config(text="")
                w["bar"].set(1, 1)
            elif phase == "transcribing" and pct:
                w["pct_lbl"].config(text="{}%".format(int(pct)))
                w["bar"].set(pct, 100)
            elif phase == "transcribing":
                w["pct_lbl"].config(text="")
                w["bar"].set(0, 1)
            else:
                w["pct_lbl"].config(text="")
                w["bar"].set(0, 1)
        except tk.TclError:
            pass
        self._xc_update_count_label()
        self._xc_maybe_collapse()

    def _xc_update_count_label(self):
        """Show 'N tasks · M done' beside the TRANSCRIPTION header."""
        lbl = getattr(self, "_xc_tasks_count_lbl", None)
        if lbl is None:
            return
        n_total = len(self._xc_tasks)
        n_done  = sum(1 for s in self._xc_tasks.values()
                      if s.get("phase") in ("done", "cached"))
        try:
            if n_total:
                lbl.config(text="({} task{} · {} done)".format(
                    n_total, "s" if n_total != 1 else "", n_done))
            else:
                lbl.config(text="")
        except tk.TclError:
            pass

    def _xc_maybe_collapse(self):
        """Hide the transcription panel once every task has reached a
        terminal phase.  Reverses itself in _xc_task_ensure if a new
        task starts (e.g. user kicks off another reconcile run)."""
        if not self._xc_tasks:
            return
        all_done = all(
            s.get("phase") in ("done", "cached", "error")
            for s in self._xc_tasks.values())
        if all_done and getattr(self, "_xc_tasks_visible", True):
            try:
                self._xc_tasks_frame.pack_forget()
                self._xc_tasks_header.pack_forget()
                self._xc_tasks_visible = False
            except tk.TclError:
                pass

    def _xc_reset(self):
        """Clear all task rows + state.  Called at the start of each
        reconcile run so a re-run doesn't accumulate stale rows."""
        for w in list(self._xc_task_widgets.values()):
            try:
                w["row"].destroy()
            except tk.TclError:
                pass
        self._xc_task_widgets = {}
        self._xc_tasks        = {}
        self._xc_task_order   = []
        # Re-show the panel header in case a previous run left it
        # collapsed.  Pack frame first (before log container) then
        # header (before frame) for top-to-bottom ordering.
        if getattr(self, "_xc_tasks_frame", None) is not None:
            try:
                if not self._xc_tasks_visible:
                    _log_outer = self._log.master.master
                    self._xc_tasks_frame.pack(
                        fill="x", pady=(0, 8), before=_log_outer)
                    self._xc_tasks_header.pack(
                        fill="x", pady=(0, 2),
                        before=self._xc_tasks_frame)
                    self._xc_tasks_visible = True
            except tk.TclError:
                pass
        self._xc_update_count_label()

    def _xc_route_log(self, msg, color=None):
        """Try to interpret `msg` as a transcription-task progress
        message and update the top panel.  Returns True when the
        message was consumed (don't echo to the bottom log) and False
        otherwise."""
        if not msg:
            return False
        if not hasattr(self, "_xc_tasks"):
            return False
        # — VO noise (blob counts / save confirmations / no-video) —
        if self._XC_VO_NOISE_RE.match(msg):
            return True

        # — VO take patterns —
        m = self._XC_VO_FRESH_RE.match(msg)
        if m:
            part, take = m.group(1), m.group(2)
            tid = ("vo", part, take)
            self._xc_task_ensure(
                tid, "Part {} T{}".format(part, take), "vo")
            self._xc_task_update(
                tid, phase="pending", detail="cache miss · queued",
                pct=0)
            return True
        m = self._XC_VO_CHUNKS_RE.match(msg)
        if m:
            part, take, nchunks = m.group(1), m.group(2), m.group(3)
            tid = ("vo", part, take)
            self._xc_task_ensure(
                tid, "Part {} T{}".format(part, take), "vo")
            self._xc_task_update(
                tid, phase="transcribing",
                detail="transcribing · {} chunks".format(nchunks),
                pct=0)
            return True
        m = self._XC_VO_CACHED_RE.match(msg)
        if m:
            part, take, nwords = m.group(1), m.group(2), m.group(3)
            tid = ("vo", part, take)
            self._xc_task_ensure(
                tid, "Part {} T{}".format(part, take), "vo")
            self._xc_task_update(
                tid, phase="cached",
                detail="cached · {} words".format(nwords))
            return True
        m = self._XC_VO_DONE_RE.match(msg)
        if m:
            part, take, secs, nwords = m.groups()
            tid = ("vo", part, take)
            self._xc_task_ensure(
                tid, "Part {} T{}".format(part, take), "vo")
            self._xc_task_update(
                tid, phase="done",
                detail="done · {} words · {}s".format(nwords, secs))
            return True
        if self._XC_VO_HEADER_RE.match(msg):
            # Informational ("Transcribing VO Part N — M takes...") —
            # let it pass through to the log so the user sees the
            # high-level grouping.  Don't claim the message.
            return False

        # — Interview-token patterns —
        m = self._XC_TOKEN_PROG_RE.match(msg)
        if m:
            tok, cur_s, tot_s, pct = m.groups()
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            self._xc_task_update(
                tid, phase="transcribing",
                detail="transcribing · {}s of {}s".format(cur_s, tot_s),
                pct=int(pct))
            return True
        m = self._XC_TOKEN_DONE_RE.match(msg)
        if m:
            tok, nwords, secs = m.groups()
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            self._xc_task_update(
                tid, phase="done",
                detail="done · {} words · {}s".format(nwords, secs))
            return True
        m = self._XC_TOKEN_CACHED_RE.match(msg)
        if m:
            tok, nwords = m.groups()
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            self._xc_task_update(
                tid, phase="cached",
                detail="cached · {} words".format(nwords))
            return True
        m = self._XC_TOKEN_FULL_RE.match(msg)
        if m:
            tok = m.group(1)
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            self._xc_task_update(
                tid, phase="transcribing",
                detail="transcribing full audio…",
                pct=0)
            return True
        m = self._XC_TOKEN_SILENCE_RE.match(msg)
        if m:
            tok = m.group(1)
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            self._xc_task_update(
                tid, phase="silence-detect",
                detail="detecting silence splits…")
            return True
        m = self._XC_TOKEN_MIXED_RE.match(msg)
        if m:
            tok, n = m.group(1), m.group(2)
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            self._xc_task_update(
                tid, phase="mixing",
                detail="mixed {} tracks".format(n))
            return True
        m = self._XC_TOKEN_START_RE.match(msg)
        if m:
            tok, n_pulls = m.group(1), m.group(2)
            tid = ("interview", tok)
            self._xc_task_ensure(tid, "[{}]".format(tok), "interview")
            # Only set "queued" if we haven't already advanced past it
            # via mixed/silence/transcribing — multiple messages can
            # land out of order.
            state = self._xc_tasks.get(tid) or {}
            if state.get("phase", "pending") == "pending":
                self._xc_task_update(
                    tid, phase="pending",
                    detail="queued · {} pulls".format(n_pulls))
            return True
        # [TOKEN] done — N pull(s) completed is a RECONCILE-phase
        # message, not transcription.  Let it pass through.
        if self._XC_TOKEN_PULL_DONE_RE.match(msg):
            return False
        return False

    def _log_line(self, msg, color=None):
        # Also write to the run log file if one is open
        if getattr(self, "_run_log_fh", None):
            try:
                self._run_log_fh.write(msg + "\n")
                self._run_log_fh.flush()
            except Exception:
                pass
        # Mirror to the fixed debug log — lock prevents concurrent open() collisions on Windows
        try:
            with self._DEBUG_LOG_LOCK:
                with open(self._DEBUG_LOG, "a", encoding="utf-8") as _dlf:
                    _dlf.write(msg + "\n")
        except Exception:
            pass
        # Everything below touches Tk widgets — the transcription panel
        # (via _xc_route_log → _xc_task_ensure/_update, which create and
        # config rows) AND the bottom log — so it MUST run on the main
        # thread.  _log_line is called from reconcile/VO worker threads,
        # where touching Tk directly is a latent crash.  Route-then-log
        # in ONE marshalled callback so the "consumed → don't double-print"
        # decision and the log write stay ordered and consistent.
        def _do():
            try:
                consumed = self._xc_route_log(msg, color)
            except Exception:
                consumed = False
            if consumed:
                return
            # The log widget lives in Step 3.  When the user navigated to
            # Step 4 (provisional-first flow) it no longer exists — file
            # writes above are the authoritative record; skip the widget
            # write silently.
            _log = getattr(self, "_log", None)
            if _log is None:
                return
            try:
                if not _log.winfo_exists():
                    return
            except tk.TclError:
                return
            _log.configure(state="normal")
            tag = "c{}".format(abs(hash(color or "")))
            if color:
                _log.tag_configure(tag, foreground=color)
            _log.insert("end", msg + "\n", tag if color else "")
            _log.see("end")
            _log.configure(state="disabled")
        self._ui(_do)

    def _set_tx_progress(self, n, total, label=""):
        def _do():
            if not hasattr(self, "_prog_lbl"):
                return
            self._prog_lbl.configure(text=label)
            self._prog_bar.set(n, total)
        self._ui(_do)

    def _run_reconcile(self, int_assets, token_audio_paths, pad_secs=PAD_SECS, n_workers=None):
        # Clear the debug mirror at the start of each run
        try:
            open(self._DEBUG_LOG, "w").close()
        except Exception:
            pass
        # Clear any task rows left over from a prior run on the same
        # Step 3 view (rare but possible if the user cancels and
        # re-runs without leaving the screen).  _run_reconcile is a
        # worker thread and _xc_reset destroys/re-packs Tk widgets, so
        # marshal it onto the main thread (its internal guards handle a
        # torn-down panel).
        self._ui(self._xc_reset)

        # ── Build transcript_sources: mix multi-file tokens ─────────────────
        # Single-file tokens pass through unchanged.  Multi-file tokens are
        # mixed by engines.mix_for_transcript() to a CONTENT-ADDRESSED path
        # under .pb_cache/mix_{md5}.wav — same source files → same path →
        # second reconcile finds the cached mix + its sidecar transcript and
        # skips both the mix pass and Whisper.  See mix_for_transcript().

        # Diagnostic — surface the cache dir and any existing mixes so a
        # cache-miss cascade is visible in the log instead of silent.
        _cd = getattr(engines, "_cache_dir", None) or ""
        _mix_count = 0
        if _cd and os.path.isdir(_cd):
            try:
                _mix_count = sum(1 for f in os.listdir(_cd)
                                 if f.startswith("mix_") and f.endswith(".wav"))
            except OSError:
                pass
        self._log_line(
            "Cache dir: {}  |  cached mixes on disk: {}".format(
                _cd or "(unset)", _mix_count),
            SUB)
        #
        # Older versions used tempfile.mkstemp so mixes had random names and
        # never survived across runs; those old temps are cleaned up here.
        # Cached mixes under _cache_dir are LEFT ALONE so they persist and
        # get cache hits next time.
        _cache_root = getattr(engines, "_cache_dir", None)
        for _old in getattr(self, "_temp_mix_files", []):
            try:
                # Preserve any path that's inside the persistent cache dir;
                # only clear old-style random temp files.
                if (_cache_root and
                        os.path.abspath(_old).startswith(os.path.abspath(_cache_root))):
                    continue
                os.remove(_old)
            except Exception:
                pass
        self._temp_mix_files = []

        # ── Pull Quotes fast path: discover pre-transcribed sessions ────────
        # If the script lives inside a recognised editorial project layout
        # (`02_MEDIA` + `03_AUDIO` siblings somewhere up the tree), we walk
        # for `*.pb_session.json` files.  Any pull whose token matches a
        # discovered session skips the mix-and-transcribe step entirely
        # — its precise Whisper-derived timecodes from Pull Quotes are
        # used directly.  Tokens without a session fall through to the
        # existing Whisper-on-mix path.
        try:
            from parsers import discover_pq_sessions as _discover_pq
        except Exception:
            _discover_pq = None
        pq_session_map = {}        # token → session file path
        pq_session_data = {}       # token → loaded session dict
        if _discover_pq is not None:
            try:
                pq_session_map = _discover_pq(getattr(self, "_script_path", "")) or {}
            except Exception:
                pq_session_map = {}
            for _w in (pq_session_map.pop("__warnings__", []) or []):
                self._log_line("  ! " + _w, WARN)
            for _tok, _sp in pq_session_map.items():
                try:
                    # A .pb_session.json, or a session in the episode file.
                    _data = read_pq_session(_sp)
                    if (_data.get("workflow") == "interview_session"
                            and _data.get("transcript")):
                        _data["_file_path"] = _sp
                        # ── Path relocation ────────────────────────────
                        # audio_cache + media were written as absolute
                        # paths on the machine that made the session
                        # (usually a different user's Downloads folder).
                        # If they don't resolve here, try the session
                        # file's own directory (basename lookup) and
                        # then fall back to the pool's assigned audio
                        # for this token.  Otherwise source_audio ends
                        # up empty and the waveform editor's resolver
                        # picks whichever pool file happens to be first
                        # — often the wrong side of the conversation.
                        _sess_dir  = os.path.dirname(_sp)
                        _pool_here = [p for p in token_audio_paths.get(_tok, [])
                                      if p and os.path.isfile(p) and not is_video(p)]
                        _relocs = 0
                        _cur_ac = _data.get("audio_cache", "") or ""
                        if _cur_ac and not os.path.isfile(_cur_ac):
                            _local = os.path.join(_sess_dir, os.path.basename(_cur_ac))
                            if os.path.isfile(_local):
                                _data["audio_cache"] = _local; _relocs += 1
                            elif _pool_here:
                                _data["audio_cache"] = _pool_here[0]; _relocs += 1
                        _fixed_media = []
                        for _mp in (_data.get("media") or []):
                            if _mp and os.path.isfile(_mp):
                                _fixed_media.append(_mp); continue
                            _local = os.path.join(_sess_dir, os.path.basename(_mp or ""))
                            if _mp and os.path.isfile(_local):
                                _fixed_media.append(_local); _relocs += 1; continue
                            # Try to fuzzy-match a pool file by basename stem
                            _stem = os.path.splitext(os.path.basename(_mp or ""))[0].lower()
                            _hit = next((p for p in _pool_here
                                         if _stem in os.path.basename(p).lower()),
                                        None) if _stem else None
                            if _hit:
                                _fixed_media.append(_hit); _relocs += 1
                        if _fixed_media:
                            _data["media"] = _fixed_media
                        # ── Audio-signature verification ────────────────
                        # For each media file referenced by this session,
                        # check its baked audio_signature against the
                        # local file.  Mismatch → WARN and DROP the
                        # session so the pool-mix path (or fresh
                        # transcribe) takes over.  Legacy sessions
                        # without audio_signatures pass silently.
                        _sigs = _data.get("audio_signatures") or {}
                        _sig_bad = False
                        _sig_msgs = []
                        for _mp in (_data.get("media") or []) + (
                                [_data.get("audio_cache")] if _data.get("audio_cache") else []):
                            if not _mp:
                                continue
                            _sig = _sigs.get(_mp)
                            if not _sig:
                                # Try basename fallback for relocated paths.
                                _bn = os.path.basename(_mp)
                                for _k, _v in _sigs.items():
                                    if os.path.basename(_k) == _bn:
                                        _sig = _v
                                        break
                            if not _sig:
                                continue   # no signature to verify — legacy
                            _ok, _reason = engines.audio_signature_matches(_sig, _mp)
                            if not _ok:
                                _sig_bad = True
                                _sig_msgs.append(
                                    "{}: {}".format(os.path.basename(_mp), _reason))
                        if _sig_bad:
                            self._log_line(
                                "  [{}] pq_session REJECTED — audio signature "
                                "mismatch; falling back to pool mix.  {}".format(
                                    _tok, " | ".join(_sig_msgs)),
                                WARN)
                            continue   # don't populate pq_session_data
                        pq_session_data[_tok] = _data
                        _reloc_note = ("  [{} paths relocated]".format(_relocs)
                                       if _relocs else "")
                        _made_by = engines.session_model(_data)
                        self._log_line(
                            "  [{}] using Pull Quotes transcript ({} words{}){}".format(
                                _tok, len(_data["transcript"]),
                                ", {}".format(_made_by) if _made_by else "",
                                _reloc_note),
                            SUCCESS)
                except Exception as _exc:
                    self._log_line(
                        "  [{}] failed to load session JSON: {}".format(
                            _tok, _exc), WARN)
        self._pq_session_data = pq_session_data   # used by process_token_pulls

        transcript_sources   = {}
        _unmixed             = {}    # token -> its files: mixed when its turn comes
        # token -> where its shared recordings start (engines.span_of)
        _tok_spans           = getattr(self, "_tok_spans", None) or {}

        def _placed(tok, paths):
            """Does any of *tok*'s files join part way in, or stop early?
            Then only a mix puts them on the token's own clock."""
            return bool(engines._live_spans(_tok_spans.get(tok), paths))

        def _mix_now(tok, paths):
            try:
                # Peek at the content-addressed mix path BEFORE
                # calling — if it already exists, mix_for_transcript
                # will silently return it and we want the log to
                # reflect a cache hit rather than pretending we
                # just re-mixed.  Falls back to False when the
                # cache dir isn't set, in which case the temp-file
                # branch always runs the mix.
                _mix_cache_p = None
                try:
                    _mix_cache_p = engines._stable_mix_cache_path(
                        paths, _tok_spans.get(tok))
                except Exception:
                    _mix_cache_p = None
                _was_cached = bool(
                    _mix_cache_p and os.path.isfile(_mix_cache_p))
                tmp = engines.mix_for_transcript(paths, _tok_spans.get(tok))
                transcript_sources[tok] = tmp
                self._temp_mix_files.append(tmp)
                if _was_cached:
                    self._log_line(
                        "  [{}] mix cached ({} tracks) → {}".format(
                            tok, len(paths), os.path.basename(tmp)),
                        SUCCESS)
                else:
                    self._log_line(
                        "  [{}] mixed {} tracks → {}".format(
                            tok, len(paths), os.path.basename(tmp)), SUB)
            except Exception as exc:
                self._log_line(
                    "  [{}] mix failed ({}); falling back to first track".format(
                        tok, exc), WARN)
                transcript_sources[tok] = paths[0]

        for tok, paths in token_audio_paths.items():
            # Pool-mix-wins rule: when the pool has >=2 audio files for
            # this token, the pool is the source of truth — remix + re-
            # transcribe fresh (using the fixed mix algorithm), ignoring
            # any pq_session's stale .pb_audio.wav / transcript that
            # may have been baked from a bad mix.  Single-file tokens
            # (0 or 1 pool files) fall back to the pq_session when one
            # exists, because there's nothing new to mix.
            _pool_audios = [p for p in (paths or []) if not is_video(p)]
            # A session that's only a tiny draft gets a second pass like any
            # other draft, and that starts from the file: its sidecar (the
            # session's mirror, labelled tiny) or a new draft.
            if (tok in pq_session_data and _pool_audios and engines.draft_model()
                    and engines.session_model(pq_session_data[tok])
                    == engines.DRAFT_MODEL):
                pq_session_data.pop(tok, None)
                self._log_line(
                    "  [{}] Pull Quotes transcript is only a {} draft; {} refines "
                    "the file after this run".format(
                        tok, engines.DRAFT_MODEL, engines.get_active_model_size()),
                    WARN)
            if tok in pq_session_data and len(_pool_audios) < 2:
                transcript_sources[tok] = None
                self._log_line(
                    "  [{}] pq_session wins (pool has {} audio file{})".format(
                        tok, len(_pool_audios),
                        "s" if len(_pool_audios) != 1 else ""),
                    SUB)
                continue
            if tok in pq_session_data and len(_pool_audios) >= 2:
                # Drop the pq_session for this token so the mix path
                # below fires cleanly — otherwise process_token_pulls
                # would still see pq_session_data[tok] and use its
                # transcript.
                pq_session_data.pop(tok, None)
                self._log_line(
                    "  [{}] pool-mix wins ({} audio files); "
                    "pq_session ignored (would be stale)".format(
                        tok, len(_pool_audios)),
                    SUB)
            if not paths:
                transcript_sources[tok] = None
            elif len(paths) == 1 and not _placed(tok, paths):
                transcript_sources[tok] = paths[0]
                self._log_line(
                    "  [{}] source: {}".format(
                        tok, os.path.basename(paths[0])), SUB)
            else:
                for _sp in paths:
                    _s0, _ = engines.span_of(_tok_spans.get(tok), _sp)
                    if _s0 > 0:
                        self._log_line(
                            "  [{}] {} joins from {} (shared with another "
                            "token)".format(tok, os.path.basename(_sp),
                                            engines.format_start(_s0)), SUB)
                # A new mix can take minutes, so it waits for its token's turn
                # like Whisper does, and the top of the script isn't held up.
                _p = None
                try:
                    _p = engines._stable_mix_cache_path(paths, _tok_spans.get(tok))
                except Exception:
                    pass
                if _p and os.path.isfile(_p):
                    _mix_now(tok, paths)
                else:
                    _unmixed[tok] = paths
        # Live concurrency control — shared with the UI toggle so Fast↔Background
        # switching takes effect immediately without restarting the run.
        _live_workers = getattr(self, "_reconcile_live_workers", None)
        _cond         = getattr(self, "_reconcile_live_cond",    None)
        _active_ref   = getattr(self, "_reconcile_live_active",  None)
        if _live_workers is None:
            _cpu = os.cpu_count() or 2
            n_workers     = n_workers or max(1, _cpu - 1)
            _live_workers = [n_workers]
            _cond         = threading.Condition()
            _active_ref   = [0]

        def _gate_in():
            with _cond:
                while _active_ref[0] >= _live_workers[0]:
                    _cond.wait(timeout=0.3)
                _active_ref[0] += 1

        def _gate_out():
            with _cond:
                _active_ref[0] -= 1
                _cond.notify_all()

        pulls       = self.pulls
        total       = len(pulls)
        done        = 0
        results     = []
        result_q    = queue.Queue()

        # Open a run log file next to the script for post-run auditing
        self._run_log_fh = None
        try:
            script_path = getattr(self, "_script_path", None)
            if script_path:
                import datetime
                ts       = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                log_path = os.path.splitext(script_path)[0] + "_run_{}.log".format(ts)
                self._run_log_fh = open(log_path, "w", encoding="utf-8")
                self._run_log_fh.write("PostBridge run log — {}\n{}\n\n".format(
                    ts, script_path))
        except Exception:
            self._run_log_fh = None

        # Log gate concurrency level so we can verify fast vs background mode
        _lw_val = _live_workers[0] if _live_workers else "?"
        self._log_line(
            "Concurrency: {} worker(s)  [{}]".format(
                _lw_val,
                "background" if _lw_val == 1 else "fast"),
            SUB)

        # Pre-load Whisper model before any gated work starts.
        # Without this, the first thread to need it loads the model while holding
        # a gate slot — freezing progress for 60+ seconds with nothing visible.
        #
        # Anything not yet transcribed gets the tiny model here, so Step 4 and
        # the Assembly are there to work in at once; the chosen model follows
        # in the background (refine.py).  None: tiny is the one chosen.
        _first = engines.draft_model()
        if HAS_WHISPER:
            try:
                # The model this pass needs: the draft's, or the ACTIVE size
                # (picker override or config default) when there is no draft.
                # Only this one is loaded now -- the chosen model's load (or
                # first-use download) is the second pass's to wait for.
                self._log_line(
                    "Loading model ({})…".format(
                        _first or engines.get_active_model_size()), INFO)
                engines.get_model(size=_first)
                self._log_line("Model ready.", SUCCESS)
                if _first:
                    self._log_line(
                        "Anything new gets a quick {} draft now; {} refines it "
                        "in the background after this.".format(
                            _first, engines.get_active_model_size()), SUB)
            except Exception as e:
                self._log_line("Model load failed: {}".format(e), ERR)
                self._elapsed_running = False
                # Clear the busy flags the caller set before launching
                # this worker thread — otherwise the spinner dots keep
                # animating and the model picker stays gated behind a
                # warning dialog until app restart.
                self._ui(self._stop_reconcile_runners)
                return

        vo_takes_by_part = {}

        def _note_draft(who, path):
            """A saved transcript that is only tiny's: the run is quick and its
            matches rough until the second pass, and the log should say so."""
            if _first and engines.transcript_model(path) == engines.DRAFT_MODEL:
                self._log_line(
                    "  {}: this transcript is a tiny draft; {} refines it and "
                    "matches again after this run".format(
                        who, engines.get_active_model_size()), WARN)

        _total_tx = sum(
            len(engines.pair_takes(vb.get_paths()))
            for vb in self.vo_bins.values()
        )
        _tx_done        = 0
        _tx_cached      = 0
        _tx_fresh       = 0
        _chunk_counts   = []   # (part_index, take_i, n_chunks) for chunked runs
        if _total_tx:
            self._set_tx_progress(0, _total_tx, "VO transcription — 0 / {}".format(_total_tx))

        _t_run_start = time.perf_counter()   # overall wall-clock start
        _t_tx_start  = time.perf_counter()

        # Shared counters — protected by a lock because VO parts now transcribe
        # concurrently (one thread per VO part, up to MAX_WORKERS).
        import threading as _th
        _tx_lock = _th.Lock()

        def _transcribe_vo_part(pi, vb):
            """Transcribe all takes for one VO part. Returns list of take tuples."""
            nonlocal _tx_done, _tx_cached, _tx_fresh

            paths = vb.get_paths()
            takes = engines.pair_takes(paths)
            if not takes:
                return []

            self._log_line(
                "Transcribing VO Part {} — {} take{}…".format(
                    pi, len(takes), "s" if len(takes) != 1 else ""), INFO)

            part_takes = []
            for take_i, (vp, ap) in enumerate(takes):
                if self._cancel.is_set():
                    break

                if not ap:
                    self._log_line(
                        "  Part {} Take {}: no audio file, skipping".format(
                            pi, take_i + 1), WARN)
                    continue

                blobs       = None
                audio_words = engines.cache_load(ap)
                if audio_words is not None:
                    blobs = engines.cache_load_blobs(ap)
                    with _tx_lock:
                        _tx_done   += 1
                        _tx_cached += 1
                        _d, _t = _tx_done, _total_tx
                    self._log_line(
                        "  Part {} Take {}: {} words  [cached]".format(
                            pi, take_i + 1, len(audio_words)), INFO)
                    self._set_tx_progress(
                        _d, _t, "VO transcription — {} / {}  [cached]".format(_d, _t))
                    _note_draft("Part {} Take {}".format(pi, take_i + 1), ap)
                elif (_pb_result := engines.pb_transcript_load(ap))[0] is not None:
                    audio_words, blobs = _pb_result
                    with _tx_lock:
                        _tx_done   += 1
                        _tx_cached += 1
                        _d, _t = _tx_done, _total_tx
                    self._log_line(
                        "  Part {} Take {}: {} words  [pre-transcribed]".format(
                            pi, take_i + 1, len(audio_words)), SUCCESS)
                    self._set_tx_progress(
                        _d, _t, "VO transcription — {} / {}  [pre-transcribed]".format(
                            _d, _t))
                    _note_draft("Part {} Take {}".format(pi, take_i + 1), ap)
                else:
                    # ── Log why both caches missed (helps diagnose stale/moved files) ──
                    _why = []
                    _cp = engines._cache_path(ap) if engines._cache_dir else None
                    if not engines._cache_dir:
                        _why.append(".pb_cache: no cache dir")
                    elif not _cp or not os.path.exists(_cp):
                        _why.append(".pb_cache: file not found")
                    else:
                        try:
                            with open(_cp, encoding="utf-8") as _cf:
                                _cd = json.load(_cf)
                            _exp = os.path.abspath(ap)
                            if _cd.get("path") != _exp:
                                _why.append(".pb_cache: path mismatch")
                            elif abs(_cd.get("mtime", 0) - os.path.getmtime(ap)) > 1:
                                _why.append(".pb_cache: mtime stale")
                            elif _cd.get("version") != CACHE_VERSION:
                                _why.append(".pb_cache: version mismatch")
                            else:
                                _why.append(".pb_cache: load error")
                        except Exception:
                            _why.append(".pb_cache: read error")
                    _pbt = engines.pb_transcript_path(ap)
                    if not os.path.isfile(_pbt):
                        _why.append("no .pb_transcript.json")
                    else:
                        try:
                            with open(_pbt, encoding="utf-8") as _pf:
                                _pd = json.load(_pf)
                            _pm = os.path.getmtime(ap)
                            if abs(_pd.get("mtime", 0) - _pm) > 2:
                                _why.append(
                                    ".pb_transcript: mtime stale"
                                    + ("" if _pd.get("audio_signature")
                                       else " / no signature"))
                            elif not _pd.get("words"):
                                _why.append(".pb_transcript: no words")
                            else:
                                _why.append(".pb_transcript: load error")
                        except Exception:
                            _why.append(".pb_transcript: read error")
                    self._log_line(
                        "  Part {} Take {}: cache miss ({}) — transcribing fresh".format(
                            pi, take_i + 1, "  ·  ".join(_why)),
                        WARN)

                    _wait_turn(_line_keys["vo", pi])
                    if self._cancel.is_set():
                        break

                    # This part's lines land as the pass gets past them.
                    _blocks = _vo_by_part.get(pi, [])
                    _carried = getattr(self, "_confirmed_carryover", None) or {}
                    _landed = _vo_landed.setdefault(pi, set())

                    def _land_vo(words, frontier, _vp=vp, _ap=ap, _sofar=part_takes):
                        _takes = list(_sofar) + [(words, 0.0, _vp, _ap, None)]
                        try:
                            if self._monolog:
                                fresh = monolog.paragraphs_past(
                                    _blocks, _takes, _ap, frontier, _landed)
                            else:
                                fresh = lines_past(_blocks, _takes, _ap, frontier,
                                                   _landed | set(_carried))
                        except Exception as exc:
                            print("Landing VO lines failed: {}".format(exc),
                                  file=sys.stderr)
                            return
                        _landed.update(r["order"] for r in fresh)
                        self._draft_land(fresh, _ap)

                    _heard = self._draft_listen(
                        ap, _first or engines.get_active_model_size(), _land_vo)
                    _t0 = time.perf_counter()
                    if WAVEFORM_CONFORM:
                        chunks = engines.detect_silence_splits(ap)
                        if chunks:
                            with _tx_lock:
                                _chunk_counts.append((pi, take_i + 1, len(chunks)))
                            self._log_line(
                                "  Part {} Take {}: {} chunk{} — transcribing…".format(
                                    pi, take_i + 1, len(chunks),
                                    "s" if len(chunks) != 1 else ""), INFO)
                            audio_words = engines.transcribe_in_chunks(
                                ap, chunks, model_size=_first, segment_cb=_heard,
                                cancel_event=self._cancel)
                            self._log_line(
                                "  Part {} Take {}: chunked done in {:.1f}s "
                                "({} words)".format(
                                    pi, take_i + 1, time.perf_counter() - _t0,
                                    len(audio_words) if audio_words else 0), INFO)
                        else:
                            self._log_line(
                                "  Part {} Take {}: silence analysis failed — "
                                "falling back to full-file".format(
                                    pi, take_i + 1), WARN)

                    if audio_words is None:
                        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                            tmp_a = tf.name
                        try:
                            ok, err = engines.extract_window(ap, 0, None, tmp_a)
                            if not ok:
                                msg = "  Part {} Take {}: audio extract failed".format(
                                    pi, take_i + 1)
                                if err:
                                    msg += " — {}".format(
                                        err[:200] if len(err) > 200 else err)
                                self._log_line(msg, ERR)
                                continue
                            audio_words = engines.transcribe_clip(
                                tmp_a, model_size=_first, segment_cb=_heard,
                                cancel_event=self._cancel)
                            self._log_line(
                                "  Part {} Take {}: full-file done in {:.1f}s "
                                "({} words)".format(
                                    pi, take_i + 1, time.perf_counter() - _t0,
                                    len(audio_words) if audio_words else 0), INFO)
                        finally:
                            try: os.unlink(tmp_a)
                            except: pass

                    if WAVEFORM_CONFORM and audio_words:
                        _t1 = time.perf_counter()
                        blobs = engines.detect_speech_blobs(ap)
                        self._log_line(
                            "  Part {} Take {}: {} blob{} in {:.1f}s".format(
                                pi, take_i + 1,
                                len(blobs) if blobs else 0,
                                "s" if (blobs and len(blobs) != 1) else "",
                                time.perf_counter() - _t1), INFO)

                    with _tx_lock:
                        _tx_done  += 1
                        _tx_fresh += 1
                        _d, _t = _tx_done, _total_tx
                    self._set_tx_progress(
                        _d, _t, "VO transcription — {} / {}".format(_d, _t))

                    if not audio_words:
                        self._log_line(
                            "  Part {} Take {}: no words transcribed".format(
                                pi, take_i + 1), ERR)
                        continue
                    engines.cache_save(ap, audio_words, blobs=blobs, model=_first)
                    # ALSO write the .pb_transcript.json sidecar next to
                    # the source audio.  The internal cache above is keyed
                    # by md5 in .pb_cache/ so only reconcile can see it;
                    # the sidecar makes the same transcript reachable from
                    # Pull Quotes (USE EXISTING on drop), which is how the
                    # user searches transcript text after reconcile.  The
                    # interview-source path already writes both; this
                    # brings VO takes into parity.
                    try:
                        engines.pb_transcript_save(ap, audio_words, blobs=blobs,
                                                   model=_first)
                    except Exception:
                        pass
                    self._draft_finish(ap)
                    self._log_line(
                        "  Part {} Take {}: {} words  [saved to cache]".format(
                            pi, take_i + 1, len(audio_words)), INFO)

                v_offset = 0.0
                if vp and not self._is_aaf_mode():
                    with _vo_sem:
                        v_offset = engines.detect_av_offset(ap, vp)
                    self._log_line(
                        "  Part {} Take {}: {} words  video offset {:+.2f}s".format(
                            pi, take_i + 1, len(audio_words), v_offset), SUCCESS)
                else:
                    self._log_line(
                        "  Part {} Take {}: {} words{}".format(
                            pi, take_i + 1, len(audio_words),
                            "  (no video)" if not vp else "  (AAF — offset skipped)"),
                        SUCCESS)

                part_takes.append((audio_words, v_offset, vp, ap, blobs))

            return part_takes

        # ── VO transcription via gated raw threads ────────────────────────────
        # Each thread acquires the live-worker gate before doing heavy work, so
        # Fast↔Background toggling takes effect immediately.  Threads also submit
        # their reconcile future as soon as transcription completes (pipelining).
        _new_recon_q = queue.Queue()   # VO reconcile futures added mid-run

        # Shared progress counter: each individual pull bumps this when it
        # completes.  The stall watchdog (below) treats counter advancement
        # as "alive" so a long-running token batch (e.g. 26 pulls × ~100s)
        # doesn't trip the 5-minute future-level timeout while it's still
        # making per-pull progress.  Mutable list so closures share the int.
        _pull_progress = [0]

        # Whisper's work takes turns in script order, so the top of the script
        # is first in and can be worked on while the rest comes.  Dispatching
        # 7+ in parallel also just causes pathological contention on the shared
        # WhisperModel (15+ min with no completions).  A token gives up its
        # gate slot while it waits, or background mode's single slot could
        # sit with a later token while an earlier one needs it; and waiting
        # counts as alive for the stall watchdog.
        _vo_by_part = {}
        for vb in self.vo_blocks:
            _vo_by_part.setdefault(vb["part_index"], []).append(vb)
        if self._monolog:
            _vo_by_part = {pi: list(self.vo_blocks) for pi in self.vo_bins}
        _pulls_by_token = {}
        for p in pulls:
            _pulls_by_token.setdefault(p["token"], []).append(p)
        for _tok in _pulls_by_token:
            _pulls_by_token[_tok].sort(key=lambda p: p["order"])
        _line_keys = {}
        for _tok, _tp in _pulls_by_token.items():
            _line_keys["token", _tok] = (_tp[0]["order"], "token", _tok)
        for pi in self.vo_bins:
            _orders = [b["order"] for b in _vo_by_part.get(pi, [])]
            _line_keys["vo", pi] = (min(_orders) if _orders else float("inf"), "vo", pi)
        _line = DraftLine(_line_keys.values(), width=FULL_TRANSCRIBE_CONCURRENCY)
        _vo_landed = {}       # part -> orders its first pass has landed

        def _wait_turn(key, gated=False):
            def _alive():
                _pull_progress[0] += 1
            if gated:
                _gate_out()
            try:
                _line.wait(key, self._cancel, tick=_alive)
            finally:
                if gated:
                    _gate_in()

        _t_rec_start = time.perf_counter()

        def process_token_pulls(token, token_pulls):
            """Process all pulls for a single token sequentially with a time cursor."""
            results = []
            cursor  = 0.0
            _turn   = _line_keys["token", token]
            if token in _unmixed and not self._cancel.is_set():
                _wait_turn(_turn, gated=True)
                if not self._cancel.is_set():
                    _mix_now(token, _unmixed[token])
            tsrc    = transcript_sources.get(token)
            pad     = pad_secs
            # Pulls confirmed in the previous run are passed through as-is so
            # the user can fix problem tokens via ← BACK without re-running
            # work they've already approved.
            _carryover = getattr(self, "_confirmed_carryover", None) or {}
            _landed_pulls = set()     # already on Step 4 from the first pass

            self._log_line(
                "  [{}] starting {} pull(s)  src={}{}".format(
                    token, len(token_pulls),
                    os.path.basename(tsrc) if tsrc else "none",
                    "  [{} confirmed carried over]".format(
                        sum(1 for p in token_pulls if p.get("order") in _carryover))
                    if _carryover else ""),
                SUB)

            # ── Pick the fastest available path for this whole token ──────────
            # Per-pull Whisper has high fixed overhead (model warmup, audio
            # decode, VAD).  When a token has many pulls, transcribing the
            # full audio once + looking up word ranges is dramatically faster
            # AND produces a cached transcript that subsequent runs reuse for
            # free.  Three sources, in priority order:
            #   1. A Pull Quotes session JSON registered for this token —
            #      best, includes speaker diarisation
            #   2. A .pb_transcript.json sitting next to the audio (from any
            #      prior run, VO transcription, or PQ session)
            #   2b. For a MIXED source: the sidecars beside the pool files
            #      the mix was built from, when they all agree.  The mix is
            #      a fresh file with a hashed name, so it can never have a
            #      sidecar on a first run — without this the transcript
            #      Pull Quotes deliberately mirrored next to every source
            #      file is unreachable, and a full re-transcribe happens
            #      with a complete transcript sitting right there.
            #   3. Auto-promote: transcribe the full audio now if pulls ≥
            #      AUTO_FULL_TRANSCRIBE_THRESHOLD and the source exists
            _pq_data = (getattr(self, "_pq_session_data", None) or {}).get(token)
            if _pq_data is None and tsrc:
                _pb_words, _ = engines.pb_transcript_load(tsrc)
                _pooled_from = None
                if not _pb_words:
                    _pool_srcs = token_audio_paths.get(token) or []
                    # A shared recording's sidecar is on that file's clock,
                    # not this token's: never stands in for the mix.
                    if len(_pool_srcs) > 1 and not _placed(token, _pool_srcs):
                        _pb_words, _pb_blobs = engines.pooled_transcript_load(
                            _pool_srcs)
                        if _pb_words:
                            _pooled_from = len(_pool_srcs)
                            # Stamp it onto the mix so later runs (and the
                            # CHECK TRANSCRIPTS forecast) hit directly.
                            try:
                                engines.pb_transcript_save(
                                    tsrc, _pb_words, blobs=_pb_blobs,
                                    model=engines.transcript_model(_pool_srcs[0]))
                            except Exception:
                                pass
                            self._log_line(
                                "  [{}] reusing the transcript mirrored beside "
                                "all {} pool sources ({} words) — no re-"
                                "transcribe needed".format(
                                    token, _pooled_from, len(_pb_words)),
                                SUCCESS)
                if _pb_words:
                    _pq_data = {
                        "transcript":  _pb_words,
                        "audio_cache": tsrc,
                        "media":       [tsrc],
                        "id":          token,
                        "_file_path":  tsrc,
                    }
                    if not _pooled_from:      # pooled path already logged
                        self._log_line(
                            "  [{}] using cached full-audio transcript "
                            "({} words)".format(token, len(_pb_words)),
                            SUCCESS)
                        _note_draft("[{}]".format(token), tsrc)
                elif (len(token_pulls) >= AUTO_FULL_TRANSCRIBE_THRESHOLD
                      and not self._cancel.is_set()):
                    self._log_line(
                        "  [{}] {} pulls + no cached transcript — transcribing full "
                        "audio once (much faster than {} per-pull calls)".format(
                            token, len(token_pulls), len(token_pulls)),
                        INFO)
                    # Heartbeat: a full-audio transcribe can take 5-15 minutes.
                    # Without a heartbeat the stall watchdog would mark this
                    # future abandoned at the 300s timeout.  Bump _pull_progress
                    # every 30s so the watchdog sees the future is alive.
                    _hb_stop = threading.Event()
                    def _heartbeat():
                        while not _hb_stop.wait(30.0):
                            _pull_progress[0] += 1
                    _hb_thread = threading.Thread(
                        target=_heartbeat, daemon=True)
                    _hb_thread.start()
                    try:
                        _t_wait = time.perf_counter()
                        _wait_turn(_turn, gated=True)
                        _wait_s = time.perf_counter() - _t_wait
                        if _wait_s > 5.0:
                            self._log_line(
                                "  [{}] starting full transcribe after {:.0f}s "
                                "waiting in queue".format(token, _wait_s),
                                SUB)
                        _t_full = time.perf_counter()
                        # Throttled progress logger — every 10s emit a
                        # progress line so the user sees "[TOKEN]
                        # transcribing 5:23 of 32:45 (16%)" rather than
                        # silence for 5+ minutes per token.
                        _last_prog_log = [0.0]
                        def _prog_cb(frac, msg, _tok=token):
                            now = time.perf_counter()
                            if now - _last_prog_log[0] < 10.0:
                                return
                            _last_prog_log[0] = now
                            self._log_line(
                                "  [{}] {}".format(_tok, msg), SUB)

                        def _land_pulls(words, frontier, _src=tsrc):
                            try:
                                fresh = pulls_past(
                                    token_pulls,
                                    {"transcript": words, "audio_cache": _src,
                                     "media": [_src], "id": token, "_file_path": _src},
                                    frontier, _landed_pulls | set(_carryover))
                            except Exception as exc:
                                print("Landing pulls failed: {}".format(exc),
                                      file=sys.stderr)
                                return
                            _landed_pulls.update(r["order"] for r in fresh)
                            self._draft_land(fresh, _src)

                        _full_words, _full_blobs = engines.transcribe_file(
                            tsrc, progress_cb=_prog_cb, model_size=_first,
                            segment_cb=self._draft_listen(
                                tsrc, _first or engines.get_active_model_size(),
                                _land_pulls),
                            cancel_event=self._cancel)
                        if _full_words:
                            engines.pb_transcript_save(
                                tsrc, _full_words, blobs=_full_blobs,
                                model=_first)
                            _pq_data = {
                                "transcript":  _full_words,
                                "audio_cache": tsrc,
                                "media":       [tsrc],
                                "id":          token,
                                "_file_path":  tsrc,
                            }
                            self._log_line(
                                "  [{}] full transcript ready ({} words, "
                                "{:.1f}s) — cached as .pb_transcript.json".format(
                                    token, len(_full_words),
                                    time.perf_counter() - _t_full),
                                SUCCESS)
                    except engines.TranscriptionCancelled:
                        pass                  # the pull loop below marks them
                    except Exception as e:
                        self._log_line(
                            "  [{}] full-audio transcribe failed ({}); falling back "
                            "to per-pull Whisper".format(token, e),
                            WARN)
                    finally:
                        _hb_stop.set()
                        self._draft_finish(tsrc)

            # Pulls left to Whisper's own windows go in turn too.
            if _pq_data is None and tsrc and not self._cancel.is_set():
                _wait_turn(_turn, gated=True)

            # Log pull result cache status for this token on first pull
            # (checked AFTER reconcile_interview_pull so we don't double-call
            # os.path.getmtime — which can hang indefinitely on inaccessible files)
            _logged_pull_cache = False
            for pull in token_pulls:
                # ── Carry over confirmed results from the previous run ────────
                if pull.get("order") in _carryover:
                    r = _carryover[pull["order"]]
                    results.append(r)
                    # A reassigned row's times are in another file — they
                    # say nothing about where this token's file is.
                    if r.get("rec_out_s", 0.0) > 0.0 and not r.get("_s4_reassigned"):
                        cursor = max(cursor, r["rec_out_s"])
                    continue

                if self._cancel.is_set():
                    r = engines._base_result(pull)
                    r["status"] = "cancelled"
                    results.append(r)
                    continue
                _pull_t0 = time.perf_counter()
                # Only enforce the temporal ordering cursor when this pull's
                # source in-point is at or after the cursor.  If the script
                # uses clips non-chronologically (narrative order ≠ source
                # file order), the cursor would otherwise filter out ALL words
                # from legitimately earlier parts of the interview.
                _pull_in_s = pull.get("in_seconds", 0.0)
                _effective_cursor = (cursor
                                     if _pull_in_s >= cursor - engines._PULL_ORDERING_LOOKBACK
                                     else 0.0)

                # Fast path: a full transcript is available for this token
                # (Pull Quotes session, cached .pb_transcript.json, or auto-
                # promoted earlier in process_token_pulls).  Script timecodes
                # are precise enough to use directly — just look up the words
                # in the cached transcript.  Otherwise fall back to per-pull
                # Whisper on a padded window.
                if _pq_data is not None:
                    r = engines.reconcile_pull_from_session(pull, _pq_data)
                    # The whole transcript has the last word on a pull that
                    # landed early.
                    if pull.get("order") in _landed_pulls:
                        r["_refined"] = True
                else:
                    r = engines.reconcile_interview_pull(
                        pull, tsrc, pad=pad,
                        min_start_s=_effective_cursor,
                        model_size=_first)
                    self._draft_land([r], tsrc)
                # source_audio is set to tsrc (the mix WAV) inside
                # reconcile_interview_pull.  We keep it pointing there — the mix
                # file stays alive through Step 4 so the waveform editor shows the
                # full blended audio instead of just one track.
                _pull_elapsed = time.perf_counter() - _pull_t0
                # ── Pull cache diagnostic (once per token, after the call) ──────
                if not _logged_pull_cache:
                    _logged_pull_cache = True
                    if r.get("from_cache"):
                        self._log_line(
                            "  ↳ PULL cache HIT for '{}'".format(token), SUCCESS
                        )
                    else:
                        if not tsrc:
                            _miss = "no transcript source"
                        elif not engines._cache_dir:
                            _miss = ".pb_cache dir not set"
                        else:
                            _miss = "no cached result (status: {})".format(
                                r.get("status", "?"))
                        self._log_line(
                            "  ↳ PULL cache MISS for '{}': {}".format(token, _miss), WARN
                        )
                # Per-pull timing log — helps identify which specific pulls are slow
                _diag = r.get("_diag", "")
                # Surface script-conform success: when alignment produced
                # internal cuts, mention the cut count + alignment ratio.
                if r.get("_script_conformed"):
                    _cuts  = r.get("n_internal_cuts", 0)
                    _ratio = r.get("_conform_ratio")
                    _suffix = (" · script-conformed {:.0%} match, "
                               "{} cut{}".format(
                                   _ratio or 0.0,
                                   _cuts, "" if _cuts == 1 else "s"))
                    _diag = (_diag + _suffix) if _diag else _suffix.lstrip(" ·")
                self._log_line(
                    "    pull #{} '{}' → {}{}  ({:.1f}s)".format(
                        pull.get("order", "?"), token,
                        r.get("status", "?"),
                        "  [{}]".format(_diag) if _diag else "",
                        _pull_elapsed),
                    SUB)
                # ─────────────────────────────────────────────────────────────────
                if not tsrc:
                    vid = next((p for p in int_assets.get(token, [])
                                if is_video(p)), None)
                    if vid and not r.get("source_audio"):
                        r["source_video"] = vid
                results.append(r)
                # Bump the shared progress counter so the stall watchdog
                # in the main reconcile loop knows we're still making
                # progress even though this token's future hasn't returned.
                _pull_progress[0] += 1
                if r.get("status") in ("ok", "low_confidence", "snapped") \
                        and r.get("rec_out_s", 0.0) > 0.0:
                    cursor = max(cursor, r["rec_out_s"])

            self._log_line(
                "  [{}] done — {} pull(s) completed".format(token, len(results)),
                SUB)
            return results

        def process_vo_part(part_index, blocks):
            if self._cancel.is_set():
                return [dict(engines._vo_base_result(b), status="cancelled")
                        for b in blocks]
            takes = vo_takes_by_part.get(part_index, [])
            if self._monolog:
                # The whole script against the whole read.  Its pulls are
                # numbered by the cut, not by the script, so a prior
                # pass's confirmed rows cannot carry over by number.
                return monolog.reconcile(blocks, takes)
            fresh = engines.reconcile_vo_part(blocks, takes)
            # The whole transcript has the last word on a line that landed early.
            for r in fresh:
                if r.get("order") in _vo_landed.get(part_index, ()):
                    r["_refined"] = True
            # Same order-keyed passthrough as process_token_pulls above:
            # a VO block the user already confirmed/ignored in a prior
            # Step 4 pass is returned as-is instead of overwriting the
            # user's approved result with fresh algo output.  Without
            # this every confirmed VO row silently reverts on ← BACK.
            _carryover = getattr(self, "_confirmed_carryover", None) or {}
            if not _carryover:
                return fresh
            return [_carryover.get(r.get("order"), r) for r in fresh]

        # Total expected results (one per pull + one per individual VO block)
        total = len(pulls) + len(self.vo_blocks)

        def dispatch(item):
            t0   = time.perf_counter()
            kind, obj = item
            if kind == "pull_token":
                tok, tpulls = obj
                res = process_token_pulls(tok, tpulls)
            else:
                pi, blocks = obj
                res = process_vo_part(pi, blocks)
            elapsed = round(time.perf_counter() - t0, 2)
            for r in res:
                r["_dispatch_s"] = elapsed
            return res

        def dispatch_gated(item):
            """Dispatch one reconcile item, obeying the live worker gate."""
            _gate_in()
            try:
                return dispatch(item)
            finally:
                _gate_out()
                if item[0] == "pull_token":
                    _line.done(_line_keys["token", item[1][0]])

        # ── Reconcile loop ─────────────────────────────────────────────────────
        # Pool is sized to hold all possible items; the gate controls concurrency.
        # Pull-token items are submitted IMMEDIATELY so interview pull reconciliation
        # runs concurrently with VO transcription (pipelining).  VO-part items are
        # submitted by the VO transcription threads as each part completes.
        _total_recon_items = len(_pulls_by_token) + len(_vo_by_part)
        ex = ThreadPoolExecutor(max_workers=max(1, _total_recon_items))
        futures = {}   # fut → item (all futures ever submitted)

        # Submit interview-pull items now — they don't depend on VO transcription
        for tok, tpulls in _pulls_by_token.items():
            if not self._cancel.is_set():
                item = ("pull_token", (tok, tpulls))
                fut  = ex.submit(dispatch_gated, item)
                futures[fut] = item

        # VO transcription: one thread per part, taking turns on the line —
        # completely independent from the reconcile gate so stalled reconcile
        # futures cannot block VO transcription from starting.  The semaphore
        # bounds only the ffmpeg-heavy A/V offset detection.
        _n_fast_ref = getattr(self, "_reconcile_n_fast", MAX_WORKERS)
        _n_vo_concurrent = max(1, min(len(self.vo_bins), (_n_fast_ref + 1) // 2))
        _vo_sem = threading.Semaphore(_n_vo_concurrent)
        _vo_done_event = threading.Event()

        def _vo_thread(pi, vb):
            try:
                part_takes = _transcribe_vo_part(pi, vb)
            except engines.TranscriptionCancelled:
                part_takes = []
            except Exception as e:
                self._log_line(
                    "VO Part {}: transcription error — {}".format(pi, e), ERR)
                part_takes = []
            finally:
                _line.done(_line_keys["vo", pi])
                # A pass stopped part way: what it streamed is not the file's.
                for _vp, _ap in engines.pair_takes(vb.get_paths()):
                    if _ap and self._refine_words(_ap) is not None:
                        self._draft_finish(_ap)
            if part_takes:
                vo_takes_by_part[pi] = part_takes
            # Submit VO reconcile immediately — takes are populated above
            if not self._cancel.is_set():
                blocks = _vo_by_part.get(pi, [])
                if blocks:
                    item = ("vo_part", (pi, blocks))
                    fut  = ex.submit(dispatch_gated, item)
                    futures[fut] = item
                    _new_recon_q.put(fut)

        _vo_threads = []
        for pi, vb in self.vo_bins.items():
            if not self._cancel.is_set():
                t = threading.Thread(target=_vo_thread, args=(pi, vb), daemon=True)
                t.start()
                _vo_threads.append(t)

        def _watch_vo():
            for t in _vo_threads:
                t.join()
            if _total_tx:
                _tx_total_s = time.perf_counter() - _t_tx_start
                self._set_tx_progress(_total_tx, _total_tx,
                                      "VO transcription complete")
                self._log_line(
                    "VO transcription total: {}  ({} fresh  ·  {} cached)".format(
                        self._fmt_duration(_tx_total_s), _tx_fresh, _tx_cached),
                    INFO)
                if _chunk_counts:
                    _all_n = [n for _, _, n in _chunk_counts]
                    self._log_line(
                        "  Chunks — min: {}  max: {}  avg: {:.1f}  total: {}".format(
                            min(_all_n), max(_all_n),
                            sum(_all_n) / len(_all_n), sum(_all_n)), INFO)
            _vo_done_event.set()
        threading.Thread(target=_watch_vo, daemon=True).start()

        pending       = set(futures.keys())
        _stall_t      = time.perf_counter()
        _stall_logged = set()
        _last_pull_n  = _pull_progress[0]   # baseline for sub-future progress

        try:
            while pending or not _vo_done_event.is_set() or not _new_recon_q.empty():
                # Pick up any VO reconcile futures submitted since last iteration
                while True:
                    try:
                        pending.add(_new_recon_q.get_nowait())
                    except queue.Empty:
                        break

                if self._cancel.is_set():
                    for f in pending:
                        f.cancel()
                    break

                if not pending:
                    # VO still transcribing; no reconcile items queued yet
                    time.sleep(0.3)
                    continue

                # Wait up to 2 s for at least one future to finish
                done_set, pending = _fut_wait(
                    pending, timeout=2.0, return_when=FIRST_COMPLETED)

                # Pick up VO reconcile futures submitted while we waited
                while True:
                    try:
                        pending.add(_new_recon_q.get_nowait())
                    except queue.Empty:
                        break

                # ── Still no completions? log stall milestones ───────────────
                if not done_set:
                    # Sub-future progress also counts as "alive": if any
                    # individual pull inside a still-pending token batch
                    # completed since the last loop, reset the stall clock
                    # so a long-running token doesn't trip the hard timeout
                    # while it's actually making progress one pull at a time.
                    if _pull_progress[0] != _last_pull_n:
                        _last_pull_n  = _pull_progress[0]
                        _stall_t      = time.perf_counter()
                        _stall_logged = set()
                        continue

                    stall_s = time.perf_counter() - _stall_t
                    n_left  = len(pending)

                    # Write to the log pane at 10 / 30 / 60+ s milestones
                    for threshold in (10, 30, 60):
                        if stall_s >= threshold and threshold not in _stall_logged:
                            _stall_logged.add(threshold)
                            self._log_line(
                                "  ⏳  {} item(s) still processing…  ({:.0f}s elapsed)".format(
                                    n_left, stall_s),
                                SUB)
                    # After 60 s log every additional 60 s (120, 180, 240…)
                    if stall_s >= 120:
                        milestone = (int(stall_s) // 60) * 60
                        if milestone not in _stall_logged:
                            _stall_logged.add(milestone)
                            self._log_line(
                                "  ⏳  {} item(s) still processing…  ({:.0f}s elapsed)".format(
                                    n_left, stall_s),
                                WARN)

                    # ── Hard stall timeout: force-abandon after MAX_ITEM_STALL_S ─
                    if stall_s >= MAX_ITEM_STALL_S:
                        msg = ("  ⚠  TIMEOUT: {} item(s) abandoned after {:.0f}s"
                               " — marked as error".format(n_left, stall_s))
                        self._log_line(msg, ERR)
                        if self._run_log_fh:
                            try:
                                self._run_log_fh.write(msg + "\n")
                                self._run_log_fh.flush()
                            except Exception:
                                pass
                        for f in list(pending):
                            item = futures[f]
                            kind, obj = item
                            if kind == "pull_token":
                                _tok, tpulls = obj
                                for pull in tpulls:
                                    r = engines._base_result(pull)
                                    r["status"]       = "error"
                                    r["matched_text"] = "timeout ({:.0f}s)".format(stall_s)
                                    results.append(r)
                                    done += 1
                            else:
                                pi, blocks = obj
                                for b in blocks:
                                    r = engines._vo_base_result(b)
                                    r.update(is_vo=True, part_index=pi,
                                             status="error",
                                             matched_text="timeout ({:.0f}s)".format(stall_s))
                                    results.append(r)
                                    done += 1
                        pending.clear()
                        break   # exit outer loop — proceed to summary

                    continue

                # ── Progress resumed — reset stall clock ────────────────────
                _stall_t      = time.perf_counter()
                _stall_logged = set()
                _last_pull_n  = _pull_progress[0]

                # ── Process completed futures ────────────────────────────────
                for fut in done_set:
                    if self._cancel.is_set():
                        break
                    item = futures[fut]
                    try:
                        res_list = fut.result()
                    except Exception as e:
                        kind, obj = item
                        if kind == "pull_token":
                            _tok, tpulls = obj
                            res_list = []
                            for pull in tpulls:
                                r = engines._base_result(pull)
                                r["status"] = "error"; r["matched_text"] = str(e)
                                res_list.append(r)
                        else:
                            pi, blocks = obj
                            res_list = [dict(engines._vo_base_result(b),
                                            status="error", matched_text=str(e))
                                        for b in blocks]

                    # (A monolog's cut is numbered its own way: _finish_reconcile.)
                    if not self._cancel.is_set() and not self._monolog:
                        self._draft_land(
                            res_list, more_to_come=bool(pending)
                            or not _vo_done_event.is_set())

                    for res in res_list:
                        results.append(res)
                        done += 1

                        st    = res["status"]
                        conf  = res.get("confidence", 0)
                        is_vo = res.get("is_vo", False)
                        # Coarse 3-tier severity for the reconcile log —
                        # intentionally NOT App.STATUS_COLOR, which uses SUB
                        # (grey) for informational states like no_quote /
                        # not_run / cancelled.  The log has no muted tier;
                        # a no_quote row still warrants an orange log entry
                        # because it tells the user "we processed this and
                        # found no quote text to match".
                        color = (SUCCESS if st in ("ok","direct")
                                 else WARN if st in ("low_confidence","no_quote")
                                 else ERR)
                        cuts     = res.get("n_internal_cuts",0) + res.get("n_gap_cuts",0)
                        cut_str  = "  {}-segs".format(len(res.get("segments") or [1])) if cuts else ""
                        tag      = "VO" if is_vo else res.get("token","")
                        cache_str = "  [cached]" if res.get("from_cache") else ""
                        disp_s   = res.get("_dispatch_s")
                        time_str = "  [{:.1f}s]".format(disp_s) if disp_s and disp_s > 1.0 else ""
                        self._log_line(
                            "#{:03d}  {}  {}  conf:{:.0%}{}{}{}".format(
                                res["order"], tag, st, conf, cut_str, cache_str, time_str),
                            color)

                        # ── Diagnostic lines ───────────────────────────────
                        if is_vo and st in ("ok", "low_confidence"):
                            self._log_line(
                                "     ↳ {:.1f}s – {:.1f}s".format(
                                    res.get("rec_in_s", 0), res.get("rec_out_s", 0)),
                                SUB)
                        if is_vo and st in ("no_match", "low_confidence"):
                            qt = res.get("quote_text", "")
                            self._log_line(
                                '     ↳ searched: "{}"'.format(
                                    qt[:90] + ("…" if len(qt) > 90 else "")),
                                SUB)

                        def _update(d=done):
                            self._prog_bar.set(d, total)
                            self._prog_lbl.config(
                                text="Matching pulls — {} / {}".format(d, total))
                        self._ui(_update)
        finally:
            ex.shutdown(wait=False)

        # ── Hand off to main thread ────────────────────────────────────────────
        # We do NOT call _log_line (which uses self.after) from the background
        # thread here.  By the time all ~438 futures have completed the Tk event
        # queue is saturated with pending after(0,...) callbacks; calling
        # after() again from this thread while the main thread drains that
        # backlog can deadlock on the Tcl interpreter lock.
        #
        # Instead: compute the summary purely in Python (no Tk), write it
        # directly to the log file (file I/O only), store the results and
        # summary lines as instance variables, then schedule ONE after(0,...)
        # call to finish the UI work on the main thread.

        self._elapsed_running = False

        if self._cancel.is_set():
            # Write "Cancelled" directly to file; main-thread UI update via after
            if self._run_log_fh:
                try:
                    self._run_log_fh.write("Cancelled.\n")
                    self._run_log_fh.flush()
                    self._run_log_fh.close()
                except Exception:
                    pass
                self._run_log_fh = None
            # Same flag-cleanup as the happy path — the user cancelled
            # mid-reconcile, but the spinner dots / resource poller /
            # busy flag must still be released.
            self._ui(self._stop_reconcile_runners)
            self._ui(self._reconcile_cancelled)
            return

        # ── Compute summary (pure Python, no Tk) ──────────────────────────────
        sorted_results = sorted(results, key=lambda r: r["order"])

        _rec_total_s = time.perf_counter() - _t_rec_start
        _run_total_s = time.perf_counter() - _t_run_start

        vo_results  = [r for r in sorted_results if r.get("is_vo")]
        int_results = [r for r in sorted_results if not r.get("is_vo")]

        def _counts(rlist):
            ok_  = sum(1 for r in rlist if r.get("status") in self.OK_STATUSES)
            lc   = sum(1 for r in rlist if r.get("status") == "low_confidence")
            nm   = sum(1 for r in rlist if r.get("status") == "no_match")
            err  = sum(1 for r in rlist if r.get("status") in
                       ("no_quote", "error", "no_file", "cancelled"))
            return ok_, lc, nm, err

        vo_ok, vo_lc, vo_nm, vo_err = _counts(vo_results)
        in_ok, in_lc, in_nm, in_err = _counts(int_results)
        ok    = vo_ok + in_ok
        flags = vo_lc + vo_nm + vo_err + in_lc + in_nm + in_err

        conf_vals = [r.get("confidence", 0) for r in sorted_results
                     if r.get("status") in ("ok", "direct", "low_confidence")]
        c90  = sum(1 for c in conf_vals if c >= 0.90)
        c70  = sum(1 for c in conf_vals if 0.70 <= c < 0.90)
        c50  = sum(1 for c in conf_vals if 0.50 <= c < 0.70)
        clow = sum(1 for c in conf_vals if c < 0.50)

        seg_counts = [len(r.get("segments") or []) for r in sorted_results
                      if r.get("status") in self.OK_STATUSES and r.get("segments")]
        seg_outliers = [r for r in sorted_results
                        if r.get("status") in self.OK_STATUSES
                        and len(r.get("segments") or []) > 5]

        from collections import defaultdict as _dd2
        _vo_part_fail = _dd2(int)
        _vo_part_tot  = _dd2(int)
        for r in vo_results:
            pi = r.get("part_index", "?")
            _vo_part_tot[pi]  += 1
            if r.get("status") not in self.OK_STATUSES:
                _vo_part_fail[pi] += 1

        def _take_dur(t):
            segs = (t or {}).get("segments") or []
            return sum(e - s for s, e in segs if e > s)

        multi_take_notes = []
        for r in vo_results:
            bi = r.get("best_take_index", 0)
            if bi and bi > 0:
                td = (r.get("takes_data") or [])
                best_dur  = _take_dur(td[bi]) if bi < len(td) else 0.0
                first_dur = _take_dur(td[0])  if td else 0.0
                multi_take_notes.append(
                    "  Part {} — Take {} selected  (matched {:.1f}s vs Take 1: {:.1f}s)".format(
                        r.get("part_index", "?"), bi + 1, best_dur, first_dur))

        # ── Build summary lines (strings only, no Tk) ─────────────────────────
        sum_lines = []  # list of (text, color) tuples
        def _sl(txt, col=None):
            sum_lines.append((txt, col))

        _sl("\n" + "─" * 60, SUB)
        _sl("RECONCILE PHASE     {}  ({} items)".format(
            self._fmt_duration(_rec_total_s), len(sorted_results)), INFO)
        _sl("TOTAL RUN TIME      {}".format(self._fmt_duration(_run_total_s)), INFO)

        _sl("\nMATCH RESULTS", SUB)
        _sl("  Interview   ok: {}  low-conf: {}  no-match: {}  error: {}  "
            "/ {}  ({:.0%})".format(
                in_ok, in_lc, in_nm, in_err,
                len(int_results),
                in_ok / len(int_results) if int_results else 0), INFO)
        _sl("  VO          ok: {}  low-conf: {}  no-match: {}  error: {}  "
            "/ {}  ({:.0%})".format(
                vo_ok, vo_lc, vo_nm, vo_err,
                len(vo_results),
                vo_ok / len(vo_results) if vo_results else 0), INFO)

        _sl("\nCONFIDENCE DISTRIBUTION  (matched items only)", SUB)
        _sl("  90–100%: {}   70–89%: {}   50–69%: {}   <50%: {}".format(
            c90, c70, c50, clow), INFO)

        if seg_counts:
            _sl("\nSEGMENT COUNTS  (matched items)", SUB)
            _sl("  min: {}  max: {}  avg: {:.1f}  total segs: {}".format(
                min(seg_counts), max(seg_counts),
                sum(seg_counts) / len(seg_counts), sum(seg_counts)), INFO)
            if seg_outliers:
                _sl("  High-seg outliers (>5 segs):", WARN)
                for r in seg_outliers:
                    _sl("    #{:03d}  {}  {} segs  conf:{:.0%}".format(
                        r["order"], r.get("token", "VO"),
                        len(r.get("segments") or []),
                        r.get("confidence", 0)), WARN)

        _failing_parts = {pi: (_vo_part_fail[pi], _vo_part_tot[pi])
                          for pi in _vo_part_tot
                          if _vo_part_fail[pi] > 0}
        if _failing_parts:
            _sl("\nVO PART FAILURE SUMMARY", SUB)
            for pi in sorted(_failing_parts):
                nf, nt = _failing_parts[pi]
                _sl("  Part {}  —  {}/{} failed  ({:.0%})".format(
                    pi, nf, nt, nf / nt if nt else 0),
                    ERR if nf / nt >= 0.5 else WARN)

        if multi_take_notes:
            _sl("\nMULTI-TAKE SELECTIONS", SUB)
            for note in multi_take_notes:
                _sl(note, INFO)

        _sl("─" * 60, SUB)
        _sl("\nDone.  {} matched  ·  {} need review".format(ok, flags),
            SUCCESS if flags == 0 else WARN)

        # ── Write summary directly to log file (no Tk) ────────────────────────
        if self._run_log_fh:
            try:
                for txt, _ in sum_lines:
                    self._run_log_fh.write(txt + "\n")
                self._run_log_fh.write(
                    "\n--- {} matched  ·  {} need review ---\n".format(ok, flags))
                self._run_log_fh.flush()
                self._run_log_fh.close()
            except Exception:
                pass
            self._run_log_fh = None

        # ── Store results; schedule ONE after() call to finish on main thread ──
        # Merge with any user-approved edits made in Step 4 while this
        # reconcile was running in the background (provisional-first flow).
        # Rows the user already marked _s4_accepted or _s4_ignored win —
        # their TCs and any manual segments are preserved verbatim.  Every
        # other row is replaced by the fresh reconciled result.
        # The merge into self.results happens on the main thread in
        # _finish_reconcile — it may have to patch live Step 4 cards, and
        # swapping the list here would orphan every row dict a card or an
        # open waveform editor is holding.
        self._final_results   = sorted_results
        self._vo_takes_by_part = vo_takes_by_part
        self._pending_summary = sum_lines   # consumed by _finish_reconcile

        self._ui(self._finish_reconcile)

    def _reconcile_cancelled(self):
        """A cancelled run has wound down: back to Step 2 -- if Step 3 is still
        what is showing.  A run can take a while to stop, and by then the user
        may be somewhere else, which this must not pull them away from."""
        log = getattr(self, "_log", None)
        try:
            if log is not None and log.winfo_exists():
                self._step2()
        except tk.TclError:
            pass

    def _reconcile_wait_then_start(self):
        """A reconcile asked for while the last one is still stopping.  Two
        must not overlap: the new run clears the cancel flag, which would set
        the old run's workers going again.  So wait here, on screen, then go."""
        self._cancel.set()
        self._clear()
        self._section("STEP 3 — RECONCILING")
        msg = tk.Label(self.body, text="Waiting for the last run to stop…",
                       font=FB, bg=BG, fg=SUB, anchor="w")
        msg.pack(fill="x", pady=(0, 10))
        nav = tk.Frame(self.body, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8, 0))
        self._btn(nav, "← BACK", self._step2).pack(side="left")

        def _check():
            try:
                if not msg.winfo_exists():
                    return                # the user went back meanwhile
            except tk.TclError:
                return
            if getattr(self, "_reconcile_busy", False):
                self.after(250, _check)
            else:
                self._start_reconcile()
        self.after(250, _check)

    def _stop_reconcile_runners(self):
        """Clear the four flags that gate the spinner / resource poller /
        Settings-model-picker / provisional-first strip.  _finish_reconcile
        clears them on the happy path, but the cancel branch and the
        model-load-failure branch of _run_reconcile used to exit without
        clearing — leaving the dots animating forever and the model picker
        silently blocked behind a warning dialog until the app restarted."""
        self._dot_running         = False
        self._res_monitor_running = False
        self._reconcile_busy      = False
        self._bg_reconcile_active = False
        # Tear down the resource-sampling worker (created in _step3).
        # wait=False so a stalled nvidia-smi can't block the UI thread.
        _res_ex = getattr(self, "_res_monitor_ex", None)
        if _res_ex is not None:
            try: _res_ex.shutdown(wait=False)
            except Exception: pass
            self._res_monitor_ex = None

    def _finish_reconcile(self):
        """Called on the main thread after _run_reconcile completes.
        Appends the pre-computed summary lines to the log widget then
        transitions to Step 4.  All Tk operations happen here, safely."""
        # Read before _stop_reconcile_runners clears it.
        _was_bg = getattr(self, "_bg_reconcile_active", False)
        self._stop_reconcile_runners()
        for txt, color in getattr(self, "_pending_summary", []):
            self._log_line(txt, color)
        self._pending_summary = []
        self._confirmed_carryover = {}   # consumed; clear for next run
        self._bg_reconcile_active = False
        _final = getattr(self, "_final_results", None) or []
        self._final_results = None
        _live = _was_bg and self._s4_is_live()
        if self._monolog:
            # The real cut for the paragraphs that stood in for it, by the
            # second pass's rule: at once, around any pull that was worked on.
            if _live:
                self._refine_monolog_ready(_final, getattr(self, "_vo_takes_by_part", {}))
                self._bg_finish_live()
            else:
                self.results = _final
        elif _live:
            # Same in-place merge the per-token batches used; rows already
            # merged are skipped, so this only catches stragglers.
            self._bg_apply_batch(_final, final=True)
        elif _was_bg:
            self._s4_editing_row = None   # not on Step 4 — no editor open
            self._bg_apply_batch(_final)
        else:
            self.results = _final
        # Mix files (_temp_mix_files) are intentionally kept alive here so the
        # waveform editor can use them during Step 4.  They are cleaned up at the
        # start of the next reconcile run, or when the window closes.
        # Snapshot the conform output BEFORE any user edits so _s4_save
        # can diff against it later — that diff is the telemetry that
        # reveals where the algorithm and the editor systematically
        # disagree.
        try:
            self._write_conform_baseline()
        except Exception:
            pass
        if _live:
            self._ep_amend_stage()
        # Still on Step 3: normal transition.  Already on Step 4 via
        # → REVIEW NOW: rows were updated in place — no rebuild, so scroll
        # position, an open editor and undo history all survive.
        if not _live:
            self.after(800, self._step4)
        self._refine_resume()

    def _cancel_reconcile(self):
        if not messagebox.askyesno(
                "Cancel reconciliation?",
                "Stop the current reconcile run?\n\n"
                "Work completed so far is already cached and will be skipped on the next run.",
                default="no"):
            return
        self._cancel.set()
        self._dot_running = False
        self._log_line("Cancel requested — stopping after current items finish…", WARN)
        # Mark any in-flight transcription tasks as cancelled so the
        # top panel doesn't keep them pinned as "transcribing…" while
        # the worker winds down.
        try:
            for tid, state in list(self._xc_tasks.items()):
                if state.get("phase") in ("done", "cached", "error"):
                    continue
                self._xc_task_update(
                    tid, phase="error",
                    detail="cancelled")
        except Exception:
            pass
        # Disable the cancel button immediately so the user knows the click landed
        for w in self.body.winfo_children():
            if isinstance(w, tk.Frame):
                for child in w.winfo_children():
                    if isinstance(child, tk.Button) and "CANCEL" in (child.cget("text") or ""):
                        try:
                            child.config(state="disabled",
                                         text="Cancelling…",
                                         bg=SURF2)
                        except Exception:
                            pass

    def _step4(self):
        # Capture Step 3 log before clearing so it can be viewed from Step 4
        if getattr(self, "_log", None) and self._log.winfo_exists():
            try:
                self._reconcile_log_text = self._log.get("1.0", "end-1c")
            except Exception:
                self._reconcile_log_text = getattr(self, "_reconcile_log_text", "")
        else:
            self._reconcile_log_text = getattr(self, "_reconcile_log_text", "")

        # Step 4 always opens with a clean slate — reconcile is fast (cached)
        # so there is no benefit to carrying over confirmed/ignored state.
        self._restore_s4       = False
        self._pending_s4_state = None

        # Reset undo/redo stacks for this Step 4 session
        self._s4_undo_stack = []
        self._s4_redo_stack = []

        _mk = getattr(self, "_marker_carryover", None)
        if _mk:
            for r in self.results:
                if r.get("order") in _mk and not r.get("markers"):
                    r["markers"] = _mk[r["order"]]
        self._marker_carryover = None

        self._clear(keep_assembly=True)
        self._section("STEP 4 — REVIEW")
        # A session closed part way through its second pass picks it up here.
        self.after(1000, self._refine_resume)

        # ── Background-reconcile progress strip ─────────────────────────
        # When the user jumped into Step 4 via → REVIEW NOW while
        # transcribe is still running (provisional-first flow), show
        # a small always-visible strip up top counting provisional
        # rows still awaiting a real Whisper match.  Auto-hides when
        # _finish_reconcile fires and clears _bg_reconcile_active.
        if getattr(self, "_bg_reconcile_active", False):
            _bg_strip = tk.Frame(self.body, bg=SURF,
                                 highlightbackground=INFO,
                                 highlightthickness=1)
            _bg_strip.pack(fill="x", pady=(0, 8))
            _spin_lbl = tk.Label(_bg_strip, text="…", font=FL, bg=SURF, fg=INFO,
                                 padx=10, pady=6)
            _spin_lbl.pack(side="left")
            _msg_lbl = tk.Label(_bg_strip,
                                text="Transcribing in background — provisional "
                                     "rows will upgrade as tokens finish.",
                                font=FB, bg=SURF, fg=TEXT, anchor="w")
            _msg_lbl.pack(side="left", padx=(0, 8), fill="x", expand=True)
            _prov_n = sum(1 for r in self.results
                          if r.get("status") == "provisional")
            _count_lbl = tk.Label(
                _bg_strip,
                text="{} provisional".format(_prov_n),
                font=FB, bg=SURF, fg=SUB, padx=10)
            _count_lbl.pack(side="right")
            self._bg_strip_frame = _bg_strip
            self._bg_strip_count_lbl = _count_lbl
            self._bg_strip_msg_lbl   = _msg_lbl
            self._bg_strip_refresh()
            # Simple dot-cycle spinner tied to the strip's lifetime.
            def _tick_spin(step=0, lbl=_spin_lbl, frm=_bg_strip):
                try:
                    if not frm.winfo_exists():
                        return
                    if not getattr(self, "_bg_reconcile_active", False):
                        lbl.config(text="\u2713", fg=SUCCESS)
                        return
                    lbl.config(text=("·  ", "·· ", "···", " ··",
                                     "  ·", "   ")[step % 6])
                except tk.TclError:
                    return
                self.after(300, _tick_spin, step + 1)
            self.after(300, _tick_spin)

        tk.Label(self.body,
                 text="Reconcile log.  "
                      "[~] low confidence    [?] unmatched fallback    "
                      "These are flagged by name in the exported XML.",
                 font=FB, bg=BG, fg=SUB, wraplength=860).pack(anchor="w", pady=(0,6))

        OK_STATUSES     = self.OK_STATUSES
        REVIEW_STATUSES = self.REVIEW_STATUSES
        ok     = sum(1 for r in self.results if r["status"] in OK_STATUSES)
        review = sum(1 for r in self.results if r["status"] in REVIEW_STATUSES)
        # NEVER_RAN semantic: row didn't get to run at all.  Distinct
        # from BUILD_UNUSABLE (also excludes rows with no transcript /
        # failed extract) and from _TERMINAL_SKIP_STATUSES in engines.py
        # (also excludes rows with unverified script timecodes).
        skips  = sum(1 for r in self.results if r["status"] in ("no_file", "cancelled"))

        # Live counters — each category decrements as items are confirmed
        _ok_count        = [ok]
        _review_count    = [review]
        _confirmed_count = [0]
        _ignored_count   = [0]
        _ok_var          = tk.StringVar(value=str(ok))
        _review_var      = tk.StringVar(value=str(review))
        _confirmed_var   = tk.StringVar(value="0")
        _ignored_var     = tk.StringVar(value="0")
        _unconfirmed_count = [0]   # mutable; set accurately after card-restore loop
        # True only while the per-card build/restore loop is running.
        #
        # Every restored row that was previously accepted or ignored calls
        # _increment_confirmed / _increment_ignored, which call
        # _sync_unconfirmed_btn.  With the UNCONFIRMED tab active that ran a
        # FULL _apply_filter per row — unpack every card and divider,
        # re-sort, re-pack, then sf.update_idletasks().  That is the
        # "graphics populating in a piecemeal way" on session load: one
        # synchronous repaint per restored row, over a list that is still
        # growing.
        #
        # Every one of those calls is pure waste: the loop tail recomputes
        # the count from live _rv state and rewrites the label, then does
        # one terminal _apply_filter.
        #
        # Worse, _apply_filter REBINDS sf's <Configure> handler, which the
        # build deliberately unbound to freeze scrollregion recalculation
        # for the whole loop.  So the first in-loop call also silently
        # cancelled that optimisation for every remaining card.pack().
        #
        # Lives on self, not in a closure, because _s4_apply_state (a
        # method — undo, redo, and the selective-re-reconcile restore)
        # drives the same per-row tally callbacks and needs to suppress
        # them the same way.  A closure would have been unreachable from
        # there, which is exactly the trap that produced the duplicated
        # STATUS maps.
        self._s4_building = False

        def _sync_unconfirmed_btn():
            # Suppressed during bulk updates; the caller re-syncs both the
            # label and the filter once when it finishes.
            if getattr(self, "_s4_building", False):
                return
            try:
                _fbtns["unconfirmed"].config(
                    text="UNCONFIRMED  {}".format(_unconfirmed_count[0]))
                # CONFIRMED tab used to be painted once at build time and
                # never again, so it sat frozen while the stat cell counted.
                _fbtns["confirmed"].config(
                    text="CONFIRMED  {}".format(_confirmed_count[0]))
                if _fstate["mode"] in ("unconfirmed", "confirmed"):
                    _apply_filter()
            except Exception:
                pass

        def _increment_confirmed(status=""):
            """Move an item from its source bucket into confirmed."""
            _confirmed_count[0] += 1
            _confirmed_var.set(str(_confirmed_count[0]))
            _confirmed_num_lbl.config(fg=SUCCESS)
            if status in OK_STATUSES:
                _ok_count[0] = max(0, _ok_count[0] - 1)
                _ok_var.set(str(_ok_count[0]))
                _ok_num_lbl.config(fg=SUCCESS if _ok_count[0] > 0 else SUB)
            elif status in REVIEW_STATUSES:
                _review_count[0] = max(0, _review_count[0] - 1)
                _review_var.set(str(_review_count[0]))
                _review_num_lbl.config(fg=WARN if _review_count[0] > 0 else SUB)
            _unconfirmed_count[0] = max(0, _unconfirmed_count[0] - 1)
            _sync_unconfirmed_btn()

        def _decrement_confirmed(status=""):
            """Return an item from confirmed back to its source bucket (un-accept)."""
            _confirmed_count[0] = max(0, _confirmed_count[0] - 1)
            _confirmed_var.set(str(_confirmed_count[0]))
            _confirmed_num_lbl.config(fg=SUCCESS if _confirmed_count[0] > 0 else SUB)
            if status in OK_STATUSES:
                _ok_count[0] += 1
                _ok_var.set(str(_ok_count[0]))
                _ok_num_lbl.config(fg=SUCCESS)
            elif status in REVIEW_STATUSES:
                _review_count[0] += 1
                _review_var.set(str(_review_count[0]))
                _review_num_lbl.config(fg=WARN)
            _unconfirmed_count[0] += 1
            _sync_unconfirmed_btn()

        def _increment_ignored():
            _ignored_count[0] += 1
            _ignored_var.set(str(_ignored_count[0]))
            try: _ign_num_lbl.config(fg=ERR)
            except Exception: pass
            _unconfirmed_count[0] = max(0, _unconfirmed_count[0] - 1)
            _sync_unconfirmed_btn()

        def _decrement_ignored():
            _ignored_count[0] = max(0, _ignored_count[0] - 1)
            _ignored_var.set(str(_ignored_count[0]))
            try: _ign_num_lbl.config(fg=ERR if _ignored_count[0] > 0 else SUB)
            except Exception: pass
            _unconfirmed_count[0] += 1
            _sync_unconfirmed_btn()

        srow = tk.Frame(self.body, bg=SURF,
                        highlightbackground=BORDER, highlightthickness=1)
        srow.pack(fill="x", pady=(0,8))

        # ── Stat cell: matched ─────────────────────────────────────────────
        _ok_cell = tk.Frame(srow, bg=SURF)
        _ok_cell.pack(side="left", padx=20, pady=6)
        _ok_num_lbl = tk.Label(_ok_cell, textvariable=_ok_var,
                               font=("Courier New",18,"bold"), bg=SURF,
                               fg=SUCCESS if ok > 0 else SUB)
        _ok_num_lbl.pack()
        tk.Label(_ok_cell, text="matched", font=FB, bg=SURF, fg=SUB).pack()

        # ── Stat cell: need review ─────────────────────────────────────────
        _review_cell = tk.Frame(srow, bg=SURF)
        _review_cell.pack(side="left", padx=20, pady=6)
        _review_num_lbl = tk.Label(_review_cell, textvariable=_review_var,
                                   font=("Courier New",18,"bold"), bg=SURF,
                                   fg=WARN if review > 0 else SUB)
        _review_num_lbl.pack()
        tk.Label(_review_cell, text="need review", font=FB, bg=SURF, fg=SUB).pack()

        # ── Stat cell: no file (static) ────────────────────────────────────
        _nf_cell = tk.Frame(srow, bg=SURF)
        _nf_cell.pack(side="left", padx=20, pady=6)
        _skips_var = tk.StringVar(value=str(skips))
        _nf_num_lbl = tk.Label(_nf_cell, textvariable=_skips_var,
                               font=("Courier New",18,"bold"), bg=SURF,
                               fg=ERR if skips else SUB)
        _nf_num_lbl.pack()
        tk.Label(_nf_cell, text="no file", font=FB, bg=SURF, fg=SUB).pack()

        # ── Stat cell: confirmed (live) ────────────────────────────────────
        _conf_cell = tk.Frame(srow, bg=SURF)
        _conf_cell.pack(side="left", padx=20, pady=6)
        _confirmed_num_lbl = tk.Label(_conf_cell, textvariable=_confirmed_var,
                                      font=("Courier New",18,"bold"), bg=SURF, fg=SUB)
        _confirmed_num_lbl.pack()
        tk.Label(_conf_cell, text="confirmed", font=FB, bg=SURF, fg=SUB).pack()

        # ── Stat cell: ignored (live) ──────────────────────────────────────
        _ign_cell = tk.Frame(srow, bg=SURF)
        _ign_cell.pack(side="left", padx=20, pady=6)
        _ign_num_lbl = tk.Label(_ign_cell, textvariable=_ignored_var,
                                font=("Courier New",18,"bold"), bg=SURF, fg=SUB)
        _ign_num_lbl.pack()
        tk.Label(_ign_cell, text="ignored", font=FB, bg=SURF, fg=SUB).pack()

        # ── Filter tabs ───────────────────────────────────────────────────────
        # sort_dir: {sort_key: 1 (ascending) or -1 (descending)}.  Clicking
        # the active sort flips its direction; clicking a different sort
        # switches to it in its remembered direction.
        # Persist filter/sort state on self so a mid-review rebuild
        # (e.g. reassign apply, reconcile-merge, status change) doesn't
        # bounce the user back to the default ALL / Script view.
        if not hasattr(self, "_s4_fstate") or not isinstance(
                getattr(self, "_s4_fstate", None), dict):
            self._s4_fstate = {"mode": "all", "sort": "script",
                               "sort_dir": {"script": 1, "alphabetical": 1,
                                            "confidence": 1, "subclips": -1}}
        _fstate = self._s4_fstate
        _fbtns  = {}
        _sbtns  = {}
        _sort_labels = {"script":       "Script",
                        "alphabetical": "Alphabetical",
                        "confidence":   "Confidence",
                        "subclips":     "Sub-clips"}

        _part_dividers = {}   # part_index → divider Frame (filled during card loop)
        _part_lbls     = {}   # part_index → (Label, part name)
        # Collapse state lives on self, not in this scope, so it survives
        # the Step 4 rebuilds triggered by reassign-apply and status
        # changes — collapsing a finished part and having it spring back
        # open on the next edit would make the feature pointless.
        if not hasattr(self, "_s4_collapsed"):
            self._s4_collapsed = set()

        def _sync_part_lbl(pi, n_cards, collapsible=True):
            """Repaint one part header: chevron, name, and what is folded."""
            ent = _part_lbls.get(pi)
            if not ent:
                return
            lbl, name = ent
            collapsed = collapsible and pi in self._s4_collapsed
            if not collapsible:
                mark, tail = "\u25c6", ""
            elif collapsed:
                mark = "\u25b8"
                tail = "   ({} hidden)".format(n_cards) if n_cards else "   (empty)"
            else:
                mark = "\u25be"
                tail = "   ({})".format(n_cards) if n_cards else "   (empty)"
            try:
                lbl.config(text="  {}  {}{}".format(mark, name.upper(), tail))
            except Exception:
                pass

        def _toggle_part(pi):
            """Fold / unfold one part.  Routed through _apply_filter rather
            than packing by hand so collapse, filter and sort all share the
            one repack path and cannot disagree about ordering."""
            if pi in self._s4_collapsed:
                self._s4_collapsed.discard(pi)
                # FOCUS: opening a part folds the rest.  Scroll cost tracks
                # how many rows are laid out and nothing else -- measured on a
                # 240-row list, folding 8 of 10 parts took a scroll step from
                # 51ms to 11ms.  Keeping one part open is the only lever that
                # reaches the floor, so this makes it the default gesture
                # rather than something you have to keep doing by hand.
                if self._s4_focus_mode.get():
                    for _p in _part_dividers:
                        if _p != pi:
                            self._s4_collapsed.add(_p)
            else:
                self._s4_collapsed.add(pi)
            _apply_filter()

        def _set_all_parts(collapsed):
            if collapsed:
                self._s4_collapsed = set(_part_dividers.keys())
            else:
                self._s4_collapsed = set()
            _apply_filter()

        def _apply_filter(mode=None, sort=None):
            if mode is not None:
                _fstate["mode"] = mode
            if sort is not None:
                # Same sort clicked again → invert direction.  New sort →
                # switch, keeping that sort's remembered direction.
                if sort == _fstate["sort"]:
                    _fstate["sort_dir"][sort] *= -1
                _fstate["sort"] = sort
            cur_mode = _fstate["mode"]
            cur_sort = _fstate["sort"]
            cur_dir  = _fstate["sort_dir"].get(cur_sort, 1)

            for m, b in _fbtns.items():
                active = (m == cur_mode)
                b.config(bg=ACCENT if active else SURF2,
                         fg=BG    if active else TEXT)
            for s, b in _sbtns.items():
                active = (s == cur_sort)
                arrow  = ("  ↑" if cur_dir > 0 else "  ↓") if active else ""
                b.config(text=_sort_labels[s] + arrow,
                         bg=ACCENT if active else SURF2,
                         fg=BG    if active else TEXT)

            # Freeze scrollregion recalculation during repack
            _s4cv = getattr(self, "_s4_scroll_canvas", None)
            if _s4cv:
                sf.unbind("<Configure>")

            # Unpack everything
            for e in self._rv:
                e["card"].pack_forget()
            for div in _part_dividers.values():
                div.pack_forget()

            # Determine visible entries
            visible = []
            for e in self._rv:
                show = (cur_mode == "all" or
                        (cur_mode == "confirmed"   and e["accepted_flag"][0]) or
                        (cur_mode == "unconfirmed" and
                         not e["accepted_flag"][0] and not e["skip_var"].get()))
                if show:
                    visible.append(e)

            # Apply sort.  cur_dir = 1 (asc) or -1 (desc); each branch
            # inverts its own key so ascending is the "natural" direction
            # for that sort (script = top-of-script first, alphabetical =
            # A first, confidence = low first, sub-clips = few first).
            reverse = (cur_dir < 0)
            if cur_sort == "script":
                visible.sort(key=lambda e: e["res"].get("order", 0),
                             reverse=reverse)
            elif cur_sort == "alphabetical":
                def _alpha_key(e):
                    # Sort by token/label so all pulls for a token
                    # group together; secondary key is script order
                    # so within-token rows stay in the order they
                    # appear in the script.
                    return ((e["res"].get("token") or "").strip().lower(),
                            e["res"].get("order", 0))
                visible.sort(key=_alpha_key, reverse=reverse)
            elif cur_sort == "confidence":
                def _conf_key(e):
                    c = e["res"].get("confidence", 0) or 0
                    # Items with no confidence (adjusted/manual) sink to the bottom
                    return (1, 0) if c == 0 else (0, c)
                visible.sort(key=_conf_key, reverse=reverse)
            elif cur_sort == "subclips":
                visible.sort(
                    key=lambda e: len(e["res"].get("segments") or []),
                    reverse=reverse)

            # Repack — only show part dividers in ascending script order
            use_dividers = (cur_sort == "script" and cur_dir > 0)
            # Collapsing is only meaningful while the part dividers are on
            # screen; every other sort interleaves parts, so there is nothing
            # coherent to fold.  The collapse set is remembered either way and
            # takes effect again on returning to Script order.
            _per_part = {}
            for e in visible:
                _per_part[e["res"].get("part_index", 0)] = \
                    _per_part.get(e["res"].get("part_index", 0), 0) + 1
            cur_pi = object()  # sentinel
            for e in visible:
                if use_dividers:
                    pi = e["res"].get("part_index", 0)
                    if pi != cur_pi and pi in _part_dividers:
                        _part_dividers[pi].pack(fill="x", pady=(10, 2), padx=2)
                        cur_pi = pi
                    if pi in self._s4_collapsed:
                        continue          # header shown, cards folded away
                e["card"].pack(fill="x", pady=(0, 4), padx=2)
            for pi in _part_lbls:
                _sync_part_lbl(pi, _per_part.get(pi, 0), use_dividers)

            # Unfreeze scrollregion — one layout pass covers all repacked cards
            if _s4cv:
                # Rebind the SAME guarded handler _scroll_frame installed,
                # not a fresh lambda — a fresh one drops the
                # only-when-changed guard for the rest of the session.
                _sr = getattr(sf, "_pb_sync_scrollregion", None)
                if _sr is not None:
                    sf.bind("<Configure>", _sr)
                sf.update_idletasks()
                _s4cv.configure(scrollregion=_s4cv.bbox("all"))

        frow = tk.Frame(self.body, bg=BG)
        frow.pack(fill="x", pady=(0, 4))
        _unc_initial = sum(
            1 for r in self.results
            if not r.get("_s4_accepted") and not r.get("_s4_ignored")
        )
        _conf_initial = sum(1 for r in self.results if r.get("_s4_accepted"))
        for _fm, _fl, _fc in [
            ("all",         "ALL",         len(self.results)),
            ("confirmed",   "CONFIRMED",   _conf_initial),
            ("unconfirmed", "UNCONFIRMED", _unc_initial),
        ]:
            b = tk.Label(frow, text="{}  {}".format(_fl, _fc), font=FB,
                         bg=SURF2, fg=TEXT, cursor="hand2",
                         padx=14, pady=6, bd=0,
                         highlightbackground=BORDER, highlightthickness=1)
            b.pack(side="left", padx=(0, 4))
            b.bind("<Button-1>", lambda e, m=_fm: _apply_filter(mode=m))
            _fbtns[_fm] = b

        # ── Sort controls ──────────────────────────────────────────────────────
        srow = tk.Frame(self.body, bg=BG)
        srow.pack(fill="x", pady=(0, 8))
        tk.Label(srow, text="SORT:", font=FB, bg=BG, fg=SUB).pack(side="left")
        for _sk in ("script", "alphabetical", "confidence", "subclips"):
            b = tk.Label(srow, text=_sort_labels[_sk], font=FB,
                         bg=SURF2, fg=TEXT, cursor="hand2",
                         padx=10, pady=4, bd=0,
                         highlightbackground=BORDER, highlightthickness=1)
            b.pack(side="left", padx=(4, 0))
            b.bind("<Button-1>", lambda e, s=_sk: _apply_filter(sort=s))
            _sbtns[_sk] = b

        # ── FOCUS toggle ──────────────────────────────────────────────────
        # Remembered across Step 4 visits: it is a way of working, not a
        # per-screen setting.
        if not hasattr(self, "_s4_focus_mode"):
            self._s4_focus_mode = tk.BooleanVar(
                value=bool(self._prefs.get("s4_focus_mode", False)))

        _focus_lbl = tk.Label(srow, text="", font=FB, bg=SURF2, fg=SUB,
                              cursor="hand2", padx=10, pady=4, bd=0,
                              highlightbackground=BORDER, highlightthickness=1)
        _focus_lbl.pack(side="right", padx=(4, 0))

        def _sync_focus_lbl():
            on = self._s4_focus_mode.get()
            _focus_lbl.config(
                text=("\u2611  FOCUS" if on else "\u2610  FOCUS"),
                bg=ACCENT if on else SURF2, fg=BG if on else SUB)

        def _toggle_focus(_e=None):
            on = not self._s4_focus_mode.get()
            self._s4_focus_mode.set(on)
            self._prefs["s4_focus_mode"] = on
            try:
                self._save_prefs()
            except Exception:
                pass
            _sync_focus_lbl()
            if on:
                # Fold everything except the first part still showing, so
                # turning it on takes effect immediately rather than on the
                # next part you happen to open.
                _open = [pi for pi in sorted(_part_dividers)
                         if pi not in self._s4_collapsed]
                keep = _open[0] if _open else None
                self._s4_collapsed = set(
                    pi for pi in _part_dividers if pi != keep)
                _apply_filter()

        _focus_lbl.bind("<Button-1>", _toggle_focus)
        self._tooltip(
            _focus_lbl,
            "Keep one part open at a time.\n"
            "Scroll cost tracks how many rows are laid out — on a long\n"
            "episode this is the difference between ~50 ms and ~11 ms\n"
            "per scroll step.")
        _sync_focus_lbl()

        # Fold controls — only bite in Script order, where the dividers show.
        for _lbl, _fn in (("EXPAND ALL",   lambda: _set_all_parts(False)),
                          ("COLLAPSE ALL", lambda: _set_all_parts(True))):
            _cb = tk.Label(srow, text=_lbl, font=FB, bg=SURF2, fg=SUB,
                           cursor="hand2", padx=10, pady=4, bd=0,
                           highlightbackground=BORDER, highlightthickness=1)
            _cb.pack(side="right", padx=(4, 0))
            _cb.bind("<Enter>", lambda e, w=_cb: w.config(bg=ACCENT, fg=BG))
            _cb.bind("<Leave>", lambda e, w=_cb: w.config(bg=SURF2, fg=SUB))
            _cb.bind("<Button-1>", lambda e, f=_fn: f())

        sf = self._scroll_frame(self.body, height=380)
        self._s4_scroll_canvas = self._last_scroll_canvas
        # Freeze scrollregion updates during card building — rebind after loop
        sf.unbind("<Configure>")
        self._rv   = []
        self._skip = []
        # Latch the in-loop UNCONFIRMED re-filter off for the whole build
        # (see _sync_unconfirmed_btn).  Cleared right after the loop.
        #
        # No try/finally: if the loop raises, _step4 has already aborted
        # with a half-built screen, and the next _step4() resets the latch
        # on the line above its own loop.  Not worth re-indenting 500 lines
        # of loop body to guard a state that self-heals.
        self._s4_building = True

        # Alias the class-level maps so the existing per-card build code
        # that references bare STATUS_COLOR / STATUS_LABEL keeps working
        # verbatim.  Single source of truth lives at App.STATUS_COLOR /
        # App.STATUS_LABEL now, so surgical patchers (like
        # _s4_patch_card_status) can't drift out of sync.
        STATUS_COLOR = self.STATUS_COLOR
        STATUS_LABEL = self.STATUS_LABEL

        # Accordion: only one card body open at a time.
        _open_card   = [None]
        _cur_part_idx = object()   # sentinel — won't match any real part_index

        # Visual stripe colors by card state
        _STRIPE_DEF = BORDER
        _STRIPE_ACC = SUCCESS
        _STRIPE_IGN = ERR
        _CARD_BORDER = 2      # constant across all card states — see the card
                              # shell below for why this must not vary

        nav = tk.Frame(self.body, bg=BG); nav.pack(side="bottom", fill="x", pady=(8,0))
        self._btn(nav, "← BACK", self._s4_redo_to_step2).pack(side="left")
        self._btn(nav, "VIEW RECONCILE LOG", self._show_reconcile_log,
                  small=True).pack(side="left", padx=(12,0))
        self._btn(nav, "ASSEMBLY", self._open_assembly,
                  small=True).pack(side="left", padx=(4,0))
        if DEV_DIAGNOSTIC:
            self._btn(nav, "DIAGNOSTIC", self._show_diagnostic,
                      small=True).pack(side="left", padx=(4,0))

        # Undo / Redo buttons
        _undo_btn = self._btn(nav, "↩ UNDO", self._s4_undo, small=True)
        _undo_btn.pack(side="left", padx=(4,0))
        _redo_btn = self._btn(nav, "↪ REDO", self._s4_redo, small=True)
        _redo_btn.pack(side="left", padx=(2,0))

        # Standard Prev/Next/Reconcile trio on the right, matching
        # Step 2's layout.  EXPORT is the "next" step from review.
        # RECONCILE stays available so you can re-run the pipeline
        # without leaving Step 4 — carryover preserves confirmed rows,
        # so a re-run only touches the ones you haven't approved yet.
        self._btn(nav, "NEXT  →  EXPORT", self._step5,
                  color=ACCENT).pack(side="right")
        self._btn(nav, "RECONCILE", self._start_reconcile
                  ).pack(side="right", padx=(0, 8))

        # Keyboard shortcuts for undo/redo
        self.bind_all(keys.seq("<Control-z>"),       self._s4_undo)
        self.bind_all(keys.seq("<Control-Z>"),       self._s4_undo)
        self.bind_all(keys.seq("<Control-Shift-z>"), self._s4_redo)
        self.bind_all(keys.seq("<Control-Shift-Z>"), self._s4_redo)

        # X — toggle IGNORE on the most-recently-clicked card
        self.bind_all("<x>", self._s4_x_toggle_ignore)
        self.bind_all("<X>", self._s4_x_toggle_ignore)

        # ── Card-build + finalize deferred to the next event loop
        # tick so the chrome (header, filter tabs, scroll frame,
        # nav bar packed above) paints first.  On a saved-session
        # auto-jump into Step 4 this is what makes the shell appear
        # immediately instead of after ~5 s of card construction.
        def _s4_defer_body():
            # _cur_part_idx is defined in _step4's outer scope and
            # REASSIGNED per-iteration below (part-divider tracking).
            # Without nonlocal, the loop's `if pi != _cur_part_idx`
            # would try to read a not-yet-bound local of the same
            # name and UnboundLocalError.
            nonlocal _cur_part_idx
            for res in self.results:
                st  = res.get("status", "")
                sc  = STATUS_COLOR.get(st, SUB)
                sl  = STATUS_LABEL.get(st, st)
                pi  = res.get("part_index", 0)

                # ── Part divider (a plain script has no parts) ─────────────────────
                if pi != _cur_part_idx and not self._monolog:
                    _cur_part_idx = pi
                    part_name = next((p["name"] for p in self.parts
                                      if p["index"] == pi), "Part {}".format(pi))
                    _div = tk.Frame(sf, bg=BG)
                    tk.Frame(_div, bg=BORDER, height=1).pack(fill="x")
                    _plbl = tk.Label(_div, text="", font=FL, bg=BG, fg=ACCENT,
                                     anchor="w", cursor="hand2")
                    _plbl.pack(anchor="w", fill="x", pady=(2, 0))
                    _plbl.bind("<Button-1>", lambda e, _p=pi: _toggle_part(_p))
                    _plbl.bind("<Enter>", lambda e, w=_plbl: w.config(fg=TEXT))
                    _plbl.bind("<Leave>", lambda e, w=_plbl: w.config(fg=ACCENT))
                    _part_dividers[pi] = _div
                    _part_lbls[pi]     = (_plbl, part_name)
                    _sync_part_lbl(pi, 0)

                # ── Card shell ─────────────────────────────────────────────────────
                # highlightthickness is FIXED at _CARD_BORDER for every
                # state.  It used to be 1 normally and 2 once accepted or
                # ignored, so confirming a card grew it by 2px and reflowed
                # every row below it — visible as the list jumping under the
                # cursor mid-review.  Only the border COLOUR changes now; the
                # cost is that an unconfirmed card carries the same 2px border
                # in BORDER grey, which is exactly the trade asked for.
                # Packed once they are all built, by _apply_filter.
                card = tk.Frame(sf, bg=SURF,
                                highlightbackground=BORDER,
                                highlightthickness=_CARD_BORDER)

                # Left color stripe — 4px, reflects accept/ignore/normal state
                _stripe = tk.Frame(card, bg=_STRIPE_DEF, width=4)
                _stripe.pack(side="left", fill="y")

                # Scroll cost is roughly proportional to the number of
                # widgets in the list, so the header is built from as few as
                # it can be: the _inner wrapper existed only to sit between
                # the stripe and the header, and hdr can do that itself.
                hdr = tk.Frame(card, bg=SURF, cursor="hand2")
                hdr.pack(side="left", fill="both", expand=True,
                         padx=(8, 10), pady=(6, 6))

                _accepted_flag = [False]

                # ── Header left ────────────────────────────────────────────────────
                # Order number + token in one label.  The number gives up
                # its muted grey for the token's accent — the one colour this
                # merge costs on the left of the row.
                id_lbl = tk.Label(hdr,
                                  text="#{:03d}   {}".format(res["order"],
                                                             res["token"]),
                                  font=FL, bg=SURF, fg=ACCENT, width=21,
                                  anchor="w", cursor="hand2")
                id_lbl.pack(side="left")
                # Status carries the confidence: they were always drawn in the
                # same colour, so nothing is lost by merging them, and the
                # fixed width keeps the detail column aligned down the list.
                _conf = res.get("confidence", 0)
                stat_lbl = tk.Label(
                    hdr,
                    text=sl + ("   {:.0%}".format(_conf) if _conf else ""),
                    font=FB, bg=SURF, fg=sc, width=22, anchor="w",
                    cursor="hand2")
                stat_lbl.pack(side="left", padx=(8, 0))

                # Right-click status → context menu to change/revert it.
                # Solves accidental "adjusted" via stray click in the
                # waveform editor: pick "matched" (or Restore original) and
                # the flag flips back.  Only user-facing statuses are
                # offered — internal/error states aren't picker-safe.
                #
                # A FACTORY, not free-standing defs: previously
                # _change_status / _restore_original were loop-scoped names
                # that got rebound every iteration.  The popup's menu
                # lambdas closed over the ENCLOSING scope's names — which,
                # by the time the user right-clicked, all pointed at the
                # LAST card's version.  So clicking a menu on card N would
                # mutate the last card in self.results.  Wrapping the
                # per-row helpers in a factory rebinds them as locals to
                # each _make_status_popup call, so each stat_lbl gets its
                # own truly captured closures.
                def _make_status_popup(r, sl_w):
                    # A "success"-family status means the row belongs in
                    # the CONFIRMED bucket if _s4_accepted is True.  Any
                    # right-click change AWAY from that family (to a
                    # review-y status like low_confidence / no_match /
                    # provisional / not_run) implies the user is walking
                    # the row BACK to unconfirmed, so drop the accepted
                    # flag to keep the state consistent.  Otherwise the
                    # row keeps showing in the CONFIRMED tab despite the
                    # label saying otherwise.
                    _SUCCESS_STATUSES = self.SUCCESS_STATUSES
                    def _change(new_status):
                        self._s4_push_undo()
                        if "_original_status" not in r:
                            r["_original_status"] = r.get("status", "")
                        r["status"] = new_status
                        sl_w.config(
                            text=STATUS_LABEL.get(new_status, new_status),
                            fg=STATUS_COLOR.get(new_status, SUB))
                        # If moving off a success status, un-accept so the
                        # CONFIRMED counter drops this row and the card
                        # visual state (stripe + right-side ACCEPTED lbl)
                        # reverts to the default look.  A full rebuild
                        # picks up the new state cleanly.
                        if (new_status not in _SUCCESS_STATUSES
                                and r.get("_s4_accepted")):
                            r.pop("_s4_accepted", None)
                            try:
                                _cv = getattr(self, "_s4_scroll_canvas", None)
                                if _cv is not None:
                                    self._s4_pending_scroll_frac = float(_cv.yview()[0])
                            except Exception:
                                pass
                            self._s4_save()
                            self._step4()
                            return
                        self._s4_save()

                    def _restore():
                        orig = r.get("_original_status") or ""
                        if not orig or orig == r.get("status"):
                            return
                        self._s4_push_undo()
                        r["status"] = orig
                        r.pop("_original_status", None)
                        sl_w.config(text=STATUS_LABEL.get(orig, orig),
                                    fg=STATUS_COLOR.get(orig, SUB))
                        # Same un-accept rule for Restore — if the ORIGINAL
                        # status was a review-y one, don't leave the row
                        # confirmed with a mismatched label.
                        if (orig not in _SUCCESS_STATUSES
                                and r.get("_s4_accepted")):
                            r.pop("_s4_accepted", None)
                            try:
                                _cv = getattr(self, "_s4_scroll_canvas", None)
                                if _cv is not None:
                                    self._s4_pending_scroll_frac = float(_cv.yview()[0])
                            except Exception:
                                pass
                            self._s4_save()
                            self._step4()
                            return
                        self._s4_save()

                    def _popup(event):
                        m = tk.Menu(self, tearoff=0, bg=SURF, fg=TEXT,
                                    activebackground=ACCENT,
                                    activeforeground=BG, bd=0)
                        m.add_command(label="Export this pull as AAF…",
                                      command=lambda: self._export_single_pull(r))
                        m.add_separator()
                        _orig = r.get("_original_status") or ""
                        _cur  = r.get("status", "")
                        if _orig and _orig != _cur:
                            m.add_command(
                                label="Restore original ({})".format(
                                    STATUS_LABEL.get(_orig, _orig)
                                        .lstrip("✓✗⚠–… ").strip()),
                                command=_restore)
                            m.add_separator()
                        # Curated status options — user-facing labels only,
                        # skipping internal states (no_quote / error /
                        # no_file / cancelled) that shouldn't be user-settable.
                        for _key in ("ok", "manual", "low_confidence",
                                     "no_match", "provisional", "not_run"):
                            m.add_command(
                                label=STATUS_LABEL.get(_key, _key),
                                command=lambda k=_key: _change(k))
                        try:
                            m.tk_popup(event.x_root, event.y_root)
                        finally:
                            m.grab_release()
                    return _popup

                _status_popup = _make_status_popup(res, stat_lbl)
                keys.bind_menu(stat_lbl, _status_popup)

                # ── Detail line ────────────────────────────────────────────────────
                # Sub-clip count, timecode drift and the recorded timecode
                # range were three separate labels in three colours.  They are
                # one grey line now: the amber on "N clips" and the orange on
                # the deltas are the other colours this merge costs.  Every
                # STATE signal — status colour, stripe, border — is untouched.
                _detail_lbl = tk.Label(hdr, text="", font=FS, bg=SURF, fg=SUB,
                                       anchor="w", cursor="hand2")
                _detail_lbl.pack(side="left", fill="x", expand=True,
                                 padx=(6, 0))

                def _refresh_clips_lbl(dl=_detail_lbl, r=res, af=None):
                    """Rebuild the detail line from the row's current state.

                    Named for what it used to be (the sub-clip badge) because
                    _open_review's accept path calls it under that name.
                    """
                    bits = []
                    n = len(r.get("segments") or [(0, 0)])
                    if n > 1:
                        bits.append("{} clips".format(n))
                    _di, _do = r.get("delta_in", 0), r.get("delta_out", 0)
                    if (r.get("status", "") == "ok"
                            and (abs(_di) > 0.5 or abs(_do) > 0.5)):
                        bits.append("Δ {:+.1f} / {:+.1f}s".format(_di, _do))
                    if r.get("_s4_accepted"):
                        _i = r.get("rec_in_tc",  r.get("in_tc",  ""))
                        _o = r.get("rec_out_tc", r.get("out_tc", ""))
                        if _i and _o:
                            bits.append("{} → {}".format(_i, _o))
                    if r.get("_bg_note"):
                        bits.append(r["_bg_note"])
                    dl.config(text="   ·   ".join(bits),
                              fg=WARN if r.get("_bg_note") else SUB)

                _refresh_clips_lbl()
                self._tooltip(
                    _detail_lbl,
                    "Δ = how far the matched IN / OUT points moved from the "
                    "script timecodes\n"
                    "Positive = later in file  ·  Negative = earlier in file")
                delta_lbl = None      # merged into the detail line above

                skip_var = tk.BooleanVar(value=False)

                # ── Header right — state container ─────────────────────────────────
                # Normal: [ADJUST] [IGNORE]  |  Accepted: [✓ ACCEPTED]  |  Ignored: [⊘ IGNORED]
                # ACCEPTED and IGNORED were two labels that were never shown
                # at the same time — one label that swaps text and colour does
                # the same job.  The two wrapper frames that grouped them and
                # the action labels are gone with them; side="right" packing
                # gives the same right-aligned order.
                _state_lbl = tk.Label(hdr, text="", font=FS, bg=SURF,
                                      fg=SUCCESS, cursor="hand2")
                # initially not packed

                # source_audio: prefer explicit audio path, fall back to video path
                # so that clips sourced from video assets can still be reviewed.
                _src_audio = (res.get("source_audio", "") or
                              res.get("source_video", "") or "")

                # IGNORE button (only interactive control besides clicking to review)
                ignore_lbl = tk.Label(hdr, text="IGNORE", font=FS,
                                      bg=SURF, fg=SUB, cursor="hand2")
                ignore_lbl.pack(side="right", padx=(4, 0))
                ignore_lbl.bind("<Enter>", lambda e, w=ignore_lbl: w.config(fg=ERR))
                ignore_lbl.bind("<Leave>", lambda e, w=ignore_lbl: w.config(fg=SUB))

                # REASSIGN — opens a picker to swap this pull/VO's source
                # file without going through the cross-token phrase search,
                # which only helps when the quote is findable in another
                # already-transcribed sidecar.  Interview and VO share the
                # same entry point; the dialog adapts its layout + apply
                # logic based on res["is_vo"].
                reassign_lbl = tk.Label(hdr, text="REASSIGN", font=FS,
                                        bg=SURF, fg=SUB, cursor="hand2")
                reassign_lbl.pack(side="right", padx=(4, 0))
                reassign_lbl.bind("<Enter>", lambda e, w=reassign_lbl: w.config(fg=ACCENT))
                reassign_lbl.bind("<Leave>", lambda e, w=reassign_lbl: w.config(fg=SUB))
                reassign_lbl.bind(
                    "<Button-1>",
                    lambda e, r=res: self._s4_reassign_dialog(r))

                # ── State management helpers ────────────────────────────────────────
                def _show_actions(ig=ignore_lbl, ra=reassign_lbl, show=True):
                    """IGNORE / REASSIGN only make sense on an un-actioned row."""
                    if show:
                        ig.pack(side="right", padx=(6, 0))
                        ra.pack(side="right", padx=(6, 0))
                    else:
                        ig.pack_forget(); ra.pack_forget()

                def _set_normal(stl=_state_lbl, sw=_stripe, c=card,
                                sa=_show_actions, rcl=None):
                    stl.pack_forget()
                    sa(show=True)
                    sw.config(bg=_STRIPE_DEF)
                    c.config(highlightbackground=BORDER,
                             highlightthickness=_CARD_BORDER)

                def _set_accepted(stl=_state_lbl, sw=_stripe, c=card, r=res,
                                  sa=_show_actions):
                    sa(show=False)
                    stl.config(text="\u2713 ACCEPTED", fg=SUCCESS)
                    stl.pack(side="right")
                    # The recorded timecode range lives in the detail line now.
                    r["_s4_accepted"] = True
                    _refresh_clips_lbl()
                    sw.config(bg=_STRIPE_ACC)
                    c.config(highlightbackground=SUCCESS,
                             highlightthickness=_CARD_BORDER)

                def _set_ignored(stl=_state_lbl, sw=_stripe, c=card,
                                 sa=_show_actions):
                    sa(show=False)
                    stl.config(text="\u2298 IGNORED", fg=ERR)
                    stl.pack(side="right")
                    sw.config(bg=_STRIPE_IGN)
                    c.config(highlightbackground=ERR,
                             highlightthickness=_CARD_BORDER)

                _show_actions(show=True)

                def _un_accept(af=_accepted_flag, r=res, ss_n=_set_normal):
                    self._s4_push_undo()
                    af[0] = False
                    r["_s4_accepted"] = False   # clear persisted accepted flag
                    ss_n()
                    # Use _original_status so we return the item to the right bucket
                    eff_status = r.get("_original_status") or r.get("status", "")
                    _decrement_confirmed(eff_status)
                    self._s4_save()

                def _toggle_ignore(sv=skip_var, ss_n=_set_normal, ss_i=_set_ignored,
                                   from_restore=False):
                    if not from_restore:
                        self._s4_push_undo()
                    sv.set(not sv.get())
                    if sv.get():
                        ss_i()
                        _increment_ignored()
                    else:
                        ss_n()
                        _decrement_ignored()
                    if not from_restore:
                        self._s4_save()

                # ── Accept edited segments ──────────────────────────────────────────
                # The waveform editor's OK, and every edit made on the
                # Assembly track (which reaches it through _rv's accept_fn).
                # `apath` is the audio the edit was made against, used when
                # a no-match VO has no take to hold the segments yet.
                def _accept(new_segs, new_token=None, new_audio_path=None,
                            apath=None, r=res, af=_accepted_flag,
                            ss=_set_accepted, sl=stat_lbl,
                            rcl=_refresh_clips_lbl):
                    self._s4_push_undo()
                    old_status = r.get("status", "")
                    # Re-accepting an already-accepted row must not count
                    # it twice.
                    _was_accepted = af[0]
                    # Cross-token ADOPT from the match-review search: also
                    # reassign this pull to the new token + audio file and
                    # refresh the scripted timecode fields.  segments arg
                    # is a single-hit window (in_s, out_s) from the sidecar.
                    if new_token and new_token != r.get("token"):
                        r["token"] = new_token
                    if new_audio_path:
                        r["source_audio"] = new_audio_path
                        r["export_source"] = new_audio_path
                        r["_s4_reassigned"] = True
                        # source_video was a fallback for restored sessions;
                        # once we've reassigned, clear it so future opens
                        # use the new audio path.
                        r.pop("source_video", None)
                        if is_video(new_audio_path):
                            r["source_video"] = new_audio_path
                    # The waveform editor doesn't know about the silences
                    # at a pull's joins; keep the ones its edit left alone.
                    _gaps = engines.realign_seg_gaps(
                        r.get("segments") or [], r.get("seg_gaps"), new_segs)
                    if _gaps:
                        r["seg_gaps"] = _gaps
                    else:
                        r.pop("seg_gaps", None)
                    r["segments"]   = new_segs
                    r["rec_in_s"]   = new_segs[0][0]
                    r["rec_out_s"]  = new_segs[-1][1]
                    r["rec_in_tc"]  = secs_tc(new_segs[0][0])
                    r["rec_out_tc"] = secs_tc(new_segs[-1][1])
                    r["_s4_accepted"] = True   # persist across Step 4 re-entries
                    # For VO clips, build_aaf reads takes_data[best_i]["segments"],
                    # not the top-level segments, so keep them in sync.
                    if r.get("is_vo"):
                        _best_i = r.get("best_take_index", 0)
                        # A new list, not an in-place write: the undo
                        # snapshot holds the old one by reference.
                        _td = list(r.get("takes_data") or [])
                        if _td and _best_i < len(_td) and isinstance(_td[_best_i], dict):
                            # Matched VO: update the winning take's segments.
                            _td[_best_i] = dict(_td[_best_i], segments=list(new_segs))
                            r["takes_data"] = _td
                        elif not _td:
                            # No-match VO: takes_data was empty so build_aaf would
                            # skip this clip entirely.  Synthesise a minimal entry
                            # from the audio file the waveform editor just used.
                            r["takes_data"]      = [{"apath": apath or r.get("source_audio", ""),
                                                     "segments": list(new_segs)}]
                            r["best_take_index"] = 0
                    if old_status not in self.SUCCESS_STATUSES:
                        # Remember the original status so restore/un-accept
                        # can decrement the correct tally bucket.
                        r["_original_status"] = old_status
                        r["status"] = "manual"
                    af[0] = True
                    try:
                        if old_status not in self.SUCCESS_STATUSES:
                            sl.config(text=STATUS_LABEL.get("manual", "\u2713  adjusted"),
                                      fg=STATUS_COLOR.get("manual", SUCCESS))
                        ss()
                        rcl()   # refresh sub-clip count badge
                        if not _was_accepted:
                            _increment_confirmed(old_status)
                    except tk.TclError:
                        # This card is gone: Step 4 was left, so there is
                        # nothing on screen to update.  The edit above
                        # stands and is saved; Step 4 shows it when rebuilt.
                        pass
                    self._s4_save()

                # ── Open waveform editor — primary card action ──────────────────────
                # acc: this card's own accept, bound now -- looked up when
                # the editor's Accept fires, `_accept` is the LAST card's.
                def _open_review(event=None, r=res):
                    # Resolve source audio with a fallback ladder so cards
                    # from restored sessions / provisional-first / post-
                    # reassign flows all open cleanly.  A silent return here
                    # was the reason many cards appeared "dead to clicks".
                    sa, tried = self._s4_editor_source(r)

                    if not sa or not os.path.isfile(sa):
                        # Explain WHY the editor can't open — not silent.
                        _msg  = ("Can't open the waveform editor for #{:03d}  {}\n\n"
                                 "No usable source audio/video found.  Sources "
                                 "checked:\n\n".format(
                                     r.get("order", 0), r.get("token", "?")))
                        for _lbl, _path in tried:
                            _msg += "  • {:20}  {}\n".format(_lbl, _path)
                        _msg += ("\nUse the REASSIGN button on this card to point "
                                 "it at a valid file, or add the missing file to "
                                 "the pool via Step 2.")
                        _open = self._s4_open_editor()
                        messagebox.showwarning(
                            "No source available", _msg,
                            parent=_open._win if _open is not None else self)
                        return
                    # The pull on the Assembly's track, its excised audio
                    # shown (a line not in the cut: its recording).
                    self._open_assembly()
                    if self._assembly is not None:
                        self._assembly.open_card(r.get("order"))

                # ── Bind labels ────────────────────────────────────────────────────
                ignore_lbl.bind("<Button-1>",
                                lambda e, f=_toggle_ignore: f())
                # One state label, so which action it triggers depends on
                # which state it is showing.
                def _state_click(e=None, af=_accepted_flag, sv=skip_var,
                                 ua=_un_accept, ti=_toggle_ignore):
                    if sv.get():
                        ti()
                    elif af[0]:
                        ua()
                _state_lbl.bind("<Button-1>", _state_click)

                # ── Card click → open waveform editor ──────────────────────────────
                def _hdr_click(event=None, sv=skip_var, fn=_open_review,
                               ti=_toggle_ignore):
                    self._s4_active_toggle = ti  # track for X shortcut
                    if not sv.get():   # ignored cards do nothing on click
                        fn()

                for _w in [hdr, card, id_lbl, stat_lbl, _detail_lbl]:
                    _w.bind("<Button-1>", _hdr_click)
                for _w in [hdr, card, id_lbl, _detail_lbl]:
                    keys.bind_menu(_w, _status_popup)

                self._rv.append({
                    "skip_var": skip_var, "res": res, "card": card,
                    "ignore_lbl": ignore_lbl,
                    "accepted_flag": _accepted_flag,
                    "toggle_ignore_fn": _toggle_ignore,
                    "set_accepted_fn": _set_accepted,
                    "set_normal_fn":   _set_normal,
                    # Stashed for surgical single-card updates (see
                    # _s4_patch_card_status) so state changes on ONE row
                    # don't have to full-rebuild all ~200 cards.
                    "stat_lbl":       stat_lbl,
                    "refresh_detail_fn": _refresh_clips_lbl,
                    # The Assembly track commits its edits through this,
                    # and opens a pull's waveform editor (the whole source
                    # file, for audio outside the pull) through that.
                    "accept_fn": _accept,
                    "open_review_fn": _open_review,
                })

                # ── Restore saved state ────────────────────────────────────────────
                if res.get("_s4_ignored") and not skip_var.get():
                    _toggle_ignore(from_restore=True)
                elif res.get("_s4_accepted"):
                    _accepted_flag[0] = True
                    _set_accepted()
                    # Use _original_status if available so we decrement the right bucket
                    # (items that were low_confidence/no_match get status="manual" after
                    # accept; without _original_status they would never clear _review_count)
                    eff = res.get("_original_status") or res.get("status", "")
                    _increment_confirmed(eff)

            # Build finished — live edits from here on should update the
            # UNCONFIRMED label and re-filter normally again.
            self._s4_building = False
            # The Assembly window shows these cards now.
            if self._assembly is not None:
                self._assembly.schedule_refresh()
            _cov = getattr(self, "_coverage_changed", None)
            if _cov is not None:
                _cov()

            # Store tally callbacks on self so _s4_apply_state can reach them
            self._s4_increment_confirmed = _increment_confirmed
            self._s4_decrement_confirmed = _decrement_confirmed
            # ...and the refresh, so a bulk apply can suppress the per-row
            # storm and re-sync exactly once when it is done.
            self._s4_sync_unconfirmed    = _sync_unconfirmed_btn

            def _recount_tallies():
                """Recount every stat cell from the cards — used when
                background matches change statuses under the user."""
                _acc = _ign = _unc = _ok = _rev = _skp = 0
                for _e in self._rv:
                    _a  = bool(_e["accepted_flag"][0])
                    _g  = bool(_e["skip_var"].get())
                    _st = _e["res"].get("status", "")
                    _acc += _a
                    _ign += _g
                    _unc += (not _a and not _g)
                    if not _a:
                        _ok  += _st in OK_STATUSES
                        _rev += _st in REVIEW_STATUSES
                    _skp += _st in ("no_file", "cancelled")
                _confirmed_count[0], _ignored_count[0] = _acc, _ign
                _unconfirmed_count[0] = _unc
                _ok_count[0], _review_count[0] = _ok, _rev
                try:
                    _confirmed_var.set(str(_acc))
                    _ignored_var.set(str(_ign))
                    _ok_var.set(str(_ok))
                    _review_var.set(str(_rev))
                    _skips_var.set(str(_skp))
                    _confirmed_num_lbl.config(fg=SUCCESS if _acc else SUB)
                    _ign_num_lbl.config(fg=ERR if _ign else SUB)
                    _ok_num_lbl.config(fg=SUCCESS if _ok else SUB)
                    _review_num_lbl.config(fg=WARN if _rev else SUB)
                    _nf_num_lbl.config(fg=ERR if _skp else SUB)
                except tk.TclError:
                    pass
                _sync_unconfirmed_btn()
            self._s4_recount_tallies = _recount_tallies
            # Section folding, published on self for the same reason as the
            # tally callbacks above: they're closures over _step4's scope and
            # anything outside it (keyboard handlers, tests) needs a handle.
            self._s4_toggle_part  = _toggle_part
            self._s4_set_all_parts = _set_all_parts
            self._s4_apply_filter  = _apply_filter

            # Recompute the UNCONFIRMED count from the live _rv state now that
            # card restoration has run (accepted_flag / skip_var are authoritative).
            _unc = sum(1 for e in self._rv
                       if not e["accepted_flag"][0] and not e["skip_var"].get())
            _unconfirmed_count[0] = _unc
            if "unconfirmed" in _fbtns:
                _fbtns["unconfirmed"].config(text="UNCONFIRMED  {}".format(_unc))
            if "confirmed" in _fbtns:
                _fbtns["confirmed"].config(
                    text="CONFIRMED  {}".format(_confirmed_count[0]))

            # FOCUS means one part open, from the start: opening with them all
            # laid out is most of what this screen costs.
            if self._s4_focus_mode.get():
                _open = [pi for pi in sorted(_part_dividers)
                         if pi not in self._s4_collapsed]
                self._s4_collapsed.update(_open[1:])

            # Packs the cards, restores the scrollregion binding and does the
            # one layout pass, with the persisted filter mode (self._s4_fstate);
            # falls back to "all" on first entry.  This is what stops a
            # mid-review rebuild (reassign apply, status change, etc.) from
            # bouncing the user back to the ALL/Script default.
            _apply_filter(mode=self._s4_fstate.get("mode", "all"))

            # Restore scroll fraction requested by the caller (e.g. reassign
            # apply captures yview()[0] pre-rebuild; consumed once here so
            # normal Step 4 entry still opens at the top).
            _pend_scroll = getattr(self, "_s4_pending_scroll_frac", None)
            if _pend_scroll is not None:
                self._s4_pending_scroll_frac = None
                try:
                    # Small delay so layout settles before we scroll.
                    self.after(30, lambda f=_pend_scroll:
                        self._s4_scroll_canvas.yview_moveto(f))
                except Exception:
                    pass

            # If this Step 4 was triggered by a selective re-reconcile, restore the
            # confirmed states for all tokens that were NOT re-reconciled.
            _rr = getattr(self, "_s4_rereconcile_restore", None)
            if _rr is not None:
                self._s4_apply_state(_rr)
                self._s4_rereconcile_restore = None

            # Flush the current (fully-restored) state to the sidecar so that if
            # the user clicks ← BACK and re-runs reconciliation, the next Step 4
            # entry can reload the correct positions from the sidecar rather than
            # showing stale cache-reconciliation results.
            self._s4_save()

            # One-shot clean baseline for an OPENED session that lands at
            # Step 4.  Only fires on open-restore (flag set by _open_session),
            # never on normal forward navigation — so reconciling and landing
            # here still reads as unsaved until the user actually saves.
            if getattr(self, "_pending_mark_saved", False):
                self._pending_mark_saved = False
                self._mark_saved()
                self.after(200, self._reopen_kept_assembly)
            # ...unless this is a stage of the open episode: a finished
            # reconcile goes straight into the episode file.
            elif not getattr(self, "_bg_reconcile_active", False):
                self._ep_amend_stage()

        # Force the chrome (header, filter tabs, scroll frame, nav bar)
        # to paint NOW, before scheduling the ~5 s card build.  Windows
        # can coalesce paints across a chain of after() callbacks — we
        # tried after(1), after_idle and after(30), and Windows chose
        # to render only after cards finished building on most runs.
        # A synchronous update() drains events AND processes Windows
        # messages, so the frame is on screen before this call returns.
        #
        # This particular update() is safe against re-entrancy: the
        # only interactive handlers that could fire against this
        # partly-built Step 4 (the nav bar's own buttons) all tolerate
        # empty _rv — undo/redo are no-ops on an empty history and the
        # navigation buttons only rebuild the screen.  Well worth the
        # one-shot flush to make the shell visible right away.
        self.update()
        self.after_idle(_s4_defer_body)

    # ── Inline card-level audio playback ──────────────────────────────────────

    def _stop_playback(self):
        """Stop any currently playing audio (Windows winsound)."""
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass

    def _play_segment(self, audio_path, start_s, duration_s, status_var=None):
        """
        Asynchronously extract and play a short segment.
        status_var: an optional tk.StringVar to show state ("playing…" / "").
        """
        if not audio_path or not os.path.isfile(audio_path):
            return
        self._stop_playback()
        import tempfile, wave as _wave
        import numpy as _np
        from concurrent.futures import ThreadPoolExecutor
        from engines import extract_audio_segment

        tmp_dir  = getattr(self, "_card_play_tmpdir", None)
        if tmp_dir is None or not os.path.isdir(tmp_dir):
            tmp_dir = tempfile.mkdtemp(prefix="pb_card_")
            self._card_play_tmpdir = tmp_dir
        out_wav = os.path.join(tmp_dir, "_card_play.wav")

        if status_var is not None:
            status_var.set("▶ …")

        def _do():
            extract_audio_segment(audio_path, max(0.0, start_s),
                                  max(0.1, duration_s), out_wav, sample_rate=44100)
            with _wave.open(out_wav, "rb") as wf:
                data = wf.readframes(wf.getnframes())
            arr  = _np.frombuffer(data, _np.int16).astype(_np.float32) / 32768.0
            peak = float(_np.max(_np.abs(arr))) if len(arr) else 0.0
            if peak > 1e-6:
                arr = arr / peak * 0.72
            pcm = (arr * 32767).astype(_np.int16)
            with _wave.open(out_wav, "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2)
                wf.setframerate(44100)
                wf.writeframes(pcm.tobytes())
            return out_wav

        def _done(fut):
            try:
                path = fut.result()
            except Exception:
                if status_var is not None:
                    self._ui(lambda: status_var.set(""))
                return
            def _play():
                try:
                    import winsound
                    winsound.PlaySound(path,
                                       winsound.SND_FILENAME | winsound.SND_ASYNC)
                except Exception:
                    pass
                if status_var is not None:
                    status_var.set("")
            self._ui(_play)

        ex = ThreadPoolExecutor(max_workers=1)
        ex.submit(_do).add_done_callback(_done)
        ex.shutdown(wait=False)

    def _keep_assembly_for_next_time(self):
        """PostBridge closing: the Assembly's place and settings go into the
        prefs, with it marked open so this episode opens it again."""
        asm = getattr(self, "_assembly", None)
        try:
            if asm is not None:
                asm.close(keep_open=True)
            self._save_prefs()
        except Exception:
            pass

    def _assembly_view_key(self):
        """Which episode (or session file) the Assembly's kept place is for."""
        ep = getattr(self, "_ep", None)
        path = (ep.get("file_path") if isinstance(ep, dict) else None) or \
            getattr(self, "_script_path", "") or ""
        return os.path.normcase(os.path.abspath(path)) if path else None

    def _reopen_kept_assembly(self):
        """An episode opened at Step 4: its Assembly too, if it was open
        when PostBridge last closed."""
        key = self._assembly_view_key()
        st = ((self._prefs or {}).get("assembly_views") or {}).get(key) \
            if key else None
        if isinstance(st, dict) and st.get("open") and self._assembly is None:
            self._open_assembly()

    def _open_assembly(self):
        """The reconciled cut as one continuous track under the script."""
        if self._assembly is not None:
            self._assembly.lift()
            return
        if not getattr(self, "_rv", None):
            messagebox.showinfo("Nothing to assemble",
                                "There are no reconciled pulls to lay out yet.")
            return
        from assembly_view import AssemblyWindow
        self._assembly = AssemblyWindow(self)

    def _step4_to_assembly(self):
        """Ctrl+= on Step 4: over to the Assembly view (opened if need be)."""
        if self._assembly is not None:
            self._assembly.lift()
        else:
            cv = getattr(self, "_s4_scroll_canvas", None)   # Step 4 showing
            try:
                showing = cv is not None and cv.winfo_exists()
            except tk.TclError:
                showing = False
            if showing and getattr(self, "_rv", None):
                self._open_assembly()

    def _s4_editor_source(self, r):
        """The recording the waveform editor shows for pull `r`: its
        source audio, else its video, a VO pull's winning take, else the
        pool's file for its token.  (sa, tried): the path, or None, and
        what was looked at, for the message when there is none."""
        tried = []
        def _try(path, label):
            tried.append((label, path or "(unset)"))
            return path and os.path.isfile(path)

        sa = r.get("source_audio", "") or ""
        if not _try(sa, "source_audio"):
            sa = r.get("source_video", "") or ""
            if not _try(sa, "source_video"):
                sa = ""

        # For VO rows the winning take's apath is the canonical
        # source — try it before any pool guessing.
        if not sa and r.get("is_vo"):
            _td = r.get("takes_data") or []
            _bi = r.get("best_take_index", 0) or 0
            if 0 <= _bi < len(_td) and isinstance(_td[_bi], dict):
                _apath = _td[_bi].get("apath", "") or ""
                if _try(_apath, "takes_data[{}].apath".format(_bi)):
                    sa = _apath
                    r["source_audio"] = _apath   # cache

        # Pool fallbacks — prefer audio, then video (existing
        # behavior extended: audio was never tried before).
        if not sa:
            tok = r.get("token", "")
            _pool = getattr(self, "_pool", None)
            if _pool is not None:
                if r.get("is_vo"):
                    _pi = r.get("part_index", -1)
                    try:
                        _bin = _pool.get_vo_assets().get(_pi, {}) or {}
                    except Exception:
                        _bin = {}
                    _audios = _bin.get("audios", []) or []
                    _videos = _bin.get("videos", []) or []
                else:
                    _assigned = _pool.get_interview_assets().get(tok, []) or []
                    _audios = [p for p in _assigned if not is_video(p)]
                    _videos = [p for p in _assigned if is_video(p)]

                _aud = next((p for p in _audios if os.path.isfile(p)), None)
                if _try(_aud, "pool audio"):
                    sa = _aud
                    r["source_audio"] = _aud   # cache
                else:
                    _vid = next((p for p in _videos if os.path.isfile(p)), None)
                    if _try(_vid, "pool video"):
                        sa = _vid
                        r["source_video"] = _vid   # cache
        return (sa if sa and os.path.isfile(sa) else None), tried

    def _s4_editor_clip(self, r, sa):
        """What the waveform editor shows for pull `r` from file `sa`,
        besides its segments and what is done with them: the script around
        it, the words, the pool for "all pulls" search, and the pull's
        spotting marks.  Step 4's card and the Assembly's source view both
        open the editor from this."""
        # Gather neighbouring quote text for script context
        _ctx_before = _ctx_after = ""
        _this_order = r.get("order", -1)
        for _ri, _rr in enumerate(self.results):
            if _rr.get("order") == _this_order:
                if _ri > 0:
                    _ctx_before = (self.results[_ri - 1]
                                   .get("quote_text", "") or "")
                if _ri < len(self.results) - 1:
                    _ctx_after  = (self.results[_ri + 1]
                                   .get("quote_text", "") or "")
                break

        # Words: prefer per-result transcription (interview pulls store
        # their windowed words there); fall back to full-file cache
        # (VO takes are cached against the take file path).
        _words = (r.get("words")
                  or engines.cache_load(sa)
                  or [])

        # Format scripted timecode range for display in the editor
        _stc_in  = r.get("in_tc",  "")
        _stc_out = r.get("out_tc", "")
        _scripted_tc = (
            "{}  \u2192  {}".format(_stc_in, _stc_out)
            if _stc_in and _stc_out else ""
        )

        # Build {token: [audio_paths]} from the media pool so the
        # dialog's "🌐 all pulls" search can cross-check the
        # phrase against every OTHER token's transcript sidecar.
        # Used when the assigned token is itself wrong and the
        # quote lives in a completely different audio file.
        _pool_by_token = {}
        try:
            for _prow in getattr(self._pool, "_rows", []) or []:
                _tok = _prow["var"].get()
                _pth = _prow.get("path")
                if _tok and _pth and _tok != "— unassigned —":
                    _pool_by_token.setdefault(_tok, []).append(_pth)
        except Exception:
            _pool_by_token = {}

        return dict(title=r.get("token", ""),
                    quote_text=r.get("quote_text", ""),
                    matched_text=r.get("matched_text", ""),
                    context_before=_ctx_before,
                    context_after=_ctx_after,
                    scripted_tc=_scripted_tc,
                    words=_words,
                    pool_by_token=_pool_by_token,
                    # The pull's spotting marks, the Assembly track's own:
                    # looked up by order, as a rebuild or an undo may
                    # replace the row.
                    get_markers=lambda o=_this_order: next(
                        (x.get("markers") for x in self.results
                         if x.get("order") == o), None),
                    set_markers=lambda m, o=_this_order:
                        self._assembly_set_markers({o: m}))

    def _s4_open_editor(self):
        """The waveform editor -- the Assembly window's source view -- if
        it is built."""
        asm = getattr(self, "_assembly", None)
        src = getattr(asm, "src", None)
        return src if src is not None and src._alive() else None

    def _assembly_set_segments(self, order, segments, gaps=None, **accept_kw):
        """An edit in the Assembly window, on the track or in the source
        view: the pull's new kept source ranges, committed exactly as the
        card's accept does -- and with `gaps`, the silence at each of their
        joins (seg_gaps, see engines.kept_segments), in the same undo step.
        `accept_kw` is the accept's own: a cross-token ADOPT's new_token
        and new_audio_path."""
        e = next((e for e in getattr(self, "_rv", [])
                  if e["res"].get("order") == order), None)
        if e is None or not e.get("accept_fn") or not segments:
            return
        e["accept_fn"]([[float(a), float(b)] for a, b in segments], **accept_kw)
        if gaps is not None:
            r = e["res"]
            gaps = [round(max(0.0, float(g)), 4) for g in gaps]
            if any(gaps):
                r["seg_gaps"] = gaps
            else:
                r.pop("seg_gaps", None)

    def _assembly_set_reading(self, order, index):
        """Swap a monolog pull to another reading of the same lines -- one
        of the deliveries monolog.reconcile kept as takes_data -- as one
        undo step."""
        r = next((r for r in self.results if r.get("order") == order), None)
        td = (r or {}).get("takes_data") or []
        if r is None or not 0 <= index < len(td):
            return
        segs = [tuple(sg) for sg in (td[index].get("segments") or [])]
        if not segs:
            return
        self._s4_push_undo()
        r["_reading_chosen"] = True      # worked on: a re-cut leaves it be
        r["best_take_index"] = index
        r["segments"]   = segs
        r.pop("seg_gaps", None)          # the other reading has its own joins
        r["source_audio"] = td[index].get("apath") or r.get("source_audio", "")
        r["rec_in_s"],  r["rec_out_s"]  = segs[0][0], segs[-1][1]
        r["rec_in_tc"], r["rec_out_tc"] = secs_tc(segs[0][0]), secs_tc(segs[-1][1])
        self._s4_save()

    def _assembly_merge_pulls(self, first, second):
        """Two pulls whose audio runs straight on from one to the next made
        one: the first takes the second's audio (the join is no longer a
        cut: its last region runs on into the second's first), its words,
        its marks and fades, and the gap after it; the second is IGNOREd,
        marked as merged into the first.  One undo step."""
        rows = {r.get("order"): r for r in self.results}
        a, b = rows.get(first), rows.get(second)
        if a is None or b is None or not a.get("segments") or not b.get("segments"):
            return False
        sa = [tuple(map(float, s)) for s in a["segments"]]
        sb = [tuple(map(float, s)) for s in b["segments"]]
        segs = sa[:-1] + [(sa[-1][0], sb[0][1])] + sb[1:]
        ga = list(a.get("seg_gaps") or [0.0] * (len(sa) - 1))
        gb = list(b.get("seg_gaps") or [0.0] * (len(sb) - 1))
        gaps = ga + gb
        a_out, b_in = sa[-1][1], sb[0][0]
        self._s4_push_undo()
        self._s4_undo_hold = True
        try:
            # What it says: both, as the script has them.
            qa, qb = (a.get("quote_text") or "").rstrip(), (b.get("quote_text") or "").lstrip()
            a["quote_text"] = (qa + "\n\n" + qb) if qa and qb else (qa or qb)
            ma, mb = a.get("matched_text") or "", b.get("matched_text") or ""
            a["matched_text"] = (ma + " " + mb).strip()
            if a.get("script_span") and b.get("script_span"):
                a["script_span"] = (a["script_span"][0], b["script_span"][1])
            # Marks: a tail mark in the first's gap -- gone now -- sits at
            # where that gap was, the join.
            marks = []
            for m in a.get("markers") or ():
                m = dict(m)
                if "tail" in m:
                    m.pop("tail")
                    m["src"] = a_out
                marks.append(m)
            marks += [dict(m) for m in b.get("markers") or ()]
            if marks:
                a["markers"] = marks
            # Fades: none at the join, which is no edge any more.
            fades = [dict(m) for m in a.get("fades") or ()
                     if not (m.get("side") == "out" and abs(float(m.get("src", -1)) - a_out) < 0.25)]
            fades += [dict(m) for m in b.get("fades") or ()
                      if not (m.get("side") == "in" and abs(float(m.get("src", -1)) - b_in) < 0.25)]
            if fades:
                a["fades"] = fades
            else:
                a.pop("fades", None)
            # The gap after it is the second's.
            if "gap_after_s" in b:
                a["gap_after"], a["gap_after_s"] = True, b["gap_after_s"]
            else:
                a.pop("gap_after_s", None)
                a["gap_after"] = b.get("gap_after", True)
            self._assembly_set_segments(first, segs, gaps)
            b["_merged_into"] = first
            self._assembly_ignore(second)
        finally:
            self._s4_undo_hold = False
        self._s4_save()
        return True

    def _assembly_ignore(self, order):
        """The whole pull deleted on the Assembly track: IGNORE it, exactly
        as the card's own toggle (and its undo) would."""
        e = next((e for e in getattr(self, "_rv", [])
                  if e["res"].get("order") == order), None)
        if e is not None and not e["skip_var"].get():
            e["toggle_ignore_fn"]()

    def _assembly_unignore(self, order):
        """A pull brought back from the Assembly's text pane."""
        e = next((e for e in getattr(self, "_rv", [])
                  if e["res"].get("order") == order), None)
        if e is not None and e["skip_var"].get():
            e["toggle_ignore_fn"]()

    def _assembly_edit_many(self, edits, ignores=(), unignores=(),
                            gaps_after=None, fades=()):
        """One edit across pulls, as one undo step: {order: (segments, gaps)}
        (gaps None: the card's accept carries the join silences over), plus
        pulls to IGNORE and to bring back, {order: seconds} of silence
        after pulls (gap_after_s, as _assembly_set_gap sets it), and edge
        fades to set once the segments are in -- [(order, side, source
        time, seconds or None)], in order (engines.set_edge_fade)."""
        self._s4_push_undo()
        self._s4_undo_hold = True
        try:
            for order, gap_s in (gaps_after or {}).items():
                r = next((r for r in self.results if r.get("order") == order),
                         None)
                if r is not None:
                    r["gap_after"]   = True
                    r["gap_after_s"] = round(max(0.0, float(gap_s)), 4)
            for order, (segments, gaps) in edits.items():
                self._assembly_set_segments(order, segments, gaps)
            for order in ignores:
                self._assembly_ignore(order)
            for order in unignores:
                self._assembly_unignore(order)
            rows = {r.get("order"): r for r in self.results}
            for order, side, t, secs in fades:
                if order in rows:
                    engines.set_edge_fade(rows[order], side, t, secs)
        finally:
            self._s4_undo_hold = False
        if gaps_after or fades:
            self._s4_save()

    def _assembly_set_markers(self, changes):
        """Spotting markers edited on the Assembly track or in the waveform
        editor: {order: [marker]} for every pull whose list changed (a move
        touches two), as one undo step.  Both views show the change."""
        by_order = {r.get("order"): r for r in self.results}
        self._s4_push_undo()
        for order, markers in changes.items():
            r = by_order.get(order)
            if r is None:
                continue
            if markers:
                r["markers"] = list(markers)
            else:
                r.pop("markers", None)
        self._s4_save()
        self._s4_editor_markers_changed()

    def _s4_editor_markers_changed(self):
        """The waveform editor redraws its pull's marks, wherever they were
        changed (the Assembly track, Step 4's undo, the editor itself)."""
        dlg = self._s4_open_editor()
        if dlg is not None and hasattr(dlg, "markers_changed"):
            dlg.markers_changed()

    def _assembly_set_default_gap(self, gap_s):
        """The cut's default gap -- the silence after every pull whose own
        gap hasn't been set (gap_after_s) -- set from the Assembly view,
        as one undo step.  Saved with the session as "gap"."""
        gap_s = round(max(0.0, float(gap_s)), 4)
        if abs(gap_s - float(self.gap_var.get())) < 1e-6:
            return
        self._s4_push_undo()
        self.gap_var.set(gap_s)
        self._s4_save()

    def _fade_defaults(self):
        """(fade in, fade out, crossfade) defaults, seconds."""
        x = float(self.fade_var.get())
        return (float(getattr(self, "fade_in_var", self.fade_var).get()),
                float(getattr(self, "fade_out_var", self.fade_var).get()), x)

    def _assembly_set_default_fade(self, fade_s, kind="x"):
        """A default fade -- the crossfade where two clips butt ("x"), the
        fade in after silence ("in") or the fade out before it ("out"), at
        every edge with none of its own (engines.edge_fade) -- set from the
        Assembly view, as one undo step.  Saved with the session as "fade",
        "fade_in" and "fade_out"."""
        var = {"in": getattr(self, "fade_in_var", None),
               "out": getattr(self, "fade_out_var", None)}.get(kind) or self.fade_var
        fade_s = round(max(0.0, min(FADE_MAX, float(fade_s))), 4)
        if abs(fade_s - float(var.get())) < 1e-6:
            return
        self._s4_push_undo()
        var.set(fade_s)
        self._s4_save()

    def _assembly_set_edge_fades(self, edges, fade_s):
        """Give cut edges their own fade (seconds), or with None hand them
        back to the default, as one undo step.  `edges` is
        [(order, "in" | "out", source time)] -- both sides of a cut."""
        rows = {r.get("order"): r for r in self.results}
        todo = [(rows[o], side, t) for o, side, t in edges if o in rows]
        if not todo:
            return
        probe = [engines.set_edge_fade(dict(r, fades=list(r.get("fades") or ())),
                                       side, t, fade_s) for r, side, t in todo]
        if not any(probe):
            return
        self._s4_push_undo()
        for r, side, t in todo:
            engines.set_edge_fade(r, side, t, fade_s)
        self._s4_save()

    def _assembly_set_edge_fades_many(self, groups):
        """Several cuts faded at once (F over a highlight), as one undo
        step: [([(order, side, source time)], seconds)]."""
        rows = {r.get("order"): r for r in self.results}
        todo = [(rows[o], side, t, secs) for edges, secs in groups
                for o, side, t in edges if o in rows]
        if not todo:
            return
        self._s4_push_undo()
        for r, side, t, secs in todo:
            engines.set_edge_fade(r, side, t, secs)
        self._s4_save()

    def _assembly_set_gap(self, order, gap_s):
        """The silence after a pull, set from the Assembly track.  Lives on
        the result as gap_after_s, which the build and Step 4's undo
        already honour."""
        r = next((r for r in self.results if r.get("order") == order), None)
        if r is None:
            return
        self._s4_push_undo()
        r["gap_after"]   = True
        r["gap_after_s"] = round(max(0.0, float(gap_s)), 4)
        self._s4_save()

    def _show_reconcile_log(self):
        """Open a window showing the saved Step 3 reconcile log (for debugging)."""
        log_text = getattr(self, "_reconcile_log_text", "") or "(no log captured)"
        win = tk.Toplevel(self)
        win.title("Reconcile log (Step 3)")
        win.configure(bg=BG, cursor="arrow")
        win.minsize(520, 320)
        win.geometry("720x480")
        f = tk.Frame(win, bg=BG, cursor="arrow")
        f.pack(fill="both", expand=True, padx=12, pady=12)
        txt = tk.Text(f, bg=SURF3, fg=SUB, font=("Courier New", 10),
                     wrap="word", state="disabled", relief="flat", bd=8,
                     cursor="arrow", insertwidth=2)
        sb = _SlimScrollbar(f, command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        txt.configure(state="normal")
        txt.insert("1.0", log_text)
        txt.configure(state="disabled")
        btn_row = tk.Frame(win, bg=BG, cursor="arrow")
        btn_row.pack(fill="x", padx=12, pady=(0, 12))
        def _save():
            path = filedialog.asksaveasfilename(
                title="Save reconcile log",
                defaultextension=".txt",
                filetypes=[("Text", "*.txt"), ("All", "*.*")])
            if path:
                try:
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(log_text)
                    messagebox.showinfo("Saved", "Log saved to:\n{}".format(path))
                except Exception as e:
                    messagebox.showerror("Error", str(e))
        save_btn = tk.Button(btn_row, text="Save to file…", font=FB,
                             bg=SURF2, fg=TEXT, activebackground=ACCENT, activeforeground=TEXT,
                             relief="flat", bd=6, cursor="hand2",
                             command=_save)
        save_btn.pack(side="left", padx=(0, 8))
        close_btn = tk.Button(btn_row, text="Close", font=FB,
                             bg=SURF2, fg=TEXT, activebackground=ACCENT, activeforeground=TEXT,
                             relief="flat", bd=6, cursor="hand2",
                             command=win.destroy)
        close_btn.pack(side="left")

    # ── Transcript coverage pre-flight (Step 2 → CHECK TRANSCRIPTS) ───────────
    # Answers "will reconcile reuse the transcripts I already have, or spend
    # 20 minutes rediscovering them?" BEFORE the run starts, and gives the
    # user a way to point PostBridge at a transcript it isn't finding.
    # The forecast rules live in transcript_check.py, shared with the
    # check_transcripts.py CLI.

    def _tc_collect_inputs(self):
        """Snapshot everything the report needs, ON THE MAIN THREAD.

        MediaPool.get_assignments() reads StringVars, and Tk variable access
        from a worker thread deadlocks on Python 3.14+ (same reason
        _start_reconcile snapshots assignments before spawning its thread).
        So the worker only ever sees this plain dict.
        """
        asgn = self._pool.get_assignments() if self._pool else {}
        vo   = self._pool.get_vo_assets()   if self._pool else {}
        pulls_per_token = {}
        for p in (self.pulls or []):
            pulls_per_token[p["token"]] = pulls_per_token.get(p["token"], 0) + 1
        return {
            "tokens":    list(self.tokens or []),
            "assign":    {t: list(v) for t, v in asgn.items()},
            "vo":        {pi: {"audios": list(d.get("audios", [])),
                               "videos": list(d.get("videos", []))}
                          for pi, d in vo.items()},
            "part_name": {p["index"]: p["name"] for p in (self.parts or [])},
            "pulls":     pulls_per_token,
            "script":    getattr(self, "_script_path", "") or "",
        }

    def _tc_build_report(self, inp, quick, progress=None):
        """Compute the coverage report.  Worker-thread safe: pure file I/O."""
        import transcript_check as tc
        try:
            from parsers import discover_pq_sessions
        except Exception:
            discover_pq_sessions = lambda *a, **k: {}

        def _prog(msg):
            if progress:
                try: progress(msg)
                except Exception: pass

        # ── Pull Quotes sessions ──────────────────────────────────────────
        _prog("Looking for Pull Quotes sessions…")
        pq_rows, pq_ok = [], set()
        try:
            pq = discover_pq_sessions(inp["script"]) or {}
        except Exception:
            pq = {}
        pq.pop("__warnings__", None)
        for tok in sorted(pq):
            _prog("Verifying Pull Quotes session for {}…".format(tok))
            ok, nw, detail = tc.pq_session_status(pq[tok], quick=quick)
            if ok:
                pq_ok.add(tok)
            pq_rows.append({"token": tok, "ok": ok, "detail": detail,
                            "path": pq[tok],
                            "unused": tok not in inp["pulls"]})

        # ── Interview tokens ──────────────────────────────────────────────
        rows = []
        for tok in inp["tokens"]:
            n      = inp["pulls"].get(tok, 0)
            if not n:
                continue                      # token declared but never pulled
            audios = [p for p in inp["assign"].get(tok, []) if not is_video(p)]
            media  = []
            covered = []
            for ap in audios:
                _prog("Checking {}…".format(os.path.basename(ap)))
                ok, detail = tc.sidecar_status(ap, quick=quick)
                if ok:
                    covered.append(ap)
                try:
                    _side = engines.pb_transcript_path(ap)
                    _side = _side if _side and os.path.isfile(_side) else None
                except Exception:
                    _side = None
                media.append({"path": ap, "ok": ok, "detail": detail,
                              "sidecar": _side})
            # Does the mix have a transcript to inherit?  Same check
            # reconcile makes, so the forecast can't disagree with it.
            pooled_ok = False
            if len(audios) > 1 and len(covered) == len(audios):
                pooled_ok = engines.pooled_transcript_load(audios)[0] is not None
            free, verdict = tc.token_forecast(
                n, audios, tok in pq_ok, covered, AUTO_FULL_TRANSCRIBE_THRESHOLD,
                pooled_ok=pooled_ok)
            rows.append({"kind": "token", "label": tok,
                         "sub": "{} pull{}".format(n, "s" if n != 1 else ""),
                         "free": free, "verdict": verdict, "media": media})

        # ── VO parts ──────────────────────────────────────────────────────
        for pi in sorted(inp["vo"]):
            d     = inp["vo"][pi]
            takes = engines.pair_takes(d["videos"] + d["audios"])
            for ti, (_vp, ap) in enumerate(takes):
                label = "VO Part {} — {}".format(pi, inp["part_name"].get(pi, "?"))
                sub   = "take {}".format(ti + 1) if len(takes) > 1 else ""
                if not ap:
                    rows.append({"kind": "vo", "label": label, "sub": sub,
                                 "free": True, "media": [],
                                 "verdict": "no audio in this take - skipped"})
                    continue
                _prog("Checking {}…".format(os.path.basename(ap)))
                # Mirror reconcile's VO order: .pb_cache first, then sidecar.
                if engines.cache_load(ap) is not None:
                    rows.append({"kind": "vo", "label": label, "sub": sub,
                                 "free": True,
                                 "verdict": "instant - cached in .pb_cache",
                                 "media": [{"path": ap, "ok": True,
                                            "detail": "cached in .pb_cache"}]})
                    continue
                ok, detail = tc.sidecar_status(ap, quick=quick)
                rows.append({
                    "kind": "vo", "label": label, "sub": sub, "free": ok,
                    "verdict": ("instant - sidecar on {}".format(
                        os.path.basename(ap)) if ok
                        else "will transcribe this take"),
                    "media": [{"path": ap, "ok": ok, "detail": detail}]})

        return {"pq": pq_rows, "rows": rows, "quick": quick}

    def _check_transcripts(self):
        """Open the transcript-coverage window (Step 2 → CHECK TRANSCRIPTS)."""
        if not getattr(self, "_pool", None):
            messagebox.showinfo("No media", "Assign media first.", parent=self)
            return

        win = tk.Toplevel(self)
        win.title("Transcript coverage")
        win.configure(bg=BG, cursor="arrow")
        win.minsize(720, 460)
        # Size against the screen rather than a fixed pixel count: on a
        # high-DPI display a hard-coded 880x620 comes up physically tiny and
        # the footer controls end up crammed together.
        _sw, _sh = win.winfo_screenwidth(), win.winfo_screenheight()
        _w = max(880, min(1180, int(_sw * 0.62)))
        _h = max(620, min(900, int(_sh * 0.78)))
        win.geometry("{}x{}+{}+{}".format(
            _w, _h, max(0, (_sw - _w) // 2), max(0, (_sh - _h) // 2)))

        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=14, pady=(14, 4))
        tk.Label(head, text="Will reconcile reuse what you already have?",
                 font=FL, bg=BG, fg=TEXT).pack(anchor="w")
        status = tk.Label(head, text="", font=FS, bg=BG, fg=SUB,
                          wraplength=820, justify="left")
        status.pack(anchor="w", pady=(2, 0))

        body_outer = tk.Frame(win, bg=BG)
        body_outer.pack(fill="both", expand=True, padx=14, pady=(6, 0))
        canvas = tk.Canvas(body_outer, bg=BG, bd=0, highlightthickness=0)
        sb     = _SlimScrollbar(body_outer, command=canvas.yview)
        inner  = tk.Frame(canvas, bg=BG)
        _win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(_win_id, width=e.width))
        # Bind the wheel to the DIALOG, not bind_all: the app installs a
        # global "all"-tag handler in _scroll_frame, and a bind_all here
        # would replace it app-wide and leave Step 2 unscrollable after
        # this window closed.  A Toplevel sits in its children's bindtag
        # chain, so this catches the wheel anywhere inside the dialog.
        def _on_wheel(e):
            units = (int(-1 * e.delta) if sys.platform == "darwin"
                     else int(-1 * (e.delta / 120)))
            canvas.yview_scroll(units, "units")
        win.bind("<MouseWheel>", _on_wheel)

        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", padx=14, pady=12)

        quick_var = tk.BooleanVar(value=False)
        state = {"report": None, "busy": False}

        # ── Rendering ─────────────────────────────────────────────────────
        def _clear_inner():
            for w in inner.winfo_children():
                w.destroy()

        def _sub_header(txt):
            tk.Label(inner, text=txt, font=FL, bg=BG, fg=SUB
                     ).pack(anchor="w", pady=(12, 4))

        def _media_row(parent, m):
            r = tk.Frame(parent, bg=SURF2)
            r.pack(fill="x", pady=(2, 0))
            tk.Label(r, text="   {}".format(os.path.basename(m["path"])),
                     font=FB, bg=SURF2, fg=TEXT, anchor="w"
                     ).pack(side="left", padx=(6, 8))
            tk.Label(r, text=m["detail"], font=FS, bg=SURF2,
                     fg=SUCCESS if m["ok"] else WARN, anchor="w"
                     ).pack(side="left", fill="x", expand=True)
            if not m["ok"]:
                self._btn(r, "Locate transcript…",
                          lambda p=m["path"]: _locate_one(p),
                          small=True).pack(side="right", padx=6, pady=3)
            # A wrongly adopted transcript has to be undoable, so the button
            # is offered whenever a sidecar exists — including when it reads
            # as OK, which is exactly when a mis-pairing hides.
            if m.get("sidecar"):
                self._btn(r, "Un-assign",
                          lambda p=m["path"]: _unassign_one(p),
                          small=True).pack(side="right", padx=(0, 4), pady=3)

        def _render():
            _clear_inner()
            rep = state["report"]
            if rep is None:
                return
            if rep["pq"]:
                _sub_header("PULL QUOTES SESSIONS")
                for p in rep["pq"]:
                    r = tk.Frame(inner, bg=SURF)
                    r.pack(fill="x", pady=(2, 0))
                    tk.Label(r, text="{}  {}".format(
                        "OK" if p["ok"] else "REJECTED", p["token"]),
                        font=FL, bg=SURF, fg=SUCCESS if p["ok"] else ERR,
                        width=22, anchor="w").pack(side="left", padx=6, pady=4)
                    note = p["detail"] + ("   (no pulls use this token)"
                                          if p["unused"] else "")
                    tk.Label(r, text=note, font=FB, bg=SURF, fg=SUB, anchor="w",
                             wraplength=560, justify="left"
                             ).pack(side="left", fill="x", expand=True)

            _sub_header("PER TOKEN / VO PART")
            for row in rep["rows"]:
                box = tk.Frame(inner, bg=SURF)
                box.pack(fill="x", pady=(4, 0))
                hdr = tk.Frame(box, bg=SURF)
                hdr.pack(fill="x")
                tk.Label(hdr, text="✓" if row["free"] else "✗",
                         font=FL, bg=SURF,
                         fg=SUCCESS if row["free"] else WARN, width=3
                         ).pack(side="left", padx=(6, 0), pady=4)
                tk.Label(hdr, text=row["label"], font=FL, bg=SURF, fg=TEXT,
                         width=20, anchor="w").pack(side="left")
                tk.Label(hdr, text=row["sub"], font=FS, bg=SURF, fg=SUB,
                         width=10, anchor="w").pack(side="left")
                tk.Label(hdr, text=row["verdict"], font=FB, bg=SURF,
                         fg=SUB if row["free"] else WARN, anchor="w",
                         wraplength=460, justify="left"
                         ).pack(side="left", fill="x", expand=True, padx=(0, 6))
                for m in row["media"]:
                    _media_row(box, m)

            cost = sum(1 for r in rep["rows"] if not r["free"])
            tot  = len(rep["rows"])
            if cost:
                status.config(
                    text="{} of {} will reuse an existing transcript.  {} will "
                         "spend Whisper time — use “Locate transcript…” or "
                         "“Adopt from folder…” to point PostBridge at the "
                         "files it's missing.".format(tot - cost, tot, cost),
                    fg=WARN)
            else:
                status.config(
                    text="All {} will reuse an existing transcript. "
                         "Reconcile should be near-instant.".format(tot),
                    fg=SUCCESS)

        # ── Running the check ─────────────────────────────────────────────
        def _run():
            if state["busy"]:
                return
            state["busy"] = True
            _clear_inner()
            status.config(text="Checking…", fg=SUB)
            inp   = self._tc_collect_inputs()      # main thread — Tk vars
            quick = quick_var.get()

            def _worker():
                # Marshal every widget touch through self._ui (the main-thread
                # queue drained by _pump_ui).  self.after() from a worker
                # thread calls Tcl's createcommand off-thread -- the same
                # latent crash _log_line documents.
                def _status(text, fg):
                    def _do(text=text, fg=fg):
                        try:
                            if status.winfo_exists():
                                status.config(text=text, fg=fg)
                        except tk.TclError:
                            pass
                    self._ui(_do)
                try:
                    rep = self._tc_build_report(
                        inp, quick, progress=lambda m: _status(m, SUB))
                except Exception as e:
                    rep = None
                    _status("Check failed: {}".format(e), ERR)
                def _done():
                    state["busy"] = False
                    try:
                        if not win.winfo_exists():
                            return          # user closed it mid-check
                    except tk.TclError:
                        return
                    if rep is not None:
                        state["report"] = rep
                        _render()
                self._ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        # ── Adoption ──────────────────────────────────────────────────────
        def _adopt(media_path, src_path, silent=False):
            """Returns True when the transcript was adopted."""
            import transcript_check as tc
            words, blobs, err = tc.load_transcript_words(src_path)
            if err:
                if not silent:
                    messagebox.showerror(
                        "Can't use that file",
                        "{}\n\n{}".format(os.path.basename(src_path), err),
                        parent=win)
                return False
            warn = tc.adopt_warning(media_path, words)
            if warn and not messagebox.askyesno(
                    "Transcript may not match",
                    "{}\n\n{}\n\nAdopt it anyway?".format(warn, os.path.basename(
                        src_path)),
                    icon="warning", parent=win):
                return False
            ok, msg = tc.adopt_transcript(media_path, words, blobs)
            if not ok and not silent:
                messagebox.showerror("Adoption failed", msg, parent=win)
            return ok

        def _unassign_one(media_path):
            import transcript_check as tc
            if not messagebox.askyesno(
                    "Un-assign transcript?",
                    "Remove the transcript assigned to:\n\n{}\n\n"
                    "Only the sidecar is deleted — the media file and the "
                    "transcript it was adopted from are left alone.  Reconcile "
                    "will transcribe this file again unless you assign another "
                    "one.".format(os.path.basename(media_path)),
                    parent=win):
                return
            ok, msg = tc.remove_transcript(media_path)
            if not ok:
                messagebox.showerror("Could not un-assign", msg, parent=win)
                return
            _run()

        def _locate_one(media_path):
            src = filedialog.askopenfilename(
                parent=win,
                title="Transcript for {}".format(os.path.basename(media_path)),
                filetypes=[("PostBridge transcript",
                            "*.pb_transcript.json *.pb_session.json"),
                           ("JSON", "*.json"), ("All", "*.*")])
            if not src:
                return
            if _adopt(media_path, src):
                _run()

        def _adopt_folder():
            import transcript_check as tc
            rep = state["report"]
            if not rep:
                return
            missing = [m["path"] for r in rep["rows"] for m in r["media"]
                       if not m["ok"]]
            if not missing:
                messagebox.showinfo(
                    "Nothing missing",
                    "Every assigned file already has a usable transcript.",
                    parent=win)
                return
            folder = filedialog.askdirectory(
                parent=win, title="Folder containing the transcript files")
            if not folder:
                return
            cand = tc.find_candidates_in_folder(folder, missing)
            if not cand:
                messagebox.showinfo(
                    "No matches",
                    "No .pb_transcript.json or .pb_session.json in that folder "
                    "matches the filenames of the media still missing a "
                    "transcript.\n\nMatching is by filename stem — "
                    "INT_JORDAN.wav needs INT_JORDAN.pb_transcript.json.",
                    parent=win)
                return
            preview = "\n".join(
                "  {}  ←  {}".format(os.path.basename(k), os.path.basename(v))
                for k, v in list(cand.items())[:12])
            if len(cand) > 12:
                preview += "\n  …and {} more".format(len(cand) - 12)
            if not messagebox.askyesno(
                    "Adopt {} transcript{}?".format(
                        len(cand), "s" if len(cand) != 1 else ""),
                    "These transcripts will be stamped onto the matching "
                    "media so reconcile reuses them:\n\n{}\n\n"
                    "The original files are not moved or changed.".format(preview),
                    parent=win):
                return
            n = sum(1 for mp, sp in cand.items() if _adopt(mp, sp, silent=True))
            messagebox.showinfo(
                "Adopted",
                "{} of {} transcript{} adopted.".format(
                    n, len(cand), "s" if len(cand) != 1 else ""),
                parent=win)
            _run()

        # ── Footer ────────────────────────────────────────────────────────
        self._btn(foot, "ADOPT FROM FOLDER…", _adopt_folder,
                  small=True).pack(side="left")
        self._btn(foot, "RE-CHECK", _run, small=True).pack(side="left", padx=8)
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        qk = tk.Label(foot, text="☐", font=(_SANS, 15), bg=BG, fg=SUB,
                      cursor="hand2", padx=4)
        qk.pack(side="right", padx=(0, 6))
        ql = tk.Label(foot, text="Quick (skip SHA-256)", font=FB, bg=BG, fg=SUB,
                      cursor="hand2")
        ql.pack(side="right", padx=(0, 2))

        def _toggle_quick(_e=None):
            quick_var.set(not quick_var.get())
            on = quick_var.get()
            qk.config(text="☑" if on else "☐", fg=ACCENT if on else SUB)
            _run()
        qk.bind("<Button-1>", _toggle_quick)
        ql.bind("<Button-1>", _toggle_quick)

        _run()

    def _step5(self):
        self._clear()
        is_session = (self.workflow == "script_session")

        # Default to AAF for the unified Script → Session workflow
        if is_session and not self._export_fmt:
            self._export_fmt = "aaf"

        is_aaf = self._is_aaf_mode()
        fmt    = "AAF" if is_aaf else "XML"
        self._section("STEP 5 — EXPORT {}".format(fmt))

        # Format switcher row (only shown for script_session — lets user change their mind)
        if is_session:
            _sw_row = tk.Frame(self.body, bg=BG); _sw_row.pack(fill="x", pady=(0, 12))
            tk.Label(_sw_row, text="FORMAT", font=FL, bg=BG, fg=SUB,
                     width=26, anchor="w").pack(side="left")
            def _reswitch(f):
                self._export_fmt = f
                self.out_path.set("")
                self._step5()
            self._btn(_sw_row, "AAF", lambda: _reswitch("aaf"), small=True,
                      color=ACCENT if is_aaf else None).pack(side="left", padx=(0, 4))
            self._btn(_sw_row, "XML", lambda: _reswitch("xml"), small=True,
                      color=ACCENT if not is_aaf else None).pack(side="left")

        for lbl, var, wfn in [
            ("SEQUENCE NAME",
             self.seq_name,
             lambda r,v: tk.Entry(r, textvariable=v, font=FB,
                                  bg=SURF2, fg=TEXT, insertbackground=TEXT,
                                  relief="flat", bd=6, width=40)),
        ]:
            row = tk.Frame(self.body, bg=BG); row.pack(fill="x", pady=(0,8))
            tk.Label(row, text=lbl, font=FL, bg=BG, fg=SUB,
                     width=26, anchor="w").pack(side="left")
            wfn(row, var).pack(side="left")

        self._export_rate_row(self.body)

        ext = ".aaf" if is_aaf else ".xml"
        row3 = tk.Frame(self.body, bg=BG); row3.pack(fill="x", pady=(0,20))
        tk.Label(row3, text="SAVE {} TO".format(fmt), font=FL, bg=BG, fg=SUB,
                 width=26, anchor="w").pack(side="left")
        self._btn(row3, "BROWSE",
                  lambda: self._pick_out(ext), small=True).pack(side="right")
        path_ent = tk.Entry(row3, textvariable=self.out_path, font=FB,
                            bg=SURF2, fg=TEXT, insertbackground=TEXT,
                            relief="flat", bd=6)
        path_ent.pack(side="left", fill="x", expand=True, padx=(0, 8))
        path_ent.bind("<KeyRelease>", self._seq_from_out_path)

        # ── Clip-review panel: shows what will actually be exported ──────────
        # Segments are read live from self.results so any Step 4 edits
        # (in the Assembly's source view) are reflected here before the build starts.
        _EXPORTABLE = ("ok", "direct", "manual", "low_confidence", "snapped")
        _clip_rows = []
        for _r in getattr(self, "results", []):
            if _r.get("is_vo"):
                continue
            _st = _r.get("status", "")
            if _st not in _EXPORTABLE:
                continue
            _segs = _r.get("segments") or []
            if not _segs:
                continue
            # Check skip flag via _rv
            _rv_e = next((e for e in getattr(self, "_rv", [])
                          if e["res"] is _r), None)
            if _rv_e and _rv_e["skip_var"].get():
                continue
            _clip_rows.append(_r)

        if _clip_rows:
            _cr_hdr = tk.Frame(self.body, bg=BG)
            _cr_hdr.pack(fill="x", pady=(0, 2))
            tk.Label(_cr_hdr, text="CLIP REVIEW  —  verify edits before building",
                     font=FL, bg=BG, fg=SUB).pack(side="left")
            tk.Label(_cr_hdr, text="{} interview clips".format(len(_clip_rows)),
                     font=FS, bg=BG, fg=SUB).pack(side="right")

            _cr_frame = tk.Frame(self.body, bg=SURF,
                                 highlightbackground=BORDER, highlightthickness=1)
            _cr_frame.pack(fill="x", pady=(0, 12))

            _cr_canvas = tk.Canvas(_cr_frame, bg=SURF, height=min(160, len(_clip_rows) * 22 + 8),
                                   highlightthickness=0)
            _cr_sb = _SlimScrollbar(_cr_frame, command=_cr_canvas.yview)
            _cr_inner = tk.Frame(_cr_canvas, bg=SURF)
            _cr_canvas.create_window((0, 0), window=_cr_inner, anchor="nw")
            _cr_canvas.configure(yscrollcommand=_cr_sb.set)

            def _cr_resize(e, cv=_cr_canvas, fr=_cr_inner):
                cv.configure(scrollregion=cv.bbox("all"))
            _cr_inner.bind("<Configure>", _cr_resize)
            _cr_canvas.pack(side="left", fill="both", expand=True)
            _cr_sb.pack(side="right", fill="y")

            for _row_i, _r in enumerate(_clip_rows):
                _bg = SURF if _row_i % 2 == 0 else SURF3
                _segs = _r.get("segments") or []
                _in_s  = _segs[0][0]  if _segs else _r.get("rec_in_s",  0)
                _out_s = _segs[-1][1] if _segs else _r.get("rec_out_s", 0)
                _acc   = _r.get("_s4_accepted", False)
                _acc_col = SUCCESS if _acc else SUB
                _acc_txt = "\u2713" if _acc else "\u25cb"

                _rrow = tk.Frame(_cr_inner, bg=_bg)
                _rrow.pack(fill="x")
                tk.Label(_rrow, text="#{:03d}".format(_r.get("order", 0)),
                         font=FS, bg=_bg, fg=SUB, width=5, anchor="w").pack(side="left", padx=(6,0))
                tk.Label(_rrow, text=_r.get("token", "?"),
                         font=FL, bg=_bg, fg=ACCENT, width=14, anchor="w").pack(side="left")
                tk.Label(_rrow, text=_acc_txt,
                         font=FS, bg=_bg, fg=_acc_col, width=2).pack(side="left")
                tk.Label(_rrow, text="in: {:10.4f}s".format(_in_s),
                         font=("Courier New", 10), bg=_bg, fg=TEXT, anchor="w").pack(side="left", padx=(4,0))
                tk.Label(_rrow, text="out: {:10.4f}s".format(_out_s),
                         font=("Courier New", 10), bg=_bg, fg=TEXT, anchor="w").pack(side="left", padx=(4,0))
                if len(_segs) > 1:
                    tk.Label(_rrow, text="({} segs)".format(len(_segs)),
                             font=FS, bg=_bg, fg=WARN, anchor="w").pack(side="left", padx=(4,0))

        # A narrator's read: is every line of the script in the cut?
        try:
            self._coverage_panel(self.body)
        except Exception as _exc:
            print("Coverage panel failed: {}".format(_exc), file=sys.stderr)

        nav = tk.Frame(self.body, bg=BG); nav.pack(side="bottom", fill="x", pady=(8,0))
        self._btn(nav, "← BACK", self._step4).pack(side="left")
        self._btn(nav, "VIEW RECONCILE LOG", self._show_reconcile_log,
                  small=True).pack(side="left", padx=(12,0))
        self._btn(nav, "BUILD {}  →".format(fmt), self._build,
                  color=ACCENT).pack(side="right")

    def _pick_out(self, ext=".xml"):
        ftypes = [("AAF","*.aaf"),("All","*.*")] if ext == ".aaf" \
            else [("XML","*.xml"),("All","*.*")]
        p = filedialog.asksaveasfilename(
            title="Save {}".format(ext.upper().strip(".")),
            defaultextension=ext,
            filetypes=ftypes,
            initialfile=self._export_file_stem() + ext,
            **self._export_initial_dir())
        if p:
            self.out_path.set(p)
            self._seq_from_out_path()

    # ── What the export is called ─────────────────────────────────────────
    # The episode's name when the script is the episode's, the script's own
    # title (or file name) otherwise -- never a generic "roughcut".

    def _export_episode(self):
        """The open episode, when the script on screen is its script."""
        ep = getattr(self, "_ep", None)
        try:
            if ep and self._ep_stage_showing() == "script_session":
                return ep
        except Exception:
            pass
        return None

    def _export_base_name(self):
        ep = self._export_episode()
        title = ((ep or {}).get("title") or "").strip()
        if title:
            return title
        script = getattr(self, "_script_path", None) or ""
        return (getattr(self, "doc_title", "") or "").strip() \
            or os.path.splitext(os.path.basename(script))[0] or "roughcut"

    def _export_file_stem(self):
        """The file name the save dialog offers: the sequence name as it
        stands (so a retyped one carries over), made safe for a file."""
        name = self.seq_name.get().strip() \
            or "{} (AUTO)".format(self._export_base_name())
        name = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .")
        return name or "roughcut"

    # ── The export's sample rate ──────────────────────────────────────────
    # The recordings' own unless one is chosen on the export screen.  It is
    # never guessed: an export that could not read the recordings (their
    # folder had been renamed) took 44.1 kHz and resampled a 48 kHz read
    # without a word.

    _RATE_MATCH = "Same as the recordings"

    def _export_rate_files(self, extra=()):
        """Every file this cut's audio could come from."""
        out = [p for p in extra if p]
        for r in getattr(self, "results", None) or []:
            out.append(r.get("source_audio"))
            out.append(r.get("export_source"))
            for td in r.get("takes_data") or []:
                if isinstance(td, dict):
                    out.append(td.get("apath"))
        for takes in (getattr(self, "_vo_takes_by_part", None) or {}).values():
            for t in takes or []:
                if isinstance(t, dict):
                    out.append(t.get("apath"))
        try:
            for paths in self._pool.get_interview_assets().values():
                out.extend(paths)
        except Exception:
            pass
        return [p for p in out if p]

    def _export_rate_choice(self):
        """The rate chosen on the export screen, or None for the
        recordings' own."""
        try:
            sr = int(self._prefs.get("export_sr") or 0)
        except (TypeError, ValueError):
            sr = 0
        return sr if sr in engines.EXPORT_RATES else None

    def _export_rate(self, extra=()):
        """The rate to export at, or None when none was chosen and the
        recordings' could not be read."""
        return self._export_rate_choice() or engines.media_sample_rate(
            self._export_rate_files(extra))

    def _export_rate_unknown(self):
        messagebox.showwarning(
            "Sample rate unknown",
            "PostBridge couldn't read the sample rate of this cut's "
            "recordings. They may have been moved or renamed since they "
            "were matched.\n\nChoose a sample rate on the export screen, or "
            "put the recordings back, and export again.", parent=self)

    def _export_rate_row(self, parent):
        """SAMPLE RATE on the export screen: the recordings' own, or one
        chosen; and beside it what the recordings are."""
        row = tk.Frame(parent, bg=BG); row.pack(fill="x", pady=(0, 8))
        tk.Label(row, text="SAMPLE RATE", font=FL, bg=BG, fg=SUB,
                 width=26, anchor="w").pack(side="left")
        names = {engines.rate_label(sr): sr for sr in engines.EXPORT_RATES}
        chosen = self._export_rate_choice()
        var = tk.StringVar(value=engines.rate_label(chosen) if chosen
                           else self._RATE_MATCH)
        dd = _FlatDropdown(row, textvariable=var, width=24,
                           values=[self._RATE_MATCH] + list(names))
        dd.pack(side="left")
        note = tk.Label(row, text="", font=FB, bg=BG, fg=SUB, anchor="w")
        note.pack(side="left", padx=(12, 0))
        found = [None, False]                 # the recordings' rate, read yet

        def _say():
            try:
                if not note.winfo_exists():
                    return
            except tk.TclError:
                return
            sr, pick = found[0], names.get(var.get())
            if not found[1]:
                note.config(text="reading the recordings…", fg=SUB)
            elif sr is None:
                note.config(
                    text="The recordings' rate can't be read" + (
                        "." if pick else ": choose one to export."),
                    fg=SUB if pick else WARN)
            elif pick and pick != sr:
                note.config(text="The recordings are {}: the audio will be "
                                 "converted.".format(engines.rate_label(sr)),
                            fg=WARN)
            else:
                note.config(text="The recordings are {}.".format(
                    engines.rate_label(sr)), fg=SUB)

        def _picked(_e=None):
            self._prefs["export_sr"] = names.get(var.get()) or 0
            self._save_prefs()
            _say()
        dd.bind("<<ComboboxSelected>>", _picked)

        files = self._export_rate_files()

        def _read():
            try:
                sr = engines.media_sample_rate(files)
            except Exception:
                sr = None
            def _got():
                found[0], found[1] = sr, True
                _say()
            self._ui(_got)
        _say()
        threading.Thread(target=_read, daemon=True).start()
        self._export_rate_var, self._export_rate_picked = var, _picked

    def _export_initial_dir(self):
        """The save dialog opens in the episode's folder, when there is one."""
        ep = self._export_episode()
        root = (ep or {}).get("root")
        return {"initialdir": root} if root and os.path.isdir(root) else {}

    def _seq_from_out_path(self, _e=None):
        """The sequence takes the save file's name; it can still be retyped."""
        name = os.path.splitext(os.path.basename(self.out_path.get()))[0]
        if name:
            self.seq_name.set(name)

    def _collect_export_inputs(self):
        """Snapshot the export inputs on the main thread: the edited result
        list (IGNOREd / unusable rows dropped), interview assets with any
        re-reconcile source overrides applied, VO bins, and every media path
        for probing.  Shared by the full build and single-pull export so
        both lay out the timeline identically."""
        # Build a lookup keyed by object id so we can match Step 4 row data
        # (skip_var, accepted_flag) back to their result dicts.
        rv_by_id = {id(r["res"]): r for r in getattr(self, "_rv", [])}

        edited = []
        for res in self.results:
            st    = res.get("status", "")
            segs  = res.get("segments") or []
            is_vo = res.get("is_vo", False)

            rv_e  = rv_by_id.get(id(res))

            # User marked this clip IGNORE in the Step 4 review screen.
            if rv_e and rv_e["skip_var"].get():
                continue

            # BUILD_UNUSABLE semantic: no transcript, no data to place.
            # More permissive than engines._TERMINAL_SKIP_STATUSES (which
            # also drops no_match / error) because manually-accepted
            # no_match / error rows have already been promoted to "manual"
            # in _accept, so any remaining no_match / error row is one
            # the user chose not to accept — engines will drop it at
            # build time anyway.
            if st in ("no_file", "cancelled", "extract_failed", "no_transcript"):
                continue

            if is_vo:
                edited.append(res)
                continue

            clean_segs, _gaps = engines.kept_segments(segs, res.get("seg_gaps"))

            if not clean_segs:
                continue

            res = dict(res)
            res["segments"]  = clean_segs
            if res.get("seg_gaps"):
                res["seg_gaps"] = _gaps[1:]   # still one per join
            res["rec_in_s"]  = clean_segs[0][0]
            res["rec_out_s"] = clean_segs[-1][1]
            edited.append(res)

        int_assets = self._pool.get_interview_assets()

        # If any token was re-reconciled or had its export source fixed, make sure
        # the correct file is first — the pool still points to the originals.
        # The chosen file leads; all other pool files (including the host/Jordan
        # track) are preserved in their original order behind it.
        # Skip any override that points at a transient mix WAV (these live in
        # the OS temp folder and must never reach the export).
        for _tok, _fp in getattr(self, "_rereconcile_src_override", {}).items():
            if not _fp:
                continue
            if os.path.basename(_fp).startswith("_pb_mix_"):
                continue
            existing = int_assets.get(_tok, [])
            others   = [p for p in existing if p != _fp]
            int_assets[_tok] = [_fp] + others

        # ── Per-pull source files ─────────────────────────────────────────
        # A pull can be pointed at different audio than its token's files
        # (REASSIGN "This pull only", cross-token ADOPT).  The builders
        # otherwise export from int_assets[token] — the token's file at the
        # pull's timecodes, i.e. the wrong audio.  Rows without the explicit
        # export_source still count when their source_audio is a pool file
        # assigned to a DIFFERENT token: nothing but a user reassign puts one
        # there (reconcile uses the token's own file or a cache mix WAV).
        # The chosen file leads; the rest of its owning token's files (the
        # host side of the same recording) follow it onto their tracks.
        def _norm(p):
            return os.path.normcase(os.path.abspath(p)) if p else ""
        _owner = {}
        for _tok, _paths in int_assets.items():
            for _p in _paths:
                _owner.setdefault(_norm(_p), _tok)
        for r in edited:
            if r.get("is_vo"):
                continue
            src = r.get("export_source") or ""
            if not src:
                _sa = r.get("source_audio") or ""
                _own = {_norm(p) for p in int_assets.get(r.get("token", ""), [])}
                if _norm(_sa) in _owner and _norm(_sa) not in _own:
                    src = _sa
            if not src or os.path.basename(src).startswith("_pb_mix_"):
                continue
            _otok = _owner.get(_norm(src))
            _rest = [p for p in int_assets.get(_otok, [])
                     if _norm(p) != _norm(src)] if _otok else []
            r["_export_paths"] = [src] + _rest
            r["_export_token"] = _otok

        # ── A recording shared between tokens ─────────────────────────────
        # It is cut that much further into its file: each pull carries the
        # starts of the token whose files it exports from.
        _spans = self._pool.get_spans() if hasattr(self._pool, "get_spans") else {}
        self._tok_spans = _spans
        for r in edited:
            if r.get("is_vo"):
                continue
            _sp = _spans.get(r.pop("_export_token", None) or r.get("token", ""))
            r.pop("_starts", None)              # never one from an earlier pool
            if _sp:
                r["_starts"] = {k: v[0] for k, v in _sp.items() if v[0] > 0}

        # ── Matched in other audio than the files being cut ───────────────
        # A token whose transcript came from copies of its recordings (a
        # Pull Quotes session made from MP3s of them) is on the copies'
        # clock: its files are cut that much earlier or later.
        _lags, _notes = engines.export_decode_lags(
            edited, int_assets, self.__dict__.setdefault("_decode_lags", {}))
        _said = self.__dict__.setdefault("_decode_lag_notes", {})
        for _tok, _note in _notes.items():
            if _said.get(_tok) != _note:
                _said[_tok] = _note
                try:                    # said once, in the run log
                    self._log_line("  " + _note, INFO)
                except Exception:
                    pass
        for r in edited:
            _lag = 0.0 if r.get("is_vo") else _lags.get(r.get("token", ""), 0.0)
            if _lag:
                _st = dict(r.get("_starts") or {})
                for _p in r.get("_export_paths") or int_assets.get(r.get("token", ""), []):
                    _k = engines.span_key(_p)
                    _st[_k] = _st.get(_k, 0.0) + _lag
                r["_starts"] = _st

        try:
            vo_bin_data = {pi: vb for pi, vb in self.vo_bins.items()}
        except Exception:
            vo_bin_data = {}

        all_paths = []
        for paths in int_assets.values():
            all_paths.extend(paths)
        for vb in vo_bin_data.values():
            if hasattr(vb, "_audios"):
                all_paths.extend(vb._audios)
            elif hasattr(vb, "get_audio") and vb.get_audio():
                all_paths.append(vb.get_audio())
            if hasattr(vb, "_videos"):
                all_paths.extend(vb._videos)
            elif hasattr(vb, "get_video") and vb.get_video():
                all_paths.append(vb.get_video())

        return edited, int_assets, vo_bin_data, all_paths

    def _export_single_pull(self, res):
        """Build an AAF holding just one Step 4 pull, placed at the timeline
        position and on the track it gets in a full export — so a single
        corrected pull can be dropped into an already-built session."""
        if not engines.HAS_AAF:
            messagebox.showerror("AAF unavailable",
                                 "pyaaf2 is not installed. Run: pip install pyaaf2")
            return
        edited, int_assets, vo_bin_data, all_paths = self._collect_export_inputs()
        order = res.get("order")
        if not self._export_sides_ok([r for r in edited if r.get("order") == order],
                                     int_assets):
            return
        if not any(r.get("order") == order for r in edited):
            messagebox.showwarning(
                "Can't export this pull",
                "This pull is IGNORED or has nothing to place "
                "(no file / transcript / segments).")
            return

        seq_name = self.seq_name.get() or self._export_base_name()
        tok      = "VO" if res.get("is_vo") else (res.get("token") or "pull")
        # A fresh name per export.  Re-importing a re-exported AAF from the
        # same path into Pro Tools gave the audio of the FIRST export there
        # (a fixed pull kept coming in as its old source file).  No "#"
        # either — it is the URL fragment character in AAF media locators.
        safe     = re.sub(r'[\\/:*?"<>|#]+', "_",
                          "{} - {} pull {} {}".format(
                              seq_name, tok, order,
                              time.strftime("%H%M%S"))).strip()
        init_dir = os.path.dirname(self.out_path.get()) if self.out_path.get() else None
        out_path = filedialog.asksaveasfilename(
            title="Export this pull as AAF",
            defaultextension=".aaf", initialfile=safe + ".aaf",
            initialdir=init_dir or None,
            filetypes=[("AAF", "*.aaf")])
        if not out_path:
            return

        gap_secs = self.gap_var.get()
        fade_secs = self._fade_defaults()
        parts    = list(self.parts)
        vo_takes = dict(getattr(self, "_vo_takes_by_part", {}))
        export_sr = self._export_rate(all_paths)
        if not export_sr:
            self._export_rate_unknown()
            return

        win = tk.Toplevel(self)
        win.title("Exporting pull")
        win.configure(bg=BG)
        win.transient(self)
        win.resizable(False, False)
        lbl = tk.Label(win, text="Starting…", font=FB, bg=BG, fg=SUB,
                       wraplength=420, justify="center")
        lbl.pack(padx=24, pady=20)

        def _set_status(msg):
            self._ui(lambda m=msg: lbl.winfo_exists() and lbl.config(text=m))

        def _done(err=None):
            try:
                win.destroy()
            except Exception:
                pass
            if err:
                messagebox.showerror("Pull export failed", str(err))
            else:
                messagebox.showinfo(
                    "Pull exported",
                    "{} #{} exported to:\n{}\n\nIt sits at the same timeline "
                    "position and track as in the full export (using the "
                    "current gap setting of {:g}s).".format(
                        tok, order, out_path, gap_secs))

        def _worker():
            try:
                _set_status("Probing media settings…")
                _w, _h, seq_fps, _sr = engines.probe_media_settings(
                    [p for p in all_paths if p])
                seq_sr = export_sr
                engines.build_aaf(
                    edited, int_assets, vo_bin_data, parts,
                    seq_name, gap_secs,
                    seq_fps=seq_fps, seq_sr=seq_sr,
                    vo_takes_with_offset=vo_takes,
                    out_path=out_path,
                    progress_cb=_set_status,
                    only_orders={order},
                    fade_secs=fade_secs)
                self._ui(_done)
            except Exception as e:
                self._ui(lambda e=e: _done(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _export_sides_ok(self, edited, int_assets):
        """A token matched in a mix of its recordings that has since lost one
        from Step 2 would export without that side: say so first."""
        short = engines.tokens_short_of_their_match(
            edited, int_assets, getattr(self, "_tok_spans", None))
        if not short:
            return True
        lines = "\n".join("{}:  {}".format(tok, ", ".join(
            os.path.basename(p) for p in files) or "no files")
            for tok, files in sorted(short.items()))
        return messagebox.askyesno(
            "A side may be missing",
            "These were matched in a mix of their recordings that Step 2 no "
            "longer gives them all of, so the export would leave a side "
            "out.  What Step 2 gives them now:\n\n{}\n\nTo put it back, add "
            "the missing recording in Step 2 and assign it to the token.  "
            "(This also shows if a recording has changed on disk since it "
            "was matched.)\n\nExport anyway?".format(lines),
            default="no", parent=self)

    def _build(self):
        if not self.out_path.get():
            messagebox.showwarning("No Path", "Choose a save location first.")
            return

        edited, int_assets, vo_bin_data, all_paths = self._collect_export_inputs()
        if not self._export_sides_ok(edited, int_assets):
            return

        seq_name = self.seq_name.get()
        gap_secs = self.gap_var.get()
        fade_secs = self._fade_defaults()
        out_path = self.out_path.get()
        is_aaf   = self._is_aaf_mode()
        fmt      = "AAF" if is_aaf else "XML"
        parts    = list(self.parts)
        vo_takes = dict(getattr(self, "_vo_takes_by_part", {}))
        export_sr = self._export_rate(all_paths)
        if not export_sr:
            self._export_rate_unknown()
            return
        self._export_sr_used = export_sr
        # An AAF is never written over: Pro Tools brings a re-exported one
        # in as its first export (engines.fresh_aaf_path).
        self._export_renamed_from = None
        if is_aaf:
            _fresh = engines.fresh_aaf_path(out_path)
            if _fresh != out_path:
                self._export_renamed_from = os.path.basename(out_path)
                out_path = _fresh
                self.out_path.set(out_path)

        # ── Replace step UI with a live progress screen ───────────────────────
        self._clear()
        self._section("STEP 5 — BUILDING {}".format(fmt))
        tk.Frame(self.body, bg=BG, height=30).pack()

        pbar = ttk.Progressbar(self.body, mode="indeterminate", length=520)
        pbar.pack(pady=(0, 14), padx=60)
        pbar.start(40)   # 40 ms tick → smooth bounce

        status_lbl = tk.Label(self.body, text="Starting…",
                              font=FB, bg=BG, fg=SUB,
                              wraplength=600, justify="center")
        status_lbl.pack()

        cancel_evt = threading.Event()
        def _confirm_cancel_sync():
            if messagebox.askyesno("Cancel sync detection?",
                                   "Stop sync detection for this source?",
                                   default="no"):
                cancel_evt.set()
        cancel_btn = self._btn(self.body, "CANCEL", _confirm_cancel_sync, small=True)
        cancel_btn.pack(pady=(20, 0))

        def _set_status(msg):
            """Thread-safe status update."""
            self._ui(lambda m=msg: status_lbl.config(text=m))

        def _disable_cancel():
            try:
                cancel_btn.unbind("<Button-1>")
                cancel_btn.config(fg=SUB)
            except Exception:
                pass

        # ── Background worker ─────────────────────────────────────────────────
        def _worker():
            try:
                _t_build_start = time.perf_counter()

                # ── Write a pre-build diagnostic snapshot (dev only) ─────────
                # Shows exactly what segments will be sent to build_aaf/build_xml.
                # Saved next to the output file as <name>_build_debug.json.
                if DEV_DIAGNOSTIC:
                    _debug_path = os.path.splitext(out_path)[0] + "_build_debug.json"
                    try:
                        _debug_clips = []
                        for _r in edited:
                            _td_dbg = None
                            if _r.get("is_vo"):
                                _td_raw = _r.get("takes_data") or []
                                _bi     = _r.get("best_take_index", 0)
                                _td_dbg = {
                                    "n_takes":   len(_td_raw),
                                    "best_i":    _bi,
                                    "best_apath": (_td_raw[_bi].get("apath") if _bi < len(_td_raw) else None),
                                    "best_segs":  ([list(s) for s in (_td_raw[_bi].get("segments") or [])]
                                                   if _bi < len(_td_raw) else None),
                                }
                            _debug_clips.append({
                                "order":    _r.get("order"),
                                "token":    _r.get("token"),
                                "status":   _r.get("status"),
                                "is_vo":    _r.get("is_vo", False),
                                "rec_in_s": _r.get("rec_in_s"),
                                "rec_out_s":_r.get("rec_out_s"),
                                "segments": [list(s) for s in (_r.get("segments") or [])],
                                "n_segs":   len(_r.get("segments") or []),
                                "takes_data_dbg": _td_dbg,
                            })
                        # Also dump int_assets and rereconcile_src_override so
                        # we can post-mortem any source-file leak (e.g. a temp
                        # mix WAV ending up in the AAF).
                        _debug_payload = {
                            "clips":      _debug_clips,
                            "int_assets": {tok: list(paths)
                                           for tok, paths in int_assets.items()},
                            "rereconcile_src_override":
                                dict(getattr(self, "_rereconcile_src_override", {}) or {}),
                        }
                        with open(_debug_path, "w", encoding="utf-8") as _df:
                            json.dump(_debug_payload, _df, indent=2)
                    except Exception:
                        pass

                _set_status("Probing media settings… ({} clips, {} with edits)".format(
                    len(edited),
                    sum(1 for _r in edited if _r.get("status") in self.SUCCESS_STATUSES)))
                seq_w, seq_h, seq_fps, _sr = engines.probe_media_settings(
                    [p for p in all_paths if p])
                seq_sr = export_sr

                _no_channels = []
                _pm_failed = []
                if is_aaf:
                    _, skipped = engines.build_aaf(
                        edited, int_assets, vo_bin_data, parts,
                        seq_name, gap_secs,
                        seq_fps=seq_fps, seq_sr=seq_sr,
                        vo_takes_with_offset=vo_takes,
                        out_path=out_path,
                        progress_cb=_set_status,
                        cancel_event=cancel_evt,
                        fade_secs=fade_secs)
                    report_path = None
                else:
                    _pm_made, _pm_failed = engines.make_premiere_copies(
                        [p for p in all_paths if p],
                        progress_cb=_set_status, cancel_event=cancel_evt)
                    _set_status("Building XML…")
                    xmeml, skipped = engines.build_xml(
                        edited, int_assets, vo_bin_data, parts,
                        seq_name, gap_secs,
                        seq_w=seq_w, seq_h=seq_h,
                        seq_fps=seq_fps, seq_sr=seq_sr,
                        vo_takes_with_offset=vo_takes)
                    _set_status("Writing XML file…")
                    engines.write_xml(xmeml, out_path)
                    _no_channels = engines.channels_unknown(xmeml)
                    _set_status("Generating report…")
                    _, report_path = engines.generate_report(
                        edited, skipped, parts, seq_name, out_path)

                _build_total_s = time.perf_counter() - _t_build_start
                _set_status("{} build complete in {}  ({} clips, {} skipped)".format(
                    fmt, self._fmt_duration(_build_total_s),
                    len(edited), len(skipped)))

                n_inc  = len(edited)
                n_skip = len(skipped)

                # Write diagnostic snapshot alongside the export (dev only)
                if DEV_DIAGNOSTIC:
                    try:
                        dp = self._diagnostic_path()
                        if dp:
                            _diag = self._build_diagnostic()
                            with open(dp, "w", encoding="utf-8") as _ddf:
                                json.dump(_diag, _ddf, indent=2)
                    except Exception:
                        pass

                def _finish():
                    pbar.stop()
                    _disable_cancel()
                    self._done(n_inc, n_skip, report_path)
                    if _no_channels:
                        messagebox.showwarning(
                            "Audio channels unknown",
                            engines.channels_unknown_warning(_no_channels))
                    if _pm_failed:
                        messagebox.showwarning(
                            "Video Premiere can't open",
                            engines.premiere_copy_warning(_pm_failed))
                self._ui(_finish)

            except engines.BuildCancelled:
                def _on_cancel():
                    pbar.stop()
                    _disable_cancel()
                    self._step5()   # return user to config screen
                self._ui(_on_cancel)

            except Exception as exc:
                err = str(exc)

                def _on_err():
                    pbar.stop()
                    _disable_cancel()
                    messagebox.showerror("Build Error", err)
                    self._step5()   # return user to config screen
                self._ui(_on_err)

        threading.Thread(target=_worker, daemon=True).start()

    def _done(self, included, skipped, report_path=None):
        self._clear()
        fmt = "AAF" if self._is_aaf_mode() else "XML"
        tk.Frame(self.body, bg=BG, height=40).pack()
        tk.Label(self.body, text="✓",
                 font=("Courier New",52,"bold"), bg=BG, fg=SUCCESS).pack()
        tk.Label(self.body, text="{} EXPORTED".format(fmt),
                 font=FL, bg=BG, fg=TEXT).pack(pady=(6,2))
        tk.Label(self.body, text=self.out_path.get(),
                 font=FB, bg=BG, fg=SUB).pack()
        if report_path:
            tk.Label(self.body, text="Report: {}".format(report_path),
                     font=FB, bg=BG, fg=SUB).pack(pady=(2,0))
        tk.Frame(self.body, bg=BG, height=16).pack()

        card = tk.Frame(self.body, bg=SURF,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(padx=60, fill="x")
        for lbl, val in [
            ("Clips in timeline", str(included)),
            ("Skipped",          str(skipped)),
            ("Parts / markers",  str(len(self.parts))),
            ("Sample rate",      engines.rate_label(self._export_sr_used)
             if getattr(self, "_export_sr_used", None) else "—"),
        ]:
            r = tk.Frame(card, bg=SURF); r.pack(fill="x", padx=16, pady=3)
            tk.Label(r, text="{:<22}".format(lbl),
                     font=FB, bg=SURF, fg=SUB).pack(side="left")
            tk.Label(r, text=val, font=FB, bg=SURF, fg=TEXT).pack(side="left")
        tk.Frame(card, bg=BG, height=8).pack()
        if fmt == "AAF" and getattr(self, "_export_renamed_from", None):
            tk.Label(self.body, font=FB, bg=BG, fg=INFO, wraplength=760,
                     justify="center",
                     text="Saved as a new file, “{}”: “{}” was already there, "
                          "and Pro Tools brings a re-exported AAF in as the one "
                          "it imported before. Import this one.".format(
                              os.path.basename(self.out_path.get()),
                              self._export_renamed_from)).pack(pady=(8, 0))
        if fmt == "AAF":
            # Session Converter's import check starts from this one.
            self._pt_check_remember(self.out_path.get())
        tk.Frame(self.body, bg=BG, height=20).pack()
        nav = tk.Frame(self.body, bg=BG); nav.pack()
        self._btn(nav, "← BACK", self._step5).pack(side="left", padx=(0, 10))
        self._btn(nav, "START NEW EPISODE", self._reset).pack(side="left")

    # ── Did Pro Tools make what the AAF asked for? ────────────────────────────
    # The check lives on the Session Converter screen (_pt_check_card).  It
    # is about one AAF: the last one built here, until another is chosen.
    def _pt_check_remember(self, aaf_path):
        """An AAF was just built: the check starts from it."""
        if aaf_path and aaf_path.lower().endswith(".aaf"):
            self._prefs["last_aaf"] = os.path.normpath(aaf_path)
            self._save_prefs()

    def _pt_check_card(self, parent):
        """Reads the Pro Tools session an AAF was imported into and says
        whether every clip came in from the right file."""
        var = self._pt_check_var = tk.StringVar(
            value=self._prefs.get("last_aaf", ""))
        card = tk.Frame(parent, bg=SURF, highlightbackground=BORDER,
                        highlightthickness=1)
        card.pack(fill="x", pady=(14, 0))
        inner = tk.Frame(card, bg=SURF)
        inner.pack(fill="x", padx=24, pady=18)
        row = tk.Frame(inner, bg=SURF)
        row.pack(side="right", padx=(20, 0))
        tk.Label(inner, text="Check a Pro Tools import", font=FBT, bg=SURF,
                 fg=TEXT, anchor="w").pack(fill="x")
        tk.Label(inner, font=FB, bg=SURF, fg=SUB, anchor="w", justify="left",
                 wraplength=900,
                 text="After importing an AAF into Pro Tools, save the "
                      "session, then check here that every clip came in from "
                      "the file the AAF named.").pack(fill="x", pady=(4, 0))
        which = tk.Label(inner, font=FB, bg=SURF, fg=SUB, anchor="w",
                         justify="left", wraplength=900)
        which.pack(fill="x", pady=(4, 0))
        out = tk.Label(inner, font=FB, bg=SURF, fg=SUB, anchor="w",
                       justify="left", wraplength=900)
        out.pack(fill="x", pady=(4, 0))

        def _named(*_a):
            if which.winfo_exists():
                which.config(text="AAF: {}".format(var.get())
                             if var.get() else "No AAF chosen yet.")
        var.trace_add("write", _named)
        _named()

        def _pick():
            at = os.path.dirname(var.get())
            p = filedialog.askopenfilename(
                title="The AAF that was imported",
                initialdir=at if os.path.isdir(at) else None,
                filetypes=[("AAF", "*.aaf")])
            if p:
                var.set(os.path.normpath(p))
                out.config(text="")
        self._btn(row, "CHECK PRO TOOLS IMPORT",
                  lambda: self._pt_check_run(var.get(), out, var=var),
                  small=True).pack(side="left", padx=(0, 8))
        self._btn(row, "CHOOSE AAF…", _pick,
                  small=True).pack(side="left", padx=(0, 8))
        self._btn(row, "CHOOSE SESSION…",
                  lambda: self._pt_check_choose(var.get(), out, var=var),
                  small=True).pack(side="left")
        return out

    def _pt_check_aaf(self, aaf_path, var=None):
        """The AAF, wherever it is now: where it was built, where a
        renamed folder took it, or where the user says.  "" if given up."""
        import pt_check
        var = var if var is not None else self.out_path
        if aaf_path and os.path.isfile(aaf_path):
            return aaf_path
        found = pt_check.relocate(aaf_path) if aaf_path else None
        if not (found and os.path.isfile(found)):
            if aaf_path:
                messagebox.showinfo(
                    "Find the AAF",
                    "The AAF is no longer at\n{}\n\nChoose where it is now."
                    .format(aaf_path))
            found = filedialog.askopenfilename(
                title="The AAF that was imported",
                filetypes=[("AAF", "*.aaf")])
        if found:
            found = os.path.normpath(found)
            var.set(found)                  # the screen follows it
        return found or ""

    def _pt_check_choose(self, aaf_path, out, var=None):
        aaf_path = self._pt_check_aaf(aaf_path, var)
        if not aaf_path:
            return
        ptx = filedialog.askopenfilename(
            title="The Pro Tools session this AAF was imported into",
            initialdir=os.path.dirname(aaf_path) or None,
            filetypes=[("Pro Tools session", "*.ptx")])
        if ptx:
            self._pt_check_run(aaf_path, out, ptx, var=var)

    def _pt_check_run(self, aaf_path, out, ptx=None, var=None):
        """Run the check off the UI thread and write the answer into out."""
        import pt_check
        import ptx_reader

        def _show(text, colour):
            self._ui(lambda: out.winfo_exists() and
                     out.config(text=text, fg=colour))

        aaf_path = self._pt_check_aaf(aaf_path, var)
        if not aaf_path:
            _show("The AAF wasn't found.", ERR)
            return
        _show("Reading the Pro Tools session…", SUB)

        def _worker():
            try:
                path = ptx or pt_check.find_session_near(aaf_path)
                if not path:
                    _show("No Pro Tools session near this AAF has imported "
                          "it yet. Import it, save the session, and check "
                          "again — or choose the session.", WARN)
                    return
                rep = pt_check.check_import(aaf_path, path)
            except ptx_reader.PtxError as exc:
                _show("That session couldn't be read: {}".format(exc), ERR)
                return
            except Exception as exc:
                _show("The check failed: {}".format(exc), ERR)
                return
            text = pt_check.lines(rep)
            try:
                saved = time.strftime(
                    "%b %d %H:%M", time.localtime(os.path.getmtime(path)))
            except OSError:
                saved = "?"
            text.append("Read {} (saved {}).".format(
                os.path.basename(path), saved))
            if not rep.names_aaf:
                text.append("That session doesn't list this AAF as its "
                            "last import.")
            colour = ERR if not rep.ok else \
                SUCCESS if rep.names_aaf else WARN
            _show("\n".join(text), colour)

        threading.Thread(target=_worker, daemon=True).start()


    # ── Script Formatter workflow ─────────────────────────────────────────────

    def _script_formatter(self):
        """Standalone script builder: token chips, [PART]/[VO]/[TOKEN] block copiers,
        format reference cheat sheet, and AI prompt copier."""
        self._clear()
        self._sf_tokens = []

        # ── Header ────────────────────────────────────────────────────────────
        hdr_row = tk.Frame(self.body, bg=BG)
        hdr_row.pack(fill="x", pady=(16, 4))
        self._btn(hdr_row, "\u2190 Back", self._home, small=True).pack(side="left")
        tk.Label(hdr_row, text="Script Formatter", font=FBT,
                 bg=BG, fg=TEXT).pack(side="left", padx=20)

        sf = self._scroll_frame(self.body)

        # ── Card helper ───────────────────────────────────────────────────────
        def _card(title):
            outer = tk.Frame(sf, bg=SURF,
                             highlightbackground=BORDER, highlightthickness=1)
            outer.pack(fill="x", pady=(0, 14))
            tk.Frame(outer, bg=ACCENT, width=4).pack(side="left", fill="y")
            inner = tk.Frame(outer, bg=SURF)
            inner.pack(fill="x", padx=20, pady=16, side="left", expand=True)
            tk.Label(inner, text=title.upper(),
                     font=("Courier New", 9, "bold"),
                     bg=SURF, fg=SUB).pack(anchor="w", pady=(0, 10))
            return inner

        # ── Copy-with-feedback row helper ──────────────────────────────────
        def _copy_row(parent, label, get_text):
            row = tk.Frame(parent, bg=SURF)
            row.pack(fill="x", pady=(10, 0))
            fb = tk.Label(row, text="", font=FB, bg=SURF, fg=SUCCESS)
            fb.pack(side="right", padx=4)
            def _do():
                t = get_text()
                if not t:
                    return
                self.clipboard_clear()
                self.clipboard_append(t)
                fb.config(text="\u2713 Copied!")
                fb.after(2000, lambda: fb.config(text=""))
            self._btn(row, label, _do, small=True).pack(side="left")

        # Shared pull state
        _pull_text    = [""]
        _pull_tok_var = tk.StringVar()

        # ═════════════════════════════════════════════════════════════════════
        # SECTION 0 — Format Reference + AI Prompt
        # ═════════════════════════════════════════════════════════════════════
        ref_inner = _card("Script Format Reference")

        tk.Label(ref_inner,
                 text=("PostBridge reads scripts marked up with special directives. "
                       "If your script isn\u2019t already in this format, use the AI prompt "
                       "to reformat it: click \u201cCopy AI Prompt,\u201d paste it into ChatGPT, "
                       "Claude, or another assistant, then paste your script after it."),
                 font=FB, bg=SURF, fg=SUB,
                 justify="left", wraplength=900, anchor="w").pack(anchor="w",
                                                                  pady=(0, 8))

        tk.Label(ref_inner,
                 text=("[PART Cold Open]                    \u2190 section header\n"
                       "[VO PART_0_NARRATOR]                \u2190 voice-over block\n"
                       "Body text on the next line(s).\n"
                       "Blank lines preserved as paragraph breaks.\n"
                       "\n"
                       "[JENA 00:01:23-00:01:45]            \u2190 interview pull\n"
                       "Quote text below.  Blank lines preserved.\n"
                       "\n"
                       "Second paragraph still in the same pull.\n"
                       "\n"
                       "[JENA 00:02:14-00:02:30]            \u2190 next pull"),
                 font=("Courier New", 10), bg=SURF, fg=SUB,
                 justify="left", anchor="w").pack(anchor="w", pady=(0, 8))

        _copy_row(ref_inner, "Copy AI Prompt", self._ai_prompt_text)

        # ═════════════════════════════════════════════════════════════════════
        # SECTION 1 — Episode Tokens
        # ═════════════════════════════════════════════════════════════════════
        tok_inner = _card("Episode Tokens")

        tk.Label(tok_inner,
                 text="Token names \u2014 one per line  (e.g. INTERVIEW_A)",
                 font=FB, bg=SURF, fg=SUB).pack(anchor="w")
        tok_text = tk.Text(tok_inner, height=4,
                           font=("Courier New", 11),
                           bg=SURF2, fg=TEXT, bd=0, relief="flat",
                           highlightbackground=BORDER, highlightthickness=1,
                           insertbackground=TEXT, padx=8, pady=6)
        tok_text.pack(fill="x", pady=(4, 10))

        chip_row = tk.Frame(tok_inner, bg=SURF)
        chip_row.pack(fill="x", pady=(0, 10))
        tk.Label(chip_row, text="No tokens yet",
                 font=(_SANS, 10, "italic"),
                 bg=SURF, fg=SUB).pack(side="left")

        tk.Label(tok_inner, text="Asset block for document header",
                 font=FB, bg=SURF, fg=SUB).pack(anchor="w")
        asset_var = tk.StringVar(value="Enter tokens above")
        asset_lbl = tk.Label(tok_inner, textvariable=asset_var,
                             font=("Courier New", 11),
                             bg=SURF2, fg=SUB, justify="left", anchor="nw",
                             padx=10, pady=8)
        asset_lbl.pack(fill="x", pady=(4, 0))

        _copy_row(tok_inner, "Copy [TOKENS] Block",
                  lambda: asset_var.get() if self._sf_tokens else "")
        tk.Label(tok_inner,
                 text="Paste this block once near the top of the doc.  "
                      "Tokens are also auto-registered the first time "
                      "they appear in a [TOKEN tc-tc] header, so the "
                      "block is optional.",
                 font=FB, bg=SURF, fg=SUB,
                 wraplength=900, justify="left"
                 ).pack(anchor="w", pady=(6, 0))

        # ── Section 2: [PART name] ────────────────────────────────────
        part_inner = _card("[PART ...] - Insert a Section Header")

        tk.Label(part_inner, text="Part title",
                 font=FB, bg=SURF, fg=SUB).pack(anchor="w")
        part_var = tk.StringVar()
        tk.Entry(part_inner, textvariable=part_var,
                 font=(_SANS, 13),
                 bg=SURF2, fg=TEXT, bd=0, relief="flat",
                 highlightbackground=BORDER, highlightthickness=1,
                 insertbackground=TEXT).pack(fill="x", pady=(4, 8))

        part_preview = tk.Label(part_inner, text="-",
                                font=("Courier New", 12),
                                bg=SURF2, fg=SUB, anchor="w",
                                padx=10, pady=8)
        part_preview.pack(fill="x")

        def _update_part(*_):
            t = part_var.get().strip()
            part_preview.config(
                text=("[PART " + t + "]") if t else "-",
                fg=TEXT if t else SUB)

        part_var.trace_add("write", _update_part)
        _copy_row(part_inner, "Copy [PART ...]",
                  lambda: ("[PART " + part_var.get().strip() + "]")
                  if part_var.get().strip() else "")

        # ── Section 3: [VO id] ────────────────────────────────────────
        vo_inner = _card("[VO ...] - Insert a Voice-Over Header")

        tk.Label(vo_inner, text="VO id (e.g. PART_0_NARRATOR)",
                 font=FB, bg=SURF, fg=SUB).pack(anchor="w")
        vo_var = tk.StringVar(value="PART_0_NARRATOR")
        tk.Entry(vo_inner, textvariable=vo_var,
                 font=(_SANS, 13),
                 bg=SURF2, fg=TEXT, bd=0, relief="flat",
                 highlightbackground=BORDER, highlightthickness=1,
                 insertbackground=TEXT).pack(fill="x", pady=(4, 8))
        vo_preview = tk.Label(vo_inner, text="[VO PART_0_NARRATOR]",
                              font=("Courier New", 12),
                              bg=SURF2, fg=TEXT, anchor="w",
                              padx=10, pady=8)
        vo_preview.pack(fill="x")

        def _upd_vo(*_):
            v = vo_var.get().strip().upper()
            v = re.sub(r"[^A-Z0-9_]+", "_", v).strip("_")
            vo_preview.config(
                text=("[VO " + v + "]") if v else "-",
                fg=TEXT if v else SUB)

        vo_var.trace_add("write", _upd_vo)

        def _copy_vo():
            v = vo_var.get().strip().upper()
            v = re.sub(r"[^A-Z0-9_]+", "_", v).strip("_")
            return ("[VO " + v + "]") if v else ""
        _copy_row(vo_inner, "Copy [VO ...]", _copy_vo)

        # ── Section 4: [TOKEN tc-tc] ──────────────────────────────────
        pull_inner = _card("[TOKEN tc-tc] - Insert an Interview Pull")

        tk.Label(pull_inner, text="Token",
                 font=FB, bg=SURF, fg=SUB).pack(anchor="w")
        pull_cb = ttk.Combobox(pull_inner, textvariable=_pull_tok_var,
                               values=["\u2014 select token \u2014"],
                               state="readonly", font=(_SANS, 12))
        pull_cb.set("\u2014 select token \u2014")
        pull_cb.pack(fill="x", pady=(4, 14))

        tc_row = tk.Frame(pull_inner, bg=SURF)
        tc_row.pack(fill="x", pady=(0, 4))

        def _make_tc_group(parent, label_text):
            col = tk.Frame(parent, bg=SURF)
            col.pack(side="left", expand=True, fill="x", padx=(0, 16))
            tk.Label(col, text=label_text, font=FB, bg=SURF, fg=SUB).pack(anchor="w")
            grp = tk.Frame(col, bg=SURF2,
                           highlightbackground=BORDER, highlightthickness=1)
            grp.pack(fill="x", pady=(4, 0))

            def _only_digits(P):
                return P == "" or (P.isdigit() and len(P) <= 2)

            vcmd = (grp.register(_only_digits), "%P")
            entries = []
            for i in range(3):
                if i > 0:
                    tk.Label(grp, text=":", font=("Courier New", 13),
                             bg=SURF2, fg=SUB).pack(side="left")
                e = tk.Entry(grp, width=3, font=("Courier New", 13),
                             bg=SURF2, fg=TEXT, bd=0, relief="flat",
                             insertbackground=TEXT, justify="center",
                             validate="key", validatecommand=vcmd)
                e.pack(side="left",
                       padx=(8 if i == 0 else 0, 8 if i == 2 else 0),
                       pady=7)
                entries.append(e)

            for i, e in enumerate(entries):
                def _on_key(ev, idx=i, en=e):
                    if len(en.get()) == 2 and idx < 2:
                        entries[idx + 1].focus_set()
                        entries[idx + 1].select_range(0, "end")
                    _build_pull()

                def _on_bs(ev, idx=i, en=e):
                    if idx > 0 and not en.get():
                        entries[idx - 1].focus_set()
                        entries[idx - 1].icursor("end")

                e.bind("<KeyRelease>", _on_key)
                e.bind("<BackSpace>", _on_bs)
                e.bind("<FocusIn>", lambda ev, en=e: en.select_range(0, "end"))

            def get_val():
                vals = [en.get() for en in entries]
                if not any(vals):
                    return ""
                return ":".join(v.zfill(2) for v in vals)

            def is_done():
                return all(len(en.get()) == 2 for en in entries)

            def clear_all():
                for en in entries:
                    en.delete(0, "end")

            return get_val, is_done, clear_all

        get_in_tc,  in_done,  clear_in  = _make_tc_group(tc_row, "IN timecode")
        get_out_tc, out_done, clear_out = _make_tc_group(tc_row, "OUT timecode")

        pull_msg = tk.Label(pull_inner, text="", font=FB,
                            bg=SURF, fg=ERR, anchor="w", justify="left")
        pull_msg.pack(anchor="w", pady=(4, 0))

        pull_preview = tk.Label(pull_inner, text="\u2014",
                                font=("Courier New", 12),
                                bg=SURF2, fg=SUB, anchor="w", padx=10, pady=8)
        pull_preview.pack(fill="x", pady=(4, 0))

        def _build_pull(*_):
            tok    = _pull_tok_var.get()
            i_ok   = in_done()
            o_ok   = out_done()
            in_tc  = get_in_tc()  if i_ok else ""
            out_tc = get_out_tc() if o_ok else ""

            pull_msg.config(text="", fg=ERR)
            pull_preview.config(text="\u2014", fg=SUB)
            _pull_text[0] = ""

            if not tok or tok == "\u2014 select token \u2014" \
                    or not i_ok or not o_ok:
                return

            def _valid(tc):
                if len(tc) != 8:
                    return False
                try:
                    parts = tc.split(":")
                    return int(parts[1]) < 60 and int(parts[2]) < 60
                except (ValueError, IndexError):
                    return False

            def _secs(tc):
                h, m, s = (int(x) for x in tc.split(":"))
                return h * 3600 + m * 60 + s

            errs = []
            if not _valid(in_tc):
                errs.append("IN timecode invalid (MM/SS must be < 60)")
            if not _valid(out_tc):
                errs.append("OUT timecode invalid (MM/SS must be < 60)")
            if not errs and _secs(out_tc) <= _secs(in_tc):
                errs.append("OUT must be after IN")

            if errs:
                pull_msg.config(text=";  ".join(errs), fg=ERR)
                return

            line = "[{} {}-{}]".format(tok, in_tc, out_tc)
            pull_preview.config(text=line, fg=TEXT)
            _pull_text[0] = line

            dur = _secs(out_tc) - _secs(in_tc)
            if dur > 300:
                m_ = dur // 60
                s_ = dur % 60
                dur_s = "{}m {}s".format(m_, s_) if s_ else "{}m".format(m_)
                pull_msg.config(
                    text="\u26a0  Duration is {} \u2014 confirm timing is correct".format(dur_s),
                    fg=WARN)
            else:
                pull_msg.config(text="\u2713 Looks good", fg=SUCCESS)

        _pull_tok_var.trace_add("write", _build_pull)

        pull_btn_row = tk.Frame(pull_inner, bg=SURF)
        pull_btn_row.pack(fill="x", pady=(10, 0))
        pull_fb = tk.Label(pull_btn_row, text="", font=FB, bg=SURF, fg=SUCCESS)
        pull_fb.pack(side="right", padx=4)

        def _copy_pull():
            t = _pull_text[0]
            if not t:
                return
            self.clipboard_clear()
            self.clipboard_append(t)
            pull_fb.config(text="\u2713 Copied!")
            pull_fb.after(2000, lambda: pull_fb.config(text=""))

        def _clear_pull():
            clear_in()
            clear_out()
            pull_cb.set("\u2014 select token \u2014")
            _build_pull()

        self._btn(pull_btn_row, "Copy [TOKEN tc-tc]", _copy_pull,
                  small=True).pack(side="left")
        tk.Frame(pull_btn_row, bg=SURF, width=8).pack(side="left")
        self._btn(pull_btn_row, "Clear", _clear_pull, small=True).pack(side="left")

        # ═════════════════════════════════════════════════════════════════════
        # Token rebuild — defined after all widgets exist so closures resolve
        # ═════════════════════════════════════════════════════════════════════
        def _refresh_pull_tokens():
            opts = ["\u2014 select token \u2014"] + self._sf_tokens
            pull_cb["values"] = opts
            if _pull_tok_var.get() not in self._sf_tokens:
                pull_cb.set("\u2014 select token \u2014")
            _build_pull()

        def _rebuild_tokens(*_):
            raw = tok_text.get("1.0", "end")
            seen = set()
            toks = []
            for line in raw.splitlines():
                t = "".join(
                    c for c in line.strip().upper()
                    if c.isalnum() or c == "_")
                if t and t not in seen:
                    seen.add(t)
                    toks.append(t)
            self._sf_tokens = toks

            # Rebuild chips
            for w in chip_row.winfo_children():
                w.destroy()
            if not toks:
                tk.Label(chip_row, text="No tokens yet",
                         font=(_SANS, 10, "italic"),
                         bg=SURF, fg=SUB).pack(side="left")
            else:
                for t in toks:
                    tk.Label(chip_row, text=t,
                             font=("Courier New", 10),
                             bg="#1e2636", fg="#5a9fd4",
                             padx=8, pady=2,
                             highlightbackground="#3a6090",
                             highlightthickness=1).pack(side="left", padx=(0, 5))

            # Rebuild [TOKENS] declaration block
            if toks:
                block = "[TOKENS]\n" + "\n".join(toks) + "\n[/TOKENS]"
                asset_var.set(block)
                asset_lbl.config(fg=TEXT)
            else:
                asset_var.set("Enter tokens above")
                asset_lbl.config(fg=SUB)

            _refresh_pull_tokens()

        tok_text.bind("<KeyRelease>", _rebuild_tokens)
        tok_text.bind("<<Paste>>",
                      lambda e: tok_text.after(10, _rebuild_tokens))

    # ── Pull Quotes workflow ──────────────────────────────────────────────────
    # Two-tier model:
    #   • Episode Project (".pb_episode.json")        — list of session paths
    #   • Interview Session (".pb_session.json")      — token + media + transcript
    # Sessions self-save next to their first media file.  Projects are saved
    # explicitly to a user-chosen path.

    def _reset(self):
        self.workflow=None; self.tokens=[]; self.parts=[]; self.pulls=[]
        self.results=[]; self.doc_title=""; self.bins={}; self._pool=None
        self._aaf_data=None
        self.seq_name.set(""); self.out_path.set("")
        self._home()

if __name__ == "__main__":
    # Build verification: `PostBridge --self-test REPORT.txt` checks the
    # bundle's own ffmpeg end to end and exits without opening a window.
    # The build workflows fail the build when this does not pass.
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        sys.exit(engines.run_self_test(
            sys.argv[2] if len(sys.argv) > 2 else None))

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    # ── Optional CLI arg: a session JSON to auto-open ─────────────────────────
    # When PostBridge is launched from a Windows file association
    # ("PostBridge.exe %1" or "python main.py %1"), the session path arrives
    # as sys.argv[1].  We schedule the open after the mainloop starts so the
    # window is already visible when any error dialog appears.
    _autoload_path = None
    if len(sys.argv) > 1:
        _candidate = sys.argv[1]
        if os.path.isfile(_candidate):
            _autoload_path = _candidate

    _app = App()
    if _autoload_path:
        _app.after(0, lambda p=_autoload_path: _app._open_session(p))
    _app.mainloop()