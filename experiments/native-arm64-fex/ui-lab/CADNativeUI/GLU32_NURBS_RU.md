# glu32 с NURBS (Equation Driven Curve)

## Проблема

Инструмент «Кривая, управляемая уравнением» (Equation Driven Curve, EDC) в эскизе останавливал
SOLIDWORKS сообщением

    Assertion failed! Program: C:\Program Files\SOLIDWORKS\SLDWORKS.exe
    File: dlls/glu32/glu.c  Line: 155  Expression: "0"

В glu32 из MetalSharp Wine 11.0 (4baf68bd767) нет NURBS: `gluNewNurbsRenderer` пишет
`err:glu:wine_gluNewNurbsRenderer Nurbs renderer is not supported` и возвращает NULL, а остальные
14 функций NURBS — это `assert(0)`. Строка 155 — `gluNurbsProperty`.

SOLIDWORKS рисует через GLU выделенную и подсвеченную кривую EDC, а также кривую EDC как
вспомогательную геометрию. Стек (диагностический патч ниже):
`GLU32 ← sldrgl4u.dll+0x12d1bc ← sldgfxu.dll ← sldgraphicsuiu.dll ← sldprtu/slduiu`.
Последовательность вызовов:

| Вызов | Параметры |
|---|---|
| `gluNewNurbsRenderer` | новый объект на каждую отрисовку |
| `gluNurbsProperty` | `GLU_SAMPLING_TOLERANCE` = 5 |
| `gluNurbsCurve` (только при включённом штриховании) | 81 узел, stride 1, порядок 4, `GL_MAP1_TEXTURE_COORD_1`: координата одномерной текстуры штриха |
| `gluNurbsCurve` | 83 узла, stride 3, порядок 5, `GL_MAP1_VERTEX_3` |

Невыделенную сплошную кривую SOLIDWORKS рисует своей тесселяцией без GLU. Поэтому сбой возникал,
как только кривая EDC выделялась или подсвечивалась (в лаборатории его вызывает `Select4` на
кривой). При открытии и вращении MyCNC glu32 NURBS не вызывается.

## Исправление

`build_glu32.py` собирает glu32 из того же исходника Wine, добавив NURBS-рендерер Mesa GLU 9.0.3
(SGI libnurbs, тот же код, что в libGLU в Linux и в Homebrew). Простое удаление `assert(0)` или
пустые заглушки не годятся: SOLIDWORKS должен получить нарисованную кривую.

    ui-lab/CADNativeUI/build_glu32.py LAB OUT.dll --mesa-glu glu-9.0.3.tar.xz
    ui-lab/CADNativeUI/build_glu32.py LAB OUT.dll --stock          # Wine без изменений, для сравнения

`LAB` — это `experiments/native-arm64-fex` с `.local` (исходник Wine и настроенное дерево ARM64X
из `.local/tools/wmi-build`, компиляторы из `.local/tools/wmi-toolchain`). Архив Mesa GLU в
репозитории не хранится. Его SHA-256 должен совпасть с опубликованным
(`bd43fe12…a330f`, тот же хэш закреплён в формуле Homebrew `mesa-glu`), иначе сборка
останавливается. Две сборки одного входа различаются только меткой времени PE.

Что меняет `glu32-nurbs.patch` (описание есть и в начале файла):

- `Makefile.in`, `glu32.spec`, `glu.c` подключают 73 файла libnurbs и экспортируют те же 15 имён
  NURBS. Это набор MS GLU 1.2, без `gluNurbsCallbackData`; таблица экспорта совпадает со стоковой.
- `include/GL/gl.h`, `include/gluos.h`, `nurbs_crt.cpp`: `wine/wgl.h` с C-связыванием для C++ и
  `operator new/delete` поверх CRT (у PE-модулей Wine нет C++ runtime). Флаги `-fno-rtti
  -fno-exceptions`, импорт только `opengl32`, `ucrtbase` и `kernel32`.
- `glcurveval`: кривая с порядком выше `GL_MAX_EVAL_ORDER` вычисляется напрямую (`glVertex*`,
  `glTexCoord*`, …), иначе `glMap1f` вернул бы `GL_INVALID_VALUE`. Порог берётся у контекста (у
  CADMetalGL 8).
- `incurveeval`: в режиме тесселятора `GLU_NURBS_VERTEX` для `GL_MAP1_VERTEX_4` получает аффинные
  координаты, как требует GLU 1.3. У Mesa здесь были однородные.

Загрузчик Wine подменяет DLL с меткой «Wine builtin DLL» (смещение 0x40) встроенной glu32 из
runtime при любом порядке загрузки, кроме `n`. Поэтому `build_glu32.py` снимает метку, и DLL
грузится как native с `glu32=n,b`.

`glu32-nurbs-trace.patch` (`--extra-patch`) нужен только для диагностики: он пишет вызовы и
вызывающие модули в `err:glu`.

## Включение (флаг, по умолчанию выключено)

`launch.py` подкладывает glu32 только тогда, когда в конфиге есть ключ `"glu32.dll"` с путём к
собранной DLL. На время сеанса она копируется в `system32` префикса, оригинал сохраняется как
`.swv3-fex-original-glu32.dll` и возвращается после выхода, в `WINEDLLOVERRIDES` добавляется
`glu32=n,b`. Без ключа используется glu32 из runtime.

С версии 0.7.2 приложение несёт эту DLL в `Contents/Resources/engine/compat/glu32.dll` (сборка с
`--strip`, 1,5 МБ, её SHA-256 в `compat/checksums.json`), и `Engine.swift` пишет ключ в конфиг
сеанса. Выключить: `"glu32_nurbs": false` в `~/Library/Application Support/SOLIDWORKS ARM64/config.json`,
тогда остаётся glu32 из runtime.

## Проверка

`tests/glu_nurbs_test.c` (x86-64, как SOLIDWORKS) рисует через CADMetalGL в Wine каждую кривую
дважды: через GLU и эталонной ломаной из 8192 точек, посчитанной на CPU по де Буру. Затем
сравнивает пиксели. Запуск в лабораторном префиксе: `tests/run_glu_nurbs.py RESULTS --glu32 DLL`
(без `--glu32` используется glu32 из runtime). Живой префикс скрипт не принимает.

23 проверки: свойства с float-аргументами по ABI x64; кубические кривые с допуском 5 (как у SW),
1 и 0,5; порядки 2, 8 и 12 (выше предела evaluator); рациональная окружность; перспектива; дисплейный
список; штрих текстурой `GL_MAP1_TEXTURE_COORD_1` (и в настройке SW: RGBA-текстура, смешивание,
матрица текстуры); тесселятор с обратными вызовами x86-64 (отклонение вершин от кривой 0,00005 px);
коды ошибок `GLU_NURBS_ERROR*`; поверхность (заливка, вырез обрезкой, нормали с освещением,
каркас); отсутствие ошибок GL; скорость.

## Результаты (MacBook Pro M4, 16 ГБ, 2026-12-14)

| Проверка | Стоковая glu32 | glu32 с NURBS |
|---|---|---|
| `glu_nurbs_test` | assert, код выхода 3 | 23/23 PASS |
| Скорость, кубическая кривая | — | 69–75 мкс на кривую (ломаная из 64 точек 8 мкс) |
| SW: инструмент EDC (ввод `0.02*sin(x*60)`, 0…0,15, OK) | — | кривая создана и выделена |
| SW: выделение EDC | сбой: окно «Assertion failed», glu.c:155 | гладкая кривая с подсветкой |
| SW: EDC явная, параметрическая, сплайн по точкам, выделение, вспомогательная геометрия, правка уравнения (`SetEquationParameters2`), бобышка по профилю с EDC | — | всё выполнено, ошибок glu в журнале нет, SW работает |
| MyCNC, RealView, вращение средней кнопкой (600 движений) | 33,1–33,5 FPS, медиана кадра 30,3–30,9 мс (6 прогонов) | 32,6–32,8 FPS, 30,9–31,0 мс (4 прогона); с диагностической сборкой 33,1–33,3 |
| Открытие MyCNC | 31,0 с | 31,1–32,2 с |

Ещё два прогона с glu32 дали 25–27 FPS. В них по `--gl-stats` выросло время GL на кадр, а
одновременно работали `mediaanalysisd` (104 % CPU), `intelligenceflow` и Music. Повтор на
спокойной системе дал 32,7 FPS. Диагностическая сборка показала, что при открытии и вращении MyCNC
вызовов NURBS нет.

## Ограничения

- Поверхности с порядком выше `GL_MAX_EVAL_ORDER` (8) по-прежнему идут в `glMap2f` и получают
  `GL_INVALID_VALUE`. SOLIDWORKS поверхности GLU не вызывает. Если понадобится, можно поднять
  `kMaxOrder` в CADMetalGL (`src/core/compat/evaluators.h`).
- Обрезка поверхностей (SGI) ставит граничные вершины только в точки PWL-контура. Грубый контур
  даёт прямые рёбра, так же как в libGLU.
- Вспомогательная геометрия в SW видна сплошной линией: так выглядят и обычные осевые линии, которые
  не идут через GLU. CADMetalGL хранит `GL_LINE_STIPPLE`, но не применяет его. Штрих через
  NURBS-текстуру в тесте работает, но в SW тоже сплошной. Это отдельная задача по CADMetalGL.

## Лицензии

Код Wine в glu32 распространяется по LGPL-2.1 (`licenses/Wine-LGPL-2.1.txt`). libnurbs — SGI Free
Software License B: Mesa GLU указывает `SGI-B-1.1 AND SGI-B-2.0 AND MIT`, файлы несут заголовок
версии 1.1 или 2.0, текст 2.0 лежит в `licenses/SGI-B-2.0.txt`. Это разрешительная лицензия в духе
MIT: при передаче нужно сохранить уведомление об авторских правах и разрешение. С версии 0.7.2 DLL входит в
приложение, оба текста лежат в его `Contents/Resources/licenses`, `NOTICE.txt` называет источник.
SGI в 2008 году перевела весь код OpenGL Sample Implementation, включая libnurbs, на Free Software
License B 2.0, поэтому заголовки версии 1.1 покрыты текстом 2.0.
