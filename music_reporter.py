"""MusicReporter: the APM music report for a Pro Tools session or a
Premiere project, on its own.

A small app for anyone who cuts with APM music: choose a session (.ptx) or
a project (.prproj) and it lists every APM track placed on its tracks, as
rows in the columns of APM's reporting sheet, to copy into the sheet or
save as a CSV.

It is the Music Report screen of PostBridge and nothing else: the reading
is music_report.py, ptx_reader.py and premiere_reader.py, the screen is music_report_view.py.
Nothing here needs ffmpeg, Whisper or the rest of PostBridge.

    python music_reporter.py [session.ptx | project.prproj]
    python music_reporter.py --self-test REPORT.txt     (build check)
"""

import gzip
import json
import os
import queue
import struct
import sys
import tempfile

import tkinter as tk

from config import *

import music_report
import premiere_reader
import ptx_reader
from music_report_view import MusicReportMixin

APP_NAME = "MusicReporter"


def _resource(*parts):
    """A file shipped with the app: beside this file, or inside the built
    app's bundle."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.abspath(__file__))
    return os.path.join(base, *parts)


class MusicReporter(MusicReportMixin, tk.Tk):
    _mr_heading = APP_NAME
    _mr_standalone = True

    def __init__(self, ptx=None):
        super().__init__()
        self.title(APP_NAME)
        self.configure(bg=BG)
        try:
            icon = _resource("assets", "icon", "MusicReporter.png")
            if os.path.isfile(icon):
                self._app_icon = tk.PhotoImage(file=icon)
                self.iconphoto(True, self._app_icon)
        except Exception:
            pass
        # Sizes are for a screen at 100%.  On a scaled one Tk draws the
        # text larger, so the window grows with it or the last fields
        # fall off its right edge.
        k = max(1.0, self.winfo_fpixels("1i") / 96.0)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(int(1180 * k), sw - 80), min(int(740 * k), sh - 120)
        self.minsize(min(int(1000 * k), w), min(int(560 * k), h))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        self.geometry("{}x{}+{}+{}".format(w, h, x, y))
        self._load_prefs()
        self._ui_q = queue.Queue()
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True, padx=32, pady=(0, 8))
        # A session dropped on the Dock icon, or opened with the app (macOS).
        try:
            self.createcommand("::tk::mac::OpenDocument", self._opened)
        except Exception:
            pass
        self._pump_ui()
        self._music_report(ptx)

    # ── What the screen asks of the window it lives in ─────────────────
    def _prefs_path(self):
        return os.path.join(os.path.expanduser("~"),
                            ".musicreporter_prefs.json")

    def _load_prefs(self):
        try:
            with open(self._prefs_path(), encoding="utf-8") as f:
                self._prefs = json.load(f)
            if not isinstance(self._prefs, dict):
                self._prefs = {}
        except Exception:
            self._prefs = {}

    def _save_prefs(self):
        try:
            with open(self._prefs_path(), "w", encoding="utf-8") as f:
                json.dump(self._prefs, f, indent=2)
        except OSError:
            pass

    def _clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def _ui(self, cb):
        """Run cb on the UI thread.  Safe to call from any thread."""
        self._ui_q.put(cb)

    def _pump_ui(self):
        try:
            for _ in range(20):
                cb = self._ui_q.get_nowait()
                try:
                    cb()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self._pump_id = self.after(20, self._pump_ui)

    def destroy(self):
        try:
            self.after_cancel(self._pump_id)
        except Exception:
            pass
        super().destroy()

    def _btn(self, parent, label, cmd, small=False, color=None, width=None):
        bg = color or SURF3
        pad = (8, 4) if small else (16, 8)
        kw = dict(text=label, font=FB if small else FBT, bg=bg, fg=TEXT,
                  cursor="arrow", padx=pad[0], pady=pad[1], bd=0,
                  highlightbackground=BORDER, highlightthickness=1,
                  anchor="center")
        if width is not None:
            kw["width"] = width
        w = tk.Label(parent, **kw)
        w._pb_cmd = cmd
        w.bind("<Enter>", lambda e: w.config(bg=ACCENT))
        w.bind("<Leave>", lambda e: w.config(bg=bg))

        def _press(_e):
            w.config(bg="#a84400")
            self.after(130, lambda: w.winfo_exists() and w.config(bg=ACCENT))
            self.after(0, cmd)
        w.bind("<Button-1>", _press)
        return w

    def _opened(self, *paths):
        for p in paths:
            if str(p).lower().endswith((".ptx", ".prproj")):
                self._mr_read(os.path.normpath(str(p)))
                break


# ── Build check ────────────────────────────────────────────────────────────
def _test_session(path):
    """Write a small session file: one APM cue as two stems, a muted cue,
    and a cue on a playlist no track is using."""
    rate = 48000

    def block(kind, content, kids=b""):
        body = struct.pack("<H", kind) + content + kids
        return b"\x5a" + struct.pack("<HI", 1, len(body)) + body

    def s(text):
        raw = text.encode("utf-8")
        return struct.pack("<I", len(raw)) + raw

    files = ["KING_KING_0213_00901_A_New_Stagecoach_In_Town_APM.wav",
             "AURA_AURA_0016_00201_Grave_Robbers_APM.wav",
             "KOS_KOS_0548_11401_Nostalgic_Country_APM.wav"]
    king = "KING_KING_0213_00901_A_New_Stagecoach_In_Town_STEM_({})_APM-01.L"
    clips = [(king.format("Keys"), 0, 60), (king.format("Guitar"), 0, 60),
             ("AURA_AURA_0016_00201_Grave_Robbers_APM-01", 1, 40),
             ("KOS_KOS_0548_11401_Nostalgic_Country_APM-01", 2, 30)]
    # (playlist, a track is using it, [(clip, start s, muted)])
    lists = [("Music 1", True, [(0, 10, False), (2, 100, True)]),
             ("Music 2", True, [(1, 10, False)]),
             ("Music 2.01", False, [(3, 200, False)])]

    out = block(0x1028, b"\x00\x00" + struct.pack("<I", rate))
    names = s("Audio Files") + b"\x00" * 9
    for f in files:
        names += s(f) + b"EVAW" + b"\x00" * 5
    out += block(0x1004, struct.pack("<I", len(files)),
                 block(0x103a, b"\x00" * 9 + names))
    regions = b""
    for name, fidx, secs in clips:
        regions += block(0x2628, s(name) + bytes([0, 0x40, 0x40, 0, 0]) +
                         struct.pack("<II", 0, secs * rate) + b"\x00" * 8)
        regions += struct.pack("<I", fidx)
    out += block(0x262a, b"", regions)
    plist = pmap = used = b""
    for ch, (name, in_use, placed) in enumerate(lists):
        plist += block(0x1014, s(name) + b"\x00" + struct.pack("<IH", 1, ch))
        entries = b""
        for idx, start, muted in placed:
            sub = block(0x104f, (b"\x01\x00" if muted else b"\x00\x00") +
                        struct.pack("<I", idx) + b"\x00" +
                        struct.pack("<I", start * rate))
            entries += block(0x1050, b"", sub + bytes(30))
        pmap += block(0x1052, s(name), entries)
        if in_use:
            used += block(0x210b, struct.pack("<I", 0) + s(name))
    out += block(0x1015, b"", plist) + block(0x1054, b"", pmap)
    out += block(0x2107, b"", used)
    head = bytearray(0x14)
    head[0] = 0x03
    head[0x12], head[0x13] = 0x05, 0x2f
    with open(path, "wb") as fh:
        # The mask is its own inverse: masking the plain file writes it.
        fh.write(ptx_reader.decode(bytes(head) + out))
    return path


def _test_project(path):
    """Write a small Premiere project: one sequence, an APM cue on A1 and
    another on A2, whose M button is down."""
    T = premiere_reader.TICKS
    objs, tracks = [], []
    cues = ["KING_KING_0213_00901_A_New_Stagecoach_In_Town_APM.wav",
            "KOS_KOS_0548_11401_Nostalgic_Country_APM.wav"]
    for n, name in enumerate(cues):
        i = 100 + 10 * n
        objs.append(
            '<Media ObjectUID="m{n}"><FilePath>/Volumes/Music/{f}</FilePath>'
            '</Media>'
            '<AudioMediaSource ObjectID="{a}"><MediaSource>'
            '<Media ObjectURef="m{n}"/></MediaSource></AudioMediaSource>'
            '<SecondaryContent ObjectID="{b}"><Content ObjectRef="{a}"/>'
            '<ChannelIndex>0</ChannelIndex></SecondaryContent>'
            '<AudioClip ObjectID="{c}"><Clip><Source ObjectRef="{a}"/>'
            '<InPoint>0</InPoint><OutPoint>{len}</OutPoint></Clip>'
            '<SecondaryContents><SecondaryContentItem Index="0" '
            'ObjectRef="{b}"/></SecondaryContents></AudioClip>'
            '<SubClip ObjectID="{d}"><Clip ObjectRef="{c}"/><Name>{f}</Name>'
            '</SubClip>'
            '<AudioClipTrackItem ObjectID="{e}"><ClipTrackItem><TrackItem>'
            '<Start>{st}</Start><End>{en}</End></TrackItem>'
            '<SubClip ObjectRef="{d}"/></ClipTrackItem></AudioClipTrackItem>'
            '<AudioComponentParam ObjectID="{p}"><CurrentValue>{mute}'
            '</CurrentValue><Name>Mute</Name></AudioComponentParam>'
            '<AudioFader ObjectID="{q}"><AudioComponent><Component><Params>'
            '<Param Index="0" ObjectRef="{p}"/></Params></Component>'
            '</AudioComponent></AudioFader>'
            '<AudioComponentChain ObjectID="{r}"><ComponentChain><Components>'
            '<Component Index="0" ObjectRef="{q}"/></Components>'
            '</ComponentChain></AudioComponentChain>'
            '<AudioClipTrack ObjectUID="t{n}"><ClipTrack><ClipItems>'
            '<TrackItems><TrackItem Index="0" ObjectRef="{e}"/></TrackItems>'
            '</ClipItems></ClipTrack><AudioTrack><ComponentOwner>'
            '<Components ObjectRef="{r}"/></ComponentOwner></AudioTrack>'
            '</AudioClipTrack>'.format(
                n=n, f=name, a=i, b=i + 1, c=i + 2, d=i + 3, e=i + 4,
                p=i + 5, q=i + 6, r=i + 7, len=60 * T, st=10 * T, en=70 * T,
                mute="true" if n else "false"))
        tracks.append('<Track Index="{0}" ObjectURef="t{0}"/>'.format(n))
    xml = ('<?xml version="1.0" encoding="UTF-8" ?>'
           '<PremiereData Version="3"><Project ObjectRef="1"/>'
           '<Project ObjectID="1" Version="45"/>'
           '<Sequence ObjectUID="s0"><TrackGroups><TrackGroup Index="0">'
           '<First>x</First><Second ObjectRef="50"/></TrackGroup>'
           '</TrackGroups><Name>Show 14</Name></Sequence>'
           '<AudioTrackGroup ObjectID="50"><TrackGroup><Tracks>{}</Tracks>'
           '<FrameRate>{}</FrameRate></TrackGroup></AudioTrackGroup>{}'
           '</PremiereData>'.format("".join(tracks), T // 48000,
                                    "".join(objs)))
    with gzip.open(path, "wb") as fh:
        fh.write(xml.encode("utf-8"))
    return path


def run_self_test(report_path):
    """Check the built app end to end: read a session, make the rows, put
    the window up.  Writes what happened to report_path; 0 when all passed."""
    lines, ok = [], True

    def check(name, fn):
        nonlocal ok
        try:
            lines.append("PASS  {}: {}".format(name, fn()))
        except Exception as exc:
            ok = False
            lines.append("FAIL  {}: {!r}".format(name, exc))

    tmp = tempfile.mkdtemp(prefix="musicreporter-")
    ptx = os.path.join(tmp, "261215_Show_14_Test.ptx")
    state = {}

    def _read():
        _test_session(ptx)
        rep = state["rep"] = music_report.read(ptx, mix=False)
        ids = [c.track_id for c in rep.cues]
        assert ids == ["KING_KING_0213_00901_A_New_Stagecoach_In_Town_APM"], ids
        assert rep.muted == ["AURA_AURA_0016_00201_Grave_Robbers_APM"], rep.muted
        assert rep.date == "12/15/2026", rep.date
        return "1 track, 1 muted, the unused playlist left out"

    def _rows():
        rws = music_report.rows(state["rep"], "Show 14")
        assert len(rws) == 1 and len(rws[0]) == 5 and all(rws[0]), rws
        out = music_report.write_csv(os.path.join(tmp, "r.csv"), rws)
        assert os.path.getsize(out) > 0
        return music_report.as_tsv(rws).replace("\t", " | ")

    def _window():
        app = MusicReporter()
        try:
            app._mr_loaded(ptx, state["rep"])
            app.update()
            text = app._mr_list.get("1.0", "end")
            assert "A_New_Stagecoach_In_Town_APM" in text, text
            assert app._mr_rows(), "no rows from the screen"
        finally:
            app.destroy()
        return "the screen shows the rows"

    def _premiere():
        rep = music_report.read(_test_project(
            os.path.join(tmp, "261215_Show_14_Test.prproj")))
        ids = [c.track_id for c in rep.cues]
        assert ids == ["KING_KING_0213_00901_A_New_Stagecoach_In_Town_APM"], ids
        assert rep.muted == ["KOS_KOS_0548_11401_Nostalgic_Country_APM"], rep.muted
        assert (rep.sequence, round(rep.length)) == ("Show 14", 60), rep.length
        return "1 track, the muted track's left out"

    check("read a session", _read)
    check("read a Premiere project", _premiere)
    if "rep" in state:
        check("rows", _rows)
        check("window", _window)
    try:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        ok = False
    return 0 if ok else 1


def main(argv):
    if len(argv) > 2 and argv[1] == "--self-test":
        return run_self_test(argv[2])
    ptx = next((a for a in argv[1:]
                if a.lower().endswith((".ptx", ".prproj"))
                and os.path.isfile(a)), None)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    MusicReporter(os.path.normpath(ptx) if ptx else None).mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
