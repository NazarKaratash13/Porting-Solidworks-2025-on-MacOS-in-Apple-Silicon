# SOLIDWORKS 2025 for Apple Silicon v0.9.0

Models in 3D and drawings as sharp pages in the launcher, drawings to PDF without SOLIDWORKS, and two fixes in SOLIDWORKS itself.

- **3D in the launcher.** The file card and the large preview show parts and assemblies as live models: turn, zoom, standard views. More assemblies open in 3D, because the launcher now also reads the second form in which SOLIDWORKS stores display data (44 of 53 test assemblies; before, 27). White parts keep their shape, and transparent parts are transparent.
- **Drawings as vector pages.** The launcher shows every sheet, sharp at any zoom. The Quick Look extensions use the same drawing code.
- **Drawings to PDF without SOLIDWORKS.** **Save as PDF…** in the launcher and **Save Drawing as PDF** in Finder's right-click menu write all sheets into one vector PDF at paper size. The launcher warns when part of a drawing could not be drawn.
- **The PropertyManager no longer stays blank** after SOLIDWORKS is minimized and restored.
- **No more hang on quit from the menu bar.** The macOS menu bar told SOLIDWORKS that a submenu opened, but never that it closed. After work with assemblies SOLIDWORKS could then loop forever on quit.
- **For developers:** the display sweep can run unattended and test 16 model functions against known results; `tools/reverse` sets up REA and Ghidra for static analysis of modules. The README is rewritten in both languages.

**Checked.** On an Apple M4 with 16 GB and macOS 27.2.1:
- In a test build of the launcher, by mouse: turning models, standard views, the file list, drawings with several sheets, saving PDFs from the launcher and from Finder. 33 of 34 real drawings opened; the other one has no stored graphics.
- The two SOLIDWORKS fixes in a live SOLIDWORKS 2025 session, on the 0.8.6 engine: panels were redrawn after minimizing, and 15 of 15 sessions quit cleanly.
- On the release package itself: signatures, the signed update file, the launcher, core and drawing tests, and 14 languages. SOLIDWORKS' sample part, assembly and two drawings opened with the Quick Look code taken from the package.
- The engine is byte for byte the one of the 0.8.6.1 test build, which ran in those live sessions; the scripts that start SOLIDWORKS are those of v0.8.6.

**Not checked.**
- Pinch to zoom on a trackpad.
- Previews and thumbnails of this package inside Finder itself.
- SOLIDWORKS started from this exact package, and the update from v0.8.6 on a real installation.
- A complete SOLIDWORKS installation from a real SP5 kit ([issue #5](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/issues/5)).

**Known limits.**
- The PDF shows a drawing as it was last saved. Shaded views are drawn as lines; drawings saved by SOLIDWORKS 2014 or earlier are refused.
- An assembly of 1,860 components took up to 1.7 GB of memory while the launcher showed it. The memory is freed after you leave the launcher.
- **Save Drawing as PDF** may not appear in Finder right after the update. Open the launcher once; if it is still missing, look in the Finder menu under *Services*. When Finder starts the launcher for a PDF, its window stays open.
- Small text in some title blocks can overlap in the drawing view and in the PDF.
- SOLIDWORKS can still crash or hang in rare cases.

Close SOLIDWORKS, then choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.9.0.dmg`. The app is signed with the project's own certificate and is not notarized by Apple.

## По-русски

Модели в 3D и чёткие чертежи в лаунчере, сохранение чертежей в PDF без SOLIDWORKS и два исправления в самом SOLIDWORKS.

- **3D в лаунчере.** В карточке файла и в большом просмотре детали и сборки показываются живыми моделями: вращение, масштаб, стандартные виды. В 3D открывается больше сборок, потому что лаунчер теперь читает и вторую форму, в которой SOLIDWORKS хранит данные отображения (44 из 53 проверенных сборок, раньше 27). Белые детали не теряют форму, прозрачные стали прозрачными.
- **Чертежи векторными листами.** Лаунчер показывает все листы, чёткие при любом масштабе. Расширения Quick Look используют тот же код.
- **Чертежи в PDF без SOLIDWORKS.** «Сохранить в PDF…» в лаунчере и «Сохранить чертёж в PDF» по правой кнопке в Finder записывают все листы в один векторный PDF в размер бумаги. Если часть чертежа не удалось нарисовать, лаунчер предупреждает.
- **PropertyManager больше не остаётся пустым** после сворачивания и разворачивания SOLIDWORKS.
- **Выход больше не зависает из-за строки меню.** Строка меню macOS сообщала SOLIDWORKS, что подменю открылось, но не сообщала, что оно закрылось. После работы со сборками SOLIDWORKS мог из-за этого зациклиться при выходе.
- **Для разработчиков:** display-sweep умеет работать без присмотра и проверяет 16 функций моделирования по известным результатам; `tools/reverse` ставит REA и Ghidra для статического анализа модулей. README переписан на обоих языках.

**Проверено.** На Apple M4 с 16 ГБ и macOS 27.2.1:
- В тестовой сборке лаунчера мышью: вращение моделей, стандартные виды, список файлов, чертежи из нескольких листов, сохранение PDF из лаунчера и из Finder. Открылись 33 из 34 реальных чертежей, в оставшемся нет сохранённой графики.
- Оба исправления SOLIDWORKS в живом сеансе SOLIDWORKS 2025 на движке 0.8.6: панели перерисовываются после сворачивания, 15 из 15 сеансов завершились чисто.
- На самом пакете выпуска: подписи, подписанный файл обновления, тесты лаунчера, ядра и чертежей, 14 языков. Код Quick Look из пакета открыл образцы SOLIDWORKS: деталь, сборку и два чертежа.
- Движок побайтно совпадает с тестовой сборкой 0.8.6.1, на которой шли эти живые сеансы; скрипты запуска SOLIDWORKS те же, что в v0.8.6.

**Не проверено.**
- Масштабирование щипком на трекпаде.
- Предпросмотр и миниатюры этого пакета в самом Finder.
- Запуск SOLIDWORKS именно из этого пакета и обновление с v0.8.6 на настоящей установке.
- Полная установка SOLIDWORKS из настоящего комплекта SP5 ([задача № 5](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/issues/5)).

**Известные ограничения.**
- PDF показывает чертёж таким, каким его сохранили в последний раз. Закрашенные виды рисуются линиями, чертежи из SOLIDWORKS 2014 и старше не принимаются.
- Сборка из 1860 компонентов заняла при показе в лаунчере до 1,7 ГБ памяти. После ухода из лаунчера память освобождается.
- «Сохранить чертёж в PDF» может появиться в Finder не сразу после обновления. Откройте лаунчер один раз; если пункта всё ещё нет, посмотрите в меню Finder › «Службы». Если Finder сам запустил лаунчер ради PDF, его окно остаётся открытым.
- Мелкий текст в штампах некоторых чертежей может накладываться в просмотре и в PDF.
- SOLIDWORKS в редких случаях всё ещё может вылететь или зависнуть.

Закройте SOLIDWORKS и выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.9.0.dmg`. Приложение подписано собственным сертификатом проекта и не нотаризовано Apple.
