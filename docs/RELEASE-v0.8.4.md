# SOLIDWORKS 2025 for Apple Silicon v0.8.4

Program language, and any ANSYS kit.

- **Language of SOLIDWORKS.** The installer wizard has an *Installer language* choice (14 languages). Installation Manager opens in it; tick the program languages you want in its window. Which of the installed languages SOLIDWORKS starts in is still chosen in **Settings**.
- **Language of ANSYS.** ANSYS has a *Language* setting of its own (Settings, and next to the media in the ANSYS installer). It is passed to Wine as the guest locale, so the ANSYS installer and Workbench start in it where the product has that translation.
- **Not only ANSYS Student.** The ANSYS installer no longer requires the Student 2027 R1 file list. Any official ANSYS ZIP or folder with `setup.exe`, `instcore`, a `manifest/winx64/*.xml` and at least one product archive is accepted; the launcher finds the newest `v###` Workbench in the prefix and shows its release and edition (for example "R1 Student").

**Checked.** The code builds, the tests pass (launcher, Python, Rust core, 14 translations), including new tests for the kit check, the Workbench search and the language option. A test build of the app starts.

**Not checked.** No ANSYS kit other than Student was installed, so another edition is accepted by the check but was not run through the whole installer. The language was not run end to end: whether Workbench or Installation Manager shows the chosen language depends on the product's own translations. The language picker was not looked at in the running app.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.4.dmg` (the permanent link `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` leads here).

## По-русски

Язык программы и любой комплект ANSYS.

- **Язык SOLIDWORKS.** В мастере установки есть выбор *«Язык установщика»* (14 языков). На нём откроется Installation Manager; языки программы отметьте в его окне. На каком из установленных языков запускать SOLIDWORKS, по-прежнему выбирается в **настройках**.
- **Язык ANSYS.** У ANSYS появилась своя настройка *«Язык»* (в настройках и рядом с комплектом в установщике ANSYS). Она передаётся Wine как язык системы гостя, поэтому установщик и Workbench запускаются на нём там, где у продукта есть такой перевод.
- **Не только ANSYS Student.** Установщик ANSYS больше не требует список файлов Student 2027 R1. Подходит любой официальный ZIP или папка ANSYS с `setup.exe`, `instcore`, `manifest/winx64/*.xml` и хотя бы одним архивом продукта; лаунчер находит самый новый Workbench `v###` в префиксе и показывает выпуск и редакцию (например, «R1 Student»).

**Проверено.** Код собирается, тесты проходят (лаунчер, Python, ядро на Rust, 14 переводов), включая новые тесты проверки комплекта, поиска Workbench и параметра языка. Тестовая сборка приложения запускается.

**Не проверено.** Ни один комплект ANSYS, кроме Student, не ставился: другая редакция проходит проверку, но целиком установщиком не прогонялась. Язык не проверен от начала до конца: покажут ли Workbench или Installation Manager выбранный язык, зависит от переводов самого продукта. Выбор языка не рассматривали в запущенном приложении.

Выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.4.dmg` (постоянная ссылка `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` ведёт сюда).
