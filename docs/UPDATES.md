# Launcher updates

How the launcher updates itself, and how to publish a release ([на русском](UPDATES_RU.md)).

## What a user sees

At startup and every six hours (unless *Settings › Updates* turns it off) the launcher reads the update feed. When a newer version is out, a notice appears under the version tags. The update window shows the notes and offers *Install and Relaunch*, *Later* and *Skip This Version*. While SOLIDWORKS runs, or the launcher installs or moves a program, an update waits.

Installing:

1. downloads the archive, checks its size and SHA-256;
2. unpacks it into a hidden folder beside the installed app, on the same disk, and checks the bundle identifier, the version, arm64 and the whole code signature;
3. copies the settings into `~/Library/Application Support/SOLIDWORKS ARM64/Backups/<date> v<old version>` (the newest five stay);
4. swaps the two apps in one atomic rename, keeping the installed app's name and folder;
5. keeps the replaced app as `…/SOLIDWORKS ARM64/Updates/Previous/<version>.zip`;
6. opens the new version and quits. The new version says what changed. If it cannot be opened, the old app is swapped back.

Only the application changes. UserDefaults (`org.swv3.arm64-fex`), `config.json` and the other files in Application Support, the SOLIDWORKS prefixes, the Wine runtime and documents are not touched. *Settings › Updates › Go Back to Version …* puts the kept version back the same way.

## The feed

`update.json` is attached to every release:

```json
{"format": 1, "payload": "<base64 of the JSON below>", "signature": "<base64 Ed25519 signature of those bytes>"}
```

```json
{
  "product": "org.swv3.arm64-fex",
  "version": "0.7.1",
  "minimum_system": "14.0",
  "archive": {"url": "https://…/SOLIDWORKS-2025-AppleSilicon-v0.7.1.zip", "size": 28800000, "sha256": "…"},
  "page": "https://github.com/…/releases/tag/v0.7.1",
  "notes": {"en": "…", "ru": "…"},
  "feeds": ["https://github.com/…/releases/latest/download/update.json"]
}
```

The launcher accepts the file only if one of the keys in its `Info.plist` (`SWUpdateKeys`) signed it. Then the host does not matter: any HTTPS address may serve the feed and the archive. The feed's address (`SWUpdateFeeds`) is `releases/latest/download/update.json` of the repository, the newest release that is not a pre-release. `feeds` in a signed feed replaces it for later checks.

`release.json` next to `build-app.py` is the one place that names the repository, the update keys and the release certificate. `build-app.py` writes them into `Info.plist` (`SWProjectURL`, `SWUpdateFeeds`, `SWUpdateKeys`). The code names no repository and no file.

## Release keys

`launcher/release-keys.sh create` made them once. They live on the maintainer's Mac only, in `~/Library/Application Support/SOLIDWORKS ARM64 Release`:

- `update-signing.key` is the Ed25519 key of `update.json`. **Back it up.** Without it no installed launcher can be updated through itself; users would have to download the next version by hand.
- `signing.keychain-db` holds the self-signed code-signing identity "SOLIDWORKS ARM64 Release" in a keychain of its own (empty password, not in the keychain search list; no trust setting changed). macOS keeps the permissions it gave the app as long as every release is signed with it. Losing it costs users one more permission prompt.

To replace the update key, add the new public key to `update_keys` in one release, sign the following releases with the new key, and remove the old key later.

## Publishing a release

From the release worktree, with SOLIDWORKS's compatibility modules unchanged since the pinned release (otherwise build them first, see the launcher README):

```bash
launcher=experiments/native-arm64-fex/launcher
keys="$HOME/Library/Application Support/SOLIDWORKS ARM64 Release"
bash $launcher/release-keys.sh unlock
python3 -B $launcher/build-app.py "OUT/SOLIDWORKS 2025.app" --version X.Y.Z \
    --overlay ENGINE/overlay --compat ENGINE/compat --cadnativeui ENGINE/cadnativeui \
    --identity "SOLIDWORKS ARM64 Release" --keychain "$keys/signing.keychain-db"
bash $launcher/package-app.sh "OUT/SOLIDWORKS 2025.app" OUT
python3 $launcher/make-update.py OUT/SOLIDWORKS-2025-AppleSilicon-vX.Y.Z.zip --notes docs/updates/vX.Y.Z.json --out OUT/update.json
(cd OUT && shasum -a 256 *.dmg *.zip update.json > SHA256SUMS.txt)
git push origin HEAD:main
python3 $launcher/publish-release.py vX.Y.Z OUT --title "vX.Y.Z: …" --notes docs/RELEASE-vX.Y.Z.md
python3 $launcher/publish-release.py vX.Y.Z OUT --title "vX.Y.Z: …" --notes docs/RELEASE-vX.Y.Z.md --publish
```

`ENGINE` is `Contents/Resources/engine` of the pinned release's app, as in CI. Before the merge, put the version and the ZIP's SHA-256 into `launcher/engine-inputs.json`: `./build.sh` and CI take the engine modules from there, so publish right after the merge. `make-update.py` refuses an app that is not signed with the certificate in `release.json`. `publish-release.py` takes the repository from `git remote get-url origin`, uploads to a draft, and with `--publish` makes it the latest release and reads `releases/latest/download/update.json` back.

`docs/updates/vX.Y.Z.json` holds short notes by language. English is required; a launcher in another language falls back to it.

## Renaming the repository

1. Update your own installs to v0.7.1 or later first. Earlier launchers find updates through the GitHub API by the old name and do not follow a rename.
2. Rename the repository on GitHub, then `git remote set-url origin https://github.com/OWNER/NEW-NAME.git`.
3. Change `repository` in `release.json`. CI already uses `${{ github.repository }}`.
4. Publish the next release as above.

Installed launchers keep working throughout: GitHub forwards the old `releases/latest/download/update.json` to the new repository, and the next signed feed gives them the new address. Should the old name ever be used by another repository, launchers that have checked once since the rename no longer depend on it.
