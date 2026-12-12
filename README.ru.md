# SOLIDWORKS 2025 на Apple Silicon

Windows-версия SOLIDWORKS 2025 на Mac с Apple Silicon на полной скорости, с RealView, Simulation и настоящей интеграцией с Finder. Сборка работает как ARM64 через FEX и Wine, а рисует через CADMetalGL — драйвер OpenGL поверх Metal, настроенный под CAD.

**[Скачать v0.6.4](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases/tag/v0.6.4)** · [Что нового (англ.)](docs/RELEASE-v0.6.4.md) · [English](README.md)

![MyCNC с RealView, тенями и ambient occlusion на Apple M4](docs/assets/v060-mycnc-realview.jpg)

## Новое в v0.6.4

- **Модели в режиме Shaded вращаются примерно вдвое быстрее.** Тест Shaded из SPECapc для SOLIDWORKS 2025 на модели Motor занимает 3,8–4,3 с вместо 8,5–8,9, на MyCNC 3,8–4,2 с вместо 9,0–9,7, в полном разрешении Retina. RealView быстрее примерно на 20%. Картинка не изменилась.
- **SOLIDWORKS Performance Test (Rx) 2025:** Graphics 30,5 → 24,6 с, RealView 27,6 → 22,2 с, Overall 132,2 → 125,0 с. Открытие и сохранение файлов быстрее не стали.

Что появилось между v0.6.0 и v0.6.3: [обновления и активность в лаунчере](docs/RELEASE-v0.6.1.md), [меньше расход памяти](docs/RELEASE-v0.6.2.md), [быстрый зум и без ложных предупреждений о памяти](docs/RELEASE-v0.6.3.md).

## Главное в v0.6.0

- **26,4 кадра/с с RealView** на сборке MyCNC (733 компонента). В v0.4.0 было 1,4 кадра/с, и RealView она не показывала вообще. Замер шёл с тенями, ambient occlusion и сглаженными кромками, в окне 1800×943 на Apple M4.
- **Simulation работает.** Исследование строит сетку, решается и показывает результаты.
- **Превью в Finder** для деталей, сборок, чертежей и шаблонов, в том числе для файлов SOLIDWORKS 2014 и старше. Двойной щелчок открывает любой файл SOLIDWORKS.
- **Ощущается как приложение Mac.** Меню в строке меню macOS, панели открытия и сохранения Finder, сочетания с ⌘ в любой раскладке. Фокус больше не перехватывается.
- **Лаунчер на девяти языках.** Он же переключает язык интерфейса самого SOLIDWORKS, а графика по умолчанию стоит на «Максимум».
- **Исправлено 20 ошибок** со времён v0.4.0. [Полный список](docs/RELEASE-v0.6.0.md#20-bugs-fixed-since-v040).

## Лаунчер

<img src="docs/assets/v060-launcher-ru.png" alt="Лаунчер SOLIDWORKS 2025" width="860">

- **Графика.** «Максимум» (по умолчанию) включает движок OpenGL 4 SOLIDWORKS, RealView в каждом документе, тени, ambient occlusion и сглаженные кромки. «Баланс» оставляет движок OpenGL 4, тени и сглаженные кромки, а RealView — таким, как он сохранён в документе. «Совместимость» использует стандартный движок SOLIDWORKS и его собственные настройки.
- **Язык SOLIDWORKS.** Любой язык интерфейса, установленный в префиксе, или язык macOS.
- **Язык лаунчера.** English, Русский, Українська, 简体中文, Deutsch, Français, Español, 日本語, Português (Brasil).
- **Finder.** Показывает, настроены ли превью и открытие файлов, и восстанавливает их одной кнопкой.

## Finder

<img src="docs/assets/v060-finder.png" alt="Миниатюры SOLIDWORKS в Finder" width="640">

Встроенные расширения Quick Look читают картинку, которую SOLIDWORKS сохраняет в каждом файле, поэтому Finder не запускает SOLIDWORKS. Они работают с деталями, сборками и чертежами, их шаблонами, библиотечными элементами, инструментами формовки, блоками и основными надписями. Читается и нынешний формат файлов, и составные файлы SOLIDWORKS 2014 и старше.

Двойной щелчок открывает файл в SOLIDWORKS, а если он уже запущен — в этом же окне.

## RealView и Simulation

| RealView | Simulation |
| --- | --- |
| ![Сталь в RealView с отражением на полу](docs/assets/v060-realview-steel.jpg) | ![Статический анализ, напряжения по Мизесу](docs/assets/v060-simulation.jpg) |

## Как начать

1. Скачайте DMG из [релизов](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases/latest) и перетащите **SOLIDWORKS 2025** в «Программы».
2. Установите нативный **Python 3.11 или новее для arm64**, например через `brew install python` или установщик universal2 с [python.org](https://www.python.org/downloads/macos/). Команда `python3 -c 'import platform, sys; print(platform.machine(), sys.version.split()[0])'` должна показать `arm64` и версию от 3.11.
3. Установите закреплённую [среду MetalSharp Wine v11.0](experiments/native-arm64-fex/runtime.lock.json) и лицензированный SOLIDWORKS 2025 SP5 в отдельный [префикс ARM64/FEX](experiments/native-arm64-fex/README.md#launch).
4. Откройте лаунчер. Если macOS блокирует скачанное приложение с ad-hoc подписью, убедитесь, что оно из официального релиза. После первой попытки откройте **Системные настройки → Конфиденциальность и безопасность → Всё равно открыть**. [Инструкция Apple](https://support.apple.com/ru-ru/102445)
5. Укажите среду и префикс, затем нажмите **Запустить SOLIDWORKS**. Если префикс лежит в «Документах», подтвердите доступ к папке. Разрешите ассоциацию файлов, если хотите открывать их из Finder.

Нужны Mac с Apple Silicon и macOS 14 или новее. v0.6.4 проверена на Apple M4 с 16 ГБ и macOS 27.2. В приложении лежат лаунчер, графический драйвер, модули Wine и расширения Finder. Файлов SOLIDWORKS, лицензии, среды Wine и компонентов Windows в нём нет.

Начиная с v0.6.1 меню **Лаунчер** проверяет обновления в официальных GitHub Releases. Перед установкой закройте SOLIDWORKS. Кнопка **Сообщить об ошибке** открывает черновик на GitHub, который можно проверить и отправить. **Активность SOLIDWORKS** показывает общее время и календарь по дням. Данные хранятся на этом Mac. Выбранный установленный язык интерфейса применяется при следующем запуске SOLIDWORKS. В автоматическом режиме используется первый подходящий язык из списка языков macOS.

## Excel и обмен данными

| Работает | Нужен Excel для Windows |
| --- | --- |
| Экспорт спецификации в CSV, который открывается в Excel для Mac или Numbers | «Сохранить как Excel» для спецификации: сообщает об успехе, но ничего не записывает |
| Файлы `.xlsx` и `.csv`, открытые из SOLIDWORKS, уходят в приложения Mac | Спецификации на основе Excel и таблицы параметров: они управляют Excel через OLE |
| Экспорт STEP AP214 и STL | |

## Известные ограничения

- **Полноэкранное сглаживание выключено.** SOLIDWORKS просит для каждого вида 8× мультисэмплинг, а GPU Apple поддерживают до 4×, и вид остался бы чёрным. Пресеты включают сглаживание кромок.
- Управления Excel для Windows нет, см. выше.
- Приложение пока не нотаризовано.

## Сборка из исходников

- [Лаунчер и сборка приложения](experiments/native-arm64-fex/launcher/README.md)
- [Движок ARM64/FEX, CADMetalGL и его патчи](experiments/native-arm64-fex/README.md)
- [Расширения Quick Look](tools/solidworks-quicklook)
- [Патчи Wine CADNativeUI](experiments/native-arm64-fex/ui-lab/CADNativeUI): строка меню, панели Finder, обновление окон, фокус, Simulation и текст в чертежах
- [Прежний лаунчер V3/Rosetta](docs/DEVELOPMENT.md) и релизы до [v0.3.0](docs/RELEASE-v0.3.0.md)

## Лицензия

Проект независим от Dassault Systèmes. SOLIDWORKS — товарный знак Dassault Systèmes. SOLIDWORKS, лицензию и среду Wine получайте у их поставщиков.

Лаунчер и инструменты распространяются по [лицензии MIT](LICENSE). Патчи Wine сохраняют [лицензию Wine (LGPL 2.1)](licenses/Wine-LGPL-2.1.txt), а патчи CADMetalGL — [лицензию WineMetalGL (LGPL 3.0)](licenses/WineMetalGL-LGPL-3.0.txt).
