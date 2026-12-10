This update keeps the v0.6.0 graphics and Quick Look components and improves installation, document opening and the Mac launcher.

- **Finder.** Select several SOLIDWORKS files in Finder and open them together. The launcher waits for the configured FEX session on a cold start and sends the files to the same SOLIDWORKS process when it is already running.
- **SOLIDWORKS language.** Choose an installed interface language in the launcher. It takes effect the next time SOLIDWORKS starts. Automatic mode follows the first installed match in the macOS language list.
- **Launcher updates.** The **Launcher** menu checks GitHub Releases. After you confirm, the launcher downloads and verifies the update. Close SOLIDWORKS before installing.
- **Activity and support.** The launcher shows total time with SOLIDWORKS open and a 53-week calendar of daily activity. The data stays on this Mac. **Report an issue** opens a GitHub draft for review. It includes version information and, if available, the last exit code. Files and logs stay on the Mac.
- **Packaging.** GitHub Actions now builds and checks the ARM64/FEX launcher and packages it as DMG and ZIP.

## Install

Download `SOLIDWORKS-2025-AppleSilicon-v0.6.1.dmg` and drag the app to Applications. Use Apple Silicon, macOS 14 or later, native arm64 Python 3.11+, the pinned MetalSharp Wine v11.0 runtime and a dedicated native FEX prefix with your licensed SOLIDWORKS 2025 SP5 installation. Follow the [setup guide](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.1/README.md#get-started) or [инструкцию на русском](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.1/README.ru.md#как-начать). The app is ad-hoc signed. If Gatekeeper blocks the first launch, follow [Apple’s Open Anyway instructions](https://support.apple.com/en-us/102445).

Keep the launcher in Applications to receive future updates.

## Live validation

On an Apple M4 with macOS 27.2.1, an isolated FEX prefix ran the licensed SOLIDWORKS 2025 SP5 Student Edition. SOLIDWORKS reported Russian and English through its own API on successive launches. Finder's Open With route opened two parts on a cold launch, including a Cyrillic file name, and opened two more in the same process. The English session opened a fifth part after the restart. SOLIDWORKS add-in prompts can pause startup until you answer them.
