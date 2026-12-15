# Windows API Compatibility Analyzer

Анализатор сопоставляет локальные PE из лицензированной установки SOLIDWORKS с экспортами рантайма и пакета порта. Статический импорт, предполагаемый выбор DLL, исходный код и наблюдение во время выполнения хранятся отдельно. Интерфейс — JSON CLI. SQLite хранит пути, RVA и хэши. Держите индекс и трассы в приватном каталоге под work/.

## Инвентаризация и аудит

~~~sh
uv venv work/api-venv
uv pip install --python work/api-venv/bin/python -r tools/api_compat/requirements.txt
PY="$PWD/work/api-venv/bin/python"
"$PY" -m tools.api_compat scan \
  --root "$QA_PREFIX/drive_c/Program Files/SOLIDWORKS" \
  --prefix "$QA_PREFIX" --runtime "$SIGNED_WINE_APP" \
  --engine "v0.7.1=$BASELINE_APP/Contents/Resources/engine" \
  --engine "v0.7.2=$CANDIDATE_APP/Contents/Resources/engine" --hints
"$PY" -m tools.api_compat audit --cohort v0.7.2 \
  --source-archive "$WINE_SOURCE_TAR" --mesa-glu "$MESA_GLU_TAR"
"$PY" -m tools.api_compat inspect 'glu32!gluNurbsCurve'
"$PY" -m tools.api_compat callers 'glu32!gluNurbsCurve' --disassemble sldrgl4u.dll
"$PY" -m tools.api_compat dependencies sldworks.exe --depth 2 --limit 40
"$PY" -m tools.api_compat com-candidates --module sldworks.exe
"$PY" -m tools.api_compat tasks --cohort v0.7.2 --limit 15
~~~

Сканер читает файлы и не исполняет SOLIDWORKS. Параметр --prefix добавляет каталоги SOLIDWORKS Shared и каталог Side-by-Side common controls. Повторяемый --root включает дополнительные каталоги. Add-roots расширяет индекс и сбрасывает рассчитанный аудит, чтобы следующий отчёт учёл новые места использования. Таблицы содержат обычные и отложенные импорты, ordinal, экспортные перенаправления, API Set v6 с поправкой на модуль-импортёр, .NET ImplMap, IAT RVA, возможные строки для динамических импортов, признаки COM и ресурсы TYPELIB. RVA из ImplMap указывает на связанный управляемый метод. Строки и непроверенные GUID сохраняются как кандидаты. Дизассемблер Capstone работает по выбранному x64 файлу и находит обращения к слоту IAT и переходы по простому импортному thunk. Непрямые вызовы через сохранённые указатели и сложные цепочки могут остаться без RVA. [Формат PE](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format) · [Маршрутизация API Set](https://learn.microsoft.com/en-us/windows/win32/apiindex/api-set-loader-operation).

Аудит по умолчанию охватывает GLU, USER32, WIN32U, GDI32, GDI32FULL, COMCTL32, UXTheme, DWMAPI, OpenGL и CADMetalGL. Для другого среза укажите --dll, а для экспортов без найденного импортёра добавьте --all-exports. Команды ограничивают объём JSON по умолчанию. Аудит сверяет SHA-256 изменённых модулей с манифестом пакета. Для исходников используется архив MetalSharp Wine 4baf68bd767aff04f3671cb8a80adca41c9a3eaf с известным SHA-256. Набор патчей пакета накладывается во временной копии. Для актуального GLU отдельно проверяется Mesa GLU 9.0.3. Сопоставление учитывает псевдонимы из .spec, варианты тела, безусловные заглушки, константы, предположительно неиспользуемые аргументы, вызовы управления ресурсами и отдельные расхождения класса аргумента между .spec и C. Анализ использует разбор тел функций, а выводы об ABI и времени жизни требуют отдельного теста.

STUB и MISSING описывают конкретный наблюдаемый или предполагаемый маршрут в поле binding. IMPLEMENTED_UNVERIFIED, PARTIAL, SUSPECTED_MISMATCH и UNKNOWN сохраняют гипотезы отдельно. CONFIRMED_MISMATCH записывается после разбора контракта и прогона. Для VERIFIED CLI требует совпадающий прошедший контракт из отдельного Windows-прогона. Статус относится к проверенному сценарию.

## Трассы и изолированные контракты

~~~sh
"$PY" -m tools.api_compat trace 'user32!SetWindowPos' --include 'ntdll!LdrGetProcedureAddress' --plan
"$PY" -m tools.api_compat trace 'user32!SetWindowPos' --cohort v0.7.2 \
  --log work/private-wine.log --origin cad --include 'kernel32!GetProcAddress'
"$PY" -m tools.api_compat window-tree 6 --until 690
"$PY" -m tools.api_compat window-lifecycle 6 --hwnd 0x10058
~~~

План содержит настройки RelayInclude для тестового префикса. Импорт трассы фильтрует API и при необходимости поток, хранит PID, время, связь Call/Ret и адрес возврата. RVA вызывающего модуля вычисляется, если в этом PID наблюдалась загрузка модуля и его интервал установлен однозначно. Для известных сигнатур типизируются скалярные аргументы. Произвольные указатели не разыменовываются. Выходные данные и код ошибки сохраняются отдельной типизированной пробой. Происхождение fixture, windows и cad записывается явно. Частота вызовов в пробе не считается частотой в SOLIDWORKS.

~~~sh
x86_64-w64-mingw32-windres -I tools/api_compat/fixtures \
  tools/api_compat/fixtures/controls6.rc work/controls6.o
x86_64-w64-mingw32-gcc -std=c11 -O2 -Wall -Wextra -Werror \
  tools/api_compat/fixtures/contracts.c work/controls6.o -o work/api-contract.exe \
  -luser32 -lgdi32 -ldwmapi -luxtheme
"$PY" -m tools.api_compat probe --exe work/api-contract.exe --runtime "$SIGNED_WINE_APP" \
  --engine "$CANDIDATE_APP/Contents/Resources/engine" --seed "$QA_PREFIX" \
  --output work/api-evidence/candidate-contracts
~~~

Контрольный EXE компилируется отдельно и запускается на Windows напрямую либо через Wine в одноразовой APFS-копии лабораторного префикса. Без seed на проверенном Wine не завершилась инициализация WoW64. Используйте изолированный проверенный seed. Контур ограничивает объём трассы и не ставит перехваты в гостевой код. Логирование меняет накладные расходы и может выявлять собственные ограничения трассировки. Общий захват LastError, буферов, COM-вызовов, прямых syscalls и полных стеков нативного и JIT-кода не реализован.

Проверки Windows запускают тот же EXE с аргументами glu, windows или wgl. Каждую трассу загружают как --origin windows. Compare --runs сопоставляет типизированные сценарии, включая значения результата, наблюдаемый эффект и контекст активации. Числовые адреса и HWND между процессами не сравниваются. Для обзора смены статусов между наборами модулей используется compare v0.7.1 v0.7.2.

Временная шкала связывает сообщения Win32 с движением окна в WIN32U и Winemac по явно зафиксированному HWND. Поскольку уничтоженный HWND может использоваться повторно, указывайте конкретный прогон и отрезок времени. Карта хранит parent, owner, Z-order, стиль, DPI и координаты. В тесте наблюдаются создание родителя, дочернего и принадлежащего окна, смена положения, перерисовка и уничтожение. Полная шкала Cocoa-объектов и WindowServer, многодокументные окна, PropertyManager и матрица DPI для SOLIDWORKS требуют отдельных измерений.

## Результат первой приёмки

- Старый GLU определяется статически по экспортам, спецификации, телам функций и импортам. В v0.7.1 конструктор возвращал NULL, а gluNurbsCurve выполняла безусловный assert(0). Проверенный v0.7.2 связывает эти экспорты с Mesa NURBS. Отдельная проба сравнила конструктор на двух пакетах. Autonomous QA v0.7.2 прошла 23 проверки, включая геометрию, рендер, обратный вызов и передачу float. [Контракт gluNurbsCurve](https://learn.microsoft.com/en-us/windows/win32/opengl/glunurbscurve).
- BufferedPaintSetAlpha при корректном буфере и внутреннем прямоугольнике вернул E_NOTIMPL. Целевой альфа-байт остался 255 вместо 67. DwmRegisterThumbnail при включённом DwmIsCompositionEnabled и двух верхнеуровневых окнах того же процесса вернул E_NOTIMPL и не выдал дескриптор. CAD-последствия каждой заглушки требуют отдельного теста. [Контракт альфа-канала](https://learn.microsoft.com/en-us/windows/win32/api/uxtheme/nf-uxtheme-bufferedpaintsetalpha) · [Контракт миниатюр](https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/nf-dwmapi-dwmregisterthumbnail).
- WGL-резолвер вернул указатель на wglGetExtensionsStringARB при нулевом текущем HGLRC до и после вызова. Это повторилось с native overlay и со встроенным графическим путём поставляемого MetalSharp Wine, который включает WineMetalGL. Этот опыт не приписывает поведение чистому upstream Wine. [Контракт WGL](https://learn.microsoft.com/en-us/windows/win32/api/wingdi/nf-wingdi-wglgetprocaddress).
- COMCTL32 #345 и #380 отсутствуют у DLL по умолчанию и разрешаются под активированным контекстом common controls v6. Статическая модель хранит обе возможности. Реальный контекст каждого загружаемого модуля SOLIDWORKS требует подтверждения. GetPointerDevice остаётся отсутствующим экспортом у ожидаемой USER32 в одном delay-load из libcef.dll. Факт вызова в CAD не установлен. [Разбор ordinal #380](https://devblogs.microsoft.com/oldnewthing/20240816-00/?p=110136).

Оконный аудит служит для выбора следующего узкого теста. Подтверждённая API-разница передаётся в Autonomous QA вместе с точкой использования и проверяемым условием. В фазу внедрения CLI входят частные локальные отчёты и JSON-задачи. MCP, проверка версии Windows и подключение обязательного архитектурного шлюза к публикации остаются отдельными этапами.
