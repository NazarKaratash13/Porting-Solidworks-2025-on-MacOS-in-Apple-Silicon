# Обновления

Обновляются две вещи, и обе проходят через одну подписанную ленту `update.json`:

1. **Лаунчер** — весь бандл приложения.
2. **Компоненты порта** — движок (launch.py/programs.py), графическая прослойка, CADNativeUI, compat-DLL, Wine-runtime. Им не нужен новый лаунчер.

## Лента

```json
{"format": 2, "payload": "<base64 JSON>", "signature": "<base64 Ed25519 подписи payload>"}
```

Подлинность даёт только подпись ключом из `PortUpdateKeys`/`SWUpdateKeys`, а не адрес. Ядро (`core/port-core/src/updates.rs`):

- проверяет подпись, продукт (`org.swv3.arm64-fex`), минимальную macOS;
- проверяет, что версия новее;
- разрешает только `https://` (и `http://` для loopback при тестах);
- после скачивания сверяет размер и SHA-256 (`updates.verify_file`).

### Payload

```json
{
  "product": "org.swv3.arm64-fex",
  "version": "0.8.1",
  "archive": {"url": "https://github.com/…/releases/download/v0.8.1/SOLIDWORKS-2025.zip", "size": 52428800, "sha256": "…"},
  "minimum_system": "14.0",
  "page": "https://github.com/…/releases/tag/v0.8.1",
  "notes": {"en": "…", "ru": "…", "de": "…"},
  "published": "2026-12-24",
  "feeds": [],
  "channel": "stable",
  "components": [
    {
      "id": "overlay",
      "version": "2026.12.24",
      "archive": {"url": "https://…/overlay-2026.12.24.zip", "size": 1048576, "sha256": "…"},
      "requires_launcher": "0.8.0",
      "notes": {"en": "Fewer redraws when rotating large assemblies.", "ru": "Меньше перерисовок при вращении больших сборок."}
    }
  ]
}
```

| Поле | Формат | Смысл |
|---|---|---|
| `product`, `version`, `archive` | 1 и 2 | обязательные. Версия трёхчастная, допускается пререлиз `0.9.0-beta.1` |
| `notes` | 1 и 2 | заметки по языкам. Лаунчер берёт свой язык → базовый → `en` |
| `feeds` | 1 и 2 | перенос ленты: лаунчер запоминает новые адреса (переименование репозитория) |
| `minimum_system`, `page`, `published` | 1 и 2 | необязательные |
| `channel` | 2 | `stable` или `beta`. Бета видна только при «Канал обновлений → Бета» |
| `components` | 2 | компоненты порта, у каждого своя версия, архив и SHA-256 |

**Совместимость с 0.7.x.** 0.7.x читает формат 1 и не знает `channel`/`components`. Пока у пользователей может стоять 0.7.x, релиз выкладывает `update.json` формата 1 без компонентов. Новые компоненты в этом же релизе описываются в `update.json` формата 2 под другим именем, `update-v2.json`, и это имя добавляется в `PortUpdateFeeds` следующей версии. После того как все перейдут на 0.8, можно перейти на один файл формата 2.

## Каналы

- **Стабильный** читает `releases/latest/download/update.json`.
- **Бета** сначала читает `releases/download/beta/update.json` — постоянный релиз с тегом `beta`, его asset перезаписывается. Если там нет ничего новее, читает стабильную ленту.

Правило публикации: при стабильном релизе обновите и `beta/update.json`, чтобы бета-пользователи не застряли на старом пререлизе.

## Компоненты

- Лаунчер получает только те компоненты, которые новее установленных (`installed_components`), и только если лаунчер не старше `requires_launcher`.
- В окне обновления видно, что ещё обновится: «Движок порта», «Графическая прослойка»… Названия — ключи `update.component.<id>`.
- Установку компонента выполняет движок (`PythonEngine.installComponent`): распаковка в `Contents/Resources/engine/<id>` или в кеш runtime и запись версии. См. [INTEGRATION.md](INTEGRATION.md).

Идентификаторы: `engine`, `overlay`, `cadnativeui`, `runtime`. Новый id = строка `update.component.<id>` в каталогах.

## Ключи и публикация

- Ключ подписи и сертификат лежат в `~/Library/Application Support/SOLIDWORKS ARM64 Release/`. Их нельзя коммитить или выводить в лог; сделайте резервную копию.
- `release.json` (корень проекта) — единственное место с именем репозитория и публичными ключами. Используйте тот же файл, что в `launcher/release.json` 0.7.x.
- Публикация — те же скрипты 0.7.x: `make-update.py` подписывает ленту, `publish-release.py` выкладывает релиз. Для формата 2 и `components` в `make-update.py` нужно добавить флаги `--component id=zip`.
- Тестовая лента подписывается тестовым ключом, никогда не релизным:

  ```bash
  core/target/release/port-cli feed-sign payload.json test.key
  ```

## Установка обновления

1. Скачивание с прогрессом.
2. Проверка размера и SHA-256.
3. Замена бандла (`BundleSwap`, переносится из `Updates.swift` 0.7.x):
   - распаковка во временную папку;
   - проверка подписи кода тем же сертификатом;
   - старая версия уходит в `Updates/Previous/<v>.zip`;
   - атомарная замена;
   - перезапуск.
4. Шаги 1–2 уже работают. Шаг 3 — блокер релиза, см. [MIGRATION.md](MIGRATION.md).
