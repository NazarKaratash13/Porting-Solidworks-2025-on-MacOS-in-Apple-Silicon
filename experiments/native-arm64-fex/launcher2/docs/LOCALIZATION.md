# Локализация

## Языки

| id | Язык | Плюральные формы |
|---|---|---|
| `en` | English (базовый) | one, other |
| `ru` | Русский | one, few, many, other |
| `uk` | Українська | one, few, many, other |
| `de` | Deutsch | one, other |
| `fr` | Français | one, many, other |
| `es` | Español | one, many, other |
| `it` | Italiano | one, many, other |
| `pt-BR` | Português (Brasil) | one, many, other |
| `pl` | Polski | one, few, many, other |
| `fi` | Suomi | one, other |
| `ja` | 日本語 | other |
| `ko` | 한국어 | other |
| `zh-Hans` | 简体中文 | other |
| `zh-Hant` | 繁體中文 | other |

По умолчанию язык берётся из macOS: «Как в macOS». `zh-TW`/`zh-HK` выбирают `zh-Hant`, `pt-PT` выбирает `pt-BR`. В «Настройки → Язык лаунчера» его можно выбрать вручную, и интерфейс переключается без перезапуска.

## Формат каталога

`locales/<id>.json` — плоский JSON, ключ → строка:

```json
{
 "_meta": {"name": "Deutsch", "english": "German", "dir": "ltr", "fallback": "en"},
 "files.open_in": "In {version} öffnen",
 "files.count": "{count, plural, one {# Datei} other {# Dateien}}"
}
```

- `_meta.name` — самоназвание, показывается в списке языков.
- `_meta.english` — английское название.
- `_meta.dir` — `ltr` или `rtl`; интерфейс зеркалится сам.
- `_meta.fallback` — у кого брать недостающие ключи. Цепочка: `pt-BR → pt → fallback → en`.
- `{name}` — аргумент. Набор аргументов должен совпадать с английским.
- `{count, plural, =0 {…} one {…} few {…} many {…} other {…}}` — подмножество ICU MessageFormat. `#` — само число, отформатированное по языку. `other` обязателен. Каких категорий требует язык, задаёт `core/port-core/src/i18n/plural.rs`.
- Многострочные списки (`whatsnew.items`) — одна строка с `\n` между пунктами.

Ключи сгруппированы по экранам: `files.*`, `programs.*`, `settings.*`, `setting.<id>.*` (настройки продуктов из каталога), `installer.*`, `update.*`, `error.<code>` (коды ошибок ядра) и т. д.

## В коде

```swift
Text(model.t("files.open_in", ["version": program.displayVersion]))
Text(model.t("files.count", ["count": files.count]))
model.t.optional("product.\(id).beta_info")           // nil, если ключа нет
model.t.first(["launch.failed.\(code)", "launch.failed.generic"])
L("shortcut.find")                                     // ключ, который передают как данные (реестр команд)
```

Не склеивайте строки из кусков: в каждом языке свой порядок слов. Если нужно новое сочетание, заведите новый ключ с аргументами.

## Как добавить язык

1. Скопируйте `locales/en.json` в `locales/<id>.json` (например `nl.json`, `sv.json`, `ar.json`) и поправьте `_meta`.
2. Переведите строки. Если плюральных категорий нет в `plural.rs`, добавьте язык туда и напишите тест.
3. Запустите проверку и сборку:

   ```bash
   core/target/release/port-cli l10n-check --swift app/Sources
   ```

   ```bash
   scripts/build.sh
   ```

   Каталог встраивается в бинарник при сборке ядра. `CFBundleLocalizations` заполняется автоматически, поэтому системные меню тоже переводятся.
4. Снимите экраны и посмотрите, не обрезаются ли длинные строки:

   ```bash
   PORT_SNAPSHOT_LANGS=<id> "build/Port Launcher Preview.app/Contents/MacOS/PortLauncher" --snapshot /tmp/snaps
   ```

## Что проверяет `l10n-check`

- синтаксис сообщений и плюралов;
- те же аргументы, что в `en`;
- все категории, нужные языку;
- нет ключей, которых нет в `en`;
- `--swift DIR`: каждый ключ из `t("…")`, `t.optional("…")`, `t.first([...])` и `L("…")` существует в базовом каталоге.

Ошибка проверки останавливает сборку в `scripts/build.sh`.
