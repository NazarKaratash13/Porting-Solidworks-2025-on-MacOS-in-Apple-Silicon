# Compatibility Laboratory

Для проверки установки и журналов используйте [Wine Doctor](WINE_DOCTOR_RU.md).
Правила для снимков Mac требуют Retina 2× и 192 DPI в Wine. [Результаты измерений](CAD_PERFORMANCE_RU.md).

Приоритет порта — совместимость инженерных сценариев и целостность документов.
Проверенные исправления получают воспроизводимый сценарий и доказательства
результата. Производительность измеряется на сценариях с одинаковым
инженерным результатом. Эксперименты AOT ведутся отдельно.

Лаборатория принимает наблюдения по идентификаторам приложения и сценария,
версии, происхождению среды и контрольным суммам. Сопоставление UI и
формирование отчёта работают с этим форматом. Действия конкретного приложения
и выбор ожидаемых элементов находятся в адаптере. Первый адаптер работает с
SOLIDWORKS. Для другого приложения нужен собственный сценарий, профиль
ожидаемых элементов и сбор снимков в тот же формат.

| Компонент | Текущая реализация |
| --- | --- |
| UI Inspector | Два повторных наблюдения Win32 и итогового кадра для выбранных контролов |
| Автономный QA и проверка геометрии | [Autonomous QA](AUTONOMOUS_QA_RU.md), контроль геометрии, перестроения и сохранения |
| Статический анализ и трассировка | [Windows API Compatibility Analyzer](WINDOWS_API_COMPAT_RU.md), локальный PE-индекс, трассы, контракты |
| Эталон Windows | QA умеет запускать сценарий зубчатого колеса на отдельном Windows-стенде. Формат UI принимает снимки из Windows, когда подготовлен адаптер захвата |
| Сводка | HTML и JSON из сохранённых отчётов. Версии, происхождение и искусственные дефекты отмечаются отдельно |
| Обход состояний | [Autonomous Compatibility Explorer](AUTONOMOUS_EXPLORER_RU.md), каталог COM, наблюдения интерфейса, целевая трасса и записи воспроизведения |

Дальнейшие слои UI включают UI Automation/MSAA, корреляцию WM_PAINT и
оконных событий, наблюдения GDI, DWM, Cocoa и Metal. Для owner-drawn контролов
понадобятся профили, которые связывают координаты элемента с экранным кадром,
когда собственный HWND отсутствует. Расширение активного обхода команд, поиск первого
расхождения трасс между ОС и классификация контрактов по причинам
`WRONG_RETURN`, `WRONG_STATE`, `WRONG_CALLBACK`, `WRONG_ABI` и `WRONG_ORDER`
относятся к следующим этапам.

## PropertyManager

Сценарий открывает Boss-Extrude в отдельном клоне QA. COM подтверждает активную
команду и проверяет результат операции по дереву и объёму. Win32-проба
находит OK и Cancel по ID 4900 и 4903 в листе Boss-Extrude. Она сохраняет
HWND, стили, предыдущее окно в Z-order, координаты, клиппинг по предкам и
результат проверки попадания в центр. Снимок делает macOS из окна конкретного
дочернего процесса. Win32-проба выполняется до и после каждого снимка.

Для сравнения нужны два отдельных прогона и проходящий эталон.
Два согласованных снимка позволяют подтвердить совпадение или исчезновение
характерного изображения контрола. Наблюдения различают отсутствие контрола,
логически скрытый контрол, пустую геометрию, изменение доступности или
исчезновение отрисовки. Незначительные сдвиги при масштабировании допускаются.
Перекрытие, несовпадение кадров, клиппинг проверяемой области или слабое
изображение эталона дают `INCONCLUSIVE`. Сравнение двух на Mac показывает
локальную совместимость с выбранным эталоном. Windows-происхождение указывается
только для снимков с фактического Windows-стенда.

### Запуск

`LAB` — корень FEX-лаборатории. `LLVM_BIN` — каталог LLVM-MinGW
с `x86_64-w64-mingw32-gcc`. На Mac захват окна требует разрешения Screen
Recording. Выходные каталоги каждого запуска должны отсутствовать.

```sh
UI=experiments/native-arm64-fex/ui-lab/CADNativeUI
WINE_APP="$LAB/.local/signed/MetalSharp-Wine.app"
mkdir -p work/scl
swiftc -O "$UI/ReplayHost.swift" -o work/scl/ReplayHost
python3 -m pip install -r tools/compat_lab/requirements.txt

python3 "$UI/run_pm_api_trace.py" --lab "$LAB" --runtime "$WINE_APP" \
  --pe-compiler "$LLVM_BIN/x86_64-w64-mingw32-gcc" --host-capture work/scl/ReplayHost \
  --out work/scl/reference
python3 "$UI/run_pm_api_trace.py" --lab "$LAB" --runtime "$WINE_APP" \
  --pe-compiler "$LLVM_BIN/x86_64-w64-mingw32-gcc" --host-capture work/scl/ReplayHost \
  --action cancel --out work/scl/candidate

python3 -m tools.compat_lab inspect-ui --reference work/scl/reference/capture.json \
  --candidate work/scl/candidate/capture.json --out work/scl/ui-result
python3 -m tools.compat_lab selftest-ui --reference work/scl/reference/capture.json \
  --candidate work/scl/candidate/capture.json --target accept --out work/scl/ui-control
python3 -m tools.solidworks_qa run --profile integration --only propertymanager-ui \
  --ui-reference work/scl/reference/capture.json --ui-candidate work/scl/candidate/capture.json \
  --out work/scl/ui-qa
python3 -m tools.compat_lab report --qa "$QA_REPORT" --api "$API_REPORT" \
  --ui work/scl/ui-result/report.json --out work/scl/dashboard
```

`inspect-ui` возвращает 0 при прохождении, 1 при повторённом дефекте и 2 при
недостатке доказательств или неверных данных. Красная рамка на снимке
отмечает контрол с исчезнувшей отрисовкой. Сами снимки, CAD-документы, SQLite
и отчёты хранятся в приватном рабочем каталоге. HTML содержит версии,
результаты и SHA-256 исходных отчётов. Полное покрытие вычисляется только для
явно описанной матрицы тестов.

Контроль детектора удаляет пиксели ожидаемого значка из двух лабораторных
снимков при сохранении логических наблюдений Win32. Вход признаётся
искусственным, а панель помечает такой результат как контрольную мутацию.
`python3 -m unittest -v tools.test_compat_lab` проверяет положительный
и отрицательный образцы, одиночный пропавший кадр, перекрытие, клиппинг,
нулевой размер, логическую видимость и подмену файла.
