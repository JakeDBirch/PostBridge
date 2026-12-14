; MusicReporter — Windows installer (Inno Setup 6)
;
; Wraps the PyInstaller output folder (dist\MusicReporter) into a single
; MusicReporter-Setup.exe.
;
; Build (from the repo root, after `pyinstaller MusicReporter.spec`):
;   iscc installer\MusicReporter.iss
;   iscc /DAppVersion=1.0.0.42 installer\MusicReporter.iss
;
; Installs per user (no admin prompt) into %LOCALAPPDATA%\Programs\MusicReporter.
; The app never writes next to itself: what it remembers goes to
; ~\.musicreporter_prefs.json.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define SourceDir "..\dist\MusicReporter"

[Setup]
; AppId identifies the install for upgrades and uninstall — never change it.
AppId={{7B6C2F1E-3A54-4D0B-9E7A-52C1D8F4A6B3}
AppName=MusicReporter
AppVersion={#AppVersion}
AppPublisher=MeatEater
DefaultDirName={autopf}\MusicReporter
DefaultGroupName=MusicReporter
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\assets\icon\MusicReporter.ico
UninstallDisplayIcon={app}\MusicReporter.exe
OutputDir=..\installer-out
OutputBaseFilename=MusicReporter-Setup
Compression=lzma2
SolidCompression=yes
; Upgrading over a running copy would leave a half-replaced install.
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Clear the previous version's files first, so a module dropped between
; builds can't linger and get picked up by the new one.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\MusicReporter"; Filename: "{app}\MusicReporter.exe"
Name: "{autodesktop}\MusicReporter"; Filename: "{app}\MusicReporter.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MusicReporter.exe"; Description: "{cm:LaunchProgram,MusicReporter}"; Flags: nowait postinstall skipifsilent
