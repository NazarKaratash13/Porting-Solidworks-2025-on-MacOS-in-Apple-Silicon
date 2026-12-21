# 10. Ночной обходчик багов отображения (display-sweep)

**Зачем.** Искать баги отображения программой, а не токенами Claude. Инструмент:
[`tools/display-sweep`](../../tools/display-sweep/README_RU.md), написан в облаке на Rust (ветка
`lab/display-sweep`). В облаке нет SOLIDWORKS и не запускается Wine, поэтому всё, что касается
COM, Wine и экрана, здесь проверяется впервые.

## Сделано в облаке

- `core`: разбор импортов и экспортов PE, `.spec` и тел C Wine, сравнение картинок, отчёт и
  эталон. `host` (`display-sweep`): ночной прогон, разбор снимков, статическая сверка, реестр
  рисков W01–W36. `guest` (`sw-sweep.exe`): обход команд через IDispatch, Win32-осмотр окон,
  SaveBMP. 22 юнит-теста: `cd tools/display-sweep && cargo test`.

## Осталось на Mac (одна короткая сессия)

1. `LAB=… tools/display-sweep/build.sh`. Если линковка `sw-sweep.exe` падает, починить
   `build.sh` или `.cargo/config.toml`, не меняя код обхода.
2. SOLIDWORKS из лаунчера без документов, у Терминала есть «Запись экрана». Запустить
   `display-sweep night --quick --wine-src …` (команда в README).
3. Прочитать только `SUMMARY.md` и `guest-stderr.log`. Если COM-вызов не сработал (`SETUP` в
   отчёте), поправить имя или аргументы в `guest/src/sweep.rs` и повторить `--quick`.
4. Проверить вручную одно: снимок `captures/0001.png` — это то самое окно, а `views/*-diff.png`
   на виде без багов не красный. Если ложные срабатывания, подправить пороги в
   `core/src/imagecmp.rs` (`Options`) и прогнать `display-sweep analyze --run <папка>` без нового
   запуска SOLIDWORKS.

## Готово, когда

- `--quick` проходит до конца: в `report.json` есть охват `ui`, `view` и `stubs`.
- На заведомо исправном виде `sketch-front` вердикт `Match`.
- Меню macOS наверху на месте после прогона (R7), SOLIDWORKS закрывается нормально (R4).
