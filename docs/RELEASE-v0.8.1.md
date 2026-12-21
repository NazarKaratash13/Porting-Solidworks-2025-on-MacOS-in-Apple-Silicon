# SOLIDWORKS 2025 for Apple Silicon v0.8.1

This release fixes the launcher's program list and installer, and lets you start other Windows programs.

- **Several versions.** The Programs page has an *Install another version of SOLIDWORKS…* row even when a version is already installed. Each version is its own installation.
- **ANSYS Student can be installed.** ANSYS Student (experimental) has an *Install…* button on the Programs page and a *File → Install ANSYS Student…* item. Before, its button only opened the beta notice and the installer was never reached. An installed ANSYS Student is now listed and started from the list.
- **The installer no longer gets stuck.** After *Connect an existing installation…* and *Cancel*, every later *Install a Program…* showed the same connect screen, so the installation wizard could not be opened again. The wizard now starts afresh each time (an installation in progress is left alone).
- **Launch without a file has an arrow.** The button starts the default program; the arrow lists SOLIDWORKS versions, ANSYS Student and programs you added, and **Other Program…** runs any Windows `.exe` and keeps it in the list. Programs are removed from the list from their context menu.
- **Fixes per program.** SOLIDWORKS, ANSYS Student and other programs each run with their own profile; other programs get a general one without the SOLIDWORKS-specific fixes. See [Fix profiles](PROFILES.md).
- **Permanent link.** `SOLIDWORKS-2025-AppleSilicon.dmg` is attached to every release, so [`releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg`](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg) always leads to the newest version. The repository was renamed; links to the old name redirect.

**Checked.** Unit tests: launcher core (26), repository helper tests for `programs.py` (42). On the test package, run by hand: the installer opens the wizard again after *Connect…* and *Cancel*; the Programs page shows an installed ANSYS Student, the *Install another version* row and a Windows program; the program started from the list ran in Wine and its process stopped on quit. In the lab, Wine's Notepad ran inside the prefix and from a folder outside it (temporary drive letter, removed afterwards). The 14 language files are consistent.

**Not checked.** An ANSYS Student installation from a real archive. Third-party programs and games with the general profile (only Notepad ran). Warm-up for programs other than SOLIDWORKS (not implemented); AOT compilation comes later. The arrow's menu was not opened by hand in the test package.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.1.dmg` and drag the app to Applications. Close SOLIDWORKS before installing. The app and the update are signed with the project's release keys; the package has no Apple notarization. The SHA-256 file covers every download.

## По-русски

Исправлены список программ и установщик лаунчера, добавлен запуск других программ Windows.

- **Несколько версий.** На странице «Программы» есть строка «Установить ещё одну версию SOLIDWORKS…», даже когда одна версия уже стоит. Каждая версия ставится отдельно.
- **ANSYS Student можно установить.** У ANSYS Student (экспериментальный) есть кнопка «Установить…» и пункт «Файл → Установить ANSYS Student…». Раньше кнопка только открывала сообщение о бете, и до установщика дело не доходило. Установленный ANSYS Student теперь виден в списке и запускается из него.
- **Установщик не застревает.** После «Подключить готовую установку…» и «Отмена» каждое следующее «Установить программу…» показывало тот же экран подключения, и мастер установки не открывался. Теперь мастер начинается заново (идущая установка не сбрасывается).
- **У «Запуска без файла» есть стрелка.** Кнопка запускает программу по умолчанию, стрелка показывает версии SOLIDWORKS, ANSYS Student и добавленные вами программы, а «Другая программа…» запускает любой `.exe` Windows и оставляет его в списке. Убрать программу из списка можно через контекстное меню.
- **Исправления по программам.** SOLIDWORKS, ANSYS Student и другие программы запускаются каждая со своим профилем; прочие получают общий профиль без исправлений, специфичных для SOLIDWORKS. См. [профили исправлений](PROFILES.md).
- **Постоянная ссылка.** К каждому выпуску прикладывается `SOLIDWORKS-2025-AppleSilicon.dmg`, поэтому [`releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg`](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg) всегда ведёт на новейшую версию. Репозиторий переименован; ссылки со старым именем перенаправляются.

**Проверено.** Тесты: ядро лаунчера (26), вспомогательные тесты `programs.py` (42). В тестовой сборке вручную: установщик снова открывает мастер после «Подключить…» и «Отмена»; страница «Программы» показывает установленный ANSYS Student, строку «Установить ещё одну версию» и программу Windows; программа из списка запустилась в Wine, и её процесс остановился при выходе. В лаборатории «Блокнот» Wine запускался внутри префикса и из папки снаружи (временная буква диска, потом удаляется). Файлы 14 языков согласованы.

**Не проверено.** Установка ANSYS Student из настоящего архива. Сторонние программы и игры с общим профилем (запускался только «Блокнот»). Прогрев программ, кроме SOLIDWORKS, не сделан; AOT-компиляция будет позже. Меню у стрелки в тестовой сборке вручную не открывали.

Выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.1.dmg` и перетащите приложение в «Программы». Закройте SOLIDWORKS перед установкой. Приложение и обновление подписаны ключами проекта; пакет не нотаризован Apple. Файл SHA-256 охватывает все загрузки.
