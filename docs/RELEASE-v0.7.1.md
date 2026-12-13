# SOLIDWORKS 2025 for Apple Silicon v0.7.1

The launcher now updates itself the way a Mac app should. Updates come as a signed file, so they no longer depend on the name of this repository or of any release file. Settings, installed programs and documents stay where they are, and the version an update replaced can come back with one click. SOLIDWORKS itself runs exactly as in v0.7.0.

## New

- **Signed updates.** Each release carries `update.json`, signed with the project's update key. It names the version, the archive, its size and SHA-256, and short notes in the launcher's languages. A launcher installs only what that key signed, wherever the file was downloaded from. A renamed repository or a moved file needs no change in launchers already installed: GitHub forwards the old address, and the signed file names the new one for later checks.
- **What's new before you install.** When a newer version is out, the launcher shows it under the version tags. The update window lists the changes, and you choose *Install and Relaunch*, *Later* or *Skip This Version*. A progress bar shows the download.
- **Your settings are kept.** Updating replaces only the application. Before it does, the launcher copies `config.json`, `session.json`, `usage.json`, `recents.json` and its preferences into `~/Library/Application Support/SOLIDWORKS ARM64/Backups`. The newest five copies stay.
- **Going back.** The version an update replaced is kept as a zip in `…/SOLIDWORKS ARM64/Updates/Previous`. *Settings › Updates* and the *Launcher* menu put it back, and that update is not offered again until a newer one comes.
- **Automatic checks can be turned off** in *Settings › Updates*. The launcher checks at startup and every six hours. It downloads only the update file and sends nothing about you or your files.
- **macOS keeps its permissions.** From this version on, the app is signed with the same certificate in every release. macOS then keeps the permissions it gave the app, such as access to Documents and control of Excel, across updates. It may ask once more after this update.
- **A renamed or moved app stays as it is.** The update takes the name and the folder of the installed app. If the app cannot replace itself, for example from a folder you can't write to, the launcher says so and opens the release page.

## Install

From v0.7.0, use **Launcher › Check for updates** or the update notice. Otherwise download `SOLIDWORKS-2025-AppleSilicon-v0.7.1.dmg` and drag the app to Applications. Close SOLIDWORKS before installing. Requirements are those of [v0.7.0](RELEASE-v0.7.0.md). The certificate is self-signed, not issued by Apple, so Gatekeeper treats the first download as before: follow [Apple's Open Anyway instructions](https://support.apple.com/en-us/102445) once.

## Validation

Apple M4, 16 GB, macOS 27.2.

- **Update in the launcher's window.** A test copy of v0.7.1 found a test version 0.7.2 on a server on this Mac, showed it under the version tags, downloaded it, replaced itself and reopened as 0.7.2 with "Updated to version 0.7.2". Its graphics preset, units and `usage.json` were unchanged. The settings copy and the kept 0.7.1 were in their folders. *Go Back to Version 0.7.1* then reopened it as 0.7.1, kept 0.7.2 and did not offer it again.
- **Refusals.** A file signed with another key, a changed payload, another product, an archive over plain HTTP, a wrong checksum, a changed application and a too-old macOS are refused. A refused update leaves nothing behind. A feed signed with another key was refused before anything was downloaded.
- **Release files.** The app and both Quick Look extensions are signed with the release certificate (`certificate leaf = H"3ab2b4c6…"`), and the extensions keep their sandbox.

## Known issues

- **Rename after you update.** v0.7.0 and earlier look for updates by this repository's name through the GitHub API, and do not follow it when the repository is renamed. Update them to v0.7.1 first.
- After this update macOS may ask once more for access to Documents or to Excel: the app's signature changes from ad hoc to the release certificate. Later updates keep the answer.
- Everything else is as in [v0.7.0](RELEASE-v0.7.0.md#known-issues).

## Source

- `experiments/native-arm64-fex/launcher/Sources/Updates.swift` and `UpdateView.swift`: checking, verifying, installing and going back.
- `experiments/native-arm64-fex/launcher/release.json`: the repository, the update keys and the certificate, the one place that names them.
- `release-keys.sh`, `update-tool.swift`, `make-update.py` and `publish-release.py`: the release side. [docs/UPDATES.md](UPDATES.md) explains them and how to rename the repository.
