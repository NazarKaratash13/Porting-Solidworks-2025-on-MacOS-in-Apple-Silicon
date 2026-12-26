# SOLIDWORKS 2025 for Apple Silicon v0.11.0

Projects with a version history, recovery after a crash, a visible start of SOLIDWORKS, and a build anyone can run with one command.

- **Projects.** Make a project of a folder of models and save versions with comments, notes and release marks. Go back to a version, whole or some files, or save it as ZIP. The launcher also saves versions by itself after SOLIDWORKS quits and every 30 minutes while files change. The history is a git repository on your Mac. Nothing is uploaded, and your files stay where they are.
- **Recovery after a crash.** While SOLIDWORKS runs, the launcher copies its auto-recover files every minute. After a crash it offers the documents that were not saved. A restored document is a new file beside the original, which is never changed.
- **Loading.** After the launch button you see the step SOLIDWORKS is at, the time so far and the usual time. The *Activity* button is now at the foot of the file list.
- **Reports of crashes and hangs.** The port records them with names, paths and serial numbers removed. The launcher asks before it sends a report to the author; Settings has *Always* and *Never* too.
- **Large assemblies open faster.** A robot of 2,010 components opened in 118 and 121 seconds, against 149 and 134 with v0.10.1. That is about 15% in four starts, each in a fresh session, so take it as an estimate.
- **A freeze while opening old assemblies.** If the top assembly was last saved in an older SOLIDWORKS, save it once in SOLIDWORKS 2025. In the same robot that removed a freeze of about 100 seconds. Older versions can't open a file saved in 2025, so keep a copy.
- **Large assemblies take less video memory:** 1.6 GB less in assemblies of 682 and 2,010 components, with the same picture.
- **Dragging a document window** over another one's 3D view leaves no trail there.
- **Drawings:** no boxes in the text of the status bar.
- **Design tables:** a table in a part that was never saved no longer keeps SOLIDWORKS from closing. SOLIDWORKS asks you to save the part, and the table opens once you have.
- **Program manager in Rust.** Finding, moving and running programs moved from Python to Rust. Moving to another disk also works when Finder has left files in the folder.
- **Build it yourself with one command,** `./build.sh`: it checks the Mac, runs the tests, and builds and verifies the app. See the [README](../README.md#build-it-yourself).

**Checked.** In SOLIDWORKS 2025 on an Apple M4 with 16 GB:
- The new engine: opening, turning and highlighting a large assembly, a window over the model, drawings, editing and saving a part, a design table in an unsaved part. Four starts, no hang; SOLIDWORKS quit by itself each time.
- The launcher's loading display, projects and recovery, in a separate start with trial builds. The restored file was the same as the auto-recover file to the byte.
- The program manager with Wine on a copy of an installation: finding, moving to another folder and disk and back, running programs.
- `./build.sh` on that Mac, with and without the full Xcode, and on a clean Mac at GitHub.
- The finished package: its signature, `update.json` with the key earlier versions trust, engine files identical to those of the SOLIDWORKS starts, and all tests.

**Not checked.**
- SOLIDWORKS started from this exact package, and the update through the launcher.
- Recovery after a real crash, and opening the restored file in SOLIDWORKS.
- Installing SOLIDWORKS, Toolbox or ANSYS from the beginning with the Rust helper.
- Other M chips.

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
- **Большие сборки открываются быстрее.** Робот из 2010 компонентов открылся за 118 и 121 секунду против 149 и 134 в v0.10.1. Это около 15 % по четырём запускам, каждый в новом сеансе, поэтому считайте это оценкой.
- **Пауза при открытии старых сборок.** Если верхняя сборка сохранена в более старой версии, сохраните её один раз в SOLIDWORKS 2025. У того же робота это убрало паузу около 100 секунд. В старых версиях файл, сохранённый в 2025, не откроется, поэтому оставьте копию.
- **Большим сборкам нужно меньше видеопамяти:** на 1,6 ГБ меньше в сборках из 682 и 2010 компонентов, картинка та же.
- **Окно документа, которое тащат** над 3D-видом другого документа, больше не оставляет в нём следов.
- **Чертежи:** в тексте строки состояния больше нет квадратиков.
- **Таблицы параметров:** таблица в ещё не сохранённой детали больше не мешает SOLIDWORKS закрыться. SOLIDWORKS просит сохранить деталь, и после сохранения таблица открывается.
- **Менеджер программ на Rust.** Поиск, перенос и запуск программ переписаны с Python на Rust. Перенос на другой диск работает и тогда, когда Finder оставил в папке свои файлы.
- **Сборка одной командой,** `./build.sh`: проверяет Mac, прогоняет тесты, собирает и проверяет приложение. Подробности в [README](../README.ru.md#собрать-самому).

**Проверено.** В SOLIDWORKS 2025 на Apple M4 с 16 ГБ:
- Новый движок: открытие, вращение и подсветка большой сборки, окно поверх модели, чертежи, правка и сохранение детали, таблица параметров в несохранённой детали. Четыре запуска без зависаний, SOLIDWORKS каждый раз закрылся сам.
- Загрузка в лаунчере, проекты и восстановление, в отдельном запуске на пробных сборках. Восстановленный файл совпал с файлом автовосстановления побайтно.
- Менеджер программ с Wine на копии установки: поиск, перенос в другую папку, на другой диск и обратно, запуск программ.
- `./build.sh` на этом Mac, с полным Xcode и без него, и на чистом Mac в GitHub.
- Готовый пакет: подпись, `update.json` ключом, которому доверяют прошлые версии, файлы движка те же, что в запусках SOLIDWORKS, все тесты.

**Не проверено.**
- Запуск SOLIDWORKS именно из этого пакета и обновление через лаунчер.
- Восстановление после настоящего вылета и открытие восстановленного файла в SOLIDWORKS.
- Установка SOLIDWORKS, Toolbox или ANSYS с нуля новым помощником на Rust.
- Другие чипы M.

**Известные проблемы.**
- После быстрого движения край окна SOLIDWORKS может остановиться, не дойдя до указателя.
- После Ctrl+Tab прежний документ может быть виден ещё до трети секунды.
- SOLIDWORKS всё ещё может вылететь или зависнуть, поэтому сохраняйтесь чаще.

Закройте SOLIDWORKS и выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.11.0.dmg`. Приложение подписано собственным сертификатом проекта и не нотаризовано Apple.
