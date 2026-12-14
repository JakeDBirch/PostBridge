# MusicReporter — PyInstaller spec file  (Windows · macOS)
#
# The Music Report screen as an app of its own (music_reporter.py).  It is
# Python's standard library and Tk and nothing else: no ffmpeg, no Whisper,
# none of PostBridge's packages, so the bundle is a few megabytes.
#
# Build with:  pyinstaller MusicReporter.spec --noconfirm
#   Windows  →  dist\MusicReporter\MusicReporter.exe  (installer\MusicReporter.iss wraps it)
#   macOS    →  dist/MusicReporter.app                (macos/make_dmg.sh wraps it)

import sys as _sys
import os

block_cipher = None
src_dir = os.path.abspath(os.path.dirname(SPEC))   # noqa: F821

_icon_dir = os.path.join(src_dir, "assets", "icon")

# Signing on macOS: the same arrangement as PostBridge.spec, and for the
# reasons given there.  PB_CODESIGN_IDENTITY="Developer ID Application: …"
# → hardened runtime + timestamp + entitlements; unset → ad-hoc.
_codesign_identity = (os.environ.get("PB_CODESIGN_IDENTITY") or "").strip() or None
if _codesign_identity == "-":
    _codesign_identity = None
_entitlements = (os.path.join(src_dir, "macos", "entitlements.plist")
                 if _codesign_identity else None)

a = Analysis(   # noqa: F821
    ["music_reporter.py"],
    pathex=[src_dir],
    binaries=[],
    datas=[(os.path.join(_icon_dir, "MusicReporter.png"),
            os.path.join("assets", "icon"))],
    hiddenimports=["tkinter", "tkinter.filedialog"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # music_report reaches for PostBridge's ffprobe (engines) only when it
    # is there; keeping it out is what keeps this bundle small.  The rest
    # are named so a build machine that has them can't drag them in.
    excludes=["engines", "numpy", "faster_whisper", "ctranslate2", "torch",
              "av", "soundfile", "tkinterdnd2", "pyaaf2", "googleapiclient",
              "google", "matplotlib", "PIL", "scipy", "pandas", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)   # noqa: F821

exe = EXE(   # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MusicReporter",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=_codesign_identity,
    entitlements_file=_entitlements,
    # See PostBridge.spec: Apple's notary rejects the executable when the
    # Python archive is embedded in it.
    append_pkg=(_sys.platform != "darwin"),
    icon=(os.path.join(_icon_dir, "MusicReporter.ico")
          if _sys.platform == "win32" else None),
)

coll = COLLECT(   # noqa: F821
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MusicReporter",
)

if _sys.platform == "darwin":
    app = BUNDLE(   # noqa: F821
        coll,
        name="MusicReporter.app",
        icon=os.path.join(_icon_dir, "MusicReporter.icns"),
        bundle_identifier="com.meateater.musicreporter",
        info_plist={
            "NSPrincipalClass":           "NSApplication",
            "NSHighResolutionCapable":    True,
            "CFBundleShortVersionString": "1.0.0",
            "CFBundleVersion": os.environ.get("PB_BUILD_VERSION", "local"),
            "CFBundleName":               "MusicReporter",
            "LSMinimumSystemVersion":     "11.0",
            # A session or project can be dropped on the Dock icon or
            # opened with the app.  "Alternate": Pro Tools and Premiere
            # stay the ones that open their own files.
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName":       "Pro Tools Session",
                "CFBundleTypeExtensions": ["ptx"],
                "CFBundleTypeRole":       "Viewer",
                "LSHandlerRank":          "Alternate",
            }, {
                "CFBundleTypeName":       "Premiere Pro Project",
                "CFBundleTypeExtensions": ["prproj"],
                "CFBundleTypeRole":       "Viewer",
                "LSHandlerRank":          "Alternate",
            }],
        },
    )
