# Handoff for Codex: finish v0.8.0

**Кратко по-русски.** Это задание для Codex на Mac Назария: доделать версию 0.8.0. Нужно собрать в одной ветке
установщик (PR #9), правки отображения с Mac (ReleaseDC и выход), пунктир (PR #8) и новый лаунчер из сессии
Claude Code на Mac. Затем сделать печать чертежей, пройти по 71 команде с пустыми кнопками и включить
AOT-рекомпилятор на полную. Новый код пишется на Rust, всё на стороне macOS на Swift. Старые правки Wine нельзя
ломать. Релиз, теги и слияние в main делаются только после проверки и «да» Назария.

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
| AOT recompiler | `recompiler/` ([START.md](../recompiler/START.md)), `experiments/cad-native-compiler/`, [08-aot-one-button.md](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/lab/defect-triage/docs/agent-tasks/08-aot-one-button.md) | See "AOT" below |

## Tasks, in order

1. **Bring the Mac work to GitHub** (Nazariy runs one line): `git -C ~/swlab push origin task/03-display task/02-exit-hang` plus the new launcher's branch.
   *Done when* the branches are on GitHub.
2. **One branch for v0.8.0.** Merge into `release/v0.8.0`: `lab/display-sweep` (tools and docs; it includes `lab/defect-triage`), `task/03-display`, the new launcher, PR #8. Keep `task/02-exit-hang` separate until it passes (task 5). The installer touches the launcher in three places: `ProgramsView.swift` (opens `InstallWizard`, "Trial installation…"), `Views.swift` (`SetupView`), `Programs.swift` (`installAndWait`). In the new design, open the wizard from the program menu's "Install program…" item and restyle it to the approved mockups.
   *Done when* `bash experiments/native-arm64-fex/launcher/test-launcher.sh` and `python3 tools/dev.py check` pass, and CI builds both apps.
3. **Ship the Wine patches properly.** CI builds the app from the pinned v0.7.3 inputs and fails if `patches/`, `ui-lab/CADNativeUI/*.patch` and the other pinned inputs differ (`.github/workflows/macos-package.yml`, step "Verify the pinned…"). Rebuild the CADNativeUI modules and the CADMetalGL overlay with ReleaseDC and stipple on the Mac, publish them as new pinned inputs (asset + SHA-256), and update the pin.
   *Done when* CI builds from the new pin, and a display sweep with `--only` over the 71 commands shows no NO_GLYPHS and no new findings against `findings.jsonl` of run 211659.
4. **Display bugs.** Resume the night run (`display-sweep night --resume …`, see README_RU.md) to cover the remaining ~3300 commands. Group findings by Wine root cause (risk register, `wine_risks.json`) and fix in batches, one cause per commit. Many COMMAND_HUNG are view toggles (ViewOrigins, Bottom, Perspective, Shadows).
   *Done when* each batch has a before/after sweep and nothing that used to pass fails.
5. **Exit hang** (`task/02-exit-hang`). Idea: the menu bridge fully detaches at exit. See `docs/agent-tasks/02-exit-hang.md`.
   *Done when* 20 open/close cycles end with 0 hangs.
6. **Printing.** Port `drawing_pdf.py` to Rust and add ⌘P in the native menu (Swift): save the drawing as PDF through COM, then the macOS print dialog (PDFKit).
   *Done when* an A3 drawing prints and saves to PDF at the right scale (04-print-drawings.md).
7. **AOT at full strength.** See below.
   *Done when* AOT is on by default after install (one button, task 08), geometry matches the FEX baseline on the test parts, and rebuild and rotate are measurably faster.
8. **Test app for Nazariy.** CI artifact `SOLIDWORKS-2025-Test` (installs beside the current launcher, own settings, no updates, no Finder claim). His checklist: launcher in light and dark mode, Russian and English; trial installation screens; open, save and reopen a part; checkbox texts; exit without a hang; the old launcher still starts.
9. **Release** only after his yes: version, RU/EN notes like `docs/RELEASE-v0.7.5.30.md`, signed on the Mac with `launcher/release-keys.sh` and `publish-release.py`.

## AOT

Research findings (2026-12-20): hardware TSO is not available to ordinary macOS processes. The biggest gap is that calls leaving the compiled artifact deoptimise, so only leaf functions run natively.

The main next step is direct native calls for imports (ARM64EC import thunks) instead of deopt. Then:
- profile rebuild and rotate;
- record input and diff FEX against AOT;
- check geometry.

Keep FEX as the fallback for anything not proven equal. Never enable JIT, Wine or network silently in the no-Wine test path (AGENTS.md rule 7).

## How to check

- Unit and CI: `python3 tools/dev.py check`, `cargo test` in `sw-setup/` and `tools/display-sweep/`, `launcher/test-launcher.sh`, the `macOS build artifacts` workflow.
- Display: `tools/display-sweep` with `--only` (exact names with `=Name`) for targeted checks and `night --resume` for the full list. Compare `findings.jsonl` between runs.
- AOT: geometry check of the test parts (mass properties and bounding boxes) between FEX and AOT, plus timings of rebuild and rotate.
- Report per change: files, test command, real result on Apple Silicon, known failures, next smallest step (AGENTS.md).
