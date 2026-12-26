# SOLIDWORKS 2025 на Apple Silicon

[![Последний релиз](https://img.shields.io/github/v/release/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon?label=релиз)](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest)
![macOS 14 или новее](https://img.shields.io/badge/macOS-14%2B-blue)
![Apple Silicon](https://img.shields.io/badge/Apple%20Silicon-arm64-blue)
[![Лицензия MIT](https://img.shields.io/github/license/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon?label=лицензия)](LICENSE)

Windows-версия SOLIDWORKS 2025 на Mac с Apple Silicon без виртуальной машины Windows. Работают RealView и Simulation, а файлы SOLIDWORKS открываются, просматриваются и вращаются в 3D прямо в Finder.

**[Скачать для Mac](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg)** · [Все релизы](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases) · [Что нового в v0.11.0](docs/RELEASE-v0.11.0.md#по-русски) · [English](README.md)

![Сборка из 733 компонентов с RealView, тенями и ambient occlusion на Apple M4](docs/assets/v060-mycnc-realview.jpg)

Это неофициальный проект, независимый от Dassault Systèmes. Файлов SOLIDWORKS в нём нет: нужны свой комплект SOLIDWORKS 2025 SP5 и своя лицензия.

## Что понадобится

- Mac с Apple Silicon и macOS 14 или новее. Разработка и проверка идут на M4 с 16 ГБ памяти.
- Полный установочный комплект **SOLIDWORKS 2025 SP5** и действующая лицензия.
- Около 27 ГБ свободного места для SOLIDWORKS.

## Установка

1. Скачайте [DMG](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg), откройте его и перетащите приложение в «Программы».
2. Приложение не нотаризовано Apple, поэтому первый запуск macOS заблокирует. Один раз выполните [инструкцию Apple](https://support.apple.com/ru-ru/102445) («Всё равно открыть»).
3. Получите комплект в [разделе загрузок SOLIDWORKS](https://www.solidworks.com/support/downloads). В Installation Manager на Windows выберите **Download and share all files** ([официальное руководство](https://help.solidworks.com/2025/english/SolidWorks/install_guide/t_download_software_.htm?id=36.0.0.2)), затем скопируйте всю папку на Mac или подключите ISO.
4. В лаунчере откройте меню рядом с названием программы и выберите **Установить программу…**. Установщик проверит комплект, скачает Wine, подготовит WebView2 и откроет Installation Manager.
5. Завершите установку и активируйте программу своей лицензией.

Если у вас уже есть совместимый префикс Wine с SOLIDWORKS, выберите **Подключить готовую установку…**.

> [!IMPORTANT]
> Полная установка из комплекта на чистом Mac пока не подтверждена. Installation Manager открывается и загружается, но у одного пользователя прямая установка MSI остановилась на регистрации Document Manager. Следите за [задачей № 5](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/issues/5) или дополните её.

## Собрать самому

Одна команда в Терминале скачивает исходники, проверяет ваш Mac, прогоняет тесты, собирает и проверяет приложение:

```sh
git clone --depth 1 https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon.git solidworks-mac && ./solidworks-mac/build.sh
```

Нужны Mac с Apple Silicon, macOS 14 или новее, Command Line Tools от Apple со Swift 6 и 5 ГБ свободного места. Если нет Python, Rust или MinGW, скрипт предложит поставить их через [Homebrew](https://brew.sh). С `--install` готовое приложение попадёт в «Программы», остальные параметры показывает `--help`.

Лаунчер, его помощники и расширения Finder компилируются на вашем Mac. Графический драйвер и пересобранные модули Wine берутся из опубликованного релиза и сверяются по SHA-256. [Их исходники и порядок сборки](experiments/native-arm64-fex/launcher/README.md#build) тоже здесь.

Если сборка не удалась, скрипт покажет ошибку и предложит отправить журнал автору, убрав имена, адреса и серийные номера. Без вашего согласия ничего не отправляется.

## Что работает

### SOLIDWORKS

- **Графика.** RealView, тени и ambient occlusion через CADMetalGL, драйвер OpenGL поверх Metal. Сборка из 733 компонентов со всеми тремя эффектами вращалась при 26,4 кадра/с в окне 1800×943 на M4 (замер на v0.6.0). Края сглажены, а после остановки вида картинка становится ещё чётче.
- **Simulation.** Исследования строят сетку, решаются и показывают результаты.
- **Toolbox** со стандартными деталями в «Библиотеке проектирования».
- **Таблицы параметров** в Excel для Mac, в обе стороны. Новое значение попадает в модель примерно через секунду после ввода, книгу сохранять не нужно; новые строки, новые столбцы и очищенные ячейки — после сохранения книги.
- **Печать.** ⌘P печатает чертёж через системный диалог macOS с верным масштабом.
- **Поведение как у приложения Mac.** Строка меню macOS, панели открытия и сохранения Finder, сочетания с ⌘ в любой раскладке, отдельное окно macOS для каждого документа. Файлы могут лежать где угодно на Mac, в том числе на внешних дисках.

| RealView | Simulation |
| --- | --- |
| ![Сталь в RealView с отражением на полу](docs/assets/v060-realview-steel.jpg) | ![Статический анализ, напряжения по Мизесу](docs/assets/v060-simulation.jpg) |

### Лаунчер

<img src="docs/assets/v090-launcher-ru.png" alt="Лаунчер со сборкой в 3D" width="860">

- **Файлы.** Недавние документы с поиском и фильтрами. Детали и сборки вращаются в 3D, а чертежи листаются по всем листам без запуска SOLIDWORKS.
- **Проекты.** Версии папки с моделями с комментариями: можно вернуть любую или сохранить её в ZIP. История — репозиторий git на вашем Mac, наружу ничего не уходит, сам git ставить не нужно.
- **Загрузка.** После кнопки запуска видно, на каком этапе SOLIDWORKS.
- **Восстановление.** После вылета лаунчер предлагает документы, которые SOLIDWORKS успел сохранить сам. Восстановленный документ всегда новый файл рядом с оригиналом.
- **Чертежи в PDF.** **Сохранить в PDF…** записывает все листы в векторной графике, тоже без SOLIDWORKS.
- **Программы.** Несколько версий SOLIDWORKS рядом, установщик в пять шагов с пробным режимом и запуск других программ Windows через **Другая программа…**.
- **Настройки.** Режим графики, сглаживание, единицы новых документов и язык SOLIDWORKS. Файлы порта можно перенести в другую папку или на другой диск: копия сверяется с оригиналом, а старая папка остаётся, пока вы её не удалите.
- **Обновления** подписаны, сохраняют настройки, и их можно откатить ([как они устроены](docs/UPDATES_RU.md)).
- **Отчёты об ошибках.** Вылеты и зависания SOLIDWORKS записываются без имён, путей и серийных номеров. Перед отправкой автору лаунчер спрашивает; в настройках можно выбрать «Всегда» или «Никогда».
- 14 языков, светлая и тёмная темы.

<img src="docs/assets/v090-drawing-ru.png" alt="Лист чертежа в большом просмотре" width="860">

### Finder

<img src="docs/assets/v060-finder.png" alt="Миниатюры SOLIDWORKS в Finder" width="640">

- Миниатюры и быстрый просмотр деталей, сборок, чертежей и шаблонов. Нажмите пробел и вращайте модель мышью.
- По правой кнопке на чертеже доступно **Сохранить чертёж в PDF**.
- Двойной щелчок открывает файл в SOLIDWORKS, а если он уже запущен, то в том же сеансе.

Просмотр использует данные отображения, которые SOLIDWORKS сохраняет в файле. Если их нет, показывается сохранённая картинка.

## Известные ограничения

- **PDF без SOLIDWORKS** показывает чертёж таким, каким его сохранили в последний раз. Закрашенные виды рисуются линиями, чертежи из SOLIDWORKS 2014 и старше не преобразуются. Мелкий текст в некоторых штампах может накладываться. Если часть чертежа не нарисована, лаунчер предупреждает. [Подробнее](experiments/native-arm64-fex/sw-drawing/README.md#limits).
- **Большим сборкам в лаунчере нужна память:** 1860 компонентов заняли при показе до 1,7 ГБ.
- **Лишняя тень.** На пустом фоне у детали может появиться тёмная полоса с прямым краем.
- **«Сглаживание» в настройках** добавляет режим 4× при движении модели и замедляет большие сборки. Края гладкие и без него.
- **Управления Excel для Windows нет**, поэтому спецификации на основе Excel не работают, а «Сохранить как Excel» для спецификации сообщает об успехе, но ничего не записывает. Экспортируйте спецификацию в CSV.
- **Осевые линии** на видах чертежа могут рисоваться сплошными.
- **Сборка, сохранённая в старой версии SOLIDWORKS,** при открытии может заморозить окно на минуты. Сохраните верхнюю сборку один раз в SOLIDWORKS 2025: на нашей сборке из 2010 компонентов это убрало паузу около 100 секунд. Файл, сохранённый в 2025, в старых версиях уже не откроется, поэтому оставьте копию.
- **SOLIDWORKS всё ещё может вылететь или зависнуть.** Автоматический обход команд нашёл редкие случаи, их причины выясняются. Чаще сохраняйтесь и держите копии важных файлов.
- **Экспериментально:** версии SOLIDWORKS кроме 2025, ANSYS (Workbench открывается, но проекты в нём не запускали) и другие программы Windows.

## Если что-то не работает

- Откройте **Журнал** в лаунчере: там видны шаги последнего запуска.
- Выберите **Сообщить об ошибке**. Отчёт можно отправить автору сразу или приложить созданный ZIP к [новой задаче](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/issues). Задачи видны всем, поэтому не добавляйте данные лицензии и закрытые модели.
- Вернуть версию до обновления можно в разделе **Настройки › Обновления**.

## Как это устроено

```
SOLIDWORKS 2025 (x86-64, Windows)
  └─ FEX             выполняет код x86-64 на ARM64
  └─ Wine (ARM64EC)  Windows API; патчи CADNativeUI для меню, окон и панелей Finder
  └─ CADMetalGL      OpenGL 4 поверх Metal
Приложение macOS: лаунчер на SwiftUI с ядром на Rust, расширения Quick Look
```

Приложение работает с [MetalSharp Wine](https://github.com/MetalSharp/MetalSharp-Wine) v11.0, который скачивает установщик, и приносит свои пересобранные модули Wine и графический драйвер.

| Папка | Что внутри |
| --- | --- |
| [`experiments/native-arm64-fex`](experiments/native-arm64-fex/README.md) | Движок: скрипт запуска, патчи CADMetalGL и Wine |
| [`…/launcher2`](experiments/native-arm64-fex/launcher2/README.md) | Лаунчер (SwiftUI и Rust) |
| [`…/launcher`](experiments/native-arm64-fex/launcher/README.md) | Сборка, подпись и упаковка приложения |
| [`…/sw-drawing`](experiments/native-arm64-fex/sw-drawing/README.md) | Чертежи в PDF |
| [`…/sw-setup`](experiments/native-arm64-fex/sw-setup) | Помощник установки |
| [`tools/solidworks-quicklook`](tools/solidworks-quicklook) | Предпросмотр и миниатюры Finder |
| [`tools/display-sweep`](tools/display-sweep/README_RU.md) | Автоматический тестировщик команд и окон SOLIDWORKS |
| [`recompiler`](recompiler), [`cad-native-compiler`](experiments/cad-native-compiler) | Исследования AOT-компиляции, в приложение не входят |

## Разработка

- [Сборка приложения](#собрать-самому) скриптом `./build.sh`; [её части подробно](experiments/native-arm64-fex/launcher/README.md#build)
- [Разработка и архитектура](docs/DEVELOPMENT.md), [участие в проекте](CONTRIBUTING.md)
- [Замеры](docs/BENCHMARKS_RU.md)
- [Публикация релиза](docs/UPDATES_RU.md)

Переносимые проверки: `python3 tools/dev.py check`.

## Лицензия

Лаунчер и инструменты распространяются по [лицензии MIT](LICENSE). Патчи Wine сохраняют [лицензию Wine (LGPL 2.1)](licenses/Wine-LGPL-2.1.txt), а патчи CADMetalGL сохраняют [лицензию WineMetalGL (LGPL 3.0)](licenses/WineMetalGL-LGPL-3.0.txt). Сглаживание рёбер сделано по [SMAA (MIT)](experiments/native-arm64-fex/licenses/SMAA-MIT.txt).

SOLIDWORKS — товарный знак Dassault Systèmes. SOLIDWORKS и лицензию получайте у Dassault Systèmes или её партнёров.
