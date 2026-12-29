# Music Tools

Keep a lossless FLAC library on your PC and small copies of it (Opus) on your Android phone and your other
computers, in sync both ways.

- **Desktop app** (Windows, Linux): tag, check and organize the FLAC library, write and sync lyrics, and serve it
  to your phone and your other computers. Phone copies, covers and volume levelling happen by themselves.
- **Phone app** (Android): mirrors the library as Opus over Wi-Fi or a USB cable, sends FLACs you got on the go
  back to the PC, and lets you manage playlists, choose what to sync and run the PC's tools from the phone.

The main PC holds the master copy. A FLAC that lands on your phone goes to the PC, gets filed into the library and
converted, and comes back as Opus; the phone's FLAC is removed once the Opus has arrived. A laptop or second
desktop can follow the main PC the same way, with its own FLAC and/or Opus copy.

<p align="center">
  <img src="assets/screenshots/desktop-home.png" alt="The desktop app's Home page" width="68%">
  <img src="assets/screenshots/phone-sync.png" alt="The phone app's Sync tab" width="22%">
</p>

## Download

Get the latest build from [Releases](https://github.com/tianxibang/Music-tools/releases):

- **Windows**: run `MusicTools-setup-windows-x64.exe`. It installs for your user only, so it needs no admin rights.
  Prefer no installer? Unzip `MusicTools-windows-x64.zip` and run `MusicTools.exe`.
- **Fedora, openSUSE**: `sudo dnf install ./MusicTools-linux-x64.rpm`
- **Debian, Ubuntu**: `sudo apt install ./MusicTools-linux-x64.deb`
- **Other Linux**: `tar xzf MusicTools-linux-x64.tar.gz`, then run `MusicTools/install-linux.sh` to add it to your
  app menu (or just start `MusicTools/MusicTools`).
- **Android**: install `MusicTools-android.apk` (allow installing from your browser or files app when asked).

After that, both apps tell you about new versions and update themselves after asking you; see
[Updates](#updates). The desktop app needs ffmpeg and opusenc; see [External programs](#external-programs).

## Getting started

1. Open the desktop app. A short setup asks for your folders, what this computer is, how your phone syncs and
   how it should look (all of it can be changed later in **Settings**).
2. Go to **Devices** and click **Add a device**, then **A phone**.
3. Scan the QR code with the phone app (or tap the PC in its list and type the code).

That's it: the phone syncs about every 30 minutes on Wi-Fi, or whenever you tap **Sync now**.

Got a second computer? Install Music Tools there too and see [Other computers](#other-computers).

## Desktop app

<p align="center"><img src="assets/screenshots/desktop-library.png" alt="The Library page" width="80%"></p>

| Page | What it does |
|---|---|
| Home | Your library at a glance, what needs you (each with its button), recently added, how complete the library is, storage and devices. **Bring up to date** and **Add music…** |
| Library | Every song, by album, artist, what needs attention or recently added, with a side panel for tags, lyrics, the cover and the file. Edits many songs at once, renames files from tags and reads tags from file names; changes carry over to the phone copies |
| Lyrics | Write lyrics, find them online (LRCLIB, also for many songs at once) and sync them line by line or word by word, with duets and ad-libs |
| Playlists | `.m3u8` playlists stored in `<library>/Playlists`, with a copy for the phone so they sync |
| Health check | Missing tags or art, duplicates, damaged files, FLACs made from MP3s (spectrum check), broken or outdated phone copies |
| Organize | Folder info (size, play time, artists, genres, decades, quality), tag-based sorter, flatten, each with a review of what will move |
| Devices | A card for each phone and computer: how it's doing, its last sync and check, and what it asks you to decide. **Add a device** pairs a new one |
| Settings | Every option in one place, with a search box: look, folders, phone-copy quality and formats, automation, Health check limits, lyrics, updates, external programs, and under **Advanced** this computer's role, the sync server and the cable sync. Each shows its default and can be reset; export and import move your settings to another computer |

**Ctrl K** finds any page, action, setting or song. Import from a drive, making phone copies by hand and covers &
volume are there too, for when you want them.

### It looks after itself

When songs arrive in the library or change, Music Tools makes their phone copies (Opus; anything phones play badly,
like Dolby Atmos `.m4a`, WMA or multichannel files, is converted too, while small MP3/AAC files are copied as they
are), copies the covers in, levels the volume (ReplayGain) and updates the playlists, then tells you what it did.
Drop songs or folders on the window, or use **Add music…**, and they're added straight away. Choose the steps, or
switch it off, in **Settings › Automation**.

### Undo

Every change can be taken back: tag, cover and lyrics edits, renames, sorting and removals, also after a restart.
A note offers **Undo** right after the change, **Ctrl+Z** takes back the last one, and **Activity** lists the
recent ones. Removed files come back out of the trash (or the Windows Recycle Bin).

### Updates

At startup the desktop app checks GitHub for a new version (turn this off in **Settings → Updates**). It shows
what's new and asks: **Update now**, **Later**, or **Skip this version**. Updating downloads the file that fits
how you installed Music Tools, checks it against the release's SHA-256, and installs it:

- **Windows installer**: the new setup runs, closes Music Tools and starts it again.
- **.rpm / .deb**: the package goes to dnf or apt, which asks for your password.
- **.zip / .tar.gz**: the files are replaced once Music Tools has quit, then it starts again.

The phone app looks for a new version when it opens (at most twice a day), and in **Settings → App**. Android
asks you to confirm the update, and the first time to allow "Install unknown apps" for Music Tools.

### Lyrics

Pick a song, then type or paste its lyrics in **Text** (or press **Find online…** to get them from
[LRCLIB](https://lrclib.net), often already synced). Tick **Instrumental** for songs without words: they're marked
`[instrumental:true]`, like many downloaders do, instead of counting as missing lyrics. To sync lyrics, open
**Sync** and play the song:

- **Tap along**: press **Enter** as each line starts (the next line is lined up for you, so you can tap through the
  whole song), and **E** where a line ends before the next one, e.g. at an instrumental break, so it isn't shown
  during it. Switch to **Word by word** to time every word for karaoke-style lyrics. Playing at **0.5×** or **0.25×**
  makes this easier (the pitch stays the same), and **Tap delay** makes up for your reaction time.
- **Fix it on the timeline**: drag a line, a word or an ad-lib, or their edges, over the waveform; you hear the audio
  under the mouse while dragging. **Shift**+drag moves all later lines too, and edges snap to the playhead. You can
  also type times in the list, or press **[** / **]** to set the selected line's start / end to the playhead.
- **Duets and ad-libs**: set who sings each line (**Singer** column, **V**, or right-click), and add background
  vocals and ad-libs to a line (**A**, or right-click) with their own timing. The preview shows them like Apple
  Music does: singers left and right, ad-libs under their line.

Lyrics are saved as LRC **in the music file**, **in a .lrc file next to it**, or **both**: Enhanced LRC for word
timings, `v1:`/`v2:` for singers and `[bg: …]` lines for ad-libs, which most players show and the others simply
skip. They go along to the phone copies, the phone and your other computers; lyrics you edit on a computer that
follows the main PC are sent to it like tag edits.

**Many songs at once**: **Find for many songs…** looks up the songs in the list (filter it first, e.g. *Without
lyrics*) and saves the sure matches straight away. The **Found online** tab lists what happened to each song, to
check it: open it in the editor, use a match that wasn't sure, or **Undo**, which puts back the lyrics from before
(replaced lyrics are backed up as .lrc files first). **Lyrics files…** moves lyrics out of the music files into
.lrc files, or the other way round.

### Duplicates

**Health check** finds songs you have more than once, whatever the file names or formats. **Remove duplicates…**
lists each song once with all its files, labelled **Best copy (kept)**, **Copy** or **Other version: live, demo,
acoustic, remix, …**. Only the extra copies are ticked; other versions are kept unless you tick them. Songs that
are probably, but not certainly, the same appear as **possible duplicates** for you to check. Removed files go to
the trash together with their phone copies and are taken out of your playlists, so they leave the phone too.

### Importing from a drive

Plug in a drive (or pick any folder), press **Scan**, and Music Tools compares every song on it with your library:

- **New songs** are added with your sort template; WAV/AIFF become FLAC on the way in.
- **Better copies** (FLAC instead of your MP3, 24-bit instead of 16-bit) replace yours, **keeping your tags and
  cover**; the old file goes to the trash. Optionally, lossless files are checked for signs of an MP3 source first,
  so a fake can't replace a real FLAC.
- **Lossy songs** you don't have (MP3, AAC, …) go into a separate `Lossy` folder in your library. Small MP3/AAC
  files reach the phone as they are; anything phones play badly (a Dolby Atmos / E-AC-3 `.m4a`, WMA, 5.1 audio) or far
  above the Opus bitrate is converted to Opus like a FLAC. A FLAC of the same song later replaces them.
- **Other versions** (demo, live, acoustic, …) are listed for you to decide; what you already have, in equal or
  better quality, is skipped.

**Import suggested** does all of that in one click; **Review…** lets you tick and untick first. The drive is only
read: files are copied and every copy is verified.

### Other computers

A laptop or second desktop can **follow** the main PC: choose **Follows another PC** in the first-run setup (or in
**Settings › Advanced**) and pair it with the main PC (on the main PC: **Devices › Add a device › Another
computer**). It then

- **keeps its own copy** of the main PC's songs, the phone copies, or both, and every tool works on it: tags,
  lyrics, imports, sorting, phone copies, playlists;
- **merges both ways, like git**: each sync compares what changed here and on the main PC since the last one.
  Changes that don't clash are combined (a new title here, a new genre there); songs are recognised by their
  audio, so moves and renames follow along. Nothing is sent until you press **Send changes**, unless it sends by
  itself;
- **asks about conflicts**: when the same song changed on both sides in a way that doesn't combine, you compare
  them and choose, or let a setting decide (the main PC wins, or the newest change);
- **never removes on its own**: a song removed on a follower waits for your OK on the main PC's Home and Devices
  pages, and every computer keeps a history of what changed.

## Phone app

<p align="center">
  <img src="assets/screenshots/phone-library.png" alt="Library stats on the phone" width="32%">
  <img src="assets/screenshots/phone-pc.png" alt="Running the PC's pipeline from the phone" width="32%">
</p>

| Tab | What it does |
|---|---|
| Sync | Status, **Sync now**, activity log, and files that couldn't sync (retried automatically) |
| Library | Stats for the phone and the PC (songs, size, play time, free space, top artists, genres, decades, source quality). **Choose what to sync**: everything, or only the artists, albums and playlists you pick |
| Playlists | Create, rename, reorder and delete playlists. They're saved on the PC like desktop playlists and reach every device |
| PC | Run the PC's one-click pipeline from the phone and follow its log |
| Settings | Folders, automatic sync, Wi-Fi only, replace FLACs with Opus, keep extra files, unpair, check for updates |

What a sync does:

1. Sends new FLACs from the phone's `Download` and `Music` folders to the PC, which checks them and files them
   with the same rules as an [import](#importing-from-a-drive): songs it already has are skipped (by audio
   fingerprint, whatever the tags), better copies replace worse ones, and the rest are sorted with your template
   and converted.
2. Downloads the Opus versions, then deletes the phone's FLACs, but only if unchanged since they were sent
   (can be turned off).
3. Mirrors the PC's Opus export into `Music/opus_export`, the same folder the adb sync uses. Only Opus and
   playlist files there are ever deleted; anything else you put in that folder is left alone.

The app asks for **All files access**: it manages a music folder shared with other apps and removes FLACs that
other apps saved.

### Wi-Fi or USB

The phone finds the PC on your network automatically. With **USB debugging** on, it also syncs over a cable,
with no network needed: the desktop app links phones plugged in by USB (`adb reverse`), and the app tries the
cable first. Automatic syncs need a network, so with only a cable, tap **Sync now**.

### Security

- **Pairing (default):** a phone pairs once with a one-time code that expires after 5 minutes and locks after 5 wrong
  tries. Traffic is encrypted (TLS with a certificate made on first start), and the phone pins that certificate,
  so nothing else can pretend to be your PC, even when the code is typed rather than scanned.
- **Open mode:** turn off **Require pairing** to skip codes. Any device on your home network can then sync; traffic is
  still encrypted.
- Connections from outside your local network are always refused. Paths from the phone are checked: downloads
  stay inside the Opus export, uploads only reach the library through the PC's inbox (FLAC only, checksum
  verified, filed by the PC itself), and playlist edits stay in the Playlists folder.
- Each device has its own key, stored on the PC only as a hash. **Unpair** on its card on the Devices page cuts it off at once.

Found a security problem? Please report it privately; see [SECURITY.md](SECURITY.md).

### Without the app

Choose **Without the app (adb)** in **Settings › Advanced** (or **Add a device › A phone without the app**) to copy the phone copies to the phone with Android's developer
tools instead: one-way, over USB or Wireless debugging, started from the PC, with a preview before anything changes.

### Headless server

For an always-on PC: `music-tools --serve` runs only the sync server, for phones and following computers alike
(add `--pair` to print a pairing code).

Phone can't find the PC on Linux? Open the firewall:
`sudo firewall-cmd --add-port=47321/tcp --add-service=mdns --permanent && sudo firewall-cmd --reload`

## External programs

Found automatically next to the app, in a `bin/` folder beside it, or on PATH (or set them in Settings):

- **opusenc** (opus-tools): the preferred Opus encoder
- **ffmpeg**: loudness, health checks, playing songs in the lyrics editor, and converting anything that isn't FLAC or
  WAV (or everything, if opusenc is missing). Dolby Atmos / E-AC-3 needs a full build: Fedora's `ffmpeg-free` can't
  decode it, the RPM Fusion `ffmpeg` and the Windows builds can.
- **adb** (Android platform-tools): only for syncing over USB, or without the phone app

Fedora: `sudo dnf install opus-tools ffmpeg android-tools` ·
Windows: `winget install Gyan.FFmpeg Google.PlatformTools`, or drop the `.exe`s into `bin/` before running `build.py` to bundle them.

## Development

### Desktop (Python, PySide6)

```bash
uv sync                                   # or: python -m venv .venv && .venv/bin/pip install -e .
uv run python launcher.py                 # run from source
./install-linux.sh                        # optional: add it to the app menu
uv run --group dev pytest -q tests        # tests (sync server, pairing, followers, import, duplicates, …)
uv run --group build python build.py      # standalone app in dist/MusicTools/ (add --onefile for one file)
```

PyInstaller only builds for the OS it runs on; GitHub builds Windows and Linux for you (see below).

### Phone (android/, Kotlin + Jetpack Compose)

```bash
cd android
./gradlew assembleDebug                   # app/build/outputs/apk/debug/app-debug.apk
./gradlew testDebugUnitTest               # unit tests
../tests/android_interop.sh               # the app's network code against a real desktop server
```

Needs JDK 17 or 21 (Gradle 8.11 doesn't run on newer ones) and the Android SDK (`ANDROID_HOME`, or `sdk.dir` in `android/local.properties`). The sync protocol
lives in `musictools/core/netsync/` and `android/.../net/`; the tests check that both sides agree.

### Releases

Pushing a version tag builds Windows (setup and zip), Linux (rpm, deb, tar.gz) and Android, runs the tests, and
publishes a GitHub release. Its title and notes come from the matching `## 4.2: Name (date)` section of
CHANGELOG.md (`packaging/release_notes.py`), so write that first and bump `APP_VERSION` and `pyproject.toml`:

```bash
git tag v4.2 && git push origin v4.2
```

The installers are built from `packaging/`: the Inno Setup script for Windows and the nfpm config for Linux. Each
puts an `install-kind` file next to the app, which tells the updater how that copy updates.

The Android version code follows from the tag (3.1.2 → 30102), so each release installs over the previous one.
Release APKs are signed with the key in `android/keystore.properties` locally, or the `ANDROID_KEYSTORE_BASE64`
and `ANDROID_KEYSTORE_PASSWORD` repository secrets on GitHub (neither is committed; keep a backup of the key,
or phones can't update the app without reinstalling). Running the workflow by hand from the Actions tab builds
everything as downloadable artifacts without making a release.

## License

[GPL-3.0](LICENSE). You may use, change and share Music Tools; if you share a changed version, share its source
under the same license.
