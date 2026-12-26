# Подключение к реальному порту

Лаунчер ничего не знает о Wine, FEX и префиксах. Всё, что запускает Windows-программы, живёт за протоколом `PortEngine` (`app/Sources/PortLauncher/Services/Engine.swift`). Интерфейс один и тот же для любого движка.

| Движок | `kind` | Когда |
|---|---|---|
| `SimulatedEngine` | `simulated` | preview-сборка и `--simulate`: имитирует шаги, ошибки, установку |
| `LegacyAppEngine` | `legacy-app` | открывает документ в установленном 0.7.x (NSWorkspace); чтобы проверить новый интерфейс с настоящим SW |
| `PythonEngine` | `python` | **нужно написать**: launch.py и sw-setup из бандла, как в 0.7.x |

Выбор движка — `AppModel.init`. Для релиза: `PythonEngine`, если в бандле есть `Contents/Resources/engine`. Иначе показывается понятная ошибка, а не имитация.

## Протокол

```swift
protocol PortEngine: Sendable {
    var kind: String { get }
    var capabilities: EngineCapabilities { get }          // UI прячет или объясняет то, чего движок не умеет
    func launch(_ request: LaunchRequest) -> AsyncStream<LaunchEvent>
    func stop(_ request: UUID) async
    func bringToFront(_ program: Program) async
    func solidworksActivity() async -> AsyncStream<Bool>  // работает ли SOLIDWORKS: пока да, лаунчер копирует его автосохранения
    func prepare(_ program: Program) -> AsyncStream<PrepareEvent>
    func install(_ plan: InstallPlan) -> AsyncStream<InstallEvent>
    func showInstallerWizard() async
    func cancelInstall() async
}
```

`LaunchRequest` содержит:

- программу (`Program`: id, продукт, год, префикс, exe);
- документ;
- `arguments`, уже собранные ядром из настроек программы (`settings.engine_args`). Например: `--graphics balanced --smooth-view --new-units mmgs --sw-language russian`.

Имена аргументов совпадают с `launch.py` 0.7.x. Значения `auto`/`template` не передаются. Для языка `auto` движок, как и 0.7.x, сам добавляет `--preferred-languages <системные языки>`.

`LaunchEvent` — шаги журнала запуска: `environment`, `start`, `finish_start`, `document_sent`, `ready`. `launch.py` пишет их в `steps_file` (`launch-steps.jsonl`) по мере того, как они происходят; `finish_start` и `ready` сообщает мост `cadnativeui_bridge.exe` (SOLIDWORKS отвечает; `StartupProcessCompleted`). Доли работы SOLIDWORKS не сообщает, поэтому полоса загрузки показывает прошедшее время и обычное (середина пяти последних запусков), а не проценты. Затем `ready`, `failed(code:)` или `exited`. Коды ошибок (`timeout`, `crashed` — не запустилась, `stopped` — завершилась с ошибкой уже после запуска, `handover_failed`…) превращаются в тексты и советы через `launch.failed.<code>` и `log.advice.<code>.*`. Новый код ошибки = новая пара строк в каталогах.

## PythonEngine: перенос из 0.7.x

Всё нужное уже есть в `experiments/native-arm64-fex/launcher/Sources/` (0.7.x). Переносится почти дословно:

| 0.7.x | Что делает | В PythonEngine |
|---|---|---|
| `Engine.writeSessionConfig()` | `config.json` + пути движка из бандла (overlay, compat-DLL, cadnativeui, runtime_cache, usage_file) → `session.json` | `launch()` перед стартом |
| `Engine.python()` | ищет нативный arm64 Python ≥ 3.11 | один раз при создании |
| `Engine.engineArguments()` | `python -B launch.py …` из `Contents/Resources/engine` | `launch()` |
| `--open-in-running` | открывает документы в уже запущенной сессии через COM-мост | `launch()`, если сессия жива (`CADSession`) |
| `watchForWindow()` | ждёт окно SW | вместе с шагами `launch.py` → `.ready` (`StartProgress.isReady`) |
| `terminationHandler` | код выхода → ошибка | `.failed("crashed")` или `.exited` |
| `sw-setup programs scan / install / toolbox / move / recover` | JSON-строки прогресса (`ToolMessage`) | `install()` → `InstallEvent`; `move` → «Переместить весь порт…» |
| `CADSession` (`.swv3-fex-session.json`) | одна сессия на префикс | `stop`, `bringToFront` |

Логи пишутся в `~/Library/Logs/SOLIDWORKS-ARM64/` (production), как раньше. Отчёт об ошибке забирает из этой папки до 12 последних файлов и вычищает из них личные данные.

## Прослойка порта и её обновления

Движок, графическая прослойка (overlay), CADNativeUI, compat-DLL и Wine-runtime обновляются **без нового лаунчера**: это `components` в `update.json` формата 2, см. [UPDATES.md](UPDATES.md).

- Лаунчер показывает их в окне обновления.
- Ядро проверяет подпись и SHA-256 каждого архива.
- Установка компонента — распаковка в `Contents/Resources/engine/<id>`. Для runtime — в кеш, а не в бандл. Это задача `PythonEngine` (`installComponent(id:archive:)`) и её нужно написать вместе с ним.
- Компонент с `requires_launcher` ставится только на достаточно новый лаунчер.

## Интеграции

Переключатели на странице «Интеграции» хранятся в `settings.json → integrations`:

- `excel.open_tables`, `excel.update_workbook`;
- `pdf_print.enabled`, `mac_apps.enabled`.

Движок читает их перед запуском: в 0.7.x это `config.json → design_tables`. `PythonEngine` должен положить их в `session.json` под ключами, которые ждёт `launch.py`.

## Подключение по шагам

1. Скопируйте `port-launcher/` в репозиторий как `launcher2/`, рядом со старым `launcher/`, пока 0.7.x жив.
2. Напишите `PythonEngine` по таблице выше. Ориентир — 400–600 строк. Протокол и события уже готовы.
3. В `build.sh --production` положите в бандл `Contents/Resources/engine` и `Contents/PlugIns` из закреплённого релиза. Сейчас это делает `build-app.py`.
4. Перенесите `BundleSwap` (установка обновления и откат) из `Updates.swift`.
5. Пройдите проверку из [MIGRATION.md](MIGRATION.md) на одноразовой копии 0.7.x.
6. Выпустите 0.8.0 с `update.json` формата 1.
