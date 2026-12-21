# SOLIDWORKS 2025 for Apple Silicon v0.8.6

The ghost strip next to the CommandManager menu is gone.

- **No more ghost strip at the CommandManager menu.** With the context menu "Enable CommandManager / Use Large Buttons with Text / Tabs / Toolbars" open (for example during Fillet), a click or drag that reached the CommandManager opened one more menu inside the open one, and again on every mouse move. On Windows this second request is refused while a menu is open; Wine allowed it. Each of these menus is a window on the Mac, and they all stayed on screen as a stack of offset menu frames until the first menu closed. SOLIDWORKS sessions now refuse it as Windows does (`win32u-solidworks-nested-menu.patch`, only with `CADNATIVEUI_SW_COMPAT=1`, which the launcher sets for SOLIDWORKS).

**Checked.**
- In a live SOLIDWORKS 2025 session, the steps that showed the strip were repeated: Fillet, select an edge, right-click the CommandManager tab, Esc, drag in the PropertyManager.
  - Before: macOS listed about 27 leftover menu windows of SOLIDWORKS.
  - After: one window while the menu was open (also with right-clicks on other tabs while it was open), none after it closed, and no strip on screen.
- A test program (`ui-lab/CADNativeUI/nested_menu_test.c`) that opens a menu from inside an open menu:
  - Before: 7 menus at once.
  - After: 1 menu. The nested calls fail with `ERROR_POPUP_ALREADY_ACTIVE`, as on Windows.
- The code builds and the tests pass.

**Not checked / not fixed.**
- Only this one menu was checked. Other context menus in SOLIDWORKS go through the same code path and should behave like Windows now, but they were not tried one by one.
- The serif "*Trimetric" label in the graphics view is unchanged.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.6.dmg` (the permanent link `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` leads here).

## По-русски

Призрачной полосы у меню CommandManager больше нет.

- **Без призрачной полосы у меню CommandManager.** Пока было открыто контекстное меню «Включить CommandManager / Использовать большие кнопки с текстом / Вкладки / Панели инструментов» (например, во время «Скругления»), щелчок или перетаскивание, дошедшие до CommandManager, открывали внутри него ещё одно меню, и так при каждом движении мыши. В Windows такой второй запрос при открытом меню отклоняется, а Wine его разрешал. Каждое такое меню на Mac — отдельное окно, и все они оставались на экране стопкой смещённых рамок, пока не закрывалось первое меню. Теперь в сеансах SOLIDWORKS этот запрос отклоняется так же, как в Windows (`win32u-solidworks-nested-menu.patch`, только при `CADNATIVEUI_SW_COMPAT=1`; лаунчер включает его для SOLIDWORKS).

**Проверено.**
- В живом сеансе SOLIDWORKS 2025 повторены шаги, при которых появлялась полоса: «Скругление», выбор кромки, правый щелчок по вкладке CommandManager, Esc, перетаскивание в PropertyManager.
  - До исправления macOS показывал около 27 оставшихся окон меню SOLIDWORKS.
  - После: одно окно, пока меню открыто (в том числе при правых щелчках по другим вкладкам при открытом меню), ни одного после закрытия, полосы на экране нет.
- Тестовая программа (`ui-lab/CADNativeUI/nested_menu_test.c`) открывает меню из уже открытого меню.
  - До исправления одновременно открывалось 7 меню.
  - После: 1 меню. Вложенные вызовы завершаются с `ERROR_POPUP_ALREADY_ACTIVE`, как в Windows.
- Код собирается, тесты проходят.

**Не проверено / не исправлено.**
- Проверено только это меню. Остальные контекстные меню SOLIDWORKS идут тем же путём и теперь должны вести себя как в Windows, но по отдельности не проверялись.
- Надпись «*Триметрия» в графической области по-прежнему рисуется шрифтом с засечками.

Выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.6.dmg` (постоянная ссылка `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` ведёт сюда).
