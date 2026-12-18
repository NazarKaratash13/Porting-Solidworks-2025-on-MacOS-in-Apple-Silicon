# 04. Печать чертежей

**Сейчас.** В порте нет печати: в репозитории нет ни пути через winspool/CUPS, ни
нативной печати. Нужна печать чертежей и сохранение в PDF.

**Решение (основной путь, не зависит от драйверов Wine).**
Пункт «Напечатать…» (⌘P) в нативном меню macOS → мост просит SOLIDWORKS сохранить
активный чертёж в PDF через COM (`ModelDocExtension.SaveAs` с `ExportPdfData`, все
листы или текущий) во временную папку `~/Library/Caches/…` → лаунчер или мост меню
открывает системное окно печати macOS для этого PDF (PDFKit `PDFDocument.printOperation`,
масштаб «по размеру листа» выключен по умолчанию, чтобы сохранить масштаб чертежа).
Временный файл удаляется после печати.

**Контекст.** `experiments/native-arm64-fex/ui-lab/CADNativeUI/winemac-native-menu.patch`,
`cadnativeui_bridge.c`, `experiments/native-arm64-fex/com-bridge/sw_bridge.c`,
`experiments/native-arm64-fex/menu_icons.py`, лаунчер `launcher/Sources/CADSession.swift`.

## Сделано в облаке (ветка `lab/defect-triage`, не запускалось с SOLIDWORKS)

- `experiments/native-arm64-fex/drawing_pdf.py`: COM-часть. Проверяет, что активный документ —
  чертёж, `GetExportFileData(1)` + `SetSheets` (текущий или все листы) +
  `Extension.SaveAs(путь, 0, Silent|Copy, данные, 0, 0)` во временную папку внутри префикса,
  переносит PDF в папку Mac, проверяет: PDF, страниц столько же, сколько листов, размер каждой
  страницы равен листу ±0,5 мм (`GetProperties2`, индексы 5 и 6, метры). Пишет рядом
  `*.job.json` для лаунчера (путь, листы, бумага A0–A4/ANSI, ориентация, масштаб 1:1).
  Деталь и сборка: понятный отказ. Ошибка на любом шаге не оставляет файлов.
- `drawing_pdf.Printing` отвечает на запросы `print` и `export-pdf`; `design_tables.DesignTables`
  принимает `handlers` для других видов запросов.
- Командная строка: `python3 drawing_pdf.py --export-pdf out.pdf --sheet all --wine … --prefix …
  --bridge 'C:\…\SwBridge.exe'` (коды 0, 2, 3 не чертёж, 4 ошибка) и `--inspect file.pdf`
  (размеры страниц без Wine).
- Тесты: `experiments/native-arm64-fex/tests/test_drawing_pdf.py` (14, поддельный COM).

## Осталось на Mac (только сборка, запуск и проверка)

1. На открытом чертеже A3 запустить `drawing_pdf.py --export-pdf … --sheet all`, затем
   `--inspect` на результат: 420×297 мм ±0,5. Если `SaveAs` вернул кортеж иначе (мост
   по-другому отдаёт ByRef), поправить разбор ответа в `save_pdf` и записать вывод.
   Проверить, что `ExportAs3D` есть (иначе код уже его пропускает).
2. C: в `cadnativeui_bridge.c` перехватить команду печати SOLIDWORKS (как `design-table`
   в `command_opens`) и оставить запрос `leave_request(L"print", command)`; пункт
   «Экспорт в PDF…» — `export-pdf`. Значение `swCommands_Print` уточнить по API.
3. `launch.py`: запускать службу таблиц и при выключенных таблицах, если нужна печать, и
   передать `handlers={"print": Printing(…), "export-pdf": Printing(…)}` в
   `design_tables.serve` (папка заданий `~/Library/Caches/SOLIDWORKS-ARM64/print`, scratch —
   `bridge_dir`). `ask` — `DesignTables.ask`.
4. Swift (`CADSession.swift` или новый файл): следить за `*.job.json`, открыть PDF в PDFKit,
   `printOperation` с размером бумаги из задания, без «по размеру листа»; после печати или
   отмены удалить PDF и задание. Для `save` — панель сохранения Finder.
5. Запасной путь CUPS/winspool только проверить и записать вывод (`wine reg query` принтеров).

## Готово, когда

- ⌘P на чертеже открывает системное окно печати, печать на PDF-принтер даёт верный
  размер и масштаб 1:1 линейкой в Просмотре.
- Отмена печати не оставляет временных файлов и не вешает SOLIDWORKS.
- Общий чек-лист R1–R11 (особенно R4 и R7: меню и выход не сломаны).
