# SOLIDWORKS 2025 for Apple Silicon v0.8.3

ANSYS Student starts from the launcher.

- **Workbench starts.** ANSYS Workbench is a .NET program. In the Wine runtime of this app it quit at once ("Wine Mono is not installed", status 255), so choosing ANSYS Student in the arrow menu of **Launch without a file** did nothing. The runner now links the runtime's wine-mono into the ANSYS prefix before it installs or starts anything.
- **A failed launch says so.** A program that fails to start from **Launch without a file** (it has no document row to show the failure) now shows a message with the reason. The launch log has the details.

**Checked.** On an ANSYS Student 2027 R1 installation made with 0.8.2 from the official archive, Workbench opened its main window ("Unsaved Project – Workbench") after the link was made by hand. The code builds and the tests pass.

**Not checked.** Working in Workbench: it shows warnings about failed add-ins (CFD-Post, access denied to a temp path), no project was run, and the licence was not exercised. The ANSYS installer still ends with "completed with warnings" and shows its prerequisites notice (choose *Yes* to continue) because its own detection of Visual C++ does not recognise the ARM64 runtime. The new message was not triggered by hand.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.3.dmg` (the permanent link `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` leads here).

## По-русски

ANSYS Student запускается из лаунчера.

- **Workbench запускается.** ANSYS Workbench — программа на .NET. В среде Wine этого приложения она сразу закрывалась («Wine Mono is not installed», статус 255), поэтому выбор ANSYS Student в меню стрелки у «Запуска без файла» ничего не делал. Теперь раннер до установки и запуска подключает к префиксу ANSYS wine-mono из среды.
- **Неудачный запуск виден.** Если программа не запустилась из «Запуска без файла» (там нет строки документа для ошибки), лаунчер показывает сообщение с причиной. Подробности — в журнале запуска.

**Проверено.** На установке ANSYS Student 2027 R1 из официального архива, сделанной версией 0.8.2, Workbench открыл главное окно («Unsaved Project – Workbench») после того, как ссылку на Mono сделали вручную. Код собирается, тесты проходят.

**Не проверено.** Работа в Workbench: он показывает предупреждения о не загрузившихся надстройках (CFD-Post, отказано в доступе к временному пути), проект не считали, лицензию не проверяли. Установщик ANSYS по-прежнему заканчивает с «completed with warnings» и показывает окно о предварительных компонентах (выберите «Yes»), потому что его проверка Visual C++ не узнаёт среду ARM64. Новое сообщение об ошибке вручную не вызывали.

Выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.3.dmg` (постоянная ссылка `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` ведёт сюда).
