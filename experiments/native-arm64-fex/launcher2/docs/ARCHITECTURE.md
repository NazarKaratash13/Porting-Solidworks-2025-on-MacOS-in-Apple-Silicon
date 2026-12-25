# Архитектура

## Слои

```
┌──────────────────────────────────────────────────────────────┐
│ SwiftUI (app/Sources/PortLauncher)                           │
│   Features/*  ← только отображение и действия пользователя   │
│   AppModel    ← одно состояние приложения (@Observable)      │
│   DesignSystem← токены и общие компоненты                    │
├──────────────────────────────┬───────────────────────────────┤
│ PortKit (Swift)              │ Services/Engine.swift         │
│   CoreAPI: типизированные    │   protocol PortEngine         │
│   вызовы ядра, Localizer     │   Simulated / LegacyApp /     │
│                              │   (следующий) порт            │
├──────────────────────────────┴───────────────────────────────┤
│ port-core (Rust, staticlib) — port_core_call(method, json)   │
│   settings · recents · catalog · i18n · updates · kit ·      │
│   projects · legacy (миграция 0.7.x) · activity ·            │
│   launchlog · redact                                         │
└──────────────────────────────────────────────────────────────┘
```

**Почему так.** Всё, что можно проверить тестом и что не зависит от AppKit, живёт в Rust: форматы файлов, миграция, подписи обновлений, плюралы, вычистка отчётов. Swift остаётся тонким слоем интерфейса. Ту же логику можно переиспользовать из `port-cli`, из CI или из будущего helper-процесса движка.

## Ядро: один вызов

```c
char *port_core_call(const char *method, const char *json);   // → {"ok": …} или {"error": {"code", "message"}}
void  port_core_free(char *);
```

Методы перечислены в `core/port-core/src/api.rs`: `core.*`, `catalog.products`, `settings.*`, `programs.*`, `migration.*`, `recents.*`, `autorecover.*`, `projects.*`, `activity.grid`, `updates.*`, `kit.inspect`, `fs.disk_usage`, `report.redact`, `launchlog.summarize`.

Как добавить метод:

1. Напишите функцию в нужном модуле ядра с тестом.
2. Добавьте строку в `match` в `api.rs`.
3. Добавьте типизированную обёртку в `PortKit/CoreAPI.swift`.

Коды ошибок (`not_found`, `kit_unreadable`, `feed_signature`…) стабильны. Интерфейс показывает их через `error.<code>` из каталога строк.

## Данные

| Файл | Где | Кто пишет |
|---|---|---|
| `settings.json` | папка данных | лаунчер (JSON merge patch, неизвестные ключи сохраняются) |
| `recents.json` | папка данных | лаунчер; формат 0.7.x сохранён |
| `projects.json`, `projects/<id>/` | папка данных | лаунчер: список проектов и история каждого ([PROJECTS.md](PROJECTS.md)) |
| `programs-state.json` | папка данных | лаунчер (статусы, последний запуск) |
| `autorecover-vault/` | папка данных | лаунчер: свои копии файлов автовосстановления SOLIDWORKS (до 10 на документ, до 2 ГБ, старше 30 дней удаляются, кроме последней) |
| `autorecover-dismissed.json` | папка данных | лаунчер: что больше не предлагать восстановить |
| `config.json`, `usage.json`, `session.json` | папка 0.7.x | движок (launch.py) — лаунчер только читает |

Папка данных:

- **Production:** `~/Library/Application Support/SOLIDWORKS ARM64/`, общая с 0.7.x и движком.
- **Preview:** `~/Library/Application Support/Port Launcher Preview/`, а данные 0.7.x только читаются.
- **Тесты:** `PORT_LAUNCHER_HOME=/tmp/x`.

## Приложение

- `AppModel` — единственный источник состояния: настройки, программы, страница, модальное окно, уведомление. Контроллеры с побочными действиями (`LaunchController`, `UpdateController`, `RecoveryController`, `InstallerModel`) получают на него слабую ссылку; `FilesModel` хранит только состояние списка.
- `Router.swift` — `Page` (вкладки и страницы) и `Modal`. Новый экран = case + view в `Features/`.
- `AppCommands.swift` — реестр сочетаний клавиш. Страница «Клавиатурные сокращения» строится из него, поэтому меню и справка не расходятся.
- `SnapshotRunner` — `--snapshot DIR` рендерит каждый экран × язык × тему в PNG. Так проверяется вёрстка длинных языков без ручного прокликивания.

## Дизайн-система

`DesignSystem/Tokens.swift` — единственное место для чисел:

- `Space` — шаг сетки 4 pt: 2, 4, 8, 12, 16, 24, 32, 48.
- `Radius`.
- `Metrics` — размеры окна, колонок, строк, контролов.
- `Typography`.
- `Palette` — светлая и тёмная тема.
- `Motion`.

Компоненты (`Buttons`, `Controls`, `Layout`: `PageScaffold`, `SettingsRow`, `ModalCard`…) используют только токены. Чтобы поменять отступ или цвет во всём приложении, достаточно поменять одно число.

Правило: в `Features/` не бывает «магических» чисел и цветов. Если не хватает токена, его добавляют в `Tokens.swift`.

## Как расширять

**Новый продукт (ANSYS, Fusion…)**

1. Добавьте запись в `catalog/products.json`: документы, фильтры, комплект, настройки с `arg`.
2. Добавьте строки `product.<id>.*` в `locales/en.json` и остальные каталоги.

Фильтры, настройки программы, проверка комплекта и типы Finder строятся из каталога. Код писать не нужно.

**Новая настройка программы**

1. Добавьте объект в `settings` продукта: `choice` или `toggle`, `options`, `default`, `arg`, при необходимости `disabled_when`.
2. Добавьте строки `setting.<id>`, `setting.<id>.<option>` и `.detail`.

Значение уходит движку аргументом командной строки через `settings.engine_args`.

**Новая страница** — case в `Page`, view в `Features/<Name>/`, ключ `page.<name>` в каталогах.

**Новый язык** — см. [LOCALIZATION.md](LOCALIZATION.md).

**Новый движок** — реализуйте `PortEngine`, см. [INTEGRATION.md](INTEGRATION.md).

## Скорость

- Ядро — нативный код без рантайма, вызовы занимают микросекунды.
- Каталоги строк и продуктов встроены в бинарник (`build.rs`), чтения с диска при старте нет.
- Миниатюры Quick Look кешируются (`ThumbnailStore`) и запрашиваются только для видимых строк.
- Списки ленивые (`LazyVStack`/`LazyVGrid`).
- Размеры папок порта считаются в фоне (`AppModel.measure`, приоритет utility) один раз и только когда секция «Файлы порта» показана.
- Холодный старт preview-сборки — доли секунды. Бинарник весит около 13 МБ вместе с ядром.
