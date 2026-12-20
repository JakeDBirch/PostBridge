# PostBridge Changelog

---

## December 20, 2026

### Music Report: what you type stays for its own production only
- **Changed:** a title or date you typed was carried to every file opened afterwards, new projects included. It now stays only for another session or project in the same episode folder (or, with no episode folder, the same folder). A file from anywhere else starts with its own title and date.
- A length you typed stays only for the file it was typed for.

### Music Report: the length comes from the session's own mix
- **Fixed:** the Length of Production was taken from whichever file in Bounced Files was newest, so an episode with a promo bounced after it read 1:00. The mix is now the bounce named most like the session that also runs about as long as the session does (half to one and a half times its first clip to last).
- With no bounce that fits, the length is the session's first clip to its last, and the line under the fields says so.
- A bounce kept online only (Dropbox) is passed over rather than downloaded to be measured.

### Music Report: a date with its year in full is read
- **Fixed:** a session or project named with the full year (`20260423_BT_10_…`) gave no date of its own, so the Production Date came from a folder above it or, with none, was today's. It now reads as 4/23/2026, and the date no longer leads the title guess.
- The file's own date is used before a folder's. Where the two differ (a session named for the day it was started, in a folder named for the release), it is the session's that shows: correct it on the screen.
- The number Pro Tools puts on a saved copy (`…-06`) is left out of the title guess.

### Music Report: what you type in the header stays
- **A title, length or date you have typed over stays when you open another session or project**, so the same production's next file keeps the name you gave it. A field you haven't touched still takes the new file's. It also stays if you leave the screen and come back, until the app is closed.
- When something is kept, a line under the fields says which, and what the file just read would have put there. **USE THIS FILE'S** puts those back.
- In PostBridge and MusicReporter. Production Type was already remembered.

### Music Report: a track from a library with a long name is no longer missed
- **Fixed:** a track whose library code runs past six letters (`SPARKLE_SPARKLE_0036_01901_Calculating__b__APM`) was listed under the rows as "without an APM track number" and left out of the report. It is a row now, in PostBridge and MusicReporter.
- **Stems split out by hand fold into their track.** `…_Abandoned_Village_JBSTEMS_Bass`, `…_JBSTEMS_Synths` and the rest become the one row `ELSVN_ELSVN_0030_00101_Abandoned_Village_APM`. The `_APM` ending is added to match the library's own file name; check it against the library if a stem set is named some other way.

## December 19, 2026

### Premiere → AAF: a sequence cut from the "mix" alone is sent
- A narration file named like a mix ("… MASTER VO.wav") was taken for the episode's mix, and a sequence cut from it and nothing else read **0 clips on 0 tracks**. When the mix is the only thing in a sequence, it is what gets sent, and the screen says so.
- A file whose name says VO, voice-over or narration is no longer taken for the mix because it also says master, mix or bounce. A file in a mix folder still is.

## December 18, 2026

### Home is the project
- **With a project open, HOME goes to the project's page**, where the stages are. The page of workflow tiles is gone; Back from Session Converter, Format Script and the rest lands on the project too.
- **FORMAT SCRIPT** is a row under Stages, and **LOAD PROJECT FOLDER…** and **OPEN PROJECT…** are at the top right of the project's page, for getting to another project.
- With no project open, Home is still the two ways into one.

### Session Converter: cameras stack before they are synced too
- **A source's cameras stack under every clip whether or not the source has been synced.** Built before its sync was run, a three-camera source came out as camera 1 under the first clip, camera 2 under the second and camera 3 under all the rest.
- **BUILD XML stops at a source ticked for sync that hasn't been synced** and names it. Its picture would be cut as if camera and recording started together. Build anyway is still there.

### Assembly: the palette is a strip between the script and the track
- **The palette runs across the whole window, between the script and the waveform**, where it was a column beside the script. The script has its full width back whether the palette is shown or not. View > Palette (Alt+P) still shows and hides it.
- **The sections' titles are one row along its top.** Click a title to open its section as a row of buttons under them, its name at the left; click it again to fold it. Several can be open at once, and each stays as you left it.
- **The strip is as tall as what is open**, a single row with everything folded. The room comes from the script, so the track keeps its height. Past about a third of the window it scrolls. Its dividers still drag.
- The transcription progress bar is under TRANSCRIPT's name at the left of its row.

### Assembly: the script can hold its row
- **Script holds its row** (Shift+Alt+F, the View menu, and the palette) keeps the words being said on one row of the script pane, about a third of the way down. Each time they go on to the next line the page glides up one line, so the lit word moves left to right along the same row and never down the page.
- It turns Script follows words on with it. Off, the script moves as before: only when the words leave the middle of the pane.
- Scrolling the script yourself still holds it still for four seconds, and the choice is remembered.
- The first lines and the last lines of the script can't be brought to that row, as the page stops at its ends.

## December 17, 2026

### macOS: an installer for Intel Macs
- **PostBridge now has an Intel Mac installer, `PostBridge-mac-intel.dmg`**, beside the Apple Silicon one. It needs macOS 13.4 or later. Transcription runs on the processor, so expect it to be slower than on an M-series Mac.
- One run of "Build PostBridge — macOS (Apple Silicon + Intel)" makes both, or choose one.

## December 16, 2026

### Stages: one Session Converter button, and the APM report
- **AAF → XML and PREMIERE → AAF are one button, SESSION CONVERTER.** Choose a Pro Tools session (or an AAF) and it goes to Premiere as an XML; choose a Premiere project and it goes to Pro Tools as an AAF. The button then opens the last one used, as it was left. **CHOOSE ANOTHER…** takes a different file, and when an episode has been both ways the other file has its own **OPEN** on the row.
- **Choosing another session of an episode keeps its setup**: cameras, syncs and tracks carry over, as with REIMPORT. A source new to that session is filled in from the episode.
- **APM REPORT** is on the Stages panel too. It reads the episode's Pro Tools session or Premiere project, whichever was saved last, and Back returns to the episode.

### Assembly: the script shows where the track is
- **A bracket in the script's left margin marks the lines the track is showing.** Zoom in and it closes to a line or two; zoom out or scroll and it follows. Where those lines run past the top or bottom of the pane, the bracket runs to the edge and is left open there. It is put away while the source view is open.

### Assembly: a fade keeps its length when its edge moves
- **Dragging an edge no longer changes its fade in or out.** The fade goes with the edge at the length it was, as a crossfade already did. To change a fade's length, drag its handle along the top of the region.
- **A fade you set yourself is no longer lost on a long drag.** One whose edge moved more than a quarter of a second went back to the default; it now goes with the edge however far it is trimmed, rolled (Shift) or slipped.

### Assembly: margins and text size for the script
- **The script has a margin on each side**, a fifth of the pane to start with. Drag the line at either edge of the text and the other side mirrors it, so the text stays centered; double-click a line to put them back. They keep their proportion as the window changes width, and give way in a pane too narrow for them.
- **The script's text size can be changed**: Ctrl+wheel over the script, Ctrl+Shift+. and Ctrl+Shift+, or the View menu, from 8 to 36 pt. Headings and speaker names change with it.
- Both are remembered.

## December 14, 2026

### The Pro Tools import check moves to Session Converter
- **CHECK PRO TOOLS IMPORT is off the AAF EXPORTED screen** and is now a card on Session Converter, "Check a Pro Tools import".
- It starts from the last AAF built, from a script or from a Premiere project, and names it. **CHOOSE AAF…** checks another; **CHOOSE SESSION…** names the session when it isn't found beside the AAF.

### Assembly: a crossfade rides with its cut again
- Trimming either side of a crossfaded cut leaves the crossfade as it was, moved with the cut. Since December 10 its far end had stayed on the audio, so every trim at a cut changed the crossfade's length.
- A fade in or out is unchanged: its other end still stays on its audio through a trim.

### Music Report: Premiere projects too
- **The Music Report reads a Premiere project (.prproj) as well as a Pro Tools session**, in PostBridge and in MusicReporter. CHOOSE SESSION OR PROJECT takes either; with an episode open, whichever of the two was saved last is read.
- **The sequence with the most sound is read first.** When a project has more than one sequence with sound, a SEQUENCE menu names the one read and lets another be chosen; the title and date you typed stay.
- **Only what is heard is reported:** a clip switched off on the timeline and a clip on a muted track are left out and named under the rows. Music inside a nested sequence is found, for the part of the nest the cut plays.
- **The length is the sequence's own**, from its first clip to its last, picture included. No mix file is looked for.
- Not read: a track's solo, and a nest played at another speed is timed as if it weren't.
- MusicReporter's window now grows with the screen's scaling. On a screen set above 100% the last fields were pushed off its right edge.

### MusicReporter: the Music Report as an app of its own
- **MusicReporter** is the Music Report screen and nothing else, for anyone who cuts with APM music and has no use for the rest of PostBridge: choose a Pro Tools session, get the rows for APM's reporting sheet, copy them or save a CSV. It has its own installers for Windows, Apple Silicon Macs and Intel Macs (Actions → "Build MusicReporter — Windows + macOS"), about 30 MB against PostBridge's gigabyte, and its own icon: the mark in black on orange.
- It is the same reading as PostBridge's Music Report, from the same code, so a fix to one is a fix to both.
- On a Mac a session can be dropped on its Dock icon.
- **A mix's length is read without ffmpeg** when the mix is a WAV, MP3, M4A, MP4 or MOV, in PostBridge too. MusicReporter carries no ffmpeg, so a mix in another format falls back to the session's first clip to its last.

## December 9, 2026

### Music Report: the APM rows, read from the Pro Tools session
- **Music Report** (home page) reads an episode's Pro Tools session and lists every APM track placed on its tracks, in the order it is first heard, with how long each plays.
- **One row a track.** Stems (`..._STEM_(Keys)_APM`), left and right sides, and a track cut into many clips all fold into the one Track I.D. the library gave it: `KING_KING_0213_00901_A_New_Stagecoach_In_Town_APM`.
- **Only what is on a track is reported.** Music auditioned and left in the clip list is not. A clip renamed in Pro Tools is still recognised by the file it plays.
- **COPY ROWS FOR THE SHEET** copies the rows in the reporting sheet's five columns (Production Title, Production Type, Length of Production, Track I.D., Production Date): click the first empty cell under Production Title and paste. **SAVE CSV…** writes the same rows to a file. **OPEN THE SHEET** opens the sheet's link, pasted once into the box beside it.
- The title and date are guesses from the session's name (`261215_GF_14_…` gives 12/15/2026) and are meant to be corrected. The length is the newest mix in the episode's folders when there is one, else the session's first clip to its last. The Production Type is remembered.
- With an episode open, its newest session is read without asking. Save in Pro Tools first: it sees the session as last saved.
- **A muted clip is left out.** A track whose every clip is muted is not reported, and is named under the rows; a muted clip doesn't count toward the session's length either.
- **Only the playlist a track is playing is read.** Alternate playlists, and playlists Pro Tools keeps from deleted tracks, are left out; before, their clips were read as if on a track. The same holds for the Pro Tools check and Read Pro Tools edits.
- **Not read:** a track's own mute button. Music on a muted track is reported as used. Clips on the music tracks without an APM track number are listed under the rows and left out of them.

## December 10, 2026

### Assembly: bigger edge targets, and a fade that stays on its audio
- Each side of a boundary is a wider target (up to 12 px inside its region, less on a narrow one so its middle can still be grabbed) and has its own pointer: an arrow against a bar on the right for the end of the region before, on the left for the start of the region after. Hold Shift where two regions butt and it becomes the double arrow, for rolling both; it changes as Shift goes down, without moving the mouse.
- Trimming an edge no longer carries its fade along at a fixed length. The fade's other end stays on the audio it was on: open the edge out and the fade is that much longer, trim it in and it is shorter. At a crossfade the same holds for the side being trimmed; the other side isn't touched.
- Trim an edge past the end of its fade and the fade is gone: the edge goes back to the default fade.
- An edge with no fade gets none from a trim. Rolling a boundary (Shift) and slipping a region still carry their fades as they are.

### AAF → XML reads the Pro Tools session itself
- **Open the `.ptx` in place of an AAF.** Convert AAF → XML, its Step 1 and the episode's AAF → XML row take a Pro Tools session file as well as an AAF, so the picture can be conformed when Pro Tools won't export one. Save in Pro Tools first: the session is read as last saved, and nothing is written to it.
- **Pick the tracks.** A session holds every track, where an AAF held the ones selected at export, so opening one asks which tracks the picture follows. The tracks you ticked in other sessions are ticked by name (a show's VO and DIALOG are called the same every episode); with none remembered, the mono tracks are. The choice is kept in the setup; a saved setup opens without asking.
- **READ SESSION AGAIN…** (where REIMPORT AAF… was) reads the session after a re-cut and keeps the setup: videos, sync, offsets. It asks for the tracks again with the ones in use ticked, since tracks may have been added.
- With an episode open and nothing linked yet, the file dialog opens on the episode's newest session.
- A setup made from an AAF carries over: the sources go by the same names, so its videos and offsets land on the session. Checked on Backwoods University 40: all 688 clips of the session's VO, LAKE and GUEST tracks match Pro Tools' own AAF of them, source times identical.
- **What differs from an AAF.** A clip is as long as it is on the track, fades inside it, so the picture cuts at the edit under a crossfade instead of at the fade's end. A muted clip comes in with its picture, as it does in an AAF. Audio is looked for in the session's Audio Files folder, then anywhere under the session's folder.
- **Drop-frame is read from the session**, so the sequence and the missing-video report count timecode the way Pro Tools shows it. Checked against the Session Info text of Gunfighters 14 (29.97 Drop Frame) and MERL Spoof (30 Frame).
- **Not read:** the session's start timecode (the sequence starts at 00:00:00:00; every session checked starts there), and a track's own mute button (untick the track).

## December 11, 2026

### AAF → XML: continuous video where possible
- Cut a breath out of a take without moving what follows and the sound has a hole, but the take never stopped. The picture used to go to black for those frames. Now the clip before the hole runs on to the end of the clip after it, as one video clip, however long the hole. The audio clips are left as they are.
- It only happens where nothing moved: both sides of the hole are the same video, and the take is where it would be had it never been cut (within half a frame). Pull the later clip up or slip it and it stays a cut. A hole another video track covers is left alone.
- **Step 2: "Continuous video where possible"**, on to start with, saved with the setup. The result screen and the log count the places. Gunfighters 16's VO has 3 (1.8 s of black gone).
- "Close video gaps up to" is still there for holes where time did change.

## December 8, 2026

### Playback: no stutter while a transcription pass runs
- A transcription pass could hold playback's audio up for 50–90 ms at a time, and the sound stuttered (at any speed). When playback sees its audio arriving late it now switches to a deeper device buffer (about 0.45 s in place of 0.19 s) and carries on from the same moment, with one short gap as it switches.
- While the deeper buffer is in use, a speed change or an edit made during playback is heard about a quarter of a second later than usual. Playback goes back to the normal buffer on the next play once two minutes have passed with no late audio.
- This applies to the Assembly track, its source view and the per-pull editor.

### Assembly: a crossfade sounds where it is drawn
- About one cut in nine played as a fade out before the cut and a fade in that started at the cut, running twice as far past it as the crossfade drawn there — so speech just after the cut was still fading in. The track is laid out at 48 kHz and played at 32 kHz, and the rounding between them left a one-sample gap that playback took for silence. Every butt cut now plays as its crossfade, centred on the cut.
- Only the Assembly's playback was wrong: the AAF was always written from the 48 kHz layout.

## December 4, 2026

### Assembly: a menu bar, and the palette out of the way
- The Assembly window has a menu bar: **Session, Edit, Transport, Monitor, Spot, View, Transcript, Help**. Every command is in it with its key beside it, and toggles (Snap, Follow playhead, Skip edits, Script only and the rest) carry a tick.
- The transport is a strip across the top of the window, always there.
- The palette of buttons is hidden to start with, giving its width back to the script. **View > Palette** (Alt+P) brings it back beside the script; it stays the way you left it.
- Things that still live only in the palette open it at the right place: **Edit > Default gap and fades…**, **Transcript > Model and progress…**, **Help > Mouse and speakers…**.
- While a transcription pass runs, its progress (a few words and a bar) sits at the right end of the transport strip, so it shows with the palette away. A click opens the palette at TRANSCRIPT. The line under the track now only counts audio still loading.

### Assembly: read Pro Tools edits back into the cut
- **Read Pro Tools edits** (Edit panel) reads the Pro Tools session the cut was exported to and brings back what you changed there. It shows the list first; **APPLY TO THE CUT** makes the changes as one undo step.
- **What comes back:** a clip's trimmed start or end, a clip cut into more regions (with the silence you left between them), a deleted clip or a deleted pull (the pull is set to IGNORE), and the silence between pulls.
- **What doesn't, and is listed instead:** audio you added in Pro Tools, and pulls moved past or over their neighbours. Fades, levels and a pull's second microphone are not read.
- **A pull you changed in PostBridge after exporting is left alone,** and named, so reading back never undoes newer work here.
- It reads the newest session saved beside the last AAF export that lists that AAF as imported; if there isn't one, it asks for the session. Save in Pro Tools first: it sees the session as last saved.

### AAF export: check the Pro Tools import
- **The AAF EXPORTED screen can now check what Pro Tools made of the AAF.** Import the AAF, save the session, then press **CHECK PRO TOOLS IMPORT**. PostBridge reads the session file and tells you whether every clip came in from the file the AAF named.
- **A clip linked to the wrong file is named,** with its time, its track, the file that was sent and the one Pro Tools used. This is the fault where a pull plays the right stretch of the wrong recording.
- **Editing is not a fault.** Clips you have trimmed or deleted since the import are counted as such, not flagged.
- **It finds the session itself:** the first one saved after the export, in the episode's folders (Session File Backups included), that lists this AAF as imported. **CHOOSE SESSION…** picks one by hand.
- The session file is only read, never written. It shows what was in it at its last save.
- **Renaming the episode folder after exporting no longer loses the AAF.** If the folder was renamed by adding to its name (`261215_GF_14_` to `261215_GF_14_JesseJames`), the check and Read Pro Tools edits follow the AAF there, and the export path follows too. If it can't be found that way, you're asked where it is.

## December 2, 2026

### Assembly: find in the script (Ctrl+F)
- **Ctrl+F** (⌘F on a Mac), or **Find in script** in the Edit panel, opens a search field over the script. Every place the words are found is tinted as you type, with a count (3 of 12). Capitals don't matter, and a straight quote finds a curly one.
- **Enter** puts the insertion point on the match shown, and again goes on to the next; **Shift+Enter** goes back. The ◂ ▸ buttons and the Up / Down arrows do the same. It goes round at the ends.
- **Esc** or ✕ closes the field and clears the tint.
- **Find in recording is now Ctrl+Shift+F** (⇧⌘F). It was Ctrl+F.

### macOS: an installer (.dmg)
- **The macOS build now also produces `PostBridge-mac-arm64.dmg`.** Open it and drag PostBridge onto the Applications shortcut beside it. It is signed, notarized and stapled like the app when the signing secrets are set. The zipped `.app` is still built.

### macOS: the Mac's own shortcuts
On a Mac every shortcut now uses the Mac's modifier keys, the way Pro Tools maps them between the two systems. Windows is unchanged.
- **Ctrl is Command (⌘).** Save is ⌘S, Save As ⇧⌘S, Open ⌘O, Quit ⌘Q, Undo ⌘Z, Redo ⇧⌘Z (⌘Y still works), Step 4 / Assembly ⌘=, Find in script ⌘F, Find in recording ⇧⌘F, Accept & next ⌘↩, pre-roll ⌘K, split ⌘E, margin note ⌘M.
- **Alt is Option (⌥).** Zoom out full is ⌥A, Script follows words ⌥F, Script only ⌥S, and Option-drag trims one edge into the silence.
- **With the mouse:** Command+click deletes a flag, holding Command places an edge or flag freely (no snap), and Command+wheel zooms.
- **Right-click menus open on a two-finger click or Control-click.**
- **Quit from the PostBridge menu or the Dock** asks about unsaved work, as ⌘Q and the window's close button do.
- The Assembly's key panel, the hints and the menus show the Mac keys (⌘S, ⇧⌘Z, ⌥A).
- AAF → XML: **Ctrl+Shift+Z** redoes a sync change, as Ctrl+Y does (Windows too).

## November 25, 2026

### Assembly: the time between music markers
Each music marker (in, out or inflection) now shows the time since the music marker before it, written in the marker row just ahead of it, in whole seconds: 12s, or 1:12 past a minute (<1s under half a second). An SFX marker in between doesn't interrupt the count. Where there isn't room for both, the duration wins over the earlier marker's name; zoom in to see both. (The durations between speech ticks added earlier today are taken back out.)

The playhead also shows the time to the nearest music marker, ahead or behind: a dotted line along the lower marker row from the playhead to the marker, with its length beside the playhead on the marker's side. It follows the playhead as it plays or moves, and disappears when the playhead is on the marker.

Each part flag also shows the time from the last music marker before it to the part's start, in the part row just ahead of the flag. A part with no music marker since the part before shows none.

### Assembly: every edit shows its surrounding audio
- **Show surrounding audio now opens up every edit inside a pull.** Before, a jump of more than 30 seconds in the recording, or a jump back (a retake or double start), stayed closed. Each now shows a 3-second handle either side: the tape that runs on after the out, then the tape that leads into the in. Trimming into them with a drag, or with **A** and **S**, works as with any surrounding audio. A or S in the run-on handle extends the region before it, and A or S in the lead-in handle extends the region after it.

### Assembly: grab a fade anywhere on its dotted line
- **A fade or crossfade can be grabbed anywhere along its dotted end line**, top to bottom, not just at the top. When the line sits right beside the region's edge (a very short fade), only its top grabs it, so the edge below still trims. With no fade yet, the region's top corner starts one as before.

### Assembly: Tab stops at every edit boundary
- **Tab and Shift+Tab** now stop at the end of each region as well as its start, so they step through every edit boundary on the track, and at each pull's start too.

### Assembly: edit keys act at the insertion point
- **A, S, D and G act at the insertion point** (the dotted white line during playback), not the red playhead. While the cut plays, click where the edit goes, then press the key; playback carries on.
- **Return to start on stop is now Insertion follows playback** (Shift+N), Pro Tools' name, and its light is the other way round.
  - **Lit:** a stop leaves the insertion point where playback stopped.
  - **Off:** the playhead goes back to the insertion point.

### Assembly: Script only (Alt+S)
- **Alt+S** (or **Script only** under View) switches the script pane to the script as written: no struck, tinted or faded words, and nothing that was said but isn't in the script. Pulls not in the cut read as plain script too. Script words that were said keep their timing, so word lighting and clicking still work. Press Alt+S again to go back to the script set against what was said. The setting is kept for next time.

### Assembly: a key under the script
- **Script key**: a strip under the script shows a sample of each colour and style and what it means. It covers the part title, the speaker, script words as said, struck words (in the script but not said, or a whole line not in the cut), tinted words (said but not in the script), faded words (heard by the quick first pass and not yet checked), the pull at the playhead, the selected pull, the word being heard, and your highlight. Click its title to fold it away; it stays folded or open as you left it.

### Assembly: Pro Tools edit keys; Shift-drag slips a region
- **Pro Tools' default edit keys**, all at the playhead:
  - **A** trims the region's start to it.
  - **S** trims the region's end to it.
  - **D** fades in from the region's start to it.
  - **F** fades the highlight, as before.
  - **G** fades out from it to the region's end.
- **I and O are gone**: A and S do what they did, in Find in recording too. They no longer trim.
- **Snap** moves from G to **Shift+G**.
- **Shift+drag the bottom half of a region** to slip its boundaries. Both edges move together over the recording while the audio stays where it is on the track. The silence in front grows by what the silence behind gives up, so nothing after the region moves. The drag stops when the silence on either side runs out, or at a neighbouring region of the same recording.

### Assembly: a pre-roll line, and the controls as a palette
- **With pre-roll on**, a faint dotted red line marks where play will start. It sits ahead of the stopped playhead by the actual pre-roll. With the surrounding audio shown and Skip edits on, the pre-roll is counted back in the finished cut, so the line can land further back on the track. The line moves when the pre-roll length changes and disappears when pre-roll is off or during playback.
- **Transport** (timecode, Return to zero, Play, Stop, speed and pre-roll) is always shown at the top.
- **Everything else is a palette of sections that fold to their titles**: Session, Monitor, Edit, Transcript, Spot, View, Mouse · Speakers. Click a title to open or fold its section. Each section stays as you left it next time, and the palette scrolls when open sections run long. Edit starts open; the others start folded. Keys work whether a section is open or not.

### Assembly: I and O work on the track
- **I** and **O** used to work only in Find in recording; on the track they just showed a message. Now **I** starts the region under the insertion point right there, and **O** stops it there. With the surrounding audio shown, put the insertion point in the dimmed audio: **I** brings the next region's start back to that spot, and **O** extends the previous region's end out to it. Each is one undo step. I and O go by the playhead line: during playback they stop it and set the edge right there; after a stop, they use wherever the playhead stopped, not where play began.

### Assembly: Tab to the next region; pre-roll is Ctrl+K
- **Tab** puts the insertion point at the start of the next region on the track: the next stretch of audio, in the same pull or the next. **Shift+Tab** goes back to the one before. Both also stop at the start of each pull, so Shift+Tab from a pull's first region lands on that pull's start. The view follows, and the pull it lands in is selected. The arrow keys still go a whole pull at a time.
- **Pre-roll is now Ctrl+K** (it was P). P on its own does nothing.

### Ctrl+Q quits
- **Ctrl+Q quits PostBridge from any screen or window,** the Assembly included. It's the same as closing the main window: you're still asked about unsaved work or a transcription that's running.

### Assembly: a cut is the same crossfade with the surrounding audio shown
- **With Show surrounding audio on, a cut inside a pull used to turn into something else.** The dimmed audio sits between its two regions, so the cut was drawn and played as a fade out, a jump and a fade in. The X from the cut view turned into two separate slopes, and you heard a dip at every cut. Switching views changed what the fades looked and sounded like.
- **Now the fades come from the finished cut in both views.** A crossfade stays a crossfade: its outgoing slope runs past its region into the dimmed audio, and its incoming slope starts inside it, exactly as far as each side's tape plays.
- **With Skip edits on, what plays is the finished cut itself,** crossfades and all, and the playhead follows it across the track. With Skip edits off you still hear the whole track as laid out, dimmed audio included.
- With the surrounding audio shown, the waveform drawn under a fade in or out is the finished cut's, as everywhere else. A crossfade there is shown by its two slopes.

## November 23, 2026

### Keys ignore Caps Lock
- **The Assembly's keys work the same with Caps Lock on.** It used to make a plain letter read as Shift+letter: B still split, but S took Skip edits and F took Follow playhead. Now only Shift makes a letter its shifted command.
- **Ctrl+S saves with Caps Lock on** (it used to open Save As; that's Ctrl+Shift+S), and **Ctrl+O opens** with it on too.

### Assembly: a highlighted fade is the highlight
- **Highlight, then F, and the fade covers exactly what's highlighted.** A fade used to be cut down to a quarter of its region, and a crossfade was always centred on the cut whatever was highlighted. Now a fade in or out runs as far as the highlight, up to its whole region. A crossfade runs from where the highlight starts before the cut to where it ends after, even or not, and its X is drawn that way.
- **The AAF carries an uneven crossfade too:** the dissolve's cut point sits where the cut is, so Pro Tools gets the same shape.
- **A crossfade's handles move one end each.** The one after the cut sets how far it runs after; the one before sets how far it starts before. They used to set both ends together.
- **The longest fade is now 10 seconds**, up from 2.
- A crossfade is kept on its two edges: the incoming edge's fade is twice the part before the cut, the outgoing edge's twice the part after. Equal fades either side centre it on the cut, as before, so existing crossfades are unchanged.

### Assembly: three default fades, true-sounding crossfades, fades drawn as heard, F to the nearest edge, Shift+Delete
- **Separate defaults for fade in, fade out and crossfade** (in the Edit panel: *Default fades: in, out, cross*, in ms). A fade in after silence takes the first, a fade out before silence the second, and where two clips butt on one track the crossfade takes the third. That includes the cuts inside a pull, and a pull running straight on into the next of the same speaker. A fade set by hand on either side of a cut still decides it. The AAF carries all three. An episode saved before this opens with all three set to its one old default, so it sounds the same until you change them. Each is one undo step.
- **Crossfades were true crossfades** (both sides play through the overlap, each running past the cut), **but they dipped.** Both sides ramped in straight lines, and two different sounds summed that way drop about 3 dB in the middle, which sounds like a fade out then a fade in. Over a real cut they now hold their power (an equal-power curve). Over a split, where both sides are one stretch of the recording, they still ramp straight, which is what keeps that level. This is the Assembly's playback; Pro Tools applies its own crossfade shape to the AAF's dissolves.
- **The waveform under every fade is drawn as it plays:** faded, and a crossfade's two sides mixed, taken from the Assembly's own playback once the audio is loaded.
- **F with nothing highlighted** fades from the insertion point to the nearer edge of the region it's in. Toward an edge beside silence that's a fade in or out; toward a cut where two regions butt, it's a crossfade reaching as far on the other side. As with a highlight, a fade takes at most a quarter of its region.
- **Shift+Delete takes the highlighted audio out and leaves its time as silence,** so nothing after it moves. Inside a pull it becomes silence between the regions either side. Off a pull's start or end it's added to the gap before or after. A whole pull taken out goes, and its time joins the gap in front of it. There's a *Delete, leave the time* button in the Edit panel. Plain Delete still closes up.

### Assembly: Heal at a pull boundary joins the two pulls, or does nothing
- **Where the audio runs straight on from one pull into the next** (the same recording, the next one coming in where the first goes out), **H makes them one pull and the boundary is gone.** The first takes on the second's audio, its words in the text, its marks, its fades away from the join, and the gap after it. The second is IGNOREd and marked as merged into the first. It's one undo step, and undo brings both pulls back as they were.
- **Anywhere else, H at a pull boundary does nothing,** and the status line says why: different recordings, a gap in the recording, or an overlap. It used to move the first pull's end out to the next one's start and take away the gap between them, which shifted the rest of the cut while the boundary stayed.

### Assembly: drag up or down to zoom
- **While you scrub the playhead on the ruler,** moving the mouse up or down zooms: down zooms in, up zooms out, about the moment under the pointer. Moving across still scrubs.
- **A click in the waveform that goes up or down rather than across** puts the insertion point there and zooms about it the same way. A drag across still highlights.

### Assembly: a fade's end is marked
- **A dashed line runs top to bottom where each fade ends:** at the far end of a fade in or out (its other end is the region's own edge), and at both ends of a crossfade. It's the fade's colour, brighter for one you set yourself.

### Assembly: Shift-drag rolls a boundary, or trims into silence
- **Where two regions touch, Shift-drag the boundary to roll it:** the out before it and the in after it move together by the same amount, so the boundary slides and the audio either side stays where it is. Drag left and the earlier region ends sooner while the later one starts sooner. It works from either side of the boundary, inside a pull or between two, with the cut opened up (Show surrounding audio) or not. It used to roll only when you pressed right on the seam.
- **Where an edge has silence beside it, Shift-drag trims that edge alone:** the silence takes up the difference. Drag an in point left to fill the silence in front of it, right to widen it, and the audio before isn't touched. An out point works the same way into the silence after it. Nothing after the edit moves either way.
- **Shift-drag in the silence between two regions** still rolls both of them, keeping the silence.
- **Alt-drag** trims one edge alone into the silence at any boundary.

### Assembly: fade handles stop at nothing; Heal seals a crossfade
- **A fade handle only goes one way.** Drag it back to its edge and the fade is gone; keep going past the edge and it stays gone. It used to grow again on the other side.
- **Heal takes a crossfaded join from anywhere inside the crossfade**, not just within a few pixels of the cut, which zoomed in could be well inside the X.
- **Healing a cut inside a pull takes its fades with it,** in the same undo step. They used to linger and could come back on a later split at the same place.
- **Healing where two pulls meet makes them one pull,** so there's no seam left to fade (see the Heal entry above).

### Assembly: fades at every cut, and in the AAF
- **Every cut edge now has a fade, and the AAF carries it into Pro Tools.** A test import showed Pro Tools takes them. A fade in follows silence, a fade out comes before it, and where two regions butt there's a crossfade centred on the cut. The Assembly plays the fades exactly as the AAF joins them, so what you hear there is what Pro Tools opens. Both exports carry them. Nothing moves: every clip still sounds where it did without fades.
- **Default fade** (in the Edit panel, beside the default gap) sets one length for every cut you haven't set yourself. It's 10 ms on a new session. A session saved before fades opens with none, so a cut plays as it was checked.
- **Fade at this cut** gives the cut nearest the insertion point its own length; **use default** puts it back. A fade rides with its edge through a trim of up to a quarter second. It's one undo step.
- **F fades what's highlighted.** Across a cut where two regions butt, it makes a crossfade the length of the highlight. Over a region's start or end beside silence, it makes a fade in or out as long as the part of the region highlighted. Every cut in one highlight gets its own fade, as one undo step.
- **Fades are drawn on the track:** a slope across the region, and a crossfade as an X, the two slopes crossing over the cut. Between two pulls the X is whole: the second pull's background used to cover half of it, so it read as a Y. One you set yourself reads brighter. Drag a fade by its handle, at the top where the slope ends (or the region's top corner), to set its length, live; at a crossfade either one sets both sides. The handles aren't drawn: the pointer turns to the slope's diagonal over one. The edge below still trims.
- No fades are heard while the surrounding audio is being heard (Skip edits off).

### Assembly: key changes
- **F is Fade** now. **Zoom out full** is **Alt+A** only, as in Pro Tools.
- **Follow playhead is Shift+F**, and **Script follows words is Alt+F**, so the two follows share a letter. Plain **S** does nothing now. **Shift+S** is still Skip edits, and **Ctrl+S** still saves.

### Assembly: it opens where you left it
- **Your listening settings carry over** from one session to the next, for every episode: playback speed, pre-roll (on or off, and how long), Return to start on stop, Follow playhead, Script follows words, the nudge amount, Skip edits, Normalize and Snap. The first time, playback still starts at 1.5×.
- **Each episode's Assembly opens where you left it:** the insertion point on the same moment of the same pull's audio (so an edit elsewhere since doesn't move it off), the same zoom, the insertion point the same distance across the screen, the same pull selected, surrounding audio shown or hidden, and the script scrolled to the same place.
- **If the Assembly was open when you closed PostBridge,** opening that episode opens it again, at that place. Close the Assembly yourself first and the episode opens at Step 4 as before, and the Assembly comes back to that place when you open it.
- This is kept in PostBridge's own preferences, not the episode file, so it holds even when you close without saving, and doesn't make an episode read as changed. The 40 most recent episodes are remembered. Find in recording isn't reopened: the Assembly opens on its track.

### Monolog: no more double starts at paragraph breaks
- **When the narrator reads straight on from one paragraph into the next,** each paragraph is its own pull. The first one's tail could run on past its last word into the next one's opening words, and those words were heard twice at the break. On Gunfighters 12 that was 13 breaks, from a few hundredths of a second up to 4 seconds (the Tecovas read). Now the first pull ends exactly where the next comes in, and they play as one stretch of the read.
- **Episodes saved before this are fixed when they open**, and the Step 3 log names how many pulls were ended. Only a tail that runs into the next pull's start is shortened. A next pull from earlier in the read (a pickup) or from another take is left alone.

### Assembly: Heal works where one pull meets the next
- **H now heals a seam between two pulls,** not just a cut inside one. (Changed later the same day: see "Heal at a pull boundary joins the two pulls, or does nothing" above.)
- **H only heals a join right at the insertion point** (within a few pixels of it), or every join inside a highlight. With none there it says so and changes nothing. It used to heal the nearest cut anywhere in the pull, which could bring back tape far from where you were and shift everything after it.



### Assembly: Show surrounding audio doesn't stop playback
- **Enter shows or hides the surrounding audio while the cut plays,** and playback carries on from the same moment of the cut at its new place on the track. It used to stop. A moment of surrounding audio being heard (Skip edits off) has no place once it's hidden, so the cut picks up where it resumes.

### Assembly: click a speech tick to go there
- **Click one of the ticks along the top or bottom of the waveform** (where speech starts and stops) and the insertion point lands exactly on it. The pointer turns to a hand over one. A click a few pixels off still takes it, and the middle of the waveform clicks as before. The ticks show when zoomed in far enough, with snapping on or off.

### Playback speeds: five steps
- **[ and ] now step through 0.75×, 1×, 1.5×, 2× and 3×**, in the Assembly and in Find in recording. The in-between speeds (1.25×, 1.75×, 2.5×) are gone. A speed picked before this moves to the nearest of the five on the next step.
- **Playback starts at 1.5×** each time PostBridge opens. A speed you pick holds for the rest of the run, in both views.

### Assembly: Heal a cut (H)
- **H heals the cut or split at the insertion point.** The two regions either side become one region of continuous audio. Whatever was cut out between them comes back, and any silence set at that join goes. It's one undo step, and the Edit panel has a **Heal cut** button.
- **Place the insertion point on the join, in either region beside it, or in the dimmed cut audio** with Show surrounding audio on. The nearest join in that pull is healed. **Highlight across several joins** to heal them all at once.
- A join that jumps back in the recording (a pickup from earlier in the read) can't be one region, so it's left, and the status line says so.

### Part titles: PostBridge knows the narrator reads them
- **A part named "Part …" now has its title read by the narrator,** as part of the script, with nothing written in. "[PART Part 1: Evan]" is Jordan's first line of narration in that part: matched in his recording for the part and placed ahead of whatever opens it. When the part opens with a pull, the title plays before the clip. Intro, Outro and other unnumbered parts are only names. A script that already has the narrator reading the title doesn't get it twice.
- **The title has a matcher of its own.** Narrators read a title more than once at the top of the take, so it looks for "part", its number and the title's words said together, and takes the last complete reading, as for any other line. A number the transcript dropped ("Part 1" written "part") still counts, and so does a near spelling ("Tanto" for "Tonto"). On Arizona Teens all six titles land on one clean reading each.
- **An episode already in Step 4 gets its titles when it opens.** Its saved work is renumbered onto the same lines, each title is matched in the part's recording, and nothing has to be matched again. If the saved results don't line up with the script one for one, they're left exactly as saved and the log says so; Step 3 then matches the titles.
- An earlier version of this today had Script Check warn and Fix Format write the title into the script. That's gone: there's nothing to write.

### Assembly: pre-roll with the surrounding audio shown
- **Pre-roll works with Show surrounding audio on.** It used to step back on the track, where the seconds before a pull are its dimmed handle. Playback skips dimmed audio, so it jumped straight back to the insertion point and there was no pre-roll. Now, with Skip edits on, the pre-roll is that much of the finished cut ahead of the insertion point: the end of the pull before, across its gap. With Skip edits off it's what's on the track, dimmed audio included.

### Assembly: a cut's sides are its boundaries
- **Only the middle half of a cut's dimmed audio drags the whole cut.** Near either side of it (its outer quarter, and at least 14 pixels however narrow the cut is), a press takes the boundary on that side alone, as on an edge. Grabbing a boundary no longer catches the whole cut by accident.

### Assembly: Snap on and off (G)
- **G turns snapping off and on**, with a **Snap** button in the Edit panel. Off, edges, highlights and rolls go exactly where they're dragged, as holding Ctrl does. It applies in Find in recording too. On is the default.

### Assembly: Normalize, and a cut drags whole
- **Normalize** (in PLAY · MONITOR, on by default) plays every pull at the one level: a quiet recording is brought up (by up to +32 dB) and a hot one brought down, and its waveform is drawn at that level too. The level is taken from a pull's speech peaks, not its single loudest moment. Playback only: the AAF and the files are untouched. Turn it off to hear the recordings as they are.
- **Drag a cut's dimmed audio** (with Show surrounding audio on) to move both its edges together: the out before it and the in after it slide as one, so the same length of tape comes out from a little earlier or later. Nothing after it moves. A click there still just puts the insertion point there, and a double-click still brings the cut back.

### Assembly: Show surrounding audio on the track (Enter), Skip edits (Shift+S)
- **Enter now shows the surrounding audio on the track itself.** Every cut inside a pull opens to show the tape it takes out, dimmed and marked "cut", with its words faint along the bottom. Each pull also gets 3 seconds of its recording either side, dimmed the same way. Enter again closes it all back up. The playhead stays on the same moment of the cut either way. The window used to switch to a separate source view instead.
- **What plays is still the finished assembly,** straight across pulls, jumping the dimmed audio. **Skip edits** (**Shift+S**, on by default) off plays the dimmed audio too, so you can hear what was taken out. Shift+S does the same in Find in recording, and no longer switches views.
- **Every edit works the same opened up.** Drag an edge into the dimmed audio to bring some of it back. Highlight kept audio and Delete to take it out. **Double-click a cut's dimmed audio to bring the whole cut back.** Click in dimmed audio to put the insertion point there.
- **The ruler and timecode read the finished cut's time** either way. Dimmed audio has no time of its own, and spotting marks stay on their audio.
- **A Step 4 card, or a double-click with the grabber, opens its pull on the track,** opened up and in view, not in a separate view.
- Cuts longer than 30 seconds, and jumps back in the recording (a monolog pickup), stay closed.
- **The whole-recording view is now Find in recording (Ctrl+F)**, for hunting a line far from where it was pulled or in another recording ("all pulls" and ADOPT). Ctrl+F or Enter comes back to the track. A line that was never found still opens there.

### Assembly source view: Skip cuts, Accept & next, one script
- **Skip edits is back in the source view** (**Shift+S**, or the button in PLAY · MONITOR). On, which is the default, Space plays only the pull's kept audio from the playhead and jumps over what its cuts take out. From inside a cut it starts where the audio picks up again, and from past the pull it plays the pull from its start. Off, it plays the recording straight through, as before. The setting holds while PostBridge is open.
- **Accept & next** (**Ctrl+Enter**, or the button in EDIT) accepts the pull on show as it is and moves to the next one, in the source view on that pull's recording. On the track it selects the next pull. An edit was already accepted as you made it, and a pull that's already accepted isn't accepted twice.
- **The script is shown once.** The source view no longer has its own script box above the waveform. The script pane on the left is the one script, and it lights the word being heard and scrolls to keep it in view in the source view too (Shift+F still turns that off). Audio outside the pull has no word lit.

## November 13, 2026

### Google Docs: SEND TO SCRIPT at the cursor
**SEND TO SCRIPT** now offers **AT THE CURSOR**: the pull lands where your cursor is in the Doc.
- **It needs the PostBridge panel open in the Doc.** Google only lets a script that lives inside the Doc see the cursor, so PostBridge comes with one. **SET UP THE PANEL…** in the Send to Script window has **INSTALL IN THE DOC**, which puts it there for you, once per Doc. Everyone who can edit the Doc then has the panel.
- **The install asks Google for one more permission,** to add scripts to your Docs; a browser tab opens for it the first time. Nothing else PostBridge does uses it. Each Google account also has to switch on "Google Apps Script API" once; if yours is off, PostBridge opens that page and says so. **COPY SCRIPT** is there for pasting it in by hand (Extensions → Apps Script) if the install is refused.
- **After the install:** reload the Doc, then **PostBridge → Open panel** and allow it, the first time. From then on the panel opens by itself whenever the Doc is opened; Google asks you to allow that too, the first time. **PostBridge → Stop opening the panel by itself** turns it off, and if the panel ever fails to open, the menu's last line says why.
- **UPDATE IN THE DOC** replaces the button once a Doc has the panel, and brings its script up to date with a newer PostBridge.
- **With the panel open,** click where the pull should go and send it. It arrives within a few seconds, on the line the cursor is on if that line is empty, otherwise just below it. The cursor moves to the end of the pull, so a run of pulls stacks in order.
- **Without the panel** the pull waits at the end of the Doc. Opening the panel, or **PostBridge → Put waiting pulls at the cursor** in the Doc, moves it. **Leave waiting pulls where they are** keeps them at the end.
- A Doc with no sections now asks **AT THE CURSOR** or **END OF THE DOC**, where it used to go straight to the end.

### Google Docs: SEND TO SCRIPT puts the pull at an `@@` mark
Type `@@` in the Doc where the next pull should go, then **SEND TO SCRIPT**. The pull lands exactly there and the `@@` is removed; nothing is asked. With no `@@` in the Doc it works as before: it lists the sections and adds the pull at the end of the one you choose. (Google does not let PostBridge see where your cursor is, so the mark stands in for it.) If the Doc has more than one `@@`, the first is used and the rest stay for later pulls.

### Episode sources: the interviewer's side pairs with short names
- **Recordings like `DJ.mp3` and `DJ (Jordan).mp3` now land in one source.** Two recordings of the same length were paired only when their names shared two longer words, so "DJ" and "Jim Gorges" were missed while "Dave Kaufmann" paired. Scan the folder again to fix an episode already set up; the source keeps its token and transcript.
- **Sources can be fixed by hand.** Each source has **combine with** (fold another source into it) and **+ recording** (attach a recording not in a source yet).

---

## November 9, 2026

### The waveform editor and the Assembly are one window
- **The Assembly window now has two views of the cut, and the separate waveform editor window is gone.** The **cut view** is the track as before. **Shift+S** (or **Enter**) flips to the **source view**: the pull at the insertion point drawn against its whole recording, with its edit points, cuts and marks on it, the script above and the word strip below, as the waveform editor showed them. Shift+S again goes back. The playhead stays on the same moment of audio either way: a moment the cut skips lands where its audio picks up again.
- **A Step 4 card opens the Assembly in the source view on that pull.** Double-clicking a pull on the track, or Enter, does the same.
- **Each view plays what it shows.** The cut view plays the cut. The source view plays the recording straight through, so you hear what's outside the pull. This replaces SKIP CUTS: to audition the edit, flip to the cut view. One playback speed serves both.
- **Edits in the source view are saved as they are made,** like edits on the track, through the same accept and undo. ACCEPT, CANCEL, PREVIOUS and NEXT are gone. The source view never moves edit points on its own: the old editor snapped a matcher's guess to the nearest speech edges when it opened, which would now change the cut just by looking at it.
- **One set of keys in both views.** Space plays. **B** splits at the playhead. **C** takes half a second out from it (two edit points with a cut between), in the cut view too. **I** / **O** set the pull's IN / OUT to the playhead in the source view. **M** / **X** / **N** drop marks. **,** and **.** nudge the edge or region last taken. **←** / **→** step to the previous / next pull, passing over IGNOREd ones. **Ctrl+Z** is Step 4's undo. **F** fits the view, **R** / **T** zoom. **Script follows words** moves to **Shift+F**. The panels list the new keys.
- **A split stays two regions in the source view.** The old editor merged butted segments on every change, so its C had to leave a hole. Now a split is two regions of continuous audio in both views and in the AAF, as it always was on the track.
- **ADOPT from the "all pulls" search** still reassigns the pull to the other token and recording, as one undo step; the source view then shows the new recording.
- **A line never found** opens on the first 30 seconds of the recording to look in, as before. Nothing is saved until an edit point is moved.
- **The Assembly window stays open when Step 4 rebuilds its cards** (a reconcile landing, a VO take re-read). It used to close with them. It refreshes onto the new cards, on the same pull and view; an edit made before the rebuild is kept and one made after lands on the card now on screen. Leaving Step 4 for another screen still closes it.

### Assembly: Shift edits move nothing after them
- **Shift-drag right on a seam to roll it.** The out point before the seam and the in point after it move together, so one region grows by what the other loses, and everything later on the track stays where it is. This works on a split or cut inside a pull, and between two pulls. The seam snaps to where speech starts and stops, and to the insertion point. Ctrl places it freely.
- **Shift-drag in the silence between two regions rolls them too.** Both edges move together and the silence between them stays the same length.
- **Shift-drag either side of a seam to trim that side alone, leaving silence.** Trimming a region shorter leaves silence where the audio was, instead of pulling everything after it up. Opening a region out uses up the silence beside it, and stops when that silence is gone. The status line shows how much silence is left.
- **Without Shift, nothing has changed.** A trim still shuffles everything after it.
- Each of these is one undo step, even when it changes two pulls.

## November 5, 2026

### Waveform editor: spotting marks
- **The waveform editor now has the Assembly track's spotting marks.** **M** drops a music inflection at the playhead, **X** an SFX spot and **N** a note, even while the clip plays. The MARK buttons beside UNDO do the same. Drag a flag to move it (it snaps like an edit point, and Ctrl places it freely). Double-click a flag to name it. Delete, Ctrl+click or the flag's right-click menu removes it. An SFX spot or a note opens for naming as soon as it lands.
- **The editor and the Assembly track show the same marks.** Each mark belongs to the pull and is pinned to its moment in the recording. A mark set in either view shows in the other straight away and reaches the AAF's MUSIC, SFX and NOTES tracks the same way. A mark is saved as soon as you make it, like on the Assembly track, so CANCEL doesn't remove it. Ctrl+Z in the editor does, and so does Step 4's undo.
- **A mark outside the kept audio is drawn hollow.** That shows where the export will put it: at the point where the pull's kept audio picks up again.

### Waveform editor: the script lights up as the clip plays
- **The word being heard now lights up in the script above the waveform, and the script scrolls to keep it in view,** the way Pull Quotes does in its transcript. The script is lined up with the transcript of the clip, so a word the speaker skipped or said differently stays dark. The highlight clears when playback stops or another clip loads. Pull Quotes and the waveform editor now share the same highlight code.

### Waveform editor: Accept works after Step 4 refreshes
- **Accepting no longer throws "invalid command name … label".** With the editor open, anything that rebuilt Step 4's cards (a refresh, an undo) left the editor holding the card it was opened from. Accept then tried to update that card's label, failed, and stopped before the clip was counted and saved, so the accept could be lost. It now goes to the card on screen for that pull, and if Step 4 isn't showing at all, the edit is still kept and saved.

### Google Docs: shared drives, and Docs with tabs
- **A Doc on a shared drive no longer fails with "File not found".** FETCH & CHECK could read the text but not the file's name and version, because Google hides shared-drive files from a request that doesn't ask for them. The picker now browses shared drives too.
- **A Doc with several tabs asks which tab is the script.** The fetch used to run every tab together, so production notes and dramatizations were read as script. PostBridge now asks once, names the tab on the Stages card, and fetches, checks, writes notes, fixes format and sends pulls to that tab only. **CHANGE TAB…** picks another. A Doc linked before this asks the next time it is fetched.

## November 3, 2026

### Step 2's REFRESH asks first, and adds files unassigned
- **REFRESH now says what it found and asks before changing the pool.** It used to add every media file in every folder holding a pool file, which on Mike Williams meant 45 more, and assign each one to a token guessed from its name. Since the export carries every assigned file, that could add tracks to a session, and saving kept them.
- **What it adds comes in unassigned,** so a refresh never changes what the export carries. Assign the ones you want yourself.
- **A file no longer on disk is named before it is removed,** with its assignment, so a drive that isn't mounted can't quietly empty the pool.

### Export says when a side of a conversation has gone missing
- **Export now warns before building when a token has lost a recording since it was matched.** Scott's side had dropped out of Mike Williams' Step 2 pool after his pulls were matched in the mix of both sides, so the export carried only Jordan's. The warning names each token and the files Step 2 still gives it. Add the missing recording in Step 2, assign it to the token, and export again. It also shows if a recording has changed on disk since it was matched.
- **A token with no files in Step 2 no longer exports from the mix it was transcribed from.** That mix is for Whisper only, so those pulls are left out and the warning says why.

### Google Docs: no README to read before it works
- **The installer can carry the Google set-up.** With the repository secrets `GOOGLE_CLIENT_JSON` and `GOOGLE_PICKER_KEY` set, the Windows and macOS builds include the team's OAuth client file and Picker key, so Google Docs works straight after installing.
- **Otherwise PostBridge walks you through it.** The first time you use Google Docs, it says which of the two files it needs, lets you choose each one, checks it is the right kind of file (a Desktop app client, a real API key) and copies it where it belongs. It used to point you to the README.

### Pulls whose recording isn't assigned in Step 2 are back in the cut
- **A pull now plays from the file it was matched in when Step 2 gives its token no files.** Every one of that token's pulls was left out of the Assembly, and out of the AAF and XML exports, though Step 4 listed them. On Mike Williams that was all ten BRIAN_WINCHESTER_CONFESSION pulls. When Step 2 does give the token files, those are still what plays.

## October 30, 2026

### Assembly and Step 4: rendering speed
- **The script pane no longer redraws all of itself every time words come in.** While a transcript pass ran, the whole pane was rebuilt every 1.2 seconds, and that stalled the whole window. Now only the pulls whose words changed are replaced. On a real 248-pull episode, one of those updates went from about 400 ms to about 16 ms, and the time an edit takes to show went from about 200 ms to about 55 ms.
- **The track redraws less, and more cheaply.** It redraws only when words in view have changed, and a burst of wheel notches or held-down zoom keys draws once. The overview strip is redrawn only when the cut changes. A redraw went from about 60 ms to about 36 ms.
- **Step 4 opens faster:** about 3.5 seconds down to about 1.25 on the same episode. It was laying every card out twice.
- **With FOCUS on, Step 4 now opens with one part open.** It used to open with every part open until you clicked one.
- **Fixed the scrollbar error in the console window** (`_SlimScrollbar ... missing 1 required positional argument: 'e'`). Closing the Assembly left its timers running, and one could fire into a new screen's scrollbar. Closing now cancels them all.

### Assembly view: cancel the transcript refinement
- **The Refine button becomes Cancel refining while a pass runs.** The pass stops at its next segment and stays stopped, including when you come back to Step 4 or pick another model, until you press Refine or reconcile the script again. What it had heard of the file it was on is dropped, so that file goes back to its draft; files it had finished keep their new words.

### Waveform editor: opens full screen, zoom keys centre on the cursor
- **The waveform editor opens full screen,** on the monitor the app is on.
- **R, T, + and - now centre the view on the cursor.** They used to hold the middle of the view, wherever the cursor was. While audio plays they use where you clicked, not the moving playhead. At the very start or end of the file the view stops at the edge. The scroll wheel still zooms around the mouse pointer.

### Tiny first, top of the script first, and transcripts say which model made them
- **Script → Session starts at the top of the script.** Files are transcribed one at a time in the order the script comes to them, so a VO intro goes before the interviews that follow it. A file that already has a transcript doesn't wait its turn, and a slow multi-track mix now waits for its turn too instead of holding everything up at the start. The second pass keeps the same order.
- **Work starts on the first lines, not the whole file.** Lines land on Step 4 and the Assembly as tiny gets about 5 seconds past them, and Step 3 moves on to Step 4 by itself when the first real match is in. On a four-minute read, the first VO line was in about 5 seconds after Whisper started on it, and each interview pull followed as tiny reached it. Whatever you've accepted or edited stays yours. When a file finishes, its whole transcript corrects any line that landed early. Lines tiny hasn't reached read plain in the Assembly rather than struck through as never said.
- **Pull Quotes always drafts with tiny first,** including a session you aren't looking at. It used to skip the draft unless the session was on screen. A session opened part way shows what has been heard so far.
- **A VO line moved to a new file by hand** gets tiny, then the chosen model, rather than a long wait with the chosen model alone.
- **Session files say which model made them.** `.pb_session.json` files and the sessions inside episode files now carry `"model"`, shown on the session's row and status line, and in CHECK TRANSCRIPTS. Older sessions go by the model recorded on each word.
- **A transcript's label stays true across machines.** Re-saving Jordan's transcript here used to relabel it with whatever model you had chosen. It now keeps the model that actually made it. A session that's only a tiny draft gets a second pass here like any other draft; any other model is left as it is.
- **A plain-script monolog works the same way.** Step 4 and the Assembly open once tiny is past the first paragraph, with one row per paragraph of the script, and each fills in as tiny passes it. When the whole read is heard, the real cut takes over: straight away if you haven't touched anything, otherwise when you press **Update the cut**, keeping what you worked on. The paragraphs left over fill in meanwhile, so the whole read is there to work in. A line retaken later in the read keeps its first reading until the real cut arrives.
- **Not covered:** Refine doesn't redo a Pull Quotes session made with another model; re-transcribe that in Pull Quotes.
- **Whole-episode first pass may take longer.** `FULL_TRANSCRIBE_CONCURRENCY` in `config.py` is now 1, so the first file comes first. Raising it finishes the pass sooner but the first file later.

### Leaving a folder scan stays left, and background crashes get reported
- **A folder scan no longer pulls you back when it finishes.** If you left the episode screen while its folder was still being scanned, the end of the scan sent you back to that screen and wiped the one you had moved to. With the episode closed, it crashed instead. The scan's results still reach the episode.
- **Crashes in work handed back to the screen now reach the console.** They were thrown away, so a screen that crashed while building stayed blank with no explanation. They now print like every other error. A background job updating a screen you have already left stays quiet, since that is no fault.

### Opening a session with a big media pool, and `/` nudges by the default gap
- **Opening a saved session no longer throws "bad window path name".** A session that goes straight to Step 4 left Step 2 while its media pool was still filling, and the rest of the pool failed to load. Step 4 now waits until the pool is full. That also fixes what the error was hiding: rows that hadn't loaded were missing from the pool, so going back to Step 2 or saving could drop those files' assignments.
- **`/` in the Assembly view nudges later by the default gap,** in place of the big nudge. `,` and `.` still use the Nudge by value.

### Google Docs: SEND TO SCRIPT asks which section
A pull sent from Pull Quotes used to land at the very end of the Doc, to be moved by hand. **SEND TO SCRIPT** now lists the Doc's sections and adds the pull at the end of the one you choose. It reads draft section lines as well as `[PART …]` headers, highlights the section you used last, and goes to the end of the Doc only when the Doc has no sections.

### Google Docs: Fix Format works in the Doc
**FIX FORMAT IN DOC** in the findings window makes Fix Format's structure repairs in the Doc itself, so there is no `_fixed.txt` to paste back. It asks first and lists what it will do, changes only the lines that need it, removes PostBridge's notes, then fetches and checks again. Wording and timecodes never change, and the Doc's version history can undo it.

### Google Docs: plain scripts pass Script Check, and notes land by the pull they concern
- **LINK GOOGLE DOC… now appears on the Stages card.** The Google Doc buttons on the Script → Session row were never drawn, so there was no way to link a Doc. The same mistake stopped the AAF → XML button from saying **OPENING AAF…** while a large AAF is read; it does now.
- **A plain narration script no longer reports errors.** Script Check called a Gunfighters script broken ("No pulls and no VO blocks were parsed") even though it loads and cuts correctly, and **WRITE NOTES INTO DOC** would have written that into the Doc. It now reports nothing to fix.
- **Notes go under the pull they are about.** A finding that names a pull or a token now sits under that pull, where most used to pile up at the top of the Doc. On a long script with transcripts next to it, that took the notes at the top from 137 of 142 to 14. Only findings about the whole script stay at the top.
- **One line can hold several notes,** in the order Script Check lists them.

### Long interviews transcribe without running the machine out of memory
- **Whisper now gets a long file ten minutes at a time.** It builds its buffers for all the audio it is handed before it decodes a word, about 3.7 GB per hour of audio per pass. Pull Quotes runs two passes at once on a GPU, so an interview much over an hour could use all the memory on the machine and take everything down. Each window ends on the quietest moment near its end, so no word is cut in two. Files of ten minutes or less go through as before. There is no need to split a long interview by hand any more.
- **Whole-file transcription no longer stops at 2:46:39.** Audio past that point was silently left out, and an audio extract that took over a minute failed.

### Export: the sequence takes the save file's name
Choosing where to save on Step 5 now fills in **Sequence name** with the file's name, without its extension, for AAF and XML alike. You can still retype it afterwards. A cancelled dialog leaves it alone.

### Update the cut keeps your work, and silence looks like silence
- **Update the cut keeps every pull you've worked on.** Its dialog promised that, but a pull cut before the app recorded its place in the script was thrown away, worked on or not. On Episode 10 that was all 67 pulls and their markers, and the result would then have gone into the episode file. A pull now finds its place from its own text. If one can't be placed, because the script has changed, the update is refused and the cut stays exactly as it was.
- **New pulls cover only the lines you haven't worked on, so nothing plays twice.** One long new pull used to be added whole around any edited pull inside it. New pulls also give way to tape a kept pull already plays. The dialog now says how many pulls stay and how many change.
- **Choosing another reading counts as working on a pull.**
- **A continuous read could play tape twice.** The rule that puts short removals back could also put back tape a pickup was already playing: on Episode 10, 3.67 s of "five of them decided". It now leaves that tape out. Ep 6 scores the same: 73 regions, precision 98.6%, recall 99.4%.
- **Silence between regions is blank.** Zoomed out, a pull's waveform was one shape that stretched across the silence between its regions, and a join could show the peak of the tape cut there. Each region is now drawn on its own, and the silence is bare track, without the pull's bar or edge.

### Assembly view: edits work from where you clicked
- **While the cut plays, edits use the insertion point, not the moving playhead.** Split (B), zoom (R and T), Open in editor (Enter), Other reading, and an edge snapping as you drag all go by the dashed cursor that stays where you last clicked. Before, a split landed wherever playback had got to. When playback is stopped the two cursors are in the same place, so nothing changes.
- **Spotting and pull navigation stay on the live cursor.** Music inflection (M), SFX (X) and Note (N) still drop where you are listening, as markers do in Pro Tools, and ← / → still move from there.

### Assembly view: zoom in to the samples
- **The zoom goes much further in.** It stopped at 800 px/s, about 2 s across a 1700 px window. It now goes to 128,000 px/s, about 13 ms across the same window, with 4 px to a sample of the 32 kHz audio the Assembly plays. Edits still land on the AAF's 48 kHz grid.
- **Up close you see the audio itself.** The waveform was drawn from a 400-a-second summary, so zooming past that only made it blockier. From 400 px/s in, each pixel spans its real lowest and highest sample, in both directions, and past one sample a pixel it is a line through the samples. Each region is drawn on its own, so tape cut between two regions never shows at the join.
- **The ruler and clock keep up.** Ticks go down to a millisecond, and the playhead readout shows milliseconds once you're zoomed in that far.
- **Delete works on a span down to 1 ms.** Anything under 40 ms used to be ignored without a word, so a click you'd zoomed in to find couldn't be taken out.
- On Episode 10's real audio, a redraw took 7–22 ms at every zoom level tried.

### Assembly view: the text is just the text; spotting, nudge and marker changes
- **The text shows the words of the cut and nothing else.** Excised words, handles, marker labels and the `#003 TOKEN` headers are gone. A plain narration script reads as paragraphs. On an interview, the speaker's name appears only where the speaker changes, and part headings stay.
- **It reads as the script, and only differences are marked.** Where a word was said as written, you see the script's wording, with its punctuation and spelling. Script wording that wasn't said is struck through. Words said that aren't in the script are tinted, because there is nothing to strike for them. A word you delete from the script therefore shows struck, and a false start the cut removed doesn't show at all. Casing, punctuation and hyphenation don't count as differences, and neither does Whisper's spelling of a capitalised name ("Hardin" / "Harden"). A different word form does ("killings" / "killing").
- **While tiny's words are still in place, differences aren't marked.** They are probably tiny mishearing. Those words just read faded, and differences appear once the better model has heard them.
- **A line out of the cut is struck through.** That covers a line never found in the read and a pull you deleted whole. Right-click a deleted pull for **Bring back into the cut**; Enter opens a line that was never found in the waveform editor.
- **Retired with the cut words:** Restore (H, Ctrl+H), Show cut words (Shift+W) and the Script / Transcript switch (W). Undo, the track's trims and the waveform editor bring tape back.
- **Spotting is Music inflection (M), SFX (X) and Note (N).** Music in and out are gone from the palette and the keys. Marks already saved in a session still show and still export, and can be deleted. **Return to start on stop** moved to Shift+N.
- **Nudge is in time, not frames.** It defaults to 100 ms and can be set to 10 ms, 500 ms or 1 s in the Edit panel, and the choice is kept. `,` and `.` nudge by that amount. `/` is a big nudge later, by the next value up (at 1 s it stays 1 s). `<` and `>` are gone.
- **Playback isn't held in by a highlight.** Selecting still leaves the insertion point at its start, but Space plays on past the end and the highlight stays. (This reverses the Assembly's earlier play-only-the-selection behaviour.)
- **Ctrl+click deletes a mark on the ruler, and right-clicking one offers Name and Delete.** Both are one undo step.
- **Pick the model right beside Refine.** The TRANSCRIPT panel has the same model picker as Step 2, next to **Refine with `<model>`**.
- **You can see it running.** While a pass runs, the button reads **Refining…** and lights up, a bar fills across the panel, and the line under the track shows "Refining with small  34%", so it stays in view even with the panel squeezed.

### Plain scripts: a continuous read stays in one piece
- **A read that carries on across a paragraph is one region.** Every paragraph used to start a new pull, so a straight read was chopped into clips with nothing removed between them. On Ep 10, 44 of the 115 joins removed nothing. On Ep 6, 34 of 40 such joins sat inside one continuous region of the finished edit. A new pull now starts only where the tape breaks, so a pull can cover several paragraphs.
- **A cut has to be earned by a retake.** A line reworded as it was read was being cut out of the middle of its sentence. Ep 10's script says "a memoir from 1912" and the narrator read "a memoir he published years later in 1912", which came out as "a memoir he Siringo claimed". Now a short removal (6 s and 12 words at most) goes back in unless its words are said again right beside it, or the narrator stopped before saying them. "[That fall, he complained,] that fall, he complained to the mayor" is still cut.
- **Pauses inside a reading are left alone up to 4 s** (was 2 s). Longer ones are still taken down to about a second.
- Scored against the finished Ep 6 edit: 118 regions down to 73, with precision unchanged at 98.6% and recall up from 99.3% to 99.4%. Ep 10 went from 116 regions to 61. Re-run the reconcile to get the new cut; an opened session keeps the cut it was saved with.

### Pull Quotes: cancel a transcription, and step away from one
- **Cancel.** While a session transcribes, its TRANSCRIBE button reads **■ CANCEL TRANSCRIPTION** and its row in the project list has **■ CANCEL**. The session goes back to the transcript it had before the run, including one the re-transcribe dialog had cleared. It stops at the next segment, so within a few seconds.
- **A transcription you've stepped away from is still there.** Leaving Pull Quotes and coming back reloaded each session from its file, so a running transcription showed neither its progress nor its transcript, and an edit after it finished could save the empty copy over the result. The running session now comes back as itself, and a run that finishes while another project is open still saves to its own episode.
- **Part of a transcript no longer passes for all of it.** A save during a run could write what had been decoded so far beside the audio, where a later reconcile would take it for the whole recording.

### Script → Session: cancelling and starting over
- **Opening Script → Session could crash after a Step 1 screen had come and gone**, leaving the workflow unable to start until the app was restarted (`invalid command name …!label`).
- **Cancel stops the transcription.** Step 3's CANCEL used to wait for Whisper to finish the file. It now stops within a segment.
- **A cancelled run can't pull you off another screen.** Its return to Step 2 used to fire whenever it finished winding down, wherever you were by then.
- **Two reconciles can't overlap.** Starting a new one while the last was still stopping cleared the cancel, which set the old run's workers going again. The new one now waits on screen for the old one to stop, with **← BACK** to leave.

### Assembly view: return to zero, zoom out full, transient snapping
- **Return to zero (Home).** A new button at the front of the transport. The playhead, the insertion point, the track and the text all go to the top, and any selection clears. While the cut plays, it carries on from the top.
- **Zoom out full (Alt+A, as in Pro Tools; F still works).** This is the old Fit, renamed and given its Pro Tools key: the whole cut across the track.
- **Edges snap as they do in the waveform editor.** Dragging a pull's edge or either side of a cut lands on the nearest speech start or stop within 8 px, or on the playhead within 12 px. A highlight dragged on the track snaps at both ends the same way. It is the editor's own code, now shared from `match_review`. The snap points come from each pull's loaded audio and show as ticks on the track, and an edge turns amber while it is held. Hold **Ctrl** to place an edge freely. The playhead doesn't pull an edge it is already parked on, or a second trim of the same edge would stick. A plain click isn't moved, and a highlight made in the text keeps its halfway rule.
- **New defaults:** Return to start on stop on, Pre-roll on (2 s), Follow playhead off.
- **A cut that stands on a draft says so.** A re-run can be instant when a tiny transcript is already saved, with matches that are rough until the second pass lands, and nothing used to say that. Step 3's log now names each draft it picks up, and a line at the top of Step 4 reads "Working from a tiny draft" with the second pass's progress until it finishes.
- **Undo really un-accepts a pull.** Undoing an edit cleared the card's accepted look but left the pull's saved flag set. It came back accepted the next time Step 4 was built, and the second pass treated it as hand-edited.
- **Other reading shows only when a pull has one.** It used to show for any plain script, where it could only report that none was found. It comes and goes as a re-cut changes the answer.
- **Long pulls read in paragraphs.** Now that a continuous read can be one pull of several minutes, its transcript starts a new paragraph every 600 characters or so, at a sentence end or a pause of a second. The script view keeps the script's own paragraphs, and only times a pull's script when it is needed, so a redraw stays quick on an episode of long pulls.

### Assembly view: edit by highlighting the transcript; tiny first, your model behind it
- **The text beside the controls is now the transcript of the cut.** It reads as Whisper wrote it, with casing, punctuation and figures. **W** swaps the script back in; a pull with no transcript shows its script line either way.
- **Highlight words to select their audio.** Drag across them, double-click a word, triple-click a whole pull, Shift-click to extend. The selection shows on the track, and a selection made on the track lights its words in the text. Space, Del, B and the spotting keys all work on it, and so does the right-click menu. Ctrl+C copies the words. A music in lands at the start of the highlight and a music out at its end. An edge sits halfway to the neighbouring word (0.15 s at most), or at the region's edge when nothing is said between. This edits the audio, not the words: there is no typing corrections into the transcript.
- **A selection can run across pulls**, in the text or on the track. Deleting or splitting across pulls is one Ctrl+Z.
- **Tape out of the cut stays in the text, struck through:** what went from inside a pull, and about 2 s either side of it. A long run shows its first and last six words and a count (`[103 words]`). **H** (or Ctrl+H, Pro Tools' heal) puts highlighted words back; put back between two regions, they heal into one. A pull deleted whole reads as "not in the cut", and H brings it back. **Shift+W** hides the struck words.
- **Script → Session transcribes like Pull Quotes.** Anything new gets a tiny pass in Step 3, so Step 4 and the Assembly open straight away. The model you chose then runs in the background, one file at a time. On a four-minute stretch of the Ep 6 read, Step 4 was up 13 s after RECONCILE and `small` finished 10 s later.
- **The transcript firms up while you work.** Tiny's words read faded until the second pass reaches them; the new words arrive every second or so without moving your highlight or the scroll. The new TRANSCRIPT panel shows how far it has got. **Refine with `<model>`** runs the cut's files again after you pick a better model. Each transcript now says which model made it (the label always said `small` before), so a session closed part way picks up the next time Step 4 opens. Closing no longer warns about a second pass, since nothing is lost. Changing the model starts it over on the new one.
- **Better matches don't undo your work.** When a file finishes, its pulls are matched again. A pull you accepted or reassigned keeps your cut; marks and gaps you set stay on every pull; a pull never trades a usable match for no match. Nothing moves while the cut is playing or a drag is in hand, and afterwards the playhead and highlight stay on the same audio. Undo won't bring a draft match back, and the edits diff doesn't count a new match as yours.
- **A monolog is cut again once all its recordings are done.** If you haven't touched anything, the new cut comes straight in. Otherwise it waits for **Update the cut**, which keeps the pulls you edited, marked or ignored and re-cuts the rest. Its pulls are renumbered, so the undo history starts over. A new pull that overlaps one you kept is flagged for review, in case it repeats words.
- Words now count as in the cut by a point two thirds through them, since Whisper's starts run early. That had been leaving the first word of a pull out.
- Transcripts made before today have no casing, punctuation or figures, and read that way until **Refine with `<model>`** runs on them.

### Episodes: the episode file is the project's one file
- **Every stage saves into `<Title>.pb_episode.json`.** Script → Session and AAF → XML each asked for a JSON of their own on the first save, and Pull Quotes wrote a `.pb_session.json` for every interview. From an episode, SAVE (Ctrl+S) now amends the episode file, with no dialog and no other project file. SAVE AS saves the whole episode under a new name.
- **Stepping through keeps it up to date.** Going back to the episode or to Home puts a stage's work in without being asked, and so does a finished reconcile. Pull Quotes sessions save themselves as before, now into the episode, within a second of an edit.
- **Each stage reopens from that file**: Script → Session at Step 4 with its results and Step 4 state, AAF → XML with its setup and syncs, Pull Quotes with its transcripts. Transcript checks and reconcile find sessions in the episode too.
- **Older episodes convert when opened.** The `session.json`, `*_setup.json` and `.pb_session.json` files they linked to are read in and left on disk, unused and safe to delete. Paths follow a project that has moved since those files were written. Bill Richardson's session still named `F:\Blood Trails\…` after the project moved into Dropbox, so opening it stopped at "Script not found". It now opens at Step 4 with all 181 pulls and all 11 audio files found. Ctrl+S takes 34 ms, and the episode file is 0.47 MB (the session file alone was 0.81 MB).
- **The folder can move.** Paths under the project folder are stored relative to it, for the stages as they already were for sources.
- **A failed save can't damage the project.** The file is written beside itself and swapped in only once complete.
- **A script or AAF belongs to the episode** when the episode links to it or it sits inside the episode's folder. That includes one opened from Home with no episode open: its first save finds the project's episode instead of asking. Work from outside the folder keeps a file of its own.
- Still written: `.pb_transcript.json` beside the audio and the `.pb_cache` folder. These are transcript caches and per-edit recovery, not project state.

## October 27, 2026

### Assembly view: the default gap lives with the cut; the script follows the words
- **The default gap is set in the Assembly view, not at export.** Step 5's "GAP BETWEEN PARTS" was never a gap between parts: it is the silence after every pull whose own gap you haven't set. It applied to the AAF and to the Assembly alike, so changing it on Step 5 after assembling re-spaced the cut without your hearing it. It is now **Default gap** in the Assembly's Edit panel. The cut redraws as you change it, gaps you set by hand stay as they are, and it is one Ctrl+Z like any edit. It is still saved with the session. The field is gone from Step 5. Under the track, a gap set by hand reads bright and a default one dim.
- **The script scrolls with the words being said.** When the lit word leaves the middle of the pane, the script glides it back to about a third of the way down; a seek jumps straight there. Scroll the script yourself and it stays put for four seconds. **Script follows words** (Shift+S) turns it off, separately from Follow playhead (S). On the Chai Vang session the lit word stayed in view for all 250 samples of a 12-second play that started with the script scrolled to the top.

## October 26, 2026

### Waveform editor edits stick again; Assembly layout, inflections and notes
- **Accepting in the waveform editor edits the pull you opened.** Since the Assembly's track editing went in (Oct 21), Accept wrote the edit into the last card in Step 4, whichever card the editor was opened from. So no editor edit appeared to stick, in Step 4 or the Assembly. Each card's editor now accepts into its own card, and the Assembly redraws.
- **The controls sit beside the script, in resizable panels.** Session, Play · Monitor, Edit, Spot, View and Mouse · Speakers stack to the right of the script, and their buttons wrap to the panel's width. Drag the divider to narrow the script, drag between panels to size each one, and drag above the track as before. The layout is remembered for next time.
- **Back to Step 4, and save, from the Assembly.** **◂ Step 4** (Ctrl+=) brings the cards forward, and Ctrl+= on Step 4 comes back, like Pro Tools' Edit / Mix toggle. **Save** (Ctrl+S) saves the session as the header's SAVE does.
- **Music inflection (U).** A music moment you haven't called an in or an out yet: a blue diamond in the music lane, `Inflection 3` until named. It goes out on the MUSIC track.
- **Notes (K), in a lane of their own.** For anything else worth marking, a second marker lane on the ruler. A note opens straight into naming it, like an SFX spot. They go out on a new NOTES marker track after SFX.
- **Double-click a region with the grabber to open it in the waveform editor.** (Double-clicking a pull's body had stopped opening it when the Smart Tool zones went in.) Double-clicking with the selector takes the whole region.

### Assembly view: split and nudge regions, karaoke script, quicker SFX naming
- **Split a pull into regions (B, or Ctrl+E as in Pro Tools).** The region under the insertion point (the playhead, while the cut plays) splits in two there; with a span highlighted it splits at both ends, so the span becomes a region of its own. The two sides are the same continuous audio, and each trims and moves on its own. Every region is its own clip in the AAF.
- **Nudge a region for pacing (`,` / `.` a frame, `<` / `>` ten).** The selected region moves earlier or later, and everything after it moves with it, shuffle-style. It stops once it butts against what plays before it. A grabber click (bottom half) now selects the region under the mouse rather than the whole pull; on a pull with one region that is the same thing. Dragging a region moves it the same way, and the silence opened inside a pull drags like a gap, with its length shown under the track.
- **Every split and nudge is a Step 4 edit.** It commits through the card's accept, shares Step 4's undo, is saved with the session and the Step 4 state, and reaches the AAF and the XML export. Placement still comes from `engines.layout_timeline`, which now reads the silence at each join from the pull's new `seg_gaps`. An edit in the waveform editor keeps the silences at the joins it leaves alone. Swapping a monolog reading drops them.
- **Regions that butt stay separate.** Trimming a cut closed no longer welds its two sides into one segment, so a split survives. Delete over a moved region takes its silence out too.
- **The script lights each word as it is said.** While the cut plays (or wherever the playhead sits), the word being spoken is highlighted in the script pane, matched from the transcript. Where the transcript words it differently ("gonna" for "going to"), the time between the matched neighbours is shared out. Each playback tick does one lookup, about 7 µs, and touches the text only when the word changes.
- **M drops an SFX spot straight into naming it.** The same name field a double-click opens appears at once; Enter keeps the name, Esc leaves the count (`SFX 7`). Music in and out still just drop.
- **Enter in a text field no longer opens the waveform editor.** Pressing Enter to finish a mark's name also reached the window's own Enter shortcut, because the field had already closed by then. Enter now only commits the field.

### Script → Session: plain scripts cut a narrator's raw read (Gunfighters)
A script with no markers (a title, then paragraphs) now loads as a plain narration script instead of being refused. The export is the VO track alone, with no PARTS markers; underscore rules between sections are only paragraph breaks. Step 2 offers one target, **VO: Narration**, that every audio file takes; reconcile (`monolog.py`) lines the whole script up against the whole raw read and keeps the last full reading of every stretch. False starts, retakes, stumbles and talk between takes are cut. Lines reworded as they were read, ad-libs read straight through and pickups recorded after their paragraph are kept, the pickup spliced in place. Edit points come from the waveform: in ~0.05 s ahead of the voice, out ~0.6 s after it dies away, and silences over 2 s inside a reading are trimmed to ~1 s. Lines never found come up as no-match rows.
- Scored against the finished Ep 6 edit (98.9 min of raw read, 35.0 min kept): PostBridge keeps 35.7 min. Its cut holds 99.3% of the words the edit kept, and 98.6% of its words are in the edit, with edit points within 0.04 s of the editor's at the median. The remaining differences are mostly editorial trims and choices between readings.
- Assembly view: a ✂ badge under the track wherever the cut skips tape, showing how much went; hover it to read what was said there. Pulls with more than one reading show `reading n/N`; ↑ / ↓ swaps the reading, with undo (Step 4's undo now restores which reading a VO pull uses).
- Episodes launch a plain script's narrator recordings already assigned to VO: Narration.
- `monolog_bench.py` scores a run against any finished edit's AAF → XML export.

### AAF → XML: Step 2 stops hanging
Measured on a 16-source episode with a 600-clip AAF; every number is from that session.
- **Opening from the episode** read the AAF twice in a row on the UI thread, about two seconds each with the window frozen. It is now read once, in the background, while the AAF → XML button reads OPENING AAF…; the read is kept while the file is unchanged, so Step 2 and the setup pre-fill share it. Launch to Step 2: 3.7 s → 2.0 s, and the window never freezes for more than about 0.4 s.
- **Moving around Step 2.** Every SOURCE ASSIGN / SOURCE SYNC switch, lock, accept, ALIGN accept, undo and reference change tore the page down and rebuilt it, about 650 ms each. Each page is now kept while the other one shows, and only the rows whose state changed are redrawn. A redrawn row is laid out before it replaces the old one, so nothing else on the page resizes; each resize used to repaint every widget on the page. Tab switch: 650 → ~200 ms. Lock, accept, undo: 670 → ~50 ms. Results landing during SYNC ALL update their rows in place.
- **A sync that finished after its row was redrawn** (a tab switch or another row's lock while it ran) crashed partway through applying its result. The row was left with an offset but no state, so ACCEPT did nothing. It now lands on whatever row is showing, and a redrawn row keeps spinning until its result arrives. Pressing SYNC ALL twice no longer runs a source's sync twice.
- **ALIGN on long recordings.** Every redraw rescanned every sample of both recordings, which is 64 million for a 2 h 14 min Riverside file, so each drag step took 40 ms. The waveform is now drawn from a min/max peak pyramid built once on load: 4 ms per redraw, 7 ms per drag step.
- **Error messages that never appeared.** A failed SYNC now says why in a dialog instead of only showing "⚠ error". The same goes for a failed PREVIEW, a failed ALIGN load (which sat on "Extracting waveforms…" forever), a failed waveform-editor load and a failed episode folder scan. Each handler referred to the exception after Python had unbound it.
- Auto-match now picks a source's reference audio on SOURCE ASSIGN too, not only once SOURCE SYNC has been drawn.

### Episodes: cameras go to the recordings they were shot with
On the same episode, six of the sixteen Step 2 sources had another recording's camera. Each synced at 0–77% against it, or at 94% against the footage of a different part. Every one syncs at 100% against its own camera.
- **Each camera now goes to the recording it matches best.** Discovery used to take recordings longest first and give each the cameras that scored near its best as "other angles". So Part 2 took the Part 5 and Part 6 cameras, and Parts 5 and 6 fell back to whatever was left.
- **A copy suffix is not a part number.** "Richardson Part 5 (1)" matched "Part 1.MP4" as well as it matched "Part 5.MP4".
- **Sessions that share a name all survive.** Three Riverside sessions all reduced to "riverside", and each replaced the last, so two sessions' cameras were attached to nothing. Such sessions are now named after their first recording.
- **One common word is not a match.** Running time plus a single shared word ("Interview") had given the grandmother's recording an unrelated camera of the same length.
- **Rescanning corrects guesses and keeps decisions.** A rescan used to keep every camera list it found, so a wrong pairing could never be fixed by scanning again. It now re-proposes cameras that nobody chose, and keeps the name, token, VO part and stage memory; a rescan used to drop VO parts. Sources you made or edited stay exactly as they are. Script → Session and AAF → XML saves that place a recording or camera now count as your edits. A source you made with recordings but no cameras, such as one Script → Session made for a token, takes the cameras discovery finds for those recordings. No file ends up in two sources. **Rescan an existing episode once to get its pairings corrected.**
- **Script → Session no longer relabels a narrator.** Assigning a camera to a VO part stamped that part on whichever source held the camera, even when a scan had put it there wrongly. The camera now moves to the source narrating the part.
- **Step 2 auto-match stays out rather than guess.** It ignores copy suffixes, never pairs names whose numbers disagree ("…_0388" with "…_0453", "Part 5" with "Part 1"), and needs more than one word of a short name. An unassigned row is plain to see, while a wrong camera can sync convincingly.

### Episodes: saving works like everywhere else
- **Ctrl+S saves what's on screen again.** Showing the episode screen took Ctrl+S over for good. From then on, Ctrl+S in AAF → XML, Script → Session and Pull Quotes saved the episode instead of that stage's own file: no first-save dialog, no SAVED ✓, and the stage's work stayed unsaved. Ctrl+S now goes through the same quick save as the header SAVE on every screen. SAVE EPISODE shows SAVED ✓ too.
- **Unsaved means different from the episode file.** Coming back to the episode from a stage read as unsaved, because the comparison point was the stage's last save, so closing asked about changes that didn't exist. The stages write into the episode as they save, so an edit is now measured against the file itself. A moved folder doesn't count as a change.
- **Closing asks about the episode from anywhere.** The episode stays open under the stages and Home. Closing from there with episode edits not yet saved used to lose them without asking. Now it asks, and Save writes the episode without marking the stage's own work saved.

## October 21, 2026

### Assembly view: Smart Tool, command bar, speaker colours, monitoring
- **The mouse works like Pro Tools' Smart Tool.**
  - In a pull's top half (text cursor), a click places the insertion point and a drag highlights a span.
  - In its bottom half (four-way move cursor), a click selects the whole pull and a drag moves it and everything after.
  - The edges trim, as before.
  - Shift-click extends a highlight. Delete takes out what is selected; a whole pull selected that way is IGNOREd.
  - With a span highlighted, Space plays just that span.
- **A command bar across the top is the window's key.** Every action is a button showing its key, grouped as Play, Monitor, Edit, Spot and View, with a line spelling out the mouse zones.
- **Each speaker has its own colour.** VO and the host keep theirs, and each interview token gets one in alphabetical order, with a colour key at the right of the bar. A pull Step 4 still flags keeps an amber strip and label over its speaker's colour.
- **Follow playhead (S).** It can be turned off, so the view stays put while you edit during playback. It never scrolls in the middle of a drag or while you're naming a mark.
- **Pre-roll (P).** Its length is set with the − / + beside it (0.5–10 s). Playback starts that far ahead of the insertion point or highlighted span. After any edit, the insertion point lands on the new seam, so play with pre-roll runs straight into it.
- **Return to start on stop (N).** When it is on, stopping goes back to the insertion point. When it is off, the playhead stays where it stopped; pressing **0** (stop) a second time goes back to where play started, as in Cubase. Clicking while the cut plays sets the insertion point (drawn dashed) without jumping playback.
- **R and T zoom out and in**, as in Pro Tools.
- The monitoring choices and the speed are kept for the rest of the run.

### Assembly view (phase 3: spotting, and three marker tracks in the AAF)
While the cut plays, **I** and **O** drop a music cue's in and out at the playhead and **M** an SFX spot. The marks sit on their own row of the ruler, music in blue with a bar from each in to its out, SFX in pink, and appear in the script after the pull they land on, which makes the script the spotting list. Drag a flag to move it, double-click it to name it in place, select it and press Delete to remove it. Unnamed marks are counted in timeline order (`Cue 3 in` / `Cue 3 out`, `SFX 7`); a named cue's out takes its name. Each mark lives on the pull it was dropped on, pinned to that moment of the source audio (or to a point in the gap after the pull), so trims and retiming carry it along with its word. It is saved with the pull, shares Step 4's undo, and survives BACK and re-reconcile. The AAF now ends with three marker tracks: **PARTS** as before, **MUSIC** and **SFX**, each a named silent clip per mark, the same form Pro Tools already shows for PARTS. A mark closer than two seconds to the next one on its track is cut short to fit, rather than pushing the rest out of time. Placement comes from one function, `engines.place_markers`, used by both the view and the export. Marks on an IGNOREd pull drop out with it and come back if it is restored.

### Assembly view (phase 2: the track is the editor)
Edits happen on the track itself. When the right edit point may lie outside what was pulled, double-click the pull (or select it and press Enter) to open Step 4's waveform editor on its whole source file; accepting there redraws the cut. Drag a pull's edge, or either side of a cut inside it, to trim it, shuffle-style: the pull's start stays put and everything after moves up or back. Trims can open a pull into three seconds of handle without waiting for a reload, and stop at the end of the file. Drag a pull, or the gap in front of it, to change that gap; `,` and `.` nudge it a frame (`<` `>` ten). Shift-drag across part of a pull and press Delete to take it out, which is how a pause gets tightened; marking all of it IGNOREs the pull. Every edit commits exactly as Step 4's own does, through the card's accept (so the card shows as adjusted and accepted) or the pull's gap after, and shares Step 4's undo: Ctrl+Z / Ctrl+Shift+Z work in either place. The status line reads out the edit point's source timecode and the change while you drag.

### Assembly view (phase 1: look and listen)
**ASSEMBLY** on Step 4 opens the reconciled episode as one continuous track, the script above it and the cut below, over-under. Every placed pull sits exactly where the AAF puts it: placement now comes from one function, `engines.layout_timeline`, which `build_aaf` also uses (verified clip-for-clip identical on a 181-pull episode). The track plays as the same single reference Step 4 does, an interview pull from its transcription mix and a VO pull from its take, with the shared speed control (`[` / `]`, 0.75× to 3×). Transcript words are drawn on the waveform and the word under the playhead lights up. The script follows the playhead, and clicking a pull in either pane jumps there. Part starts are flagged on the ruler, gap lengths are shown under the track, and pulls Step 4 still flags are amber. Any Step 4 change redraws the cut. Space plays and stops, ← → step between pulls, `+` / `−` / `F` zoom, Ctrl+wheel zooms at the mouse. Audio loads per pull in the background with two seconds of handle either side, nearest the view first; a 57-minute episode loads in about five seconds and holds about 300 MB.

## October 19, 2026

### Google Docs bridge
The script stays in Google Docs. From the episode's Script → Session stage: **LINK GOOGLE DOC…** (Google's picker, `drive.file` scope only), **FETCH & CHECK** (the Doc as the episode's script, version-stamped, Script Check run, pulls added/removed/changed since the last fetch counted), **WRITE NOTES INTO DOC** (each finding as a highlighted `// ⚠ PostBridge:` line under its line, replaced on the next write, removable with CLEAR NOTES IN DOC) and, in a Pull Quotes session opened from the episode, **SEND TO SCRIPT** (the selected pull appended to the Doc). Launching Script → Session fetches first. Setup is a Cloud project, an Internal consent screen, a desktop OAuth client and a picker key; the README says how.

## October 14, 2026

### Episodes: one project file for every workflow
Choose the project folder once. PostBridge looks through it, folds Pro Tools copies onto the originals, puts music, effects, renders and caches aside with the reason, finds the stereo mix, groups recordings into sources (multi-mic sessions by running time and name) and attaches the cameras that rolled on each one. Every decision is reviewable; tokens, cameras and exclusions survive a rescan. The episode file lives at the project root with relative paths, so the folder can move. From it, Pull Quotes, Script → Session and AAF → XML open already linked: the pool, the token assignments, the per-source cameras, reference audio and mix are in place, and each stage's own saved file is remembered and reopened. The stages write back too: a Pull Quotes session registers its token and recordings as a source; Script → Session's pool assignments move cameras to their token's source and remember each narrator recording's `VO:` part, which the next script version opens with (a single narrated part needs no history); an AAF setup save keeps each source's cameras, sync and track row in the episode, so a fresh AAF of the same session opens synced without the setup file. Pull Quotes opened from an episode shows **← EPISODE** and **+ FROM EPISODE SOURCE**, which makes a session from a recording the episode already knows. Existing per-workflow files are untouched.

### AAF → XML: custom track map
A fourth **Video tracks** choice. Each camera (source × slot) names the video track it goes to; cameras on the same video track share its clip-audio and camera-audio tracks. The default sends slot 1 of every source to Video 1, slot 2 to Video 2, and so on, so one narrator shot on the same three cameras over two days collapses from 6 video and 8 audio tracks to 3 and 4 without touching the map. Saved with the setup. The export-complete screen also gained **BACK TO SETUP**, and the Video tracks choice now survives Back / Next.

### AAF → XML: picture lands within half a frame of the mix
On a real 23.976 export every clip's picture sat 0 to 1.8 frames early against the stereo mix, most often one frame, with no drift. Two causes.

- **One rounding per clip.** The timeline position and the source in-point were rounded to frames separately, so their errors added: up to a frame, and a different frame per clip. The timeline rounding is now folded into each clip's in-point target, so every clip's picture sits inside a window exactly one frame wide around its true moment.
- **The window sits where viewers hear.** Sound arriving late is tolerated far better than sound arriving early (ATSC: audio may lag 45 ms, lead 15 ms), so the window keeps picture at most 15 ms late and spends the rest of the frame early: late ≤ 0.36 frame and early < 0.64 at 23.976, 0.45 / 0.55 at 29.97. Verified on the same export: the one clip in ten whose picture sat 0.5 to 0.64 frame late under plain rounding now sits 0.36 to 0.5 frame early, and nothing else moves. Frame arithmetic also now runs at the exact NTSC rate (24000/1001, not 23.976), which was a quarter of the window off by the 80th minute of a source file.
- **The mix's own position.** A bounce can sit a constant few milliseconds off the session clock (14 ms on this one). With a stereo mix set, the build measures that from a handful of clips and places picture and clip audio against the mix. The console reports the figure.
- **Camera-clock drift.** The three sync probes measured the camera running against the recorder (8 ppm here) and then averaged it away. The drift is now kept with the offset, shown on the SYNC button, saved in the setup, and applied per clip at build time.
- Source windows are now exactly as long as their timeline span, so Premiere has no one-frame mismatch to read as a speed change.
- The post-build console report now gives, per source, the worst and mean picture leftover in frames instead of a single per-source residual.

### AAF → XML: sync survives REIMPORT AAF and Back
Returning to Step 2 — by pressing Back then Next, or by REIMPORT AAF, which rebuilds the page — cleared every source's sync offset, state and lock while leaving the video assignments in place. The page emptied its media pool while rebuilding and refilled it last, so the first row rebuild saw no videos, reset every assignment, and the assignment-change rule wiped the sync behind it; auto-match then re-assigned the videos by name, which is why only the sync looked lost. A manual assignment auto-match wouldn't make was lost outright. The pool is now restored before the rows are built, and re-setting an assignment to the video it already has no longer counts as a change.

- **REIMPORT AAF restores onto the rebuilt page**, through the same deferred path Open Session uses, instead of onto the page about to be torn down.
- **Quick-save still targets the setup file** after a reimport. The reimport used to drop the chosen file, so Ctrl+S asked where to save again.
- **No more silent failure from a Step 1 visit.** REIMPORT after reaching Step 2 from Step 1 raised an error on the old Step 1 status label and did nothing.
- README now documents saving the setup and REIMPORT AAF.

---

## October 2, 2026

### DVD .VOB files in the AAF workflow
VOB files were missing from the video extension list, so file pickers, folder scans and drag-and-drop silently ignored them. They now load like any other video. Folder scans skip the disc's menu files (`VIDEO_TS.VOB`, `VTS_nn_0.VOB`).

- **Sync on the picture's clock.** A VOB's audio can start a little before or after its first video frame. Sync now measures from the first frame, which is what the NLE shows, and VOB seeks land at the exact time asked for (plain input seeking in a VOB could land up to about half a second off).
- **Joining VTS_nn_1.VOB, _2, ….** A DVD title is split into 1 GB pieces of one stream. The join now glues the bytes back together instead of treating them as separate files, which broke the stream at the first seam. The output stays `.vob`, and the continuity check uses the disc's running clock to catch a missing or out-of-order piece.

---

## April 6, 2026

### Multi-source video: auto-detect best file on sync
When a source has multiple video files assigned (e.g. 4 candidate recordings for a 2-clip source), the sync button now probes all of them in parallel and automatically promotes the highest-confidence match. Previously only the first file was tried. This eliminates the need to know in advance which file contains the relevant audio.

### Multi-source clip count in video button
For sources with N>1 files, the video button now shows `"2/4 files  ·  8 clips"` — the clip count that was previously rendering outside the card boundary is now incorporated directly into the button label.

### Codebase audit
Across all 10 modules (18,341 lines reviewed): fixed 4 high-severity bugs, removed ~100 lines of dead code, eliminated redundant inline imports, replaced bare `except:` clauses with `except Exception:`, fixed a hardcoded show name in the reconcile report, and corrected logic errors in the match review waveform editor's silence detection and zoom coordinate system.

### CI: manual-trigger builds only
The GitHub Actions build workflow no longer runs automatically on every push. Builds are triggered manually from the Actions tab, preventing unnecessary artifact storage consumption on the free tier.

---

## April 4, 2026

### Sync algorithm: Stage-1 frequency corrected
Replaced the 5 Hz Stage-1 RMS envelope with 50 Hz — the root fix for systematic failures on clips with small or negative offsets. The prior 5 Hz pass was too coarse to distinguish offsets under ~0.5 s and returned false peaks that poisoned Stage 2.

### Sync: Stage-2 mirror check for false peaks
Added a Stage-2M mirror pass anchored at the negative of the Stage-1 result. When a false positive peak is detected, a narrow ±5 s retry is run on the already-extracted signals. Confidence gating selects the best result across all stages.

### Sync: speed and UX improvements
- Detection runs at CPU count − 1 threads, keeping the machine responsive
- Sync button shows a live spinner animation (SYNCING · / ·· / ···) during detection
- Ctrl+S triggers sync for the focused source in the AAF view

### AAF pool: refresh button and navigation fix
Added a manual pool refresh button. Fixed a bug where the video pool would retain stale contents after navigating away from and back to the home screen.

### Script→Session: VO matching and ordering fixes
Fixed smart apostrophe normalization (`'` → `'`), cursor ordering for VO blocks, and corrected the default gap/pad values that were not being restored from saved sessions.

### UI polish
- Redesigned header with centered PostBridge branding, two-color POST/BRIDGE treatment, and MeatEater horizontal logo
- Unified Step 3 progress display into a single status line
- Reorganized persistent nav bar, pool header, and confirm dialogs
- Fixed FILE/ASSIGNMENT column headers appearing at the bottom of the pool
- Fixed session open incorrectly jumping to Step 4 when saved at Step 2

### Concurrency: Fast/Background toggle
Replaced the per-workflow concurrency controls with a unified Fast/Background toggle. Fast mode uses CPU count − 1 threads; Background mode runs a single thread to leave the machine free for other work. Applies consistently across all workflows.

### Transcribe workflow improvements
- Replaced the binary background toggle with a live-adjustable worker stepper
- Added a progress bar with per-file status
- Parallelized VO pre-transcription
- Added a word search panel for browsing transcribed content

---

## April 3, 2026

### Standalone Transcribe Media workflow
Added a dedicated workflow for transcribing media files outside of a reconcile session. Includes a word search panel, progress feedback, and a fast path that reuses cached transcripts for VO clips already processed in a prior reconcile run.

### Session routing fix
Fixed a bug where opening a saved AAF setup file would incorrectly route to the Script→Session workflow instead of the AAF workflow.

---

## April 2, 2026

### Session management
- Cross-machine session handoff: opening a session from a different OS prompts for video/audio folder locations and remaps all paths automatically. Separate pickers for video and audio folders
- Fixed session open/save routing bugs for the AAF→XML workflow
- Sync offset is automatically reset when a video file is reassigned to a source

### Caching
- Disk cache for `detect_rx_offset` results — sync detection is skipped on re-runs when the source file hasn't changed
- Disk cache for `_probe_duration` — file duration probing no longer re-runs ffprobe on every build
- All auto-generated cache files moved into `.pb_cache/` to keep source directories clean

### AAF build
- Build runs in a background thread — the UI remains responsive during long exports
- Skips AV offset detection for AAF builds (not needed; handled by sync workflow)
- Temporal ordering constraint added to interview pull reconciliation — clips that appear in the wrong script order are flagged

### Match review and diagnostics
- Auto-snap: IN/OUT points snap to the nearest silence boundary when the waveform editor opens
- Progressive waveform loading: Phase 1 shows a fast preview window; Phase 2 loads the full file in the background
- Session diagnostic log includes matched text, timeline positions, and ordering violations
- Diagnostic output gated behind `DEV_DIAGNOSTIC` flag — off by default in production builds

### Audit fixes (April 1)
Addressed thread safety issues, AAF timeline position calculations, resource leaks in temp file handling, and dead code across multiple modules.

---

## March 29–30, 2026

### Sync algorithm development
- Multi-stage cross-correlation pipeline: Stage 1 (coarse, 1 Hz envelope) → Stage 2 (fine, 50 Hz) → Stage 3 (precision, 2 ms)
- QA pass with per-file feedback loop and confidence scoring
- Match review dialog: interactive waveform editor for manual IN/OUT adjustment, cut-point editing, silence snap, playback
- Signal verification step: after a user accepts an offset, a Stage-3 xcorr is run and logged to build a ground-truth calibration dataset
- Multi-peak Stage 1 tested and reverted — single-candidate Stage 2 produced better overall results

---

## March 19–28, 2026

### AAF→XML sync workflow overhaul
- Full sync workflow redesign: per-source video assignment, sync detection, manual alignment, lock/unlock
- Waveform sync preview dialog with zoom, pan, drag-to-adjust offset, and audio playback
- Fixed v_offset sign convention — positive offset now correctly means camera started before DAW
- Fragment detection for clips that span multiple recording files
- Resizable/reorderable columns in the source grid
- Source rows color-coded by sync state (unsynced / auto-synced / manually confirmed / locked)
- Color coding extended into dropdown widgets

---

## March 18, 2026

### Initial release
- Script→Session workflow: load PostBridge-formatted script, assign media, reconcile via Whisper, review in Step 4, export AAF or XML
- AAF→XML workflow: load Pro Tools AAF, assign and sync video, export Premiere-compatible XML
- Cross-platform: Windows (x64) and macOS (Apple Silicon + Intel via Rosetta 2)
- GitHub Actions CI: automated Windows and macOS builds
- Navigation pinned to bottom of screen for visibility with large file lists
