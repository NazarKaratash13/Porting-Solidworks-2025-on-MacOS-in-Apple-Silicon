# SOLIDWORKS 2025 V3 на Apple Silicon

Экспериментальная ветка `experiment/native-ui-arm64` развивает оболочку для оригинального SOLIDWORKS. Проверка прошла на Apple M4 с macOS 27.2.1 и SOLIDWORKS `33.5.0`. Она использовала APFS-клон установочного Wine seed, отдельный префикс и копии деталей. В процессе лаборатории загружены `pskernel.dll`, `winemetalgl.dll`, `winemetalgl.so` и `libwinemetalgl.dylib`.

## Аудит Datum CAD

| Компонент | Результат аудита |
| --- | --- |
| `WorkbenchWindow.swift` и `DatumCAD.swift` | Полезны организация `NSWindowController`, обработка закрытия, область содержимого, нативные меню и доступность. Содержимое панелей связано с моделью Datum. |
| `Documents.swift` | Полезны системные панели и работа с путями. Запись SLDPRT, SLDASM и SLDDRW остаётся за COM SOLIDWORKS. Нативные панели выбора и «Сохранить как» также уже есть в патчах V3. |
| `Viewport.swift`, шейдеры и `CADKernel` | Они реализуют самостоятельную тесселяцию и рисование. В эксперименте работает исходная визуализация WineMetalGL. |
| Сборка | Полезны приёмы сборки arm64 и локальной подписи AppKit-пакета. Пакет OCCT и собственный формат Datum остались в архиве. |

Имя новой оболочки при упаковке — SOLIDWORKS 2025 V3, с обозначением неофициальной оболочки в информации о приложении. Сейчас ветка содержит IPC и проверки исходной сессии, без нового CAD-окна.

## IPC и диагностика

`SolidWorksIPC.swift` запускает оригинальный Probe в том же Wine-префиксе. В режиме `session` канал stdin/stdout остаётся открытым. Входные строки передаются последовательно, по одному запросу. Все обращения COM выполняются в STA с циклом сообщений. Уведомления регистрируются через `IConnectionPoint`, а идентификаторы берутся из type library. Выходящие события несут маску инвалидирования, без полного дерева или геометрии. При завершении ввода подписки снимаются. Подписки приложения и детали вернули успех. Открытие второй детали через сессию вызвало уведомление об изменении активного документа. [События SOLIDWORKS](https://help.solidworks.com/2025/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks_namespace.html).

```sh
x86_64-w64-mingw32-gcc -municode -O2 tools/solidworks-bench/Probe.c \
  -o "$stage/probe.exe" -lole32 -loleaut32 -loleacc -luuid
xcrun swiftc -O -swift-version 6 -target arm64-apple-macos14.0 \
  tools/solidworks-bench/SolidWorksIPC.swift -o "$stage/sw-live"
live() { "$stage/sw-live" "$runtime" "$prefix" "$stage/probe.exe" "$@"; }
live visibility
live scan
live scan-ax
live scan-events 3500
live session
```

В session вход принимает одну строку UTF‑8 на запрос, параметры разделены табуляцией, пути имеют вид Windows. Ответы маркируются `SWV3-IPC/1`, уведомления — `SWV3-EVENT/1`. Маски 1, 2, 4 и 8 относятся к документу, командам, выделению и геометрии. Одноразовые `scan*` и `lab-*` отделены от постоянной сессии. Команда `open` вызывает оригинальный `OpenDoc6`. Сканеры не запускаются автоматически.

## Режимы

| Режим | Результат |
| --- | --- |
| Compatibility Fallback | Исходный SOLIDWORKS обслуживает окно, viewport, ввод и команды. |
| Headless | Проверено открытие отдельной детали через `DocumentVisible(false, swDocPART)`. Документ был невидимым, `ActiveView` отсутствовал. COM вернул 79 371,66 мм³. После закрытия и видимого открытия совпали объём и размер 8 мм. |
| Virtual UI | Выключен. Подавление рисования при сохранении всей оконной семантики пока не подтверждено. |

Пробам изменения видимости требуется флаг среды `SWV3_NATIVE_UI_LAB=1` и маркер `C:\sw-v3-native-ui-lab` в отдельном префиксе. `lab-visibility` проверяет активную тестовую деталь, меняет одно свойство и восстанавливает его. В шести опытах сохранился исходный объём и восстановилось исходное состояние.

- Установка `ISldWorks.Visible` и `FeatureManagerTabsVisible` в `false` вернула успешный HRESULT, однако повторное чтение осталось `true`. `UserControlBackground` в этом процессе прочитался как `true` при видимой раме. Это показывает, почему нужно измерять видимость и представление кадров отдельно от результата setter. [UserControlBackground](https://help.solidworks.com/2025/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.ISldWorks~UserControlBackground.html) · [Видимость и API](https://help.solidworks.com/2025/English/api/sldworksapiprogguide/Overview/API_Functionality_Dependent_on_SolidWorks_Being_Visible.htm).
- `IModelDoc2.Visible=false` убрал тестовую деталь из активного состояния. Документ и модельный вид ещё существовали. Восстановление вернуло активную деталь. `DocumentVisible` действует при открытии. Чтобы показать загруженную невидимой деталь, её требуется открыть заново. [IModelDoc2.Visible](https://help.solidworks.com/2025/English/api/sldworksapi/SOLIDWORKS.Interop.sldworks~SOLIDWORKS.Interop.sldworks.IModelDoc2~Visible.html) · [DocumentVisible](https://help.solidworks.com/2025/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.ISldWorks~DocumentVisible.html).
- `EnableGraphicsUpdate` отключает обновление вида, включая реакцию на выделение. `EnableFeatureTree` управляет обновлением дерева, а `EnableFeatureTreeWindow` его доступностью для ввода. Смена значения и восстановление подтверждены. `WM_SETREDRAW` может менять `WS_VISIBLE`, поэтому его проба ограничена одним видимым `SysTreeView32`. [EnableGraphicsUpdate](https://help.solidworks.com/2025/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IModelView~EnableGraphicsUpdate.html) · [EnableFeatureTreeWindow](https://help.solidworks.com/2026/english/api/sldworksapi/SOLIDWORKS.Interop.sldworks~SOLIDWORKS.Interop.sldworks.IFeatureManager~EnableFeatureTreeWindow.html) · [WM_SETREDRAW](https://learn.microsoft.com/en-us/windows/win32/gdi/wm-setredraw).

В лаборатории один SysTreeView32 принял WM_SETREDRAW и вернулся в исходное видимое состояние. Во время пробы контрол оставался видимым и доступным для ввода, а SysSetRedraw отсутствовал. Проверка не доказывает подавления рисования.

## Единственный viewport и нативные сервисы

Текущий патч WineMac создаёт клиентскую поверхность и выдаёт `CAMetalLayer` через `swv3_metal_surfaces`. WineMetalGL представляет на ней оригинальные кадры. Слой принадлежит процессу Wine. Указатели на NSView и слой не передаются через IPC. Кандидат для отдельного arm64-хозяина — экспорт оригинальной текстуры из точки present через IOSurface либо `MTLSharedTextureHandle`. Метаданные поколения, размеры в пикселях, масштаб backing store и отсечение передаются отдельно. `MTLSharedEvent` позволяет согласовать доступ производителей и потребителей с завершением GPU-команд. Переключение требует доказать единоличное владение present, восстановление исходного пути при обрыве, координаты ввода и жизненный цикл поверхности при DPI и resize. Этот мост пока не реализован. [Клиентская поверхность WineMac](patches/winemac-winemetalgl-client-surface.patch) · [IOSurface](https://developer.apple.com/documentation/iosurface?changes=_5&language=objc) · [Общая текстура Metal](https://developer.apple.com/documentation/metal/mtldevice/makesharedtexture%28handle%3A%29?changes=__5) · [Синхронизация Metal](https://developer.apple.com/documentation/metal/mtlsharedevent).

`NSOpenPanel` и `NSSavePanel` выбирают путь. Оригинальный COM открывает и сохраняет инженерные файлы. Excel Design Table со встроенной книгой и формулами пока обслуживает исходный маршрут. Кандидат для поддерживаемых конфигураций — нативное редактирование через API конфигураций, с проверкой повторного открытия и пересчёта до замены Excel. [Редактирование Excel Design Table](https://help.solidworks.com/2025/English/SolidWorks/sldworks/t_Editing_a_Design_Table.htm?format=P&value=).

## Сканер и измерения

Win32 дал 116 видимых окон и контролов. MSAA прочёл 13 узлов с ролями, состояниями и границами. UI Automation Raw View вернул `E_NOTIMPL`. WinEvent зарегистрировал обработчик на 3,5 с, но не получил событий в опыте переключения документа. `ui_registry.py` собрал 308 записей в трёх наблюдавшихся состояниях, включая ранее снятый PropertyManager и выделение грани. Два прогона генерации дали идентичный JSON. Статусы воспроизведения, подключения и тестирования остаются явными. OpenCV, OmniParser, отдельная Windows-система и извлечение графических ресурсов в этот прогон не включены. [UI Automation Raw View](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-treeoverview) · [Microsoft Active Accessibility](https://learn.microsoft.com/en-us/windows/win32/winauto/how-active-accessibility-works).

| IPC на одной детали в одном префиксе | Медиана | P95 |
| --- | ---: | ---: |
| Одноразовый Probe | 732,3 мс | 758,0 мс |
| Подключённая сессия | 420,1 мс | 444,0 мс |

Каждая серия содержит 12 одинаковых запросов `visibility` по семь чтений COM. Это измерение задержки IPC, включая эти чтения. RAM, GPU, FPS, P95 кадра, MyCNC, большие сборки и длительные прогоны новой архитектуры ещё не измерены. [Замеры текущего V3](BENCHMARKS.md).

Бинарные файлы и отчёты этого прогона находятся в `dist/native-ui-lab-2026-11-27`.
