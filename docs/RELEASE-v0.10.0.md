# SOLIDWORKS 2025 for Apple Silicon v0.10.0

Highlighting that keeps up in large assemblies, finer shadows, faster Excel tables, and a window you can resize from every edge.

- **Faster highlighting under the pointer.** SOLIDWORKS draws the whole model again for every face you point at. The port now keeps a model that has not changed. In an assembly of 682 components a new picture came every 41 ms instead of 98. `"scene_reuse": false` in `config.json` turns this off.
- **Finer shadows.** Shadows are drawn twice as fine, so their edges look less stepped. Large assemblies at rest now get all 16 extra frames too.
- **Excel edits reach the model without saving the workbook,** and sooner: the new picture appeared 0.5 to 1.2 seconds after Enter. A change you then make in SOLIDWORKS is not undone.
- **The SOLIDWORKS window resizes from every edge and corner,** and so do document windows. Before, only a line one pixel wide worked. `"frame_edges": false` turns this off.
- **Panels over the 3D view** no longer leave old pixels behind when they open over a model at rest, or when you drag a document window.
- **The macOS menu waits while a SOLIDWORKS dialog is open.** Its commands used to pile up behind the dialog. `"menu_guard": false` turns this off.
- **Move the port's files** in the launcher's Settings, to another folder or disk. On another disk the files are copied and compared with the originals first. The old folder stays until you delete it, and you can return to it.
- **Files from Finder.** The launcher opens all the files you select, and exactly those.
- **After a crash** the next start restores the graphics settings by itself, instead of stopping with "Interrupted graphics-profile transaction".

**Checked.** In SOLIDWORKS 2025 on an Apple M4 with 16 GB:
- Highlighting, with scene reuse on: 21 of 22 pictures were the same to the pixel as without it. One differed by an amount you cannot see.
- Resizing at all edges and corners, three Excel edits, panels, dragging document windows, and the menu behind an open dialog.
- SOLIDWORKS quit normally each time.

Moving was checked with small test folders on two disk images, and opening several files from Finder with automatic tests only.

On the finished package: the signature holds and is the same project certificate as in v0.9.1, `update.json` verifies with the key that v0.9.1 trusts, the graphics and window modules are the ones used in those SOLIDWORKS sessions, and the launcher's tests pass.

**Not checked.**
- SOLIDWORKS started from this exact package, and the update from v0.9.1 through the launcher.
- Moving a licensed installation to another disk. SOLIDWORKS may ask for its license there; return to the old folder in Settings if it does.
- The faster highlighting with other models and on other M chips.

**Known problems.**
- While you resize the window quickly, its edge can lag behind the pointer.
- For up to a quarter of a second after you switch documents, old pixels can stay where the other window was.
- A stray dark wedge can appear on the empty background of a part.
- SOLIDWORKS can still crash or hang in rare cases. Its own auto-recover did not write any files in our tests, so save often.

Close SOLIDWORKS, then choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.10.0.dmg`. The app is signed with the project's own certificate and is not notarized by Apple.

## По-русски

Подсветка, которая не отстаёт в больших сборках, более тонкие тени, быстрые таблицы Excel и окно, размер которого меняется за любой край.

- **Быстрая подсветка под курсором.** SOLIDWORKS рисует всю модель заново для каждой грани, на которую вы наводите курсор. Теперь порт сохраняет картинку модели, если она не изменилась. В сборке из 682 компонентов новый кадр появлялся каждые 41 мс вместо 98. `"scene_reuse": false` в `config.json` это отключает.
- **Более тонкие тени.** Тени рисуются вдвое подробнее, поэтому ступеньки на краях меньше заметны. Большие сборки в покое тоже получают все 16 дополнительных кадров.
- **Правки из Excel попадают в модель без сохранения книги** и быстрее: новая картинка появлялась через 0,5–1,2 секунды после Enter. Изменение, сделанное потом в SOLIDWORKS, не отменяется.
- **Размер окна SOLIDWORKS меняется за любой край и угол,** и окна документов тоже. Раньше работала только полоска в один пиксель. `"frame_edges": false` это отключает.
- **Панели поверх 3D-вида** больше не оставляют старых пикселей, когда открываются над неподвижной моделью или когда вы перетаскиваете окно документа.
- **Меню macOS ждёт, пока в SOLIDWORKS открыт диалог.** Раньше его команды копились за диалогом. `"menu_guard": false` это отключает.
- **Перенос файлов порта** в настройках лаунчера, в другую папку или на другой диск. На другой диск файлы сначала копируются и сверяются с оригиналами. Старая папка остаётся, пока вы её не удалите, и к ней можно вернуться.
- **Файлы из Finder.** Лаунчер открывает все выбранные файлы, и именно их.
- **После вылета** следующий запуск сам восстанавливает настройки графики, а не останавливается с сообщением «Interrupted graphics-profile transaction».

**Проверено.** В SOLIDWORKS 2025 на Apple M4 с 16 ГБ:
- Подсветка с сохранением картинки: 21 из 22 кадров совпал до пикселя с обычным. Один отличался на незаметную глазу величину.
- Изменение размера за все края и углы, три правки из Excel, панели, перетаскивание окон документов и меню за открытым диалогом.
- SOLIDWORKS каждый раз закрывался обычным образом.

Перенос проверен на небольших тестовых папках и двух образах дисков, открытие нескольких файлов из Finder — только автоматическими тестами.

В готовом пакете: подпись цела и сделана тем же сертификатом проекта, что у v0.9.1; `update.json` проходит проверку ключом, которому доверяет v0.9.1; модули графики и окон те же, что в тех запусках SOLIDWORKS; тесты лаунчера проходят.

**Не проверено.**
- Запуск SOLIDWORKS именно из этого пакета и обновление с v0.9.1 через лаунчер.
- Перенос установки с лицензией на другой диск. SOLIDWORKS может снова запросить лицензию; тогда вернитесь к старой папке в настройках.
- Быстрая подсветка на других моделях и других чипах M.

**Известные проблемы.**
- Если быстро менять размер окна, его край может отставать от курсора.
- После переключения документа до четверти секунды могут быть видны старые пиксели на месте другого окна.
- На пустом фоне у детали может появиться лишняя тёмная полоса.
- SOLIDWORKS в редких случаях всё ещё может вылететь или зависнуть. Его собственное автосохранение в наших проверках не создавало файлов, поэтому сохраняйтесь чаще.

Закройте SOLIDWORKS и выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.10.0.dmg`. Приложение подписано собственным сертификатом проекта и не нотаризовано Apple.
