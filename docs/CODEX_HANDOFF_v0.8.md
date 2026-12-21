# Handoff for Codex: Mac steps for v0.8.0

**Кратко по-русски.** Codex помогает на Mac Назария вместо Claude Code, у которого кончаются лимиты.
Версия 0.8.0 включает печать чертежей, правки отображения, установщик и новый лаунчер. Всё, что можно сделать
без живого SOLIDWORKS, делает облачный Claude в ветке `release/v0.8.0`. Codex берёт только короткие шаги на Mac:
сборку с патчами Wine, прогоны display-sweep и проверки на настоящем SOLIDWORKS. Новый код пишется на Rust, всё на
стороне macOS на Swift. Старые правки Wine нельзя ломать. Релиз, теги и слияние в main делаются только после
проверки и «да» Назария. Полный AOT вынесен в следующую версию.

Read [AGENTS.md](../AGENTS.md) first; its rules apply to every change below.

## Rules

- **Languages.** New code: Rust. macOS side (launcher, Finder, menus): Swift. Existing Python stays unless a task says to port it. When you touch one of the night Python tools (04, 05, 07, 08), port it to Rust and test it on real SOLIDWORKS.
- **No regressions in Wine fixes.** Earlier AI fixes to Wine have broken earlier fixes. Before and after every Wine or CADMetalGL change, run the display sweep (below) on the same command list and compare `findings.jsonl`. A fix that adds a finding is not done. See the risk register on branch `lab/wine-risk-register`: [docs/WINE_RISK_REGISTER_RU.md](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/lab/wine-risk-register/docs/WINE_RISK_REGISTER_RU.md).
- **No release, no tag, no merge to `main`** until Nazariy has tested the side-by-side test app and said yes. Work on `release/v0.8.0` (draft PR #9) or branches off it.
- **Licensing.** No SOLIDWORKS, Microsoft or vendor files in the repo or the release. See [07-installer.md](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/lab/defect-triage/docs/agent-tasks/07-installer.md) and `tools/release_audit.py` on `lab/defect-triage`.
- **Spare the SSD.** Display-sweep shots are capped at 2 GB per run; keep it that way.

## Where things are

| What | Where | State |
|---|---|---|
| Installer in 5 steps, trial mode, test app | `release/v0.8.0`, [PR #9](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/pull/9): `experiments/native-arm64-fex/sw-setup/` (Rust), `launcher/Sources/InstallWizard.swift`, `SetupTool.swift`, `build-app.py --test-build` | CI green; plain layout; not tried with a real kit |
| v0.7.5.30 + SOLIDWORKS/ANSYS switch | `launcher-redesign` (PR #6), the base of `release/v0.8.0` | `main` is behind both |
| Checkbox/radio text fix (Wine `ReleaseDC`, SW_COMPAT only) | Mac only: `~/swlab`, branch `task/03-display`, commit `5688a17` | Fixes all 30 NO_GLYPHS of the first sweep. **Not pushed** |
| Exit-hang fix (menu bridge defers release) | Mac only: `task/02-exit-hang`, commit `55575a7` | 2/20 exit hangs remain; not proven. **Not pushed** |
| Dashed lines (`GL_LINE_STIPPLE`) in CADMetalGL | `fix/cadmetalgl-line-stipple`, [PR #8](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/pull/8): `ui-lab/patches/cadmetalgl-line-stipple.patch`, `try-line-stipple.sh` | Cloud tests only; not seen on real SOLIDWORKS |
| New launcher design | Local Claude Code session on the Mac (branch name: ask Nazariy) | Approved by Nazariy; not on GitHub |
| Display sweep tool and night run | `lab/display-sweep`, [PR #7](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/pull/7): `tools/display-sweep/` (Rust), [README_RU.md](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/lab/display-sweep/tools/display-sweep/README_RU.md), run `tools/display-sweep/runs/2026-12-19-211659/` | Run stopped at 2104/5384 (restart cap) |
| The 71 commands with empty buttons | [no-glyphs-only.txt](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/lab/display-sweep/tools/display-sweep/runs/2026-12-19-211659/no-glyphs-only.txt) | Rerun with `--only` after the ReleaseDC fix |
| Roadmap, tasks 01–10 | `lab/display-sweep` (includes `lab/defect-triage`): `docs/ROADMAP_STABLE_PORT_RU.md`, `docs/agent-tasks/` | Task 01 done, 02 partly, 03 partly |
| Printing to PDF | `lab/defect-triage`: `experiments/native-arm64-fex/drawing_pdf.py`, [04-print-drawings.md](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/lab/defect-triage/docs/agent-tasks/04-print-drawings.md) | Python, Linux tests only |
| Warm-up, Mac apps, install sources | `lab/defect-triage`: `warmup.py`, `mac_apps.py`, `install_sources.json`, `disk_budget.py` | Python, Linux tests only |

## Who does what

The cloud Claude session works on `release/v0.8.0` (draft PR #9): merges, Rust and Swift code, CI, tests that need
no SOLIDWORKS. Codex takes only the short steps below that need the Mac with live SOLIDWORKS. Keep each step small:
one run, one result, a commit or a short report back (files, command, real result, known failures).

## Steps for Codex on the Mac

1. **Push the Mac-only work** (or let Nazariy run it): `git -C ~/swlab push origin task/03-display task/02-exit-hang`,
   plus the branch of the new launcher from the local Claude Code session.
   *Done when* the branches are on GitHub. The cloud then merges them into `release/v0.8.0`.
2. **Rebuild the pinned Wine/CADMetalGL inputs with the patches.** CI builds from the pinned v0.7.3 inputs and fails
   if `patches/`, `ui-lab/CADNativeUI/*.patch` or the other pinned inputs differ (`.github/workflows/macos-package.yml`,
   step "Verify the pinned…"). On the Mac, rebuild the CADNativeUI modules with ReleaseDC (`task/03-display`) and the
   overlay with stipple (PR #8), and hand the archive and its SHA-256 back. The cloud publishes them and updates the pin.
   *Done when* the archive builds and a display sweep with `--only` over the 71 commands shows no NO_GLYPHS and no new
   findings against `findings.jsonl` of run 211659.
3. **Check dashed lines** (PR #8) with `try-line-stipple.sh` on a drawing with hidden lines. *Done when* dashes show and
   the sweep has no new findings.
4. **Resume the night sweep** (`display-sweep night --resume …`, README_RU.md) to cover the remaining ~3300 commands,
   then push the run's findings (no pictures, no window texts, as in commit 7809319). The cloud groups them by Wine root
   cause and writes the fixes; Codex reruns `--only` on each batch before and after.
5. **Exit hang** (`task/02-exit-hang`): run 20 open/close cycles with the cloud's next fix (bridge fully detaches at
   exit, `docs/agent-tasks/02-exit-hang.md`). *Done when* 0 of 20 hang.
6. **Printing**: the cloud ports `drawing_pdf.py` to Rust and adds ⌘P (Swift, PDFKit). Codex prints an A3 drawing and
   saves it to PDF. *Done when* the scale is right (`04-print-drawings.md`).
7. **Installer on a real kit**: run the wizard once with Nazariy's SOLIDWORKS 2025 SP5 kit up to Installation Manager
   (he enters the licence himself) and report each step.
8. **Test app for Nazariy**: CI artifact `SOLIDWORKS-2025-Test` (beside the current launcher, own settings, no updates,
   no Finder claim). His checklist: launcher in light and dark mode, Russian and English; trial installation screens;
   open, save and reopen a part; checkbox texts; exit without a hang; the old launcher still starts.
9. **Release** only after his yes: signed on the Mac with `launcher/release-keys.sh` and `publish-release.py`, RU/EN
   notes like `docs/RELEASE-v0.7.5.30.md`.

**Next version, not 0.8:** AOT at full strength: direct native import calls instead of deopt, profile of rebuild and rotate, and a FEX/AOT geometry diff (`recompiler/`, `experiments/cad-native-compiler/`, `08-aot-one-button.md`).

## How to check

- Unit and CI: `python3 tools/dev.py check`, `cargo test` in `sw-setup/` and `tools/display-sweep/`, `launcher/test-launcher.sh`, the `macOS build artifacts` workflow.
- Display: `tools/display-sweep` with `--only` (exact names with `=Name`) for targeted checks and `night --resume` for the full list. Compare `findings.jsonl` between runs.
- Report per change: files, test command, real result on Apple Silicon, known failures, next smallest step (AGENTS.md).
