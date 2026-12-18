# 03. Пропадающие окна, настройки и текст

**Симптом.** Иногда пропадает страница настроек, панель или подписи. Одной причины
нет: по отчёту 18.12 это несколько разных механизмов.

**Контекст.** `docs/COMPATIBILITY_LAB_RU.md` (UI Inspector), `tools/compat_lab/visual.py`,
`tools/compat_lab/failure_signals.py`, `experiments/native-arm64-fex/ui-lab/CADNativeUI/`
(патчи `win32u-solidworks-compat.patch`, `win32u-glyph-matrix-sign.patch`,
`winemac-partial-flush.patch` уже включены — не применять повторно).

## Сделать

1. Для каждого случая сначала определить тип по таблице из отчёта: HWND нет / HWND
   скрыт / геометрия есть, контрола не видно / нет глифов / не опубликован кадр.
   Запись: имя страницы, версия, язык, активный документ, эталонное состояние.
2. `CreateDIBSection` с шириной 0 (строки layout): привязать вызов к HWND и месту
   вызова через Explorer (`failure_signals`), выяснить, промежуточный ли это размер.
   Не заменять 0 на 1 в GDI.
3. ListView `LVM_ENABLEGROUPVIEW` (0x109d) и `LVM_ISGROUPVIEWENABLED` (0x10af) не
   обработаны в comctl32: найти страницу SOLIDWORKS, где нужна группировка, и только
   тогда реализовать минимально с тестом Wine.
4. Каждый найденный механизм — отдельный сценарий UI Inspector с двумя прогонами.

## Готово, когда

- Для Boss-Extrude и Mass Properties три прогона UI Inspector без `MISSING_RENDER`.
- Каждая исправленная причина имеет свой минимальный сценарий и отрицательный контроль.
- Разбор с `--baseline` без новых `critical/high`. Общий чек-лист R1–R11.
