# SOLIDWORKS 2025 for Apple Silicon v0.10.1

SOLIDWORKS writes its auto-recover files again.

- **Cause.** SOLIDWORKS writes no recovery files while its backup folder setting is empty, and it does not say so. In the port that setting could stay empty.
- **Fix.** The launcher fills the setting before SOLIDWORKS starts, with the folder SOLIDWORKS made for itself. A folder you have chosen stays as it is, and so does auto-recover that you switched off. `"recovery_folder": false` in `config.json` turns the fix off.
- **After a crash** SOLIDWORKS is meant to offer the recovered document itself at its next start. That is its own function, and it has not been tried here.
- On a new installation the fix takes effect from the second start, because SOLIDWORKS makes the folder during the first one.

Everything else is as in [v0.10.0](RELEASE-v0.10.0.md): faster highlighting, finer shadows, quicker Excel tables, resizing from every edge, and moving the port's files.

**Checked.** In SOLIDWORKS 2025 on an Apple M4, a recovery file appeared after one minute, the interval set for the test, once the setting was filled. A copy of it opened with the unsaved change. That test set it through SOLIDWORKS itself.

On the finished package: the launcher's code wrote the setting correctly in an empty Wine prefix and left a filled one alone. The signature holds, `update.json` verifies with the key that earlier versions trust, the engine modules are byte for byte those of v0.10.0, and the launcher's tests pass.

**Not checked.**
- SOLIDWORKS started from this exact package, and the update through the launcher.
- Recovery after a real crash.

**Known problems** are those of v0.10.0, apart from auto-recover. Keep saving often: a recovery file is only as fresh as the interval in *Options › Backup/Recover*.

Close SOLIDWORKS, then choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.10.1.dmg`. The app is signed with the project's own certificate and is not notarized by Apple.

## По-русски

SOLIDWORKS снова создаёт файлы автовосстановления.

- **Причина.** Пока папка резервных копий в настройках SOLIDWORKS пуста, он не записывает файлы восстановления и не сообщает об этом. В порте эта настройка могла оставаться пустой.
- **Исправление.** Лаунчер заполняет её перед запуском SOLIDWORKS папкой, которую SOLIDWORKS сам себе создал. Папка, выбранная вами, не меняется, и отключённое вами автовосстановление остаётся отключённым. `"recovery_folder": false` в `config.json` отменяет исправление.
- **После вылета** SOLIDWORKS должен сам предложить восстановленный документ при следующем запуске. Это его собственная функция, здесь её не проверяли.
- В новой установке исправление действует со второго запуска: папку SOLIDWORKS создаёт во время первого.

Всё остальное как в [v0.10.0](RELEASE-v0.10.0.md#по-русски): быстрая подсветка, более тонкие тени, быстрые таблицы Excel, изменение размера окна за любой край и перенос файлов порта.

**Проверено.** В SOLIDWORKS 2025 на Apple M4 с заполненной настройкой файл восстановления появился через минуту, такой интервал стоял в пробе. Его копия открылась с несохранённым изменением. В той пробе настройку заполнили через сам SOLIDWORKS.

В готовом пакете: код лаунчера правильно записал настройку в пустом префиксе Wine и не тронул уже заполненную. Подпись цела, `update.json` проходит проверку ключом, которому доверяют прошлые версии, модули движка побайтно те же, что в v0.10.0, тесты лаунчера проходят.

**Не проверено.**
- Запуск SOLIDWORKS именно из этого пакета и обновление через лаунчер.
- Восстановление после настоящего вылета.

**Известные проблемы** те же, что в v0.10.0, кроме автовосстановления. Всё равно сохраняйтесь чаще: файл восстановления не свежее интервала в «Параметры › Резервное копирование/Восстановление».

Закройте SOLIDWORKS и выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.10.1.dmg`. Приложение подписано собственным сертификатом проекта и не нотаризовано Apple.
