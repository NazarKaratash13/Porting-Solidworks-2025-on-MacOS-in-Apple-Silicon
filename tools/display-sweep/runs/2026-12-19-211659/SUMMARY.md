# Ночной прогон display-sweep — 2026-12-19-211659

SOLIDWORKS 33.5.0.

Подтверждено: критичных 0, высоких 396, средних 0. Неподтверждённых сигналов: 490. Статических рисков Wine: 258 (высоких 1). Новых подтверждённых с прошлого прогона: 396, ушло: 0. **Есть новые подтверждённые проблемы высокой важности.**

**Внимание:** Прогон не дошёл до конца: достигнут предел перезапусков (60). Продолжить с того же места: display-sweep night --resume "~/Library/Logs/SOLIDWORKS-ARM64/display-sweep/2026-12-19-211659"

## Подтверждено

- **высокая** COMMAND_HUNG (новое): none / swCommands_Asm_Lin_Feat_Pattern. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Bring_Move_Comp. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Cancel_Inplace. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Display_State_Redo. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Draw_View_Start_Hlr. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Drw_Rebuild_All. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Dve_Rmb_Undo. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- **высокая** COMMAND_HUNG (новое): none / swCommands_Dve_Uptosurface. команда не вернулась за 45 с, SOLIDWORKS не отвечает через COM; модального окна не видно
- …и ещё 388 в report.json

## Охват

- Интерфейс: выполнено команд 2104 (план последнего запуска 5384), запрещено политикой 727, недоступны в этом состоянии 1604, открыли окно 174 (8%), ошибка вызова COM 0, разрешено политикой 2782, упали или зависли 65
- Картинка: совпало 0, сравнено видов 0
- Перезапуски SOLIDWORKS: перезапусков 60, последний 60: COMMAND_HUNG на «part / swCommands_Surfaces»
- Снимки для просмотра: МБ 72, команд со снимком 2355, листов по 4 (sheets/) 33, не сохранено из-за предела места 0, разных картинок (shots/) 129
- Заглушки Wine: 32-битных модулей (не в процессе SOLIDWORKS, пропущены) 180, API-наборов без файла 71183, «пропаж» в модулях, без которых SOLIDWORKS не запустился бы (ошибка анализа, не в списке) 1, внутренних импортов SOLIDWORKS не сопоставлено (не Wine, не в списке) 13, импортов 1618642, импортов по номеру, найденных только в .spec 0, модулей SOLIDWORKS 3539, модулей при старте SLDWORKS.exe 40, нечитаемых файлов 0

## Риски Wine (статически, до запуска команд)

- **высокая** MISSING_EXPORT: comctl32.dll!#345. Wine не экспортирует эту функцию (импорт по номеру; без --wine-src не проверено по .spec); статический импорт; грузится при старте SLDWORKS.exe; вызывают cosworks.dll, cwcommfuncs.dll, js0group.dll, sldProcMon.exe и ещё 4, ×8
- **средняя** WINE_FIXME_STUB: user32.dll!GetGuiResources. в Wine только FIXME-заглушка; статический импорт; грузится при старте SLDWORKS.exe; вызывают gabiswengine.exe, sldProcMon.exe, sldappu.dll, ×3
- **средняя** MISSING_EXPORT: advapi32.dll!RegOpenKeyTransactedW. Wine не экспортирует эту функцию; статический импорт; модуль не из стартовой загрузки (дополнение или по требованию); вызывают catbbmagic.dll, catsysts.dll, ×2
- **средняя** WINE_FIXME_STUB: user32.dll!AnimateWindow. в Wine только FIXME-заглушка; статический импорт; грузится при старте SLDWORKS.exe; вызывают sldappu.dll, slduiu.dll, ×2
- **средняя** WINE_FIXME_STUB: user32.dll!DisableProcessWindowsGhosting. в Wine только FIXME-заглушка; статический импорт; грузится при старте SLDWORKS.exe; вызывают di0panv2.dll, sldappu.dll, ×2
- **средняя** WINE_FIXME_STUB: user32.dll!DrawAnimatedRects. в Wine только FIXME-заглушка; статический импорт; грузится при старте SLDWORKS.exe; вызывают ToolkitProVC141x64U.dll, sldxtoolkitu.dll, ×2
- **средняя** WINE_FIXME_STUB: uxtheme.dll!BufferedPaintInit. в Wine только FIXME-заглушка; статический импорт; грузится при старте SLDWORKS.exe; вызывают gabiswengine.exe, sldappu.dll, ×2
- **средняя** WINE_FIXME_STUB: uxtheme.dll!BufferedPaintUnInit. в Wine только FIXME-заглушка; статический импорт; грузится при старте SLDWORKS.exe; вызывают gabiswengine.exe, sldappu.dll, ×2
- …и ещё 250 в report.json

## Эвристики (по снимку, проверить глазами: увеличенные вырезки в crops/)

EMPTY_ICON ×3, LOW_CONTRAST ×12, OFF_WINDOW ×1, TEXT_CLIPPED ×8.

- **низкая** LOW_CONTRAST (новое): none/Options → «Настройки пользователя - Общие» → Button «В&ключить документы, открытые из других …». контраст текста к фону 1.77:1 (читаемо от 3:1); эвристика, проверить глазами
- **низкая** LOW_CONTRAST (новое): none/Options → «Настройки пользователя - Общие» → Button «О&дна команда на выбор». контраст текста к фону 1.15:1 (читаемо от 3:1); эвристика, проверить глазами
- **низкая** TEXT_CLIPPED (новое): none/View_Options_Colors_Dimension → «Выбор цвета» → Static «Выбор цвета». текст шириной 64 px в поле 30 px: обрезано 34 px; эвристика по шрифту, проверить глазами
- **низкая** TEXT_CLIPPED (новое): none/View_Options_Colors_Highlight → «Выбор цвета» → Static «Выбор цвета». текст шириной 64 px в поле 30 px: обрезано 34 px; эвристика по шрифту, проверить глазами
- **низкая** EMPTY_ICON (новое): part/Equations → «Уравнения, глобальные переменные и разме…» → Button «». картинка элемента пустая: один цвет; эвристика, проверить глазами
- **низкая** LOW_CONTRAST (новое): part/Equations → «Уравнения, глобальные переменные и разме…» → Static «Угловые единицы:». контраст текста к фону 1.66:1 (читаемо от 3:1); эвристика, проверить глазами
- **низкая** TEXT_CLIPPED (новое): part/InsertFaceDraft → «SOLIDWORKS Student Edition - Для учебных…» → Static «Положительный уклон». текст шириной 113 px в поле 90 px: обрезано 23 px; эвристика по шрифту, проверить глазами
- **низкая** TEXT_CLIPPED (новое): part/LoftedCut → «SOLIDWORKS Student Edition - Для учебных…» → Static «Тип касания направляющей :». текст шириной 148 px в поле 135 px: обрезано 13 px; эвристика по шрифту, проверить глазами
- …и ещё 16 в report.json

## Не подтверждено (шум, нужен снимок экрана)

COMMAND_NO_RETURN ×2, DIALOG_STUCK ×8, FRAME_ELEMENT_LOST ×13, NO_GLYPHS ×466, SETUP ×1. Подробно в report.json.

К сведению: SETTINGS_RESTORED: обход изменил значений: 1; все возвращены как были: SOLIDWORKS 2025\SW Event Log\Check In.
К сведению: CONTEXT_DROPPED: после повторных зависаний или падений остальные команды этого контекста не проверялись.
К сведению: CONTEXT_DROPPED: после повторных зависаний или падений остальные команды этого контекста не проверялись.

## Не проверялось

- цвет, сдвиг на пару пикселей и вид элементов: это видно только глазами
- пороги сравнения картинок подобраны на синтетических картинках, не на SOLIDWORKS
