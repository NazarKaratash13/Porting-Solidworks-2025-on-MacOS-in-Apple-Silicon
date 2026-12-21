"""Local read-only diagnosis of Wine, CAD and recorded UI scenarios."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import platform
import plistlib
import re
import shutil

from .capture import png_pixels, retina_frame, sha
from .wine_signals import scan

GIB = 1 << 30
DEFAULT_APP = Path("/Applications/SOLIDWORKS 2025.app")
NATIVE = {"winemac.so": "winemac", "win32u.so": "win32u", "ntdll.so": "ntdll",
          "ntdll.dll": "ntdll_pe", "wineserver": "wineserver", "user32.dll": "user32",
          "mshtml.dll": "mshtml", "SwBridge.exe": "com_bridge", "cadnativeui_bridge.exe": "bridge"}
ADVICE = {
    "expired_popup": "Защита SP5 пропустила удалённое подменю при обходе. Сверьте выход процесса и завершение COM.",
    "invalid_bitmap": "Wine получил недопустимые размеры DIB. Проверьте расчёт размеров у вызывающей стороны до отрисовки.",
    "dib_failed": "CreateDIBSection вернул NULL. Сопоставьте параметры BITMAPINFO и область на кадре.",
    "empty_blend_after_dib": "За отказом DIB на том же потоке последовал AlphaBlend пустой области после выбора NULL. Проверьте, требовался ли там рисунок.",
    "desktop_blt_failed": "BitBlt вернул FALSE при копировании с экранного DC. Проверьте SRCCOPY и цвет через gdi-desktop-blit.",
    "blt_failed": "BitBlt вернул FALSE. Проверьте источник, размеры и клиппинг.",
    "unhandled": "В журнале есть признак необработанной ошибки. Сверьте код выхода, модуль и стек.",
    "execute_fault": "Ошибка исполнения страницы. Сверьте версию ntdll и журнал FEX с исправлением 0.7.3. Адрес сам по себе не доказывает причину.",
    "listview_groups": "Wine не распознал сообщения группировки списка. Проверьте LVM_ENABLEGROUPVIEW и LVM_ISGROUPVIEWENABLED в конкретном диалоге.",
    "nurbs": "Нет реализации GLU NURBS. Проверьте загруженную glu32.dll и версию пакета этого сеанса.",
    "dns": "Не удалось разрешить имя компьютера. Проверьте задержки сетевых операций отдельно от отрисовки.",
    "recent_docs": "Ошибка Windows Recent Documents. Отдельно проверьте недавние документы лаунчера и сохранение через Finder.",
    "loader_wait": "Есть ожидание загрузчика. Снимите короткий стек именно во время задержки.",
    "timeout": "Есть сообщение о тайм-ауте. Проверьте фазу и ответ основного HWND.",
    "flush_mismatch": "Проверка частичной публикации выявила разные пиксели. Сравните с полной публикацией.",
    "missing_dll": "Есть отказ загрузки DLL. Проверьте первую зависимость цепочки и востребованность функции.",
    "com_apartment": "Проверьте поток инициализации COM, обработку сообщений и момент закрытия.",
    "com_marshal": "Проверьте время жизни COM-объекта и порядок освобождения интерфейсов.",
    "odbc": "Не загрузился ODBC. Связь с видимостью элементов не установлена.",
    "profiler": "Не загрузился профилировщик CLR. Уточните процесс и результат закрытия WPF.",
    "html": "Проверьте HTML-движок и загрузку документа на вкладке Task Pane.",
    "xml": "Сбой разбора XSLT. Сверьте ресурс и содержимое HTML-панели.",
    "font": "Проверьте шрифт, подстановку, DPI и вывод глифов.",
    "graphics": "Ошибка графического слоя. Сравните окно, область 3D и финальный кадр.",
    "activation": "Не удалось активировать компонент WinRT. Проверьте требуемую функцию.",
    "metal_fallback": "Metal перешёл на системный путь кэша. Это не измерение задержки.",
    "tracking_limit": "Достигнут предел сопоставления вызовов. Сузьте трассу.",
}


def read(path, limit=8 << 20):
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Missing or oversized input: {path.name}")
    return json.loads(path.read_bytes())


def retina_settings(path):
    """Read only the global HKCU display settings. These do not prove the live window DPI."""
    settings = {}
    section = None
    fields = {(r"software\\wine\\mac driver", '"retinamode"'): "retina",
              (r"control panel\\desktop", '"logpixels"'): "desktop_dpi",
              (r"software\\wine\\fonts", '"logpixels"'): "font_dpi"}
    if not path.is_file() or path.stat().st_size > 64 << 20:
        raise ValueError("Missing or oversized Wine user registry")
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("["):
                section = line[1:].partition("]")[0].lower()
            elif line.startswith('"'):
                key, _, value = line.strip().lower().partition("=")
                field = fields.get((section, key))
                if field:
                    if field in settings:
                        raise ValueError("Ambiguous display settings")
                    if field == "retina":
                        settings[field] = value in ('"y"', '"yes"', '"true"', '"1"')
                    elif re.fullmatch("dword:[0-9a-f]{1,8}", value):
                        settings[field] = int(value[6:], 16)
                    else:
                        settings[field] = None
    return settings


def environment(app, config, reserve):
    engine = app / "Contents/Resources/engine"
    info = {"system": platform.mac_ver()[0] or platform.system(), "arch": platform.machine(),
            "reserve_gib": reserve, "files": {}, "problems": []}
    problems = info["problems"]
    try:
        with (app / "Contents/Info.plist").open("rb") as f:
            info["version"] = plistlib.load(f)["CFBundleShortVersionString"]
    except (OSError, KeyError, plistlib.InvalidFileException):
        problems.append("app/Info.plist")
    for folder, filename in (("cadnativeui", "runtime-manifest.json"), ("overlay", "manifest.json"),
                             ("compat", "checksums.json")):
        try:
            manifest = read(engine / folder / filename)
            if folder == "cadnativeui":
                info["wine_revision"] = manifest["wine_revision"]
                manifest = {file: manifest[key + "_sha256"] for file, key in NATIVE.items()}
            if not isinstance(manifest, dict) or not 1 <= len(manifest) <= 64:
                raise ValueError
            for name, expected in manifest.items():
                root = (engine / folder).resolve()
                f = (root / name).resolve()
                if not f.is_relative_to(root) or not f.is_file() or f.stat().st_size > 256 << 20:
                    raise ValueError
                label = folder + "/" + name
                info["files"][label] = sha(f)
                if info["files"][label] != expected:
                    problems.append(label)
        except (OSError, KeyError, TypeError, ValueError):
            problems.append(folder + " / manifest or files")
    plugins = app / "Contents/PlugIns"
    for name in ("SOLIDWORKSPreview", "SOLIDWORKSThumbnail"):
        if not (plugins / (name + ".appex") / "Contents/MacOS" / name).is_file():
            problems.append(name)
    try:
        cfg = read(config)
        prefix = Path(cfg["prefix"]).expanduser()
        runtime = Path(cfg["runtime_app"]).expanduser()
        try:
            display = info["display"] = retina_settings(prefix / "user.reg")
            if not display.get("retina") or display.get("desktop_dpi") != 192 or display.get("font_dpi", 192) != 192:
                problems.append("RetinaMode / LogPixels")
        except (ValueError, OSError):
            problems.append("user.reg / display")
        drive = (prefix / "drive_c").resolve(strict=True)
        if (prefix / "dosdevices/c:").resolve(strict=True) != drive:
            problems.append("dosdevices/c:")
        exe = (prefix / cfg.get("program", "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe")).resolve()
        if (exe.name.casefold() != "sldworks.exe" or not exe.is_relative_to(drive) or not exe.is_file()
                or exe.stat().st_size > 512 << 20):
            problems.append("CAD executable")
        else:
            info["cad_sha256"] = sha(exe)
            if cfg.get("expected_sldworks_sha256") != info["cad_sha256"]:
                problems.append("CAD hash absent or different")
        info["free_gib"] = round(shutil.disk_usage(prefix).free / GIB, 2)
        if info["free_gib"] < reserve:
            problems.append("disk reserve")
        modules = runtime / "Contents/lib/wine"
        for name in ("aarch64-windows/libarm64ecfex.dll", "aarch64-unix/libarm64ecfex.so"):
            item = modules / name
            if item.is_file():
                info["files"][name] = sha(item)
            else:
                problems.append(name)
    except (ValueError, KeyError, OSError, TypeError):
        problems.append("config / prefix / runtime")
    return info


def windows(path):
    if not path.is_file() or path.stat().st_size > 16 << 20:
        raise ValueError("Invalid snapshot size")
    with path.open("rb") as f:
        rows = [json.loads(line) for line in f]
    if not rows or rows[-1].get("kind") != "complete":
        raise ValueError("Missing snapshot footer")
    footer = rows[-1]
    observed = [row for row in rows if row.get("kind") == "window"]
    if (footer.get("truncated") != 0 or footer.get("windows") != len(observed)
            or footer.get("menus") != sum(row["kind"] == "menu" for row in rows)
            or len({row["hwnd"] for row in observed}) != len(observed) or not observed
            or len({row["pid"] for row in observed}) != 1):
        raise ValueError("Truncated or inconsistent snapshot")
    return observed


def positive(rect):
    left, top, right, bottom = rect
    return right > left and bottom > top


def index_windows(rows):
    by_handle = {row["hwnd"]: row for row in rows}
    index = defaultdict(list)
    for row in rows:
        ancestry = []
        current = row
        while current:
            if len(ancestry) >= 64:
                raise ValueError("Invalid parent chain")
            cls = current["class"]
            # MFC can store pointers in child IDs. They vary even between identical runs.
            ident = current["id"]
            ancestry.append(("Afx:*" if cls.startswith("Afx:") else cls, ident if -1 <= ident <= 65535 else None))
            parent = current["parent"]
            current = by_handle[parent] if parent else None
        index[tuple(reversed(ancestry))].append(row)
    return index


def compare_windows(reference, candidate):
    """Same scenario and locale only. Compare unique class/control ID paths, never HWND numbers."""
    left, right = (index_windows(windows(path)) for path in (reference, candidate))
    changes, checked, ambiguous = [], 0, 0
    for key, group in left.items():
        if len(group) != 1 or len(right[key]) > 1 or any(ident is None for _, ident in key):
            ambiguous += 1
            continue
        old = group[0]
        if not old["visible"] or not positive(old["rect"]) or not positive(old["clip"]):
            continue
        checked += 1
        new = next(iter(right[key]), None)
        if not new:
            state = "absent"
        elif not new["visible"]:
            state = "hidden"
        elif not positive(new["rect"]):
            state = "empty_rect"
        elif not positive(new["clip"]):
            state = "clipped"
        elif old.get("label") and not new.get("label"):
            state = "label_lost"
        elif old["enabled"] and not new["enabled"]:
            state = "disabled"
        else:
            continue
        changes.append({"state": state, "class": key[-1][0], "id": key[-1][1],
                        "parent_id": key[-2][1] if len(key) > 1 else None})
    return {"checked": checked, "ambiguous": ambiguous, "changes": changes,
            "status": "REVIEW" if changes else "NO_CHANGE_OBSERVED" if checked else "INCONCLUSIVE"}


def caption_probe(rows, image, target):
    """Look for flat interiors, not character recognition or proof of a paint bug."""
    roots = [r for r in rows if r["hwnd"] == target and r["visible"] and not r["parent"]]
    if len(roots) != 1:
        return {"status": "INCONCLUSIVE"}
    x, y, right, bottom = roots[0]["rect"]
    if not right > x or not bottom > y or image.width * image.height > 24_000_000:
        return {"status": "INCONCLUSIVE"}
    sx, sy = image.width / (right - x), image.height / (bottom - y)
    if abs(sx / sy - 1) > .035:
        return {"status": "INCONCLUSIVE"}
    blank, checked = [], 0
    for row in rows:
        if (row["parent"] != target or not row["visible"] or not row["enabled"] or not row.get("label")
                or not positive(row["rect"]) or row["clip"] != row["rect"]):
            continue
        typ = row["style"] & 15
        button = row["class"] == "Button" and typ in (0, 1, 2, 3, 4, 9) and not row["style"] & 0xc0
        if not (button or row["class"] == "Static" and (row["style"] & 31) in (0, 1, 2)):
            continue
        l, t, r, b = row["rect"]
        width, height = r-l, b-t
        # Ignore the bevel and the checkbox / radio marker.
        inset = min(width * .12, height * .35)
        if button and typ >= 2:
            l += height * 1.15
        box = (round((l+inset-x)*sx), round((t+height*.24-y)*sy),
               round((r-inset-x)*sx), round((b-height*.24-y)*sy))
        if (box[2]-box[0] < 16 or box[3]-box[1] < 8 or min(box) < 0
                or box[2] > image.width or box[3] > image.height):
            continue
        low, high = image.crop(box).convert("L").getextrema()
        checked += 1
        if high-low < 12:
            blank.append(row["id"])
    return {"checked": checked, "flat_ids": blank,
            "status": "REVIEW" if blank else "NO_FLAT_REGION" if checked else "INCONCLUSIVE"}


def dialog_pixels(folder, frame, guest):
    from .explorer_evidence import projected_windows
    try:
        from PIL import Image
    except ImportError:
        return {"status": "NO_PILLOW"}
    rows = windows(folder / "after.jsonl")
    native = read(folder / "cocoa.json")
    if native["pid"] != frame["window"]["pid"] or any(r["pid"] != guest for r in rows):
        return {"status": "INCONCLUSIVE"}
    matching = [m for m in projected_windows(rows, native) if frame["window"]["id"] in m["cocoa_ids"]]
    if len(matching) != 1 or matching[0]["status"] != "MATCHING_BOUNDS":
        return {"status": "INCONCLUSIVE"}
    root = next(r for r in rows if r["hwnd"] == matching[0]["hwnd"])
    with Image.open(folder / "compositor.png", formats=["PNG"]) as image:
        if not retina_frame(image.size, frame["window"]["bounds"], guest=root["rect"], dpi=root.get("dpi")):
            return {"status": "INCONCLUSIVE", "reason": "guest_geometry_or_dpi"}
        return {**caption_probe(rows, image, root["hwnd"]), "guest_dpi": root.get("dpi")}


def shutdown(session):
    """Monotonic marks from the disposable QA harness. Never infer a crash from SIGKILL."""
    marks = {row["phase"]: row["monotonic_ns"] for row in session.get("marks", []) if "monotonic_ns" in row}
    phases = ("exit-returned", "exit-com-error", "bridge-closed", "launcher-timeout", "launcher-ended")
    times = {name: round((marks[name] - marks["exit-requested"]) / 1e6, 2)
             for name in phases if name in marks and "exit-requested" in marks}
    if "launcher-timeout" in times and session.get("exit") == -9:
        note = ("ExitApp вернул управление. " if "exit-returned" in times else "")
        note += "Истёк срок ожидания лаунчера. Тест завершил процесс сигналом SIGKILL."
    elif session.get("exit") == -9:
        note = "Завершение сигналом SIGKILL. По этим отметкам неизвестно, кто его отправил."
    elif "exit-com-error" in times:
        note = "Вызов ExitApp завершился ошибкой COM."
    else:
        note = None
    return times, note


def scenario(root):
    session = read(root / "session.json")
    guest = session.get("case", {}).get("guest_pid")
    info = {"status": session["status"], "version": session.get("identity", {}).get("package_version"),
            "exit": session.get("exit"), "source_intact": session.get("source_intact"),
            "discarded": session.get("discarded_matches"), "commands": []}
    log = scan(root / "wine.log", pid=guest)
    if log["lines"] != session.get("log_lines"):
        info["incomplete"] = True
    info["shutdown_ms"], info["exit_note"] = shutdown(session)
    graph = root / "graph.json"
    if not graph.exists():
        info["incomplete"] = True
        return info, log
    hashes = session.get("case", {}).get("evidence_sha256", {})
    info["graph_verified"] = sha(graph) == session.get("case", {}).get("graph_sha256")
    for edge in read(graph)["edges"][:30]:
        folder = edge["evidence"]
        if not re.fullmatch(r"edge-\d{2}", folder):
            raise ValueError("Invalid scenario folder")
        frame = edge.get("frame") or {}
        row = {"command": edge["command"], "status": edge["status"], "run_command_ms": edge.get("run_command_ms"),
               "volume": edge.get("volume_check", {}).get("status"), "frame": frame.get("status", "NOT TESTED"),
               "scope": frame.get("scope"), "snapshots": {}}
        for name in ("before", "after", "dismissed"):
            path = root / folder / (name + ".jsonl")
            if name == "dismissed" and not path.exists():
                continue
            try:
                observed = windows(path)
                if guest and any(w["pid"] != guest for w in observed):
                    raise ValueError
                expected = hashes.get(folder + "/" + path.name)
                if expected and sha(path) != expected:
                    raise ValueError
                row["snapshots"][name] = len(observed)
            except (OSError, ValueError):
                row["snapshots"][name] = "INCONCLUSIVE"
        if frame.get("status") == "OBSERVED":
            path = root / folder / "compositor.png"
            if (not path.is_file() or sha(path) != frame.get("sha256")
                    or frame.get("window", {}).get("pid") != session.get("host_pid")):
                row["frame"] = "INCONCLUSIVE"
            else:
                try:
                    w, h = png_pixels(path)
                    x, y, r, b = frame["window"]["bounds"]
                    row["pixels"] = [w, h]
                    row["points"] = [r-x, b-y]
                    if not h or not r > x or not b > y or abs(w*(b-y) / (h*(r-x)) - 1) > .02:
                        row["frame"] = "BOUNDS_MISMATCH"
                    elif not retina_frame((w, h), frame["window"]["bounds"]):
                        row["frame"] = "NOT_RETINA"
                    else:
                        row["scale"] = 2
                    if (row.get("scale") == 2 and row["scope"] == "dialog-by-bounds" and row["snapshots"]["after"] != "INCONCLUSIVE"
                          and info["graph_verified"] and hashes.get(folder + "/after.jsonl")
                          and sha(root / folder / "cocoa.json") == hashes.get(folder + "/cocoa.json")):
                        row["captions"] = dialog_pixels(root / folder, frame, guest)
                except (ValueError, KeyError, OSError):
                    row["frame"] = "INCONCLUSIVE"
        info["commands"].append(row)
    return info, log


def timings(path, hz):
    if not path.is_file() or path.stat().st_size > 16 << 20:
        raise ValueError("Invalid timings file")
    with path.open("rb") as f:
        for line in f:
            item = json.loads(line)
            if item.get("event") not in {"ready", "end"}:
                continue
            wall = item.get("startup_ms", item.get("wall_ms"))
            if not isinstance(wall, (int, float)) or not 0 <= wall < 1e10:
                raise ValueError("Invalid or missing phase duration")
            result = {"phase": item.get("phase", "startup"), "wall_ms": wall}
            if "label" in item and re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", item["label"]):
                result["phase"] = item["label"] + " / " + result["phase"]
            fex = item.get("fex") or {}
            for key in ("compile_count", "compile_ticks", "disk_hits", "disk_misses", "retired_or_reset_threads"):
                if key in fex:
                    if type(fex[key]) is not int or fex[key] < 0:
                        raise ValueError("Invalid FEX counter")
                    result[key] = fex[key]
            if hz and "compile_ticks" in result:
                result["compile_sum_ms"] = round(result["compile_ticks"] * 1000 / hz, 3)
            if "disk_hits" in result and "disk_misses" in result:
                total = result["disk_hits"] + result["disk_misses"]
                if total:
                    result["hit_pct"] = round(100 * result["disk_hits"] / total, 2)
            yield result


def bridge_summary(runs):
    from .lifecycle_evidence import collect
    traces = collect(runs)
    def methods(calls):
        return [c["method"] if re.fullmatch(r"[a-zA-Z_]\w{0,63}", c["method"]) else "?"
                for c in calls[:16]]
    rows = []
    for item in traces["runs"]:
        data = item["result"]
        rows.append({"session_sha256": item["session_sha256"], "trace_sha256": item["trace_sha256"],
                     "version": item["version"], "verdict": data["verdict"], "exit": data["exit"],
                     "at_destroy": methods([c for event in data["destroy_events"] for c in event["inflight"]]),
                     "pending": methods(data["outstanding_calls"]), "late": methods(data["late_calls"]),
                     "unadvise_pending": len(data["outstanding_unadvise"]),
                     "release_pending": len(data["outstanding_release"]),
                     "unadvise_complete": data["completed_unadvise"], "release_complete": data["completed_release"]})
    return {"runs": rows, "duplicates_removed": traces["duplicates_removed"]}


def report(args):
    result = {"schema": "wine-doctor/1", "utc": datetime.now(timezone.utc).isoformat(),
              "logs": [], "scenarios": [], "timings": [], "warnings": [], "ui": []}
    logs = list(args.log)
    if args.local:
        home = Path.home() / "Library"
        cfg = args.config or home / "Application Support/SOLIDWORKS ARM64/config.json"
        result["environment"] = environment(args.app, cfg, args.reserve_gib)
        recent = sorted((home / "Logs/SOLIDWORKS-ARM64").glob("session-*.log"), reverse=True)
        logs += [path for path in recent if path.is_file() and not path.is_symlink()][:args.recent]
        if not recent:
            result["warnings"].append("Не найдены журналы запусков.")
    for path in dict.fromkeys(logs):
        if not path.is_file():
            raise ValueError(f"Expected log: {path.name}")
        entry = scan(path)
        # Keep session dates, omit user-provided filenames and raw messages.
        entry["source"] = path.name if re.fullmatch(r"session-[0-9TZ-]+\.log", path.name) else f"log-{len(result['logs'])+1}"
        result["logs"].append(entry)
    for i, root in enumerate(args.run, 1):
        case, entry = scenario(root)
        entry["source"] = case["source"] = f"run-{i}"
        result["scenarios"].append(case)
        result["logs"].append(entry)
    if args.compare_windows:
        try:
            result["comparison"] = compare_windows(*args.compare_windows)
        except (ValueError, KeyError, TypeError):
            result["comparison"] = {"status": "INCONCLUSIVE", "checked": 0, "ambiguous": 0, "changes": []}
    for path in args.ui:
        visual = read(path)
        if not all(key in visual for key in ("scenario", "kind", "status", "counts")):
            raise ValueError("Expected an inspect-ui report")
        if visual.get("candidate_scale") != 2 or visual.get("candidate_dpi") != 192:
            visual["status"] = "INCONCLUSIVE"
        result["ui"].append({key: visual[key] for key in ("scenario", "kind", "status", "counts")})
    for i, path in enumerate(args.timings, 1):
        for row in timings(path, args.hz):
            if len(result["timings"]) >= 1000:
                raise ValueError("Too many phases")
            result["timings"].append({"input": i, **row})
    result["hz"] = args.hz
    alerts, incomplete = [], result["warnings"]
    for index, folder in enumerate(getattr(args, "pm", []), 1):
        from .propertymanager import summarize
        item = summarize(folder)
        item["source"] = f"PM-{index}"
        result.setdefault("pm", []).append(item)
        if item["exit"] != 0 or any(c["status"] == "FAILED" for c in item["commands"]):
            alerts.append(f"PM-{index} · проверьте выход, изображение и обработку ввода.")
        if any(c["status"] == "INCONCLUSIVE" for c in item["commands"]):
            incomplete.append(f"PM-{index} · неполная последовательность действий или незавершённый сеанс.")
    if args.bridge:
        result["bridge"] = bridge_summary(args.bridge)
        for i, trace in enumerate(result["bridge"]["runs"], 1):
            if trace["verdict"] == "INCONCLUSIVE":
                incomplete.append(f"COM-{i} · нельзя подтвердить закрытие моста.")
            if trace["verdict"] == "INTERRUPTED_WITH_OUTSTANDING_OPERATIONS":
                pending = trace["pending"].copy()
                if trace["unadvise_pending"]:
                    pending.append("Unadvise")
                if trace["release_pending"]:
                    pending.append("Release")
                alerts.append(f"COM-{i} · при прерывании остались незаконченные операции · " +
                              (", ".join(pending) or "обработка события"))
    if result.get("environment", {}).get("problems"):
        alerts.append("Проверьте целостность среды или запас места.")
    if any(row["truncated"] or row["oversize"] or not row["lines"] for row in result["logs"]):
        incomplete.append("Часть журнала отсутствует, пуста или превышает лимит.")
    if any(case["status"] == "FAILED" or case["exit"] not in (0, None) or case["source_intact"] is False
           for case in result["scenarios"]):
        alerts.append("Сценарий завершился с ошибкой. Проверьте код выхода и сохранность исходного файла.")
    for case in result["scenarios"]:
        if (case.get("incomplete") or not case.get("graph_verified") or case["discarded"] != 0
                or case["source_intact"] is not True or case["exit"] is None):
            incomplete.append(case["source"] + " · неполные данные сессии")
        for cmd in case["commands"]:
            if cmd.get("captions", {}).get("flat_ids"):
                alerts.append(case["source"] + " · однотонная область на месте ожидаемой подписи. Нужна проверка кадра.")
            if cmd.get("scope") == "dialog-by-bounds" and cmd.get("captions", {}).get("status") not in ("REVIEW", "NO_FLAT_REGION"):
                incomplete.append(case["source"] + " · подписи диалога проверить не удалось.")
            if "INCONCLUSIVE" in cmd["snapshots"].values() or cmd["frame"] != "OBSERVED":
                incomplete.append(case["source"] + " · нет полного подтверждения окна и кадра")
    if result.get("comparison", {}).get("status") == "INCONCLUSIVE" or any(
            row["status"] == "INCONCLUSIVE" for row in result["ui"]):
        incomplete.append("Данных для сравнения интерфейса недостаточно.")
    if any(row["status"] == "FAILED" for row in result["ui"]):
        alerts.append("Есть расхождение с визуальным эталоном. Проверьте происхождение эталона и тип проверки.")
    if not (result["logs"] or result["timings"] or args.local or args.compare_windows or args.ui or args.bridge or result.get("pm")):
        incomplete.append("Нет измерений.")
    if any(row["signals"].get(key) for row in result["logs"] for key in ("unhandled", "flush_mismatch")):
        alerts.append("В выбранных журналах есть необработанная ошибка или расхождение поверхностей. Сверьте дату и версию.")
    result["warnings"] = list(dict.fromkeys(incomplete))
    result["alerts"] = alerts
    result["status"] = "ALERT" if alerts else "INCONCLUSIVE" if incomplete else "REVIEW"
    return result


def html(data):
    def table(headers, rows):
        cells = lambda values, tag: "<tr>" + "".join(f"<{tag}>{escape(str(v)) if v is not None else '—'}</{tag}>"
                                                     for v in values) + "</tr>"
        return ("<div><table><thead>" + cells(headers, "th") + "</thead><tbody>" +
                "".join(cells(row, "td") for row in rows) + "</tbody></table></div>")

    start = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Wine · Диагностика CAD</title><style>
body{font:16px/1.48 -apple-system,system-ui,sans-serif;background:#f2f5f8;color:#142f40;margin:4vw auto;max-width:1100px;padding:0 18px}
h1{font-size:clamp(28px,4vw,47px);letter-spacing:-.035em;margin:8px 0}h2{font-size:23px;margin:32px 0 12px}
small{font:13px ui-monospace,monospace;color:#41596c}div{overflow:auto;background:white;border-radius:10px}
table{width:100%;border-spacing:0;text-align:left;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:10px 12px;vertical-align:top;border-bottom:1px solid #e4edf0}th{background:#154759;color:white}
strong{color:#943328}p{max-width:88ch}details{margin-top:16px}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere}
</style>"""
    parts = [start, f"<small>WINE DOCTOR · {escape(data['utc'])} · {data['status']}</small>",
             "<h1>Диагностика CAD</h1>",
             "<p>События журнала подсказывают, что проверить. Они сами по себе не доказывают причину визуального дефекта. "
             "Старые сеансы могут относиться к другой версии. Один вызов может дать несколько сигналов.</p>"]
    for msg in dict.fromkeys(data["alerts"] + data["warnings"]):
        parts.append(f"<p><strong>{escape(msg)}</strong></p>")
    if env := data.get("environment"):
        parts += ["<h2>Локальная установка</h2>", table(["Версия", "macOS", "CPU", "Свободно, ГиБ", "Проверено файлов", "Замечания"],
                  [[env.get("version"), env["system"], env["arch"], env.get("free_gib"), len(env["files"]),
                    ", ".join(env["problems"]) or "По проверенным файлам нет"]])]
        if display := env.get("display"):
            parts += ["<h2>Параметры Wine</h2>", table(["RetinaMode", "DPI рабочего стола", "DPI шрифтов"],
                      [[display.get(k) for k in ("retina", "desktop_dpi", "font_dpi")]]),
                      "<p>Значения HKCU из user.reg. Фактическое разрешение каждого снимка проверяется отдельно.</p>"]
    if data["scenarios"]:
        parts += ["<h2>Проверки окон</h2>", table(["Запуск", "Версия", "Сессия", "Выход", "Исходник цел", "Пропущено строк"],
                  [[c["source"], c["version"], c["status"], c["exit"], c["source_intact"], c["discarded"]] for c in data["scenarios"]]),
                  table(["Запуск", "Команда", "Вызов COM, мс", "Окна до / после / закрытие", "Объём", "Кадр"],
                        [[c["source"], cmd["command"], cmd["run_command_ms"],
                          " / ".join(str(v) for v in cmd["snapshots"].values()), cmd["volume"],
                          f"Retina 2× · {cmd['pixels'][0]} × {cmd['pixels'][1]}"
                          if cmd["frame"] == "OBSERVED" and cmd.get("scale") == 2 else cmd["frame"]]
                         for c in data["scenarios"] for cmd in c["commands"]])]
        for case in data["scenarios"]:
            for cmd in case["commands"]:
                if probe := cmd.get("captions"):
                    parts.append(f"<p>{escape(case['source'])} · Проверено {probe.get('checked', 0)} областей подписей. "
                                 f"ID однотонных областей · {escape(str(probe.get('flat_ids') or '—'))}. "
                                 f"{escape(probe['status'])}. Проверка контраста не распознаёт текст.</p>")
            if case["shutdown_ms"]:
                parts.append(table(["Завершение · " + case["source"], "От вызова ExitApp, мс"],
                                   case["shutdown_ms"].items()))
            if case["exit_note"]:
                parts.append(f"<p>{escape(case['source'])} · {escape(case['exit_note'])}</p>")
    if "bridge" in data:
        parts += ["<h2>Завершение COM-моста</h2>",
                  "<p>Отдельные диагностические сеансы. Вложенное событие DestroyNotify само по себе не означает "
                  "зависания. Файл bridge.log не связан подписью с отчётом сессии.</p>",
                  table(["Сеанс", "Версия", "Выход", "При DestroyNotify", "Без ответа", "Unadvise завершено / ожидает",
                         "Release завершено / ожидает", "Итог"],
                        [[f"COM-{i}", row["version"], row["exit"], ", ".join(row["at_destroy"]) or "—",
                          ", ".join(row["pending"]) or "—", f"{row['unadvise_complete']} / {row['unadvise_pending']}",
                          f"{row['release_complete']} / {row['release_pending']}", row["verdict"]]
                         for i, row in enumerate(data["bridge"]["runs"], 1)])]
    if data.get("pm"):
        parts += ["<h2>PropertyManager · Retina 2×</h2>",
                  "<p>Клик засчитывается при изменении и состояния, и пикселей. Контраст не подтверждает точность текста. "
                  "Время RunCommand измеряет вызов COM до возврата управления.</p>",
                  table(["Сеанс", "Операция", "Кадры", "Проверено кликов", "RunCommand, мс", "Выход", "Статус", "Кадр / ID / дефект"],
                        [[case["source"], cmd["command"], cmd["frames"], f"{cmd['verified']} / {cmd['clicks']}",
                          cmd["ms"], case["exit"], cmd["status"],
                          ", ".join(f"{e['frame']} / {e['control']} / {e['status']}" for e in cmd["errors"][:16])]
                         for case in data["pm"] for cmd in case["commands"]])]
    if data["logs"]:
        totals = Counter()
        for row in data["logs"]:
            totals.update(row["signals"])
        parts += ["<h2>Сигналы Wine</h2>", table(["Сигнал", "События", "Журналы", "Проверка"],
                  [[name, n, sum(name in row["signals"] for row in data["logs"]), ADVICE.get(name, "Проверьте журнал.")]
                   for name, n in totals.most_common()]),
                  "<h2>Откуда взяты данные</h2>", table(["Источник", "Строки", "Ошибки по каналам", "Отказы загрузки DLL", "Сигналы и первые строки"],
                   [[row["source"], row["lines"], ", ".join(f"{k} × {v}" for k, v in row["channels"].items()),
                     ", ".join(row["missing"]), " · ".join(f"{k} #{v[0]['line']}" for k, v in row["examples"].items())]
                    for row in data["logs"]])]
    if data["timings"]:
        parts += ["<h2>Задержки и FEX</h2><p>Время CompileBlock суммируется по потокам. Потоки могут перекрываться и завершаться. Вычитать эту сумму из длительности операции нельзя.</p>",
                  table(["Файл", "Фаза", "Всего, мс", "CompileBlock, мс", "Компиляции", "Попадания, %", "Выбывшие потоки"],
                        [[row.get(k) for k in ("input", "phase", "wall_ms", "compile_sum_ms", "compile_count",
                                               "hit_pct", "retired_or_reset_threads")] for row in data["timings"]])]
    if diff := data.get("comparison"):
        parts += ["<h2>Сравнение Win32</h2>", f"<p>{diff['status']} · проверено {diff['checked']} · неоднозначно {diff['ambiguous']}</p>",
                  table(["Класс", "ID", "ID родителя", "Изменение"],
                        [[r["class"], r["id"], r["parent_id"], r["state"]] for r in diff["changes"]])]
    if data["ui"]:
        parts += ["<h2>Сравнение кадров</h2>", table(["Сценарий", "Тип", "Статус", "Результат"],
                  [[row[k] for k in ("scenario", "kind", "status", "counts")] for row in data["ui"]])]
    parts.append("<details><summary>Числа, контрольные суммы и номера строк</summary><pre>" +
                 escape(json.dumps(data, ensure_ascii=False, indent=2)) + "</pre></details></html>")
    return "".join(parts)


def configure(parser):
    parser.add_argument("--out", type=Path, required=True, help="New private report directory")
    parser.add_argument("--local", action="store_true", help="Inspect installed CAD package, config and recent session logs")
    parser.add_argument("--app", type=Path, default=DEFAULT_APP)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--reserve-gib", type=int, default=25)
    parser.add_argument("--recent", type=int, default=10)
    parser.add_argument("--compare-windows", nargs=2, type=Path, metavar=("REFERENCE", "CANDIDATE"))
    parser.add_argument("--bridge", action="append", default=[], type=Path,
                        help="Instrumented COM session directory with session.json and bridge.log")
    for name in ("log", "run", "timings", "ui", "pm"):
        parser.add_argument("--" + name, action="append", default=[], type=Path)
    parser.add_argument("--hz", type=int, help="Measured counter frequency for FEX ticks")


def run(args):
    if not (args.local or args.log or args.run or args.timings or args.ui or args.compare_windows or args.bridge or getattr(args, "pm", [])):
        raise ValueError("Select --local or provide diagnostic inputs")
    if not 0 <= args.recent <= 100 or args.reserve_gib < 0 or args.hz is not None and not 0 < args.hz <= 10**12:
        raise ValueError("Invalid budget or counter frequency")
    if args.out.exists() or args.out.is_symlink():
        raise ValueError("Choose a new report directory")
    data = report(args)
    page = html(data)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, value in [("report.json", json.dumps(data, ensure_ascii=False, indent=2)), ("index.html", page)]:
        with (args.out / name).open("x", encoding="utf-8") as f:
            f.write(value + "\n")
    print(data["status"], args.out / "index.html")
    return 1 if data["alerts"] else 2 if data["warnings"] else 0

