# Port Launcher 0.8

Новый лаунчер порта Windows-CAD на Apple Silicon (Wine + FEX). Сейчас поддерживает SOLIDWORKS, ANSYS Student в бете. Он заменяет лаунчер 0.7.x и сохраняет его данные: программы, настройки, недавние файлы, активность.

*A new launcher for the Windows CAD port on Apple Silicon. Rust core + SwiftUI app, 14 languages, multi-product catalog, signed updates for the launcher and for port components. English summary at the end.*

## Что внутри

```
port-launcher/
├── catalog/products.json   продукты порта (SOLIDWORKS, ANSYS…): типы файлов, фильтры, настройки, требования к комплекту
├── locales/*.json          14 языков, один плоский JSON на язык
├── core/                   Rust: port-core (вся логика, C ABI) + port-cli (проверки, утилиты)
├── app/                    SwiftUI-приложение (SwiftPM, Swift 6, macOS 14+)
│   └── Sources/
│       ├── CPortCore/      заголовок C ABI ядра
│       ├── PortKit/        мост к ядру: CoreAPI, модели, Localizer
│       └── PortLauncher/
│           ├── App/            окно, верхняя панель, маршрутизация, команды, снимки экранов
│           ├── DesignSystem/   токены (сетка, радиусы, типографика, палитра), кнопки, контролы, раскладки
│           ├── Features/       Files · Projects · Programs · Integrations · Settings · Install · Support · Modals · Updates · Launch
│           └── Services/       движок (PortEngine), системные сервисы, миниатюры, форматирование
├── scripts/build.sh        сборка .app одной командой
└── docs/                   архитектура, локализация, миграция, интеграция, обновления, продуктовые решения
```

## Сборка и запуск

Нужны Xcode Command Line Tools (Swift 6) и Rust (`cargo`).

```bash
scripts/build.sh
```

```bash
open "build/Port Launcher Preview.app"
```

- `scripts/build.sh` — preview-сборка: отдельный bundle id `org.port.launcher.preview`, своя папка данных. Данные 0.7.x только читаются, запуски имитируются.
- `scripts/build.sh --debug` — быстрая отладочная сборка.
- `scripts/build.sh --production` — релизная сборка с bundle id `org.swv3.arm64-fex`, чтобы 0.7.x обновился на неё. Нужен `release.json` с репозиторием и ключами обновлений, см. [docs/MIGRATION.md](docs/MIGRATION.md).

Проверки:

```bash
cargo test --manifest-path core/Cargo.toml
```

```bash
swift test --package-path app
```

```bash
core/target/release/port-cli l10n-check --swift app/Sources
```

Снимки всех экранов на нескольких языках, без окна:

```bash
PORT_SNAPSHOT_LANGS=ru,en,de "build/Port Launcher Preview.app/Contents/MacOS/PortLauncher" --snapshot /tmp/snaps
```

## Что умеет

- **Файлы** — недавние документы с поиском, фильтрами по типу, сортировкой, списком или плиткой, миниатюрами Quick Look и большим просмотром на Пробел. Открытие в любой установленной версии, «Запуск без файла», перетаскивание в окно, поиск перемещённых файлов.
- **Проекты** — папка с моделями и история её версий: комментарии, заметки, выпуски, автосохранения, возврат всей папки или отдельных файлов, копия и ZIP любой версии. История лежит на этом Mac, наружу ничего не отправляется ([как устроено](docs/PROJECTS.md)).
- **Чертежи в PDF** — «Сохранить в PDF…» в меню файла и «Сохранить чертёж в PDF» по правой кнопке в Finder: все листы одним векторным PDF без запуска SOLIDWORKS (что не переносится, см. [sw-drawing](../sw-drawing/README.md#limits)). После установки пункт в Finder может появиться не сразу: запустите лаунчер один раз, а если пункта всё ещё нет, откройте в строке меню Finder > Службы.
- **Программы** — установленные версии со статусом запуска, версия по умолчанию, установщик с проверкой комплекта и диска, бета-продукты.
- **Интеграции** — Excel (таблицы параметров рядом с моделями), печать через macOS, открытие ссылок и файлов в программах Mac.
- **Настройки** — язык и оформление лаунчера, настройки программы из каталога (язык SW, единицы, графика, сглаживание), обновления с каналами и откатом, Finder и Quick Look с восстановлением связи, «Файлы порта» с размерами.
- **Поддержка** — журнал запуска по шагам с подсказками, тепловая карта активности, отчёт об ошибке с вычищенными личными данными (копировать, архив или GitHub).
- Всё из 0.7.5 перенесено: проверка обновлений, «Вернуть версию…», «Что нового», активность, отчёт об ошибке, единицы, автообновление, Finder, файлы порта, чипы версии.

## Документация

| | |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | слои, поток данных, как добавить экран, продукт или настройку |
| [PROJECTS](docs/PROJECTS.md) | проекты: где лежит история, как хранятся документы, как проходит возврат |
| [LOCALIZATION](docs/LOCALIZATION.md) | формат каталогов, плюралы, как добавить язык |
| [MIGRATION](docs/MIGRATION.md) | как ~36 пользователей 0.7.x обновятся на 0.8 и что для этого нужно |
| [INTEGRATION](docs/INTEGRATION.md) | как подключить реальный порт (launch.py, programs.py, прослойку) |
| [UPDATES](docs/UPDATES.md) | формат update.json 1/2, компоненты порта, ключи, публикация |
| [PRODUCT](docs/PRODUCT.md) | продуктовые решения и что дальше |

---

### English summary

Port Launcher 0.8 is the launcher of the Windows CAD port for Apple Silicon. A Rust core (`core/port-core`, one C ABI call `port_core_call(method, json)`) holds settings, recents, the product catalog, i18n, update verification and 0.7.x migration; a SwiftUI app (`app/`) is the interface. Products come from `catalog/products.json`, languages from `locales/*.json` (14 shipped). The engine that actually runs Windows programs sits behind the `PortEngine` protocol (see `docs/INTEGRATION.md`). Build with `scripts/build.sh`.
