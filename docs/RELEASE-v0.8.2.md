# SOLIDWORKS 2025 for Apple Silicon v0.8.2

A fix for installing ANSYS Student (experimental).

- **ANSYS prerequisites.** The vendor's setup stopped with "There was a problem installing the following prerequisites: MS .NET Framework 4.7.2, MS VC++ 2022 Redistributable x64". Before it starts, the launcher now installs the Visual C++ 2022 runtimes (x64 and x86) quietly from the kit and records .NET Framework 4.7.2 in the prefix (the Wine runtime's wine-mono provides the 4.x runtime), so setup finds both and has nothing to install. A failure of these steps goes to the session log and does not stop setup.

**Checked.** On a copy of the prefix of a failed installation, the Visual C++ runtimes installed quietly (status 0, the 14.50 packages registered) and the .NET Framework 4.7.2 entries were imported and read back. The code builds and the repository tests pass.

**Not checked.** A complete ANSYS Student installation with the fix: it depends on the real ANSYS kit, and the vendor's setup did not run again here. Whether setup accepts the registry entries, and whether Workbench runs on wine-mono, is unknown. If the dialog still appears, send `session.log` from `~/Library/Application Support/SOLIDWORKS ARM64/ansys-student-271/`. To start over, close the stuck installer and choose **Install…** for ANSYS Student again.

Choose **Check for Updates** in the launcher, or download `SOLIDWORKS-2025-AppleSilicon-v0.8.2.dmg` (the permanent link `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` now leads here). The app and the update are signed with the project's release keys; the package has no Apple notarization.

## По-русски

Исправление установки ANSYS Student (экспериментальный).

- **Предварительные компоненты ANSYS.** Установщик производителя останавливался с сообщением «There was a problem installing the following prerequisites: MS .NET Framework 4.7.2, MS VC++ 2022 Redistributable x64». Теперь до его запуска лаунчер тихо ставит среды Visual C++ 2022 (x64 и x86) из комплекта и записывает в префикс .NET Framework 4.7.2 (4.x обеспечивает wine-mono из среды Wine), поэтому установщик находит оба компонента и ему нечего ставить. Сбой этих шагов попадает в журнал сеанса и установщик не останавливает.

**Проверено.** На копии префикса неудавшейся установки среды Visual C++ поставились тихо (статус 0, пакеты 14.50 зарегистрированы), а записи .NET Framework 4.7.2 импортировались и прочитались обратно. Код собирается, тесты репозитория проходят.

**Не проверено.** Полная установка ANSYS Student с исправлением: она зависит от настоящего комплекта ANSYS, а установщик производителя здесь заново не запускали. Неизвестно, примет ли он записи в реестре и запустится ли Workbench на wine-mono. Если окно снова появится, пришлите `session.log` из `~/Library/Application Support/SOLIDWORKS ARM64/ansys-student-271/`. Чтобы начать заново, закройте зависший установщик и снова выберите «Установить…» у ANSYS Student.

Выберите «Проверить обновления» в лаунчере или скачайте `SOLIDWORKS-2025-AppleSilicon-v0.8.2.dmg` (постоянная ссылка `releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg` теперь ведёт сюда). Приложение и обновление подписаны ключами проекта; пакет не нотаризован Apple.
