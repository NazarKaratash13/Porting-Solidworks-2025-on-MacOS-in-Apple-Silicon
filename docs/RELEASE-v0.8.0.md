# SOLIDWORKS 2025 for Apple Silicon v0.8.0

This release brings a new launcher, a five-step installer with a trial mode, printing of drawings, and display fixes in Wine and CADMetalGL.

- **New launcher.** A SwiftUI app with a Rust core: Files, Programs, Compatible programs (Excel) and Log, light and dark themes, 14 languages. The program menu next to the product name offers **Install a Program…** (the installer) and **Manage Installations…** (the Programs page, which also holds the trial installation). Settings, the update channel and the Finder integration carry over from 0.7.x.
- **Installer in five steps.** The `sw-setup` helper (Rust) checks the SOLIDWORKS 2025 SP5 kit, prepares Wine and WebView2 and starts the vendor installer in a separate prefix. **Trial installation** walks through every screen without changing the Mac.
- **Check boxes and buttons have their labels again.** SOLIDWORKS releases a check box's paint context through the parent dialog, and Wine then refused every later drawing call. Wine now leaves such a context usable (only for SOLIDWORKS). PropertyManager boxes such as Merge result, Draft outward and Flip side to cut, and the Interference Detection options, are drawn with their text.
- **Dashed lines.** CADMetalGL draws `glLineStipple` dashes: hidden edges and sketch construction lines are dashed. Centerlines in drawing views can still be drawn solid.
- **Printing drawings.** ⌘P prints the active drawing through the macOS print panel; **Export Drawing to PDF** saves it as a checked PDF at the sheet size.
- **Quitting.** The menu bridge no longer calls into SOLIDWORKS while it is busy or quitting. In the lab, SOLIDWORKS hung on quit in 2 of 20 cycles after this change, against 40–60 % before.

**Checked.** The side-by-side test package was checked by hand against the release checklist: the launcher in light and dark mode, in Russian and English, the program menu and Compatible programs; the trial installation; opening, saving and reopening a part; check box labels; dashed lines; printing a drawing; quitting; the 0.7.5 launcher still starting. The repository suite passed (130 tests), the launcher regression suite (146), the installer helper (22), the new launcher core (24) and its localization check (14 languages). The CADMetalGL core passed 105 host tests and 379 GPU tests, line stipple included. On one copy of a licensed prefix, the display sweep found 30 empty check box labels with the 0.7.5 modules and none with 0.8.0. An A3 drawing printed through ⌘P kept its scale (100.37 mm for a 100 mm line at 144 dpi).

**Not checked yet.** A complete installation from a real SP5 kit through the new installer (only the trial ran), drawing-view centerlines, 20 quit cycles on the final package, and ANSYS Student, which stays experimental. If SOLIDWORKS gets a command right after it starts, its main window can still be unmaximized; wait for it to finish starting.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.0.dmg` and drag the app to Applications. Close SOLIDWORKS before installing. The app and the update are signed with the project's release keys; the package has no Apple notarization. Get the full SOLIDWORKS 2025 SP5 kit and your license from Dassault Systèmes. The SHA-256 file covers every download. See the [installation guide](../README.md#get-started).

## По-русски

Новый лаунчер, установщик в пять шагов с пробным режимом, печать чертежей и исправления отображения в Wine и CADMetalGL.

- **Новый лаунчер** на SwiftUI с ядром на Rust: «Файлы», «Программы», «Программы совмещения» (Excel) и «Журнал», светлая и тёмная темы, 14 языков. В меню рядом с названием программы есть «Установить программу…» (установщик) и «Управлять установками…» (страница «Программы», там же пробная установка). Настройки, канал обновлений и связь с Finder переносятся из 0.7.x.
- **Установщик в пять шагов.** Помощник `sw-setup` на Rust проверяет комплект SOLIDWORKS 2025 SP5, готовит Wine и WebView2 и запускает установщик Dassault Systèmes в отдельном префиксе. Пробная установка проходит все экраны и ничего не меняет на Mac.
- **У флажков и кнопок снова есть подписи.** SOLIDWORKS освобождал контекст рисования флажка через родительский диалог, и Wine после этого отказывал во всех вызовах рисования. Теперь такой контекст остаётся рабочим (только для SOLIDWORKS). Флажки PropertyManager — «Объединить результат», «Уклон наружу», «Перевернуть сторону для выреза» — и параметры «Проверки интерференции» рисуются с текстом.
- **Пунктир.** CADMetalGL рисует штрихи `glLineStipple`: невидимые рёбра и вспомогательные линии эскиза пунктирные. Осевые линии на видах чертежа пока могут оставаться сплошными.
- **Печать чертежей.** ⌘P печатает активный чертёж через системную панель печати macOS, «Экспортировать чертёж в PDF» сохраняет проверенный PDF в размер листа.
- **Выход.** Мост меню не обращается к SOLIDWORKS, пока тот занят или закрывается. В лаборатории после этого зависание при выходе было в 2 циклах из 20, раньше в 40–60 %.

**Проверено.** Тестовую сборку проверили вручную по списку: лаунчер в светлой и тёмной теме, по-русски и по-английски, меню программы и «Программы совмещения»; пробная установка; открытие, сохранение и повторное открытие детали; подписи флажков; пунктир; печать чертежа; выход; запуск лаунчера 0.7.5. Прошли тесты репозитория (130), лаунчера (146), помощника установки (22), ядра нового лаунчера (24) и проверка переводов (14 языков). Ядро CADMetalGL прошло 105 тестов хоста и 379 GPU-тестов, включая пунктир. На одной копии лицензированного префикса display-sweep нашёл 30 флажков без подписи с модулями 0.7.5 и ни одного с 0.8.0. Чертёж A3, напечатанный по ⌘P, сохранил масштаб (100,37 мм для линии 100 мм при 144 dpi).

**Ещё не проверено.** Полная установка с настоящего комплекта SP5 через новый установщик (проверен только пробный режим), осевые линии на видах чертежа, 20 циклов выхода на финальной сборке и ANSYS Student, который остаётся экспериментальным. Если команда приходит сразу после запуска SOLIDWORKS, его главное окно может быть ещё не развёрнуто: дождитесь окончания запуска.

Обновление предложит лаунчер («Проверить обновления»), или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.0.dmg` и перетащите приложение в «Программы». Перед установкой закройте SOLIDWORKS. Приложение и обновление подписаны ключами проекта, нотаризации Apple нет. [Краткая инструкция по установке SOLIDWORKS](../README.ru.md#как-начать).
