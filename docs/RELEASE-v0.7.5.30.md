# SOLIDWORKS 2025 for Apple Silicon v0.7.5.30

This prerelease updates the native launcher for SOLIDWORKS 2025 SP5 on Apple Silicon.

- Updated the sidebar and settings cards. In a compact window the middle of the sidebar scrolls, while Launch, Logs and the version label stay visible. The ANSYS Student shortcut stays on one line next to the scrollbar.
- The launcher compares three- and four-part version numbers numerically. A four-part preview no longer offers the older v0.7.5 as an update.
- The first-run wizard checks the complete SOLIDWORKS 2025 SP5 kit, prepares Wine and WebView2, and starts the vendor installer in a separate prefix. See the [installation guide](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.7.5.30/README.md#get-started).

The native interface was checked at 940 × 600 with a simulated startup error and an update notice. The ARM64 build and launcher regression suite passed. For a stable release, a complete licensed installation and a CAD save-and-reopen test on the final package are still pending.

**ANSYS Student is experimental.** The installer window opened in testing. Workbench and concurrent use with SOLIDWORKS remain unverified.

Download the DMG or ZIP below to install this preview manually. The package uses ad hoc signing and has no Apple notarization. Get the full SOLIDWORKS 2025 SP5 kit and your license from Dassault Systèmes. The SHA-256 file covers both downloads.

## По-русски

Обновил боковую панель и карточки настроек. При уменьшении окна прокручивается середина боковой панели, а кнопка запуска, журналы и версия остаются видимыми. Исправил сравнение версий, из-за которого предварительная сборка могла предлагать старую v0.7.5 как обновление.

Проверил сборку ARM64, тесты лаунчера и окно 940 × 600 с тестовой ошибкой запуска и уведомлением об обновлении. Для стабильного релиза ещё требуется полный прогон установки под лицензией и проверка сохранения и повторного открытия детали. ANSYS Student остаётся экспериментальным, запуск Workbench ещё требует проверки.

Предрелиз устанавливается вручную из DMG или ZIP. [Краткая инструкция по установке SOLIDWORKS](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.7.5.30/README.ru.md#как-начать).
