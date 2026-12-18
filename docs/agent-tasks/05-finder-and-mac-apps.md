# 05. Finder и нативные приложения в лаунчере

**Уже есть.** Quick Look и миниатюры, открытие из Finder с очередью при запуске,
панели Открыть/Сохранить Finder, раздел Excel в лаунчере (`TablesView.swift`),
мост таблиц (`design_tables.py`, `workbook.py`). Ветка
`experiment/cadnativeui-regression` содержит коммит «Hand SOLIDWORKS documents to Mac
applications through HKLM» — посмотреть, не дублировать.

## Сделано в облаке (ветка `lab/defect-triage`, не запускалось на Mac)

- `experiments/native-arm64-fex/mac_apps.py`: ключ `"linked_apps"` в `config.json`
  (`{"spreadsheet": "com.apple.iWork.Numbers", "pdf": "com.apple.Preview", …}`; виды:
  spreadsheet, pdf, document, presentation, image, web, cad). Неверный bundle id отбрасывается.
  Без ключа ничего не меняется; старый лаунчер ключ не читает.
- `launch.py` на время сеанса ставит winebrowser-у `HKCU\Software\Wine\WineBrowser`
  `Browsers = <engine>/cad-open.sh,/usr/bin/open` и пишет таблицу `linked-apps.tsv` рядом с
  `config.json`; после сеанса значение возвращается.
- `cad-open.sh`: путь или `file://` (с %-кодами, кириллица и пробелы) → `open -b <bundle> -- путь`;
  если приложения нет — обычный `open`; веб-адреса — как раньше.
- `open_command`, `reveal_command` (`open -R`) для кнопок лаунчера.
- `build-app.py` кладёт `mac_apps.py`, `cad-open.sh`, `drawing_pdf.py` в engine.
- Тесты: `tests/test_mac_apps.py` (9, поддельный реестр и поддельный `open`).

## Осталось на Mac (только сборка, запуск и проверка)

1. Проверить главное допущение: эта сборка winebrowser для файла из префикса читает
   `Browsers` и запускает первую программу списка. Если нет — записать, как он запускает
   `open`, и поменять способ в `linked_applications` (одна функция).
2. Swift, настройки лаунчера: для каждого вида список `NSWorkspace.urlsForApplications(toOpen:)`,
   выбор пишется в `config.json["linked_apps"]` как bundle id, «Как в macOS» удаляет ключ вида.
3. «Показать в Finder» для активного документа (меню и лаунчер) через `open -R`; перетаскивание
   на значок в Dock; Pack and Go в ZIP; BOM в CSV/XLSX — отдельными коммитами.
4. Проверка: BOM в CSV из SOLIDWORKS открывается в Numbers, затем в Excel после смены выбора.

## Не делать

- Не менять формат `recents.json` и `config.json` несовместимо: старый лаунчер должен
  читать новый конфиг (тест на это).
- Не трогать Quick Look extension без необходимости.

## Готово, когда

- Таблица параметров открывается в Numbers и Excel по выбору; R9 проходит в обоих.
- «Показать в Finder» выделяет нужный файл для пути с кириллицей и пробелами.
- Общий чек-лист R1–R11.
