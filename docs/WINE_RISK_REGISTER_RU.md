# Слабые места Wine для SOLIDWORKS: реестр рисков

Список мест в Wine, где у SOLIDWORKS 2025 на порте FEX/ARM64EC может ломаться отрисовка
или поведение окон. Цель: проверять эти места заранее, а не ждать, пока пользователь
наткнётся на них. Машиночитаемая версия для обходчика интерфейса лежит в
[`tools/compat_lab/wine_risks.json`](../tools/compat_lab/wine_risks.json); этот файл её
объясняет.

## Откуда данные

- **Репозиторий.** 30 патчей Wine в `experiments/native-arm64-fex`, старая серия V3 в
  `docs/patches`, отчёты UI-лаборатории (`ui-lab/CADNativeUI`, `ui-lab/task-pane-regression`),
  `docs/WINDOWS_API_COMPAT_RU.md`, задачи `docs/agent-tasks`, заметки проекта по задачам 01–03.
- **Исходники Wine, которые реально стоят в порте.** Порт v0.7.5.30 запускает подписанный
  MetalSharp Wine `4baf68bd767` (`wine-11.22-150`, выпуск v11.0, см.
  `experiments/native-arm64-fex/runtime.lock.json`) и пересобирает поверх него `winemac.so`,
  `win32u.so`, `wineserver`, `ntdll.so` и PE-модули `mshtml`, `user32`, `ntdll` со своими
  патчами (`ui-lab/CADNativeUI/build_release.py`). Все пункты проверены по коду MetalSharp,
  а не по стоковому Wine; номера строк в JSON относятся к MetalSharp до патчей порта. Прочитаны
  только модули из реестра: `comctl32`, `uxtheme`, `dwmapi`, `win32u`, `user32`,
  `winemac.drv`, `gdiplus`, `ole32`, `comdlg32`, `mshtml`. Весь Wine не читался.
- **Сообщество.** Баги WineHQ 27403 (захват мыши, PropertyManager), 26706 (инструменты не
  активируются), 52064 (сбой SolidWorks 2008, графические сбои после исправления), 58532
  (ошибки eDrawings в 2023); жалобы проекта SOLIDWORKS-for-Linux (белые подменю, «Gecko failed
  to init», пустой установщик, нереализованная функция NETAPI32). Форумы CrossOver по 2024–2025
  пусты.
- **Документация SOLIDWORKS API.** Панели Task Pane и надстроек встраиваются как ActiveX или
  .NET через `ITaskpaneView.AddControl` и `DisplayWindowFromHandlex64`.

Исходников SOLIDWORKS нет, и DLL не декомпилировались. Готовой выгрузки импортов SOLIDWORKS
в репозитории тоже нет (сканер `tools.api_compat scan` держит её в приватном `work/`), поэтому
«SOLIDWORKS вызывает X» здесь доказано только там, где это видно в журналах, трассах или патчах.

## Как читать статус

| Статус | Значение |
| --- | --- |
| `confirmed_open` | Видели на SOLIDWORKS, не исправлено |
| `confirmed_fixed` | Видели и исправили; проверять на регрессию и на тот же приём в других окнах |
| `stub_confirmed` | По коду точно известно, что Wine ведёт себя не как Windows; на SOLIDWORKS этого ещё не видели |
| `hypothesis` | Вывод из кода Wine, документации или сообщества; на SOLIDWORKS не наблюдалось |

В JSON у пунктов, которые закрывает патч из релизной сборки, есть поле `in_release`, а у
пунктов, которые внёс сам MetalSharp, `new_in_metalsharp`.

Оценки 1–5: `likelihood` (что SOLIDWORKS попадёт в это место) и `severity` (насколько плохо
для работы). Это суждение, а не измерение.

## Реестр по убыванию риска

| ID | Место | Статус | Вероятность × тяжесть | Проверка |
| --- | --- | --- | --- | --- |
| W36 | ntdll ARM64EC / FEX: исполнение по нулевому адресу | подтверждено, открыто | 5×5=25 | log |
| W37 | MetalSharp съедает ⌘+клик (а ⌘ у нас это Ctrl) (новое от MetalSharp) | в коде точно, на SOLIDWORKS не видели | 5×4=20 | scenario |
| W11 | ole32: COM-вызовы моста при разборке окон, сбой slduiu.dll на выходе | подтверждено, открыто | 4×4=16 | log |
| W05 | mshtml без ARM64 Gecko: пустые HTML-панели | подтверждено, открыто | 5×3=15 | crawl |
| W12 | Всплывающее окно есть в Win32, но не на экране macOS | подтверждено, открыто | 5×3=15 | crawl |
| W01 | Повторный SetCapture: клики ✓/✗ в PropertyManager | подтверждено, исправлено | 3×4=12 | crawl |
| W16 | Исправления Task Pane из V3 и лаборатории не входят в релиз | подтверждено, открыто | 4×3=12 | scenario |
| W32 | Подмена шрифтов (Segoe UI, Century Gothic): обрезанные подписи | гипотеза | 4×3=12 | crawl |
| W18 | PrintWindow без OpenGL-содержимого | в коде точно, на SOLIDWORKS не видели | 5×2=10 | contract |
| W02 | SetWindowPos(HWND_TOPMOST) на дочерних окнах | подтверждено, исправлено | 3×3=9 | trace |
| W03 | ReleaseDC с чужим DC | подтверждено, исправлено | 3×3=9 | trace |
| W09 | Пропущенный flush поверхности: кадр не опубликован | гипотеза | 3×3=9 | crawl |
| W15 | Цветовой ключ на слоистом дочернем окне (пурпурная Task Pane) | подтверждено, открыто | 3×3=9 | crawl |
| W25 | Принадлежащие всплывающие окна при скрытии владельца | гипотеза | 3×3=9 | scenario |
| W28 | Перетаскивание из Finder и Design Library | гипотеза | 3×3=9 | scenario |
| W30 | GDI+ метафайлы и путь печати | гипотеза | 3×3=9 | log |
| W31 | Русская раскладка: сочетания клавиш и кириллица | гипотеза | 3×3=9 | scenario |
| W33 | Окна WPF (HwndWrapper) | гипотеза | 3×3=9 | crawl |
| W34 | ActiveX-панели надстроек в Task Pane | гипотеза | 3×3=9 | crawl |
| W38 | MetalSharp: дочерние окна другого процесса в удалённом слое (новое от MetalSharp) | гипотеза | 3×3=9 | crawl |
| W10 | Кэш дерева окон отдаёт устаревший ответ | гипотеза | 2×4=8 | scenario |
| W13 | CreateDIBSection с шириной 0 | подтверждено, открыто | 4×2=8 | trace |
| W14 | ListView: группы и плиточный вид | подтверждено, открыто | 4×2=8 | crawl |
| W29 | Буфер обмена: EMF и OLE не доходят до приложений macOS | гипотеза | 4×2=8 | scenario |
| W35 | libcef.dll ждёт GetPointerDevice, которого нет | в коде точно, на SOLIDWORKS не видели | 2×4=8 | log |
| W04 | MDI: Tile/Cascade двигали Task Pane | подтверждено, исправлено | 2×3=6 | scenario |
| W06 | mshtml: document.open с NULL (Simulation) | подтверждено, исправлено | 2×3=6 | scenario |
| W07 | Знак матрицы глифа во FreeType | подтверждено, исправлено | 2×3=6 | contract |
| W17 | LockWindowUpdate почти заглушка: мерцание | в коде точно, на SOLIDWORKS не видели | 3×2=6 | log |
| W19 | uxtheme: BufferedPaintSetAlpha, GetThemeBitmap и др. | в коде точно, на SOLIDWORKS не видели | 3×2=6 | log |
| W21 | ImageList: масштаб для Retina, подсветка | в коде точно, на SOLIDWORKS не видели | 3×2=6 | log |
| W22 | Toolbar: ответы NM_CUSTOMDRAW на стирание фона | гипотеза | 2×3=6 | log |
| W23 | TreeView: текст через обратный вызов, WM_PRINTCLIENT | гипотеза | 2×3=6 | crawl |
| W24 | TrackMouseEvent: «залипшая» подсветка и захват | гипотеза | 2×3=6 | scenario |
| W26 | Слоистые окна с альфой при масштабе 2x | гипотеза | 2×3=6 | contract |
| W39 | MetalSharp выводит Wine на передний план (новое от MetalSharp) | подтверждено, исправлено | 2×3=6 | scenario |
| W08 | GLU NURBS | подтверждено, исправлено | 1×5=5 | contract |
| W20 | dwmapi: композиция «включена», но функции заглушки | в коде точно, на SOLIDWORKS не видели | 2×2=4 | log |
| W27 | Вызовы для окон другого процесса | гипотеза | 2×2=4 | log |
| W40 | MetalSharp: имя видеокарты из winemac.conf (новое от MetalSharp) | гипотеза | 2×2=4 | log |

## Что изменилось после сверки с MetalSharp

- **Ни один пункт не закрылся сам.** Все заглушки и FIXME из реестра есть и в MetalSharp:
  uxtheme, dwmapi, ImageList, Toolbar, TreeView, ListView, LockWindowUpdate, AnimateWindow,
  TrackMouseEvent, раскладки, буфер обмена, GDI+. Переработки MetalSharp касаются курсора,
  активации окон, видеокарт, полноэкранного режима и WebView2, а не элементов управления.
- **W03 остаётся открытым в релизе.** `release_dc` в MetalSharp так же не сверяет HWND;
  исправление есть только в локальном коммите Mac `5688a17`.
- **W16 стал подтверждённым.** Релиз накладывает на `win32u` только три патча
  (`solidworks-compat`, `glyph-matrix-sign`, `window-tree-cache`). Даже патчи Task Pane эпохи FEX
  (`taskpane-layout`, `taskpane-visibility-damage`, `taskpane-motion-damage`) остаются в
  лаборатории.
- **W18 уточнён.** В MetalSharp PrintWindow уже копирует пиксели окна, но
  `PW_RENDERFULLCONTENT` не поддержан, а область модели живёт в слое CADMetalGL, поэтому на
  снимок не попадает.
- **4 новых пункта от переработок MetalSharp:** W37–W40 ниже.

## Главное по пунктам

**W37, ⌘+клик.** В MetalSharp любой левый клик с зажатой ⌘ (если ни одно окно не держит захват
мыши) переключает «удержание курсора в окне» для игр и до программы не доходит
(`cocoa_app.m:1747`, `mouse.c:897`). В релизе порта ⌘ работает как Ctrl
(`CADNATIVEUI_MAC_KEYS=1`), а Ctrl+клик в SOLIDWORKS добавляет грань, ребро или элемент дерева к
выбору. Значит, ⌘+клик для множественного выбора, скорее всего, просто теряется. По коду это
точно; на живом SOLIDWORKS не проверено. Проверка занимает минуту: выбрать грань, затем ⌘+клик
по второй.

**W38, окна другого процесса.** MetalSharp рисует дочернее окно, чей родитель в другом процессе,
в отдельный слой Core Animation (сделано для WebView2). Так же могут встраиваться панели
надстроек и eDrawings. Риск: устаревшая картинка или неверный порядок слоёв рядом с CADMetalGL.

**W39, передний план.** MetalSharp выводит Wine вперёд, когда упорядочивается любое его окно.
Один такой случай (кража фокуса через 34 с после открытия MyCNC) уже исправлен
`winemac-foreground.patch`; другие пути, например диалоги прогресса при перестроении, не проверены.

**W40, видеокарта.** MetalSharp может подставлять имя GPU и версию драйвера из раздела
`winemac.conf` для конкретной программы. SOLIDWORKS решает по ним, включать ли RealView.

**W12, всплывающее окно «Title/Description».** Симптом подтверждён, причина нет. Кандидаты
по порядку: окно перекрывает OpenGL-вид, и слой Metal закрывает его (тот же класс, что баг
Heads-Up View, исправленный вырезами в `cadmetalgl-window-shape-holes`); окно с
`WS_EX_LAYERED` без `SetLayeredWindowAttributes`/`UpdateLayeredWindow`, а WineMac такие окна
не показывает (`winemac.drv/window.c:1841`); показ через `AnimateWindow`, который в Wine
сведён к `ShowWindow` (`user32/win.c:810`); пустой прямоугольник в момент показа. Обходчик
различит их за один проход по полям из `check` в JSON.

**W16, перенос старых исправлений.** В серии V3 были патчи для разделителя, вкладок, заголовка
и перетаскивания Task Pane, отмены в PropertyManager и вырезов OpenGL. В FEX перенесены не все,
и баг ✓/✗ уже вернулся именно так. Самая дешёвая защита: прогнать приёмочные сценарии старых
патчей на FEX.

**W32, шрифты.** Если в префиксе нет Segoe UI или Century Gothic, Wine подставит другой шрифт
с другой шириной, и подписи в PropertyManager обрежутся или пропадут. Это легко принять за баг
отрисовки. Шрифты в установщике пока не закреплены (задача 07).

**W18, PrintWindow.** В MetalSharp он перерисовывает окно и копирует его пиксели, но всегда
возвращает `TRUE`, скрытое окно даёт чёрный снимок, а `PW_RENDERFULLCONTENT` не поддержан. Для
соседнего обходчика это важно: снимок через PrintWindow нельзя считать эталоном для области
модели, она живёт в слое CADMetalGL.

**W09 и W10, наши собственные патчи.** Исправление взаимной блокировки при flush оставляет
поверхность «грязной» и ждёт следующего flush; если его нет, на экране старый кадр. Кэш дерева
окон верен, только пока сервер учитывает каждое изменение дерева. Обе гипотезы проверяются
переключателями в конфиге (`flush_trylock`, `window_tree_cache`) без нового кода.

**W31, русская раскладка.** В `win32u/input.c` не поддержаны переключение HKL_NEXT/HKL_PREV,
смена локали и составные раскладки. Сочетания клавиш при русской раскладке macOS стоит
проверить отдельно.

## Первая дешёвая проверка: один сеанс с FIXME

Лаунчер пишет журнал с `WINEDEBUG=-all,err+all`, поэтому заглушки Wine в нём молчат. Один
обычный сеанс (открыть деталь, сборку, чертёж, Options, Task Pane, PropertyManager) с

~~~
WINEDEBUG=-all,err+all,trace+cursor,fixme+uxtheme,fixme+dwmapi,fixme+listview,fixme+treeview,fixme+toolbar,fixme+imagelist,fixme+tooltips,fixme+win,fixme+keyboard,fixme+gdiplus,fixme+commdlg,fixme+mshtml,fixme+ole,fixme+d3d9,warn+font
~~~

и поиск по `check.log_regex` из JSON сразу переведёт пункты `stub_confirmed` и часть гипотез
в «SOLIDWORKS это вызывает» или «не вызывает». Это стоит минут Mac и ни одного токена на
чтение кода. Часть FIXME печатается на каждый вызов (например, `AnimateWindow`), так что
журнал будет больше обычного.

## Формат JSON для обходчика

Каждый элемент `risks[]`:

- `id`, `area`, `wine_location` (файл:строка в MetalSharp `4baf68bd767`), `apis` (ключи как в
  `tools/api_compat`: `dll!Function`), `messages`;
- `solidworks_usage`: что SOLIDWORKS делает в этом месте или зачем ему это место;
- `status`, `likelihood`, `severity`, `fix`, `in_release`, `new_in_metalsharp` и `residual` (что остаётся после исправления
  или чем грозит гипотеза);
- `evidence[]`: `kind` = `repo` / `source` / `upstream` / `community` / `docs` и `ref`;
- `check`: `kind` = `log` / `trace` / `crawl` / `contract` / `scenario`, текст `how` и, где
  есть, `winedebug`, `log_regex`, `trace_include` (для `tools.api_compat trace`) и
  `window_classes` (классы окон, которые обходчику нужно посетить; `*` означает префикс).

## Ограничения

- Список не полный. Он закрывает интерфейс и взаимодействие с «Windows»; ядро OpenGL/Metal
  (CADMetalGL), FEX и лицензирование сюда не входят, кроме W36 как самого частого сбоя.
- Оценки вероятности для гипотез условны, пока не прошёл сеанс с FIXME и проход обходчика.
- Выгрузка импортов SOLIDWORKS (`tools.api_compat scan` на Mac) уточнит пункты с «вызов не
  доказан»: если функции нет в импортах и в строках для динамической загрузки, пункт можно
  понизить.
