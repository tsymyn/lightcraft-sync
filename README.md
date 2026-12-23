# LightCraft Sync

A standalone desktop launcher for photographers who develop the same originals on two computers. Each machine keeps its own **local LightCraft library**. Your existing sync service carries the originals, XMP sidecars and small session markers. No cloud account is connected to this app.

**Experimental. Start with a disposable library and copies of a few files.** Keep independent backups. The launcher cannot guarantee exclusive editing on an eventually consistent cloud drive.

## Getting started

1. Install LightCraft and its matching CLI on both computers. Download the Mac or Windows x64 package from a successful [Desktop packages run](https://github.com/tsymyn/lightcraft-sync/actions/workflows/build.yml). Extract the inner ZIP if GitHub adds an outer one. On Mac open LightCraft Sync.app. On Windows keep the extracted folder together and open LightCraft Sync.exe. The builds are unsigned on Windows and ad-hoc signed without notarization on Mac. No Python installation is needed.
2. In LightCraft on each machine, import the photo folder into a separate local catalog. Keep the catalog outside the shared tree. Make the photos and XMP files available offline. Use the **same shared folder boundary** on both machines. Include hidden files in sync. Verify that your sync provider actually copies the session markers.
3. On the machine with the current edits, save metadata to XMP in LightCraft. Consider enabling automatic XMP writing. Quit LightCraft and let the folder finish syncing. Do not blindly save both machines' catalogs over the same XMP files.
4. Choose the local library directory containing catalog.snap, the shared photo folder and the installed lightcraft-cli executable. On Mac the default is /Applications/LightCraft.app/Contents/MacOS/lightcraft-cli. On Windows look beside lightcraft.exe under `%LOCALAPPDATA%\Programs\ArtCraft\LightCraft` or `C:\Program Files\ArtCraft\LightCraft`.
5. Start with **Scan only**. It archives observed XMP locally and checks changes using a temporary copy of the catalog. It neither creates a shared session marker nor imports changes into your live catalog. Only imported, visible library originals are considered. The app does not import new files or remove missing photos.
6. Click **Sync & launch**. This checks for other sessions, creates a temporary shared marker, performs a fresh scan and applies verified incoming edits if no rows require review. It then starts LightCraft with the selected library. Keep the companion running until LightCraft exits. The optional startup checkbox runs this flow when you open the companion. Opening LightCraft directly bypasses it.
7. Before changing computers, save your edits to XMP in LightCraft, quit the editor, wait for the final scan, and check that your sync service has finished. The companion never automatically publishes local catalog edits.

## What a scan means

| Status | Behavior |
|---|---|
| Matched | No projected change. Record the per-photo catalog and XMP baseline. |
| Incoming | Sidecar content changed since a matching baseline and the tracked catalog state is unchanged. Eligible for automatic reread. |
| Review | No trusted baseline or an unexplained mismatch. Decide which version to keep. |
| Local edits | The catalog changed while the sidecar stayed the same. Automatic reread is blocked. |
| Conflict | Both changed or the sidecar path changed. No automatic merge. |
| Missing / Blocked | Previously known sidecar disappeared, ambiguous filename, unavailable data, parse error or failed validation. Inspect first. A failed preview may hold the whole group of up to 40 photos. |
| No XMP | No sidecar observed yet. No automatic action. |

To take the disk version, select a verified row and confirm **Read selected XMP**. This can replace metadata and develop settings. Review the whole change, even if the displayed rating and exposure agree. To keep the local version, first export the other version to a safe location. **Open without sync** skips rereads but still checks for peer sessions. In LightCraft, deliberately save the desired photo to XMP. Auto-write can overwrite another computer's changes. Rescan after closing. New or ambiguous changes stop the normal launch. A review selection is never taken as permission to apply other rows.

## History, checkpoints and recovery

**Version history** exports an observed XMP to a new file without overwriting anything. To recover a prior edit, close both editors, preserve the current sidecar separately, replace it manually with the exported version and scan again. Keep exports outside the shared tree. Use **Local backups** to reveal per-library state, original XMP bytes and pre-apply catalog checkpoints. These can contain personal metadata and filenames. They are unencrypted and retained locally until removed. Monitor disk space.

Checkpoints include the catalog snapshot, journal and available settings files. For a failed live apply, close LightCraft, back up the full library and test the checkpoint in a separate library directory first. Keep snapshots and journals paired. A failed live CLI command may already have applied some records. No automatic rollback is attempted.

## Safety boundaries

- LightCraft Sync uses the [CLI](https://github.com/storytold/lightcraft/blob/main/docs/control-protocol.md) and [XMP reread commands](https://github.com/storytold/lightcraft/blob/main/docs/xmp-interop.md). The catalog is never patched directly. The app compares SHA-256 content hashes and photo.inspect fields, previews targeted reads on a copy, rechecks disk and catalog state, saves a checkpoint, then verifies the live reread. Changes outside those exposed fields are not detectable. It cannot atomically lock a remote file between verification and the CLI read.
- A random device alias and timestamp are written to a per-session JSON file in `.lightcraft-sync` under the shared folder. It refreshes every 15 seconds and expires after two minutes without refresh. Peer markers block launch. A peer arriving later raises a warning but cannot stop edits. Sleep, clock skew, delayed sync, partitions, missing hidden files, different folder roots or launching LightCraft separately can defeat the warning. There is no forced read-only mode.
- While the launched editor is running the companion observes XMP about every ten seconds and again on exit. It does not inject remote edits during an active session. Intermediate writes between polls may be missed. Files that have never been observed cannot be recovered. A quiet interval is no proof that cloud sync has completed.
- Works best with one sidecar per original. Ambiguous stem names are blocked. Use distinct full filenames for same-stem NEF and DNG pairs. Managed originals inside a catalog, virtual copies, live multi-user editing and cross-machine catalog sharing are out of scope. Only use trusted local libraries, CLI binaries and photos.

## Development

Use Python 3.12. Install requirements.txt in a virtual environment, then run `python app.py`. Run `python -m unittest discover -s tests -v` and `python package_app.py` to test and package on the target OS. Set LC_CLI and LC_SAMPLE to the installed CLI and a public sample DNG to run the optional two-library integration test. It copies the sample into a temporary directory. GitHub Actions uses synthetic tests and smoke-launches the packaged UI without opening your library. Qt notices are in notices/.
