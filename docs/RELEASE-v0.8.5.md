# SOLIDWORKS 2025 for Apple Silicon v0.8.5

Documents from anywhere on the Mac, and a sans-serif Resources pane.

- **Open and save anywhere.** SOLIDWORKS saw only your home folder (drive H:) and the workspace (W:). A document on an external disk, a network share, `/Users/Shared` or another folder was refused ("only documents in your home folder can be opened"), and Finder panels could not save there. The rest of the Mac is now drive **Z:** (the session maps `/`; H: and W: still win inside their folders). Opening from Finder, the Dock, the launcher and the recent-files list use it.
- **No more serif fonts in the Resources pane.** The pane (web content) asks for Segoe UI, Tahoma and similar Windows fonts that macOS does not have, and Wine drew it all in a serif face. They now map to Arial.

**Checked.** A test program run in the Wine of this app created, wrote and deleted files on `Z:\…` and `H:\…`, including a Cyrillic folder name, with sizes up to 400 GB (sparse). The font mapping was tried in a live SOLIDWORKS 2025 session: the Resources pane came out in a sans-serif face. The code builds and the tests pass.

**Not checked / not fixed.**
- "Not enough disk space when accessing H:\…\….DF1" while running a Simulation study: **not reproduced**. File creation, writes, extension and pre-allocation on H: all work in tests, and the log of that session has no write error. The Mac's disk was almost full at that time, which can cause this message for solver result files (several GB). If it comes back with plenty of free space, send the launch log.
- The ghost strip next to the pop-up menu "Enable CommandManager" (a toolbar remnant) is not fixed.
- A document on a disk that is not mounted when SOLIDWORKS starts, and opened later from Finder, is reachable only after the disk is there at the start of the session.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.5.dmg` (the permanent link `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` leads here).

## По-русски

Документы из любого места на Mac и панель «Ресурсы» без шрифта с засечками.

- **Открытие и сохранение где угодно.** SOLIDWORKS видел только домашнюю папку (диск H:) и рабочую папку (W:). Документ на внешнем диске, сетевой папке, в `/Users/Shared` или другом каталоге отклонялся («открываются только документы из домашней папки»), а панели Finder не могли сохранять туда. Теперь остальной Mac — это диск **Z:** (сеанс подключает `/`; внутри своих папок по-прежнему выбираются H: и W:). Открытие из Finder, Dock, лаунчера и списка последних файлов его использует.
- **Панель «Ресурсы» без засечек.** Панель (веб-содержимое) просит шрифты Windows — Segoe UI, Tahoma и подобные, которых нет в macOS, и Wine рисовал всё шрифтом с засечками. Теперь они заменяются на Arial.

**Проверено.** Тестовая программа в Wine этого приложения создавала, писала и удаляла файлы на `Z:\…` и `H:\…`, в том числе в папке с кириллицей, размерами до 400 ГБ (разреженно). Замена шрифтов проверена в живом сеансе SOLIDWORKS 2025: панель «Ресурсы» стала рисоваться шрифтом без засечек. Код собирается, тесты проходят.

**Не проверено / не исправлено.**
- «Нет места на диске при доступе к H:\…\….DF1» при расчёте Simulation: **не воспроизведено**. Создание, запись, расширение и предвыделение места на H: в тестах работают, в журнале того сеанса ошибки записи нет. Диск Mac в тот момент был почти заполнен, а файлы результатов решателя занимают несколько ГБ, из-за этого такое сообщение возможно. Если оно повторится при большом запасе места, пришлите журнал запуска.
- Призрачная полоса возле всплывающего меню «Включить CommandManager» (остаток панели инструментов) не исправлена.
- Документ на диске, который не был подключён к началу сеанса SOLIDWORKS и открывается позже из Finder, доступен только если диск был на месте при запуске.

Выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.5.dmg` (постоянная ссылка `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` ведёт сюда).
