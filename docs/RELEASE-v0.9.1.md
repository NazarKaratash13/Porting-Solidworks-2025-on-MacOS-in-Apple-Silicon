# SOLIDWORKS 2025 for Apple Silicon v0.9.1

A smoother 3D view, highlighting under the pointer, and the tabs of the right-hand panel.

- **Smooth edges in the 3D view.** Every frame is smoothed as it is shown. When the view stands still, SOLIDWORKS draws it up to 16 more times with tiny shifts, and the window shows the average, so the picture gets sharper by itself. This stops as soon as you use the mouse or keyboard.
- **No queue of frames.** The next frame waits for the one before it, so the view should trail the mouse by one frame instead of up to three. The gain has not been measured in SOLIDWORKS.
- **Correct colours** in the 3D view on wide-gamut displays; it was too saturated before.
- **Less memory for outlines** in large assemblies at rest: one 64 MB buffer instead of over 1 GB a frame.
- **Faces, edges and vertices light up under the pointer again.** SOLIDWORKS' *dynamic highlight* option had been switched off; the launcher now turns it on at every start. `"hover_highlight": false` in `config.json` leaves the option alone. SOLIDWORKS can still switch it off in Large Assembly Mode.
- **The tabs of the right-hand Task Pane are visible** when a document is open and the pane is pinned. The 3D view used to cover them.
- **The launcher no longer says "It closed while starting"** when SOLIDWORKS fails after it had opened.

**Recommended:** turn off *Smooth edges* in the launcher's Settings if you had it on. It adds SOLIDWORKS' own 4× smoothing to every frame, turns large assemblies slower, and switches the new smoothing of moving frames off.

**Checked.** On an Apple M4 with 16 GB and macOS 27.2.1, in SOLIDWORKS 2025 with an assembly of 682 components and a part, *Smooth edges* off:
- The assembly turned at about 20 frames a second and the part at about 83, in a 3257×1887 window. There is no measurement of v0.9.0 to compare with.
- After a stop the picture sharpened within 1.5 seconds, 15 times. Another 8 times it stayed as it was, because the first extra frame took too long.
- Faces lit up with a barely visible delay, and the tabs of the right-hand panel were there. SOLIDWORKS quit normally.

On the finished package: the signature holds and is the same project certificate as in v0.9.0, `update.json` verifies with the key that v0.9.0 trusts, the 3D view files are byte for byte the ones used in that SOLIDWORKS session, the DMG checksum is right, and the launcher's tests pass.

**Not checked.**
- SOLIDWORKS started from this exact package, and the update from v0.9.0 through the launcher.
- The new view together with *Smooth edges*, and on other M chips.
- Unpinning and pinning the Task Pane.

**Known problems.**
- **Shadows are rough.** Their edges are stepped, as in earlier versions. A dark wedge with a straight edge can appear on the empty background of a part; its cause is being looked for.
- SOLIDWORKS can still crash or hang in rare cases.

Close SOLIDWORKS, then choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.9.1.dmg`. The app is signed with the project's own certificate and is not notarized by Apple.

## По-русски

Более гладкий 3D-вид, подсветка под курсором и вкладки правой панели.

- **Гладкие края в 3D-виде.** Каждый кадр сглаживается при показе. Когда вид стоит, SOLIDWORKS рисует его ещё до 16 раз с крошечными сдвигами, а окно показывает среднее, поэтому картинка сама становится чётче. Как только вы трогаете мышь или клавиатуру, это прекращается.
- **Без очереди кадров.** Следующий кадр ждёт предыдущий, поэтому вид должен отставать от мыши на один кадр, а не до трёх. В SOLIDWORKS этот выигрыш не измеряли.
- **Верные цвета** 3D-вида на дисплеях с широким охватом: раньше они были слишком насыщенными.
- **Меньше памяти на контуры** больших сборок в покое: один буфер на 64 МБ вместо более чем 1 ГБ на кадр.
- **Грани, рёбра и вершины снова подсвечиваются под курсором.** Настройка SOLIDWORKS «динамическая подсветка» была выключена, теперь лаунчер включает её при каждом запуске. `"hover_highlight": false` в `config.json` это отменяет. В режиме больших сборок SOLIDWORKS может отключать подсветку сам.
- **Вкладки правой панели видны,** когда открыт документ и панель закреплена. Раньше их закрывал 3D-вид.
- **Лаунчер больше не пишет, что программа закрылась при запуске,** если SOLIDWORKS завершился с ошибкой уже после открытия.

**Совет:** если в настройках лаунчера включено «Сглаживание», выключите его. Оно добавляет к каждому кадру собственное сглаживание SOLIDWORKS 4×, замедляет вращение больших сборок и отключает новое сглаживание кадров в движении.

**Проверено.** На Apple M4 с 16 ГБ и macOS 27.2.1, в SOLIDWORKS 2025 на сборке из 682 компонентов и на детали, «Сглаживание» выключено:
- Сборка вращалась примерно при 20 кадрах в секунду, деталь примерно при 83, в окне 3257×1887. Замера v0.9.0 для сравнения нет.
- После остановки картинка становилась чётче за время до 1,5 секунды, 15 раз. Ещё 8 раз она оставалась прежней: первый дополнительный кадр рисовался слишком долго.
- Грани подсвечивались с едва заметной задержкой, вкладки правой панели были на месте. SOLIDWORKS закрылся обычным образом.

В готовом пакете: подпись цела и сделана тем же сертификатом проекта, что у v0.9.0; `update.json` проходит проверку ключом, которому доверяет v0.9.0; файлы 3D-вида побайтно те же, что в том запуске SOLIDWORKS; контрольная сумма DMG верна; тесты лаунчера проходят.

**Не проверено.**
- Запуск SOLIDWORKS именно из этого пакета и обновление с v0.9.0 через лаунчер.
- Новый вид вместе с включённым «Сглаживанием» и на других чипах M.
- Открепление и закрепление правой панели.

**Известные проблемы.**
- **Тени грубые.** Их края ступенчатые, как и в прошлых версиях. На пустом фоне у детали может появиться тёмная полоса с прямым краем, её причину ищем.
- SOLIDWORKS в редких случаях всё ещё может вылететь или зависнуть.

Закройте SOLIDWORKS и выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.9.1.dmg`. Приложение подписано собственным сертификатом проекта и не нотаризовано Apple.
