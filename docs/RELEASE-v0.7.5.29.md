# SOLIDWORKS 2025 for Apple Silicon v0.7.5.29

This preview improves the first installation of **SOLIDWORKS 2025 SP5** on an Apple Silicon Mac.

## What changed

- Fixed the blank Installation Manager and WebView2 error on first launch ([issue #5](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/issues/5)). In the isolated test, the bundled WebView2 119 installed and then failed to create its controller. The launcher now installs the verified Microsoft WebView2 159 runtime before starting Installation Manager.
- Fixed a launcher race where the background ANSYS status check could cancel a SOLIDWORKS setup request during the switch to Programs. The launcher registers the setup request first.
- Added first-run checks for the full SOLIDWORKS media, a Wine download in the launcher and an embedded ARM64 Python. New installations use a separate Wine prefix.

With a fresh prefix on Apple M4 running macOS 27.2.1, the public build's installation path reached the official Installation Manager and its WebView2 page loaded successfully. The launcher regression suite passed. A licensed installation through to CAD launch and Finder Quick Look from this package remain unverified.

**ANSYS Student 2027 R1 is experimental.** Testing reached the installer window. Complete installation, Workbench and concurrent use with SOLIDWORKS remain unverified. ANSYS may fail to start.

## Install

1. Download the DMG below and drag **SOLIDWORKS 2025** to Applications on an Apple Silicon Mac with macOS 14 or later.
2. Get the full licensed SOLIDWORKS 2025 SP5 kit from [SOLIDWORKS downloads](https://www.solidworks.com/support/downloads). In the Windows Installation Manager choose **Download and share all files**. Copy the complete folder to your Mac or mount the ISO.
3. In the launcher, choose **Install SOLIDWORKS**, select the media folder or its top-level setup.exe, and choose **Download Wine** if prompted. Open Installation Manager and finish with your own SOLIDWORKS license.

The package uses ad hoc signing and has no Apple notarization. This preview installs manually from the GitHub release. The DMG and ZIP include the port and launcher. Obtain SOLIDWORKS and its license from Dassault Systèmes. The SHA-256 file covers both downloads.

## По-русски

Исправил запуск Installation Manager у SOLIDWORKS 2025 SP5. Комплектный WebView2 устанавливался, но мастер не мог создать контроллер и показывал пустое окно. Лаунчер заранее ставит проверенную версию WebView2 и запускает мастер в отдельном префиксе. Также исправил конфликт с фоновой проверкой статуса ANSYS при переходе на вкладку «Программы».

На чистом префиксе мастер загрузил страницу. Полная установка и активация SOLIDWORKS, запуск CAD из нового префикса и Finder Quick Look ещё требуют проверки. ANSYS Student 2027 R1 остаётся экспериментальным. Подтверждён только запуск установщика ANSYS, Workbench может не заработать.

Скачайте DMG, откройте лаунчер и выберите **Установить SOLIDWORKS**. Укажите полный официальный комплект 2025 SP5, скачайте Wine из лаунчера и откройте Installation Manager. Нужна собственная лицензия SOLIDWORKS. Сборка подписана ad hoc и пока без нотариализации Apple.
