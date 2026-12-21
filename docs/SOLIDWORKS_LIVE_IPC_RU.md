# ARM64 IPC для оригинального SOLIDWORKS 2025

Клиент `SolidWorksIPC.swift` запускает `Probe.exe` через загрузчик Wine той же сессии. Запрос и ответ проходят по локальным анонимным каналам stdin/stdout. Probe подключается к существующему объекту `SldWorks.Application` через `GetActiveObject` в COM. Клиент компилируется как Mach-O ARM64. Probe исполняется как x86‑64 Windows-процесс рядом с уже запущенным `SLDWORKS.exe`.

## Сборка и запуск

Из корня репозитория соберите оба компонента в приватный временный каталог.

```sh
stage=$(mktemp -d /private/tmp/sw2025-live.XXXXXXXX)
xcrun swiftc -O -swift-version 6 -target arm64-apple-macos14.0 \
  tools/solidworks-bench/SolidWorksIPC.swift -o "$stage/sw-live"
x86_64-w64-mingw32-gcc -O2 -municode tools/solidworks-bench/Probe.c \
  -o "$stage/probe.exe" -lole32 -loleaut32 -loleacc -luuid
```

Укажите каталог runtime и рабочий префикс текущего экземпляра SOLIDWORKS. Путь к префиксу зависит от конфигурации установленной оболочки V3. В префиксе диск `Z:` должен указывать на `/`.

```sh
live() { "$stage/sw-live" "$runtime" "$prefix" "$stage/probe.exe" "$@"; }
live snapshot
live scan
```

`snapshot` читает путь, версию COM-сервера, дерево FeatureManager, выделение и текущую команду. Для детали он также запрашивает массу и объём через `CreateMassProperty2`. Дополнительный аргумент `snapshot 'D1@Boss-Extrude1'` читает именованный размер в метрах. Для выделенной грани отчёт включает её площадь, если исходный объект предоставляет `GetArea`. Неподдерживаемые свойства и ошибки COM представлены в JSON. [SOLIDWORKS COM и Dispatch](https://help.solidworks.com/2025/English/api/sldworksapiprogguide/Overview/COM_vs_Dispatch.htm) · [Доступ к граням через COM](https://help.solidworks.com/2025/English/api/sldworksapiprogguide/Overview/Accessing_Objects.htm).

`scan` запускает реализованный в репозитории NativeUI Scanner. Он обращается к живому Win32-окну того же процесса и читает видимые окна, дочерние контролы, их классы, заголовки, DPI, координаты и доступное стандартное меню `HMENU`. Самостоятельный сторонний инструмент с таким именем в окружении не найден. Команды выполняются по запросу, с лимитами дерева, окна, размера ответа и времени, без постоянного опроса.

## Проверка инженерной операции

Создайте копию подходящей детали в каталоге `$stage` под именем `IPC-Control.SLDPRT`, откройте её в оригинальном SOLIDWORKS и сохраните, если при открытии она получила флаг изменения. Следующий пример относится к проверочной детали с `Boss-Extrude1` и исходной глубиной 5 мм.

```sh
live edit-fixture "$stage/IPC-Control.SLDPRT" "$stage/IPC-Verified.SLDPRT" \
  'D1@Boss-Extrude1' 0.008
live reopen "$stage/IPC-Verified.SLDPRT" 'D1@Boss-Extrude1'
```

Probe перед изменением проверяет, что копия активна, сохранена, в интерфейсе отсутствует выполняемая команда и целевой файл отсутствует. Далее он вызывает `IDimension.SetSystemValue3`, `IModelDoc2.EditRebuild3`, проверяет новое значение и изменившийся объём, затем вызывает `IModelDocExtension.SaveAs3`. Команда `reopen` закрывает только указанный активный сохранённый документ и открывает файл заново через `OpenDoc6`. При сбое после изменения в памяти тестовая копия может остаться с несохранённым изменением. [SetSystemValue3](https://help.solidworks.com/2025/English/api/sldworksapi/SolidWorks.interop.sldworks~SolidWorks.interop.sldworks.IDimension~SetSystemValue3.html) · [EditRebuild3](https://help.solidworks.com/2025/English/api/sldworksapi/SOLIDWORKS.Interop.sldworks~SOLIDWORKS.Interop.sldworks.IModelDoc2~EditRebuild3.html).

## Результат живого прогона

Проверка прошла на Apple M4 с macOS 27.2.1. Запущенный SOLIDWORKS Student Edition сообщил `RevisionNumber` `33.5.0` через COM. В списке отображённых файлов того же процесса присутствовали `SLDWORKS.exe` и `pskernel.dll`. Использовалась установленная оболочка V3 `0.3.0` с её действующим префиксом. Публичный V3 `v0.2.0` был эталоном предыдущей проверки лаунчера.

- FeatureManager вернул 47 узлов, включая `Boss-Extrude1`, `Ø5.0mm Dowel Hole1` и `Mirror1`. `ISelectionMgr` вернул выбранный `Boss-Extrude1` с типом `Extrusion` и отдельно выбранную левым кликом грань с площадью около 9 921,46 мм².
- `GetRunningCommandInfo` отличил состояние без команды от активной команды «Скругление» с ID `9`. Запись при открытом PropertyManager была отклонена.
- NativeUI Scanner увидел 63 видимых Win32-окна и контрола в исходном состоянии, 64 после выделения и 115 при открытом скруглении. В последнем состоянии он прочитал заголовки оригинальных кнопок и разделов PropertyManager. Основная рама не предоставила стандартный `HMENU`. Полное содержимое рисуемых приложением панелей и всплывающих меню остаётся за пределами этого сканера. Оригинальные компоненты SOLIDWORKS продолжают обслуживать эти состояния.
- Глубина выдавливания изменилась с 5 до 8 мм. Объём вырос с 49 607,28 до 79 371,66 мм³. После закрытия и открытия `IPC-Verified.SLDPRT` SOLIDWORKS подтвердил глубину 8 мм и тот же объём. SHA‑256 исходного `Control.SLDPRT` совпал до и после проверки.

Локальные результаты, клиент ARM64, Probe и итоговый SLDPRT находятся в `dist/solidworks-live-2026-11-27`. Проверены доступ к оригинальной сессии, нативный IPC, чтение состояния, динамический обход Win32 и одна инженерная операция с сохранением. Отображение по-прежнему обслуживает оригинальный SOLIDWORKS.
