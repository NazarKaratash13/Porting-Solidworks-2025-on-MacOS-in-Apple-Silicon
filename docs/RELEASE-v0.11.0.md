# SOLIDWORKS 2025 for Apple Silicon v0.11.0

Projects with a version history, recovery after a crash, a visible start of SOLIDWORKS, and a build anyone can run with one command.

- **Projects.** Make a project of a folder of models and save versions with comments, notes and release marks. Go back to a version, whole or some files, or save it as ZIP. The launcher also saves versions by itself after SOLIDWORKS quits and every 30 minutes while files change. The history is a git repository on your Mac. Nothing is uploaded, and your files stay where they are.
- **Recovery after a crash.** While SOLIDWORKS runs, the launcher copies its auto-recover files every minute. After a crash it offers the documents that were not saved. A restored document is a new file beside the original, which is never changed.
- **Loading.** After the launch button you see the step SOLIDWORKS is at, the time so far and the usual time. The *Activity* button is now at the foot of the file list.
- **Reports of crashes and hangs.** The port records them with names, paths and serial numbers removed. The launcher asks before it sends a report to the author; Settings has *Always* and *Never* too.
- **Large assemblies take less video memory:** 3.3 GB instead of 4.9 in an assembly of 682 components, with the same picture.
- **Dragging a document window** over another one's 3D view leaves no trail there.
- **Drawings:** no boxes in the text of the status bar.
- **Design tables:** a table in a part that was never saved no longer keeps SOLIDWORKS from closing. SOLIDWORKS asks you to save the part, and the table opens once you have.
- **Program manager in Rust.** Finding, moving and running programs moved from Python to Rust. Moving to another disk also works when Finder has left files in the folder.
- **Build it yourself with one command,** `./build.sh`: it checks the Mac, runs the tests, and builds and verifies the app. See the [README](../README.md#build-it-yourself).

@@EN_SPEED@@

@@EN_CHECKED@@

**Known problems.**
- The edge of the SOLIDWORKS window can stop short of the pointer after a quick drag.
- After Ctrl+Tab the previous document can show for up to a third of a second.
- SOLIDWORKS can still crash or hang in rare cases, so save often.

Close SOLIDWORKS, then choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.11.0.dmg`. The app is signed with the project's own certificate and is not notarized by Apple.

## По-русски

Проекты с историей версий, восстановление после вылета, видимая загрузка SOLIDWORKS и сборка из исходников одной командой.

- **Проекты.** Сделайте проектом папку с моделями и сохраняйте версии с комментариями, заметками и метками выпуска. Можно вернуться к версии целиком или взять из неё отдельные файлы, а также сохранить её в ZIP. Лаунчер и сам сохраняет версии: после закрытия SOLIDWORKS и каждые 30 минут, пока файлы меняются. История — репозиторий git на вашем Mac. Наружу ничего не уходит, файлы остаются на своих местах.
- **Восстановление после вылета.** Пока SOLIDWORKS работает, лаунчер каждую минуту копирует его файлы автовосстановления. После вылета он предлагает несохранённые документы. Восстановленный документ — новый файл рядом с оригиналом, оригинал не меняется.
- **Загрузка.** После кнопки запуска видно, на каком этапе SOLIDWORKS, сколько прошло и сколько бывает обычно. Кнопка «Активность» теперь под списком файлов.
- **Отчёты о вылетах и зависаниях.** Порт записывает их без имён, путей и серийных номеров. Перед отправкой автору лаунчер спрашивает; в настройках есть также «Всегда» и «Никогда».
- **Большим сборкам нужно меньше видеопамяти:** 3,3 ГБ вместо 4,9 в сборке из 682 компонентов, картинка та же.
- **Окно документа, которое тащат** над 3D-видом другого документа, больше не оставляет в нём следов.
- **Чертежи:** в тексте строки состояния больше нет квадратиков.
- **Таблицы параметров:** таблица в ещё не сохранённой детали больше не мешает SOLIDWORKS закрыться. SOLIDWORKS просит сохранить деталь, и после сохранения таблица открывается.
- **Менеджер программ на Rust.** Поиск, перенос и запуск программ переписаны с Python на Rust. Перенос на другой диск работает и тогда, когда Finder оставил в папке свои файлы.
- **Сборка одной командой,** `./build.sh`: проверяет Mac, прогоняет тесты, собирает и проверяет приложение. Подробности в [README](../README.ru.md#собрать-самому).

@@RU_SPEED@@

@@RU_CHECKED@@

**Известные проблемы.**
- После быстрого движения край окна SOLIDWORKS может остановиться, не дойдя до указателя.
- После Ctrl+Tab прежний документ может быть виден ещё до трети секунды.
- SOLIDWORKS всё ещё может вылететь или зависнуть, поэтому сохраняйтесь чаще.

Закройте SOLIDWORKS и выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.11.0.dmg`. Приложение подписано собственным сертификатом проекта и не нотаризовано Apple.
