"""Deterministic defect triage: group raw lab evidence by likely cause, without an LLM.

Inputs are launcher session logs (Wine ``err``/``fixme`` output, launcher markers) and the
JSON reports the laboratory already writes (Autonomous QA, UI Inspector, live Explorer).
Every observation is classified by an ordered rule table (``triage_rules.json``), reduced
to a stable signature and grouped. The agent then reads one short brief instead of logs.

The tool never executes guest code and never edits its inputs. A baseline from an earlier
triage marks groups as NEW, KNOWN, FIXED or REGRESSED so that a fix that breaks an older fix
is visible at once.
"""
from collections import Counter, defaultdict, deque
from hashlib import sha1, sha256
import json
from pathlib import Path
import re

RULES = Path(__file__).with_name("triage_rules.json")
SEVERITY = {"critical": 0, "high": 1, "medium": 2, "low": 3}
GATE = {"critical", "high"}
CONTEXT_LINES = 300
EXAMPLES = 3
LOG_SUFFIXES = {".log", ".txt", ".err", ".out"}

WINE_LINE = re.compile(r"^(?:[0-9a-fA-F]{4,8}:){0,2}(?P<level>err|fixme|warn|trace):(?P<channel>[\w.-]+):"
                       r"(?P<function>[^\s]*)\s*(?P<message>.*)$")
GUID = re.compile(r"\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}")
# Interface pointer IDs: counter-pid-tid-random, new in every run.  Only in the messages that print them.
IPID_FUNCTIONS = ("get_stub_manager_from_ipid", "dispatch_rpc", "ipid_to_ifstub", "ipid_get_dispatch_params")
WIN_PATH = re.compile(r"(?i)\b[A-Z]:\\[^\"'\s]*")
UNIX_PATH = re.compile(r"(?:/Users|/Volumes|/home|/private|/var/folders)/[^\"'\s]*")
BINARY = re.compile(r"(?i)\.(dll|exe|ocx|drv|sys)$")
HEX = re.compile(r"\b(?:0x)?[0-9a-fA-F]*\d[0-9a-fA-F]*\b")


class Rules:
    def __init__(self, path=RULES):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("schema") != 1:
            raise ValueError(f"Unsupported triage rules schema in {path}")
        self.decode = data.get("decode", {})
        self.expected = [str(item["signature"] if isinstance(item, dict) else item) for item in data.get("expected", [])]
        self.rules = []
        for rule in data["rules"]:
            if rule["severity"] not in SEVERITY:
                raise ValueError(f'Unknown severity in rule {rule["id"]}')
            compiled = dict(rule)
            compiled["_text"] = re.compile(rule["text"])
            compiled["_key"] = re.compile(rule["key"]) if rule.get("key") else None
            compiled["_channel"] = re.compile(rf'^(?:{rule["channel"]})$', re.I) if rule.get("channel") else None
            self.rules.append(compiled)

    def match(self, line):
        """Return (rule, parsed wine fields) or None. Wine warn/trace output is never a defect by itself."""
        parsed = WINE_LINE.match(line)
        if parsed and parsed["level"] in {"warn", "trace"}:
            return None
        for rule in self.rules:
            if rule["_channel"] or rule.get("level"):
                if not parsed:
                    continue
                if rule.get("level") and parsed["level"] != rule["level"]:
                    continue
                if rule["_channel"] and not rule["_channel"].match(parsed["channel"]):
                    continue
                if rule["_text"].search(parsed["message"] if rule["text"] != "." else line):
                    return rule, parsed
                continue
            if rule["_text"].search(line):
                return rule, parsed
        return None

    def is_expected(self, signature):
        return any(signature == item or signature.startswith(item) for item in self.expected)


def normalize(text, limit=160):
    """Remove values that change between runs (addresses, handles, counters, user paths)."""
    guids = GUID.findall(text)
    text = GUID.sub("{GUID}", text)

    def path(match):
        name = re.split(r"[\\/]", match.group(0).rstrip("\\/\")"))[-1]
        return name if BINARY.search(name) else "<path>"

    text = WIN_PATH.sub(path, text)
    text = UNIX_PATH.sub(path, text)
    text = HEX.sub("#", text)
    for guid in guids:
        text = text.replace("{GUID}", guid.lower(), 1)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def redact(text, limit=240):
    text = re.sub(r"(?i)\b([A-Z]):(\\+)users\\+[^\\\"'\s]+", lambda m: f"{m[1]}:{m[2]}users{m[2]}<user>", text)
    text = re.sub(r"/(Users|home)/[^/\"'\s]+", r"/\1/<user>", text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def fingerprint(*parts):
    return sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:10]


class Triage:
    def __init__(self, rules=None):
        self.rules = rules or Rules()
        self.groups = {}
        self.sources = []
        self.lines = 0

    def add(self, *, rule_id, category, severity, signature, component, hint, source, location, example,
            preceded_by=(), times=1):
        key = fingerprint(category, signature)
        group = self.groups.get(key)
        if group is None:
            expected = self.rules.is_expected(signature)
            group = self.groups[key] = {
                "id": key, "category": category, "severity": "expected" if expected else severity,
                "rule": rule_id, "signature": signature, "component": component, "hint": hint,
                "count": 0, "sources": set(), "examples": [], "preceded_by": Counter()}
        group["count"] += times
        group["sources"].add(source)
        if len(group["examples"]) < EXAMPLES:
            group["examples"].append({"at": location, "text": redact(example)})
        # Nearer to the failure weighs more: the nearest gets 5 points, the fifth 1.
        group["preceded_by"].update({item: 5 - index for index, item in enumerate(preceded_by[:5])})
        return key

    # ---------- logs ----------
    def log(self, path, label=None):
        label = label or path.name
        recent = deque(maxlen=CONTEXT_LINES)
        decode = self.rules.decode
        with path.open("rb") as stream:
            data = stream.read(4096)
            if b"\0" in data:
                raise ValueError(f"{path} looks binary, not a log")
            stream.seek(0)
            for number, raw in enumerate(stream, 1):
                self.lines += 1
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                found = self.rules.match(line)
                if not found:
                    continue
                rule, parsed = found
                where = parsed["message"] if parsed else line
                detail = None
                if rule["_key"]:
                    hit = rule["_key"].search(line)
                    if hit:
                        detail = hit.group(1)
                        if rule.get("decode"):
                            code = detail.lower().lstrip("0") or "0"
                            name = decode.get(rule["decode"], {}).get(code)
                            detail = f"{code} {name}" if name else code
                        elif GUID.fullmatch(detail) and parsed and parsed["function"] in IPID_FUNCTIONS:
                            detail = "{ipid}"
                        elif not GUID.fullmatch(detail):
                            detail = detail if rule["id"].startswith("dll.") else normalize(detail, 80)
                        detail = detail.lower() if rule["id"].startswith(("dll.", "com.")) else detail
                origin = f'{parsed["level"]}:{parsed["channel"]}:{parsed["function"]}' if parsed else rule["id"]
                signature = f"{origin} {detail}" if detail else f"{origin} {normalize(where)}"
                component = detail if detail and rule["id"].startswith(("dll.", "com.")) else (
                    parsed["channel"] if parsed else rule["category"].lower())
                preceded = ()
                if SEVERITY[rule["severity"]] == 0:
                    preceded = list(dict.fromkeys(item for item in reversed(recent) if item != signature))[:5]
                self.add(rule_id=rule["id"], category=rule["category"], severity=rule["severity"],
                         signature=signature, component=component, hint=rule["hint"], source=label,
                         location=f"{label}:{number}", example=line, preceded_by=preceded)
                if SEVERITY[rule["severity"]] <= 2:
                    recent.append(signature)
        self.sources.append({"kind": "log", "name": label, "sha256": digest(path)})

    # ---------- lab reports ----------
    def report(self, path):
        content = path.read_bytes()
        report = json.loads(content)
        label = path.parent.name + "/" + path.name
        if isinstance(report.get("checks"), dict):
            self.qa(report, label)
            kind = "qa"
        elif isinstance(report.get("targets"), dict) and "status" in report:
            self.ui(report, label)
            kind = "ui"
        elif report.get("source") == "live-cad" or "command_evidence" in report:
            self.explorer(report, label)
            kind = "explorer"
        else:
            raise ValueError(f"{path}: not a QA, UI Inspector or Explorer report")
        self.sources.append({"kind": kind, "name": label, "sha256": sha256(content).hexdigest()})

    def qa(self, report, label):
        for name, check in sorted(report["checks"].items()):
            status = check.get("status")
            if status not in {"FAILED", "FLAKY", "PARTIAL"}:
                continue
            reasons = sorted({str(a.get("signature")) for a in check.get("attempts", []) if a.get("signature")})
            # The same zones as `solidworks_qa triage`, keyed by the first part of the check's signature.
            zones = {reason.split(".")[0] for reason in reasons}
            geometric = zones & {"geometry", "gear"} or re.search(r"(?i)geometr|volume|mass|gear", name)
            if status == "FAILED" and not geometric and zones & {"ui", "visual", "graphics"}:
                zone = sorted(zones & {"ui", "visual", "graphics"})[0]
                category = {"ui": "WINDOW_UI", "visual": "VISUAL", "graphics": "GDI_GRAPHICS"}[zone]
                severity, hint = "high", "Сценарий QA выявил дефект интерфейса или графики: смотреть шаги попытки."
            elif status == "PARTIAL":
                category, severity, hint = "HARNESS", "low", "Ошибка самого тестового стенда, не CAD: смотреть harness-error.txt."
            elif status == "FLAKY":
                category, severity, hint = "FLAKY", "high", "Результат меняется между попытками: гонка, таймаут или зависимость от состояния."
            elif geometric:
                category, severity, hint = "GEOMETRY", "critical", "Неверный инженерный результат: целостность документа важнее скорости."
            else:
                category, severity, hint = "QA_FAILURE", "high", "Сценарий QA не прошёл: смотреть шаги попытки."
            detail = next((a.get("detail") for a in check.get("attempts", []) if a.get("detail")), "")
            self.add(rule_id=f"qa.{status.lower()}", category=category, severity=severity,
                     signature=f"qa:{name} {','.join(reasons) or status}", component=name, hint=hint,
                     source=label, location=f"{label}#{name}", example=f"{status}: {detail}")

    def ui(self, report, label):
        if report.get("kind") == "negative-control":
            return
        defects = {"MISSING_RENDER": ("VISUAL", "high", "Контрол есть в Win32, но не нарисован в итоговом кадре."),
                   "LOGICALLY_ABSENT": ("WINDOW_UI", "high", "Адаптер не нашёл ожидаемый контрол: HWND не создан или не тот контекст."),
                   "LOGICALLY_HIDDEN": ("WINDOW_UI", "high", "Win32 считает контрол или предка скрытым."),
                   "LAYOUT_EMPTY": ("WINDOW_UI", "high", "Контрол существует, но имеет нулевую площадь после layout.")}
        scenario = f'{report.get("application", "?")}/{report.get("scenario", "?")}'
        for target, item in sorted(report["targets"].items()):
            state = item.get("state")
            if state in defects:
                category, severity, hint = defects[state]
                self.add(rule_id="ui." + state.lower(), category=category, severity=severity,
                         signature=f"ui:{scenario}:{target} {state}", component=target, hint=hint,
                         source=label, location=f"{label}#{target}", example=f'{state}: {item.get("reason", "")}')

    def explorer(self, report, label):
        for row in report.get("failure_signals", ()):
            dll = row["api"].split("!")[0].lower()
            category = "GDI_GRAPHICS" if dll.startswith("gdi") else "WINDOW_UI"
            site = f'{row["caller"]}+0x{int(row["return_rva"]):x}'
            examples = row.get("examples") or [{}]
            self.add(rule_id="explorer.failure_return", category=category, severity="medium",
                     signature=f'{row["api"]} returned failure at {site.lower()}', component=row["api"],
                     hint="Вызов из кода CAD вернул отказ. Аргументы в примере: сначала проверить, были ли они допустимы.",
                     source=label, location=f"{label}#{site}", times=int(row.get("count", 1)),
                     example=json.dumps({"commands": sorted(row.get("commands", {})),
                                         "arguments": examples[0].get("arguments")}, ensure_ascii=False))
        for anomaly in report.get("anomalies", ()):
            status = str(anomaly.get("status", "ANOMALY"))
            hang = "UNRESPONSIVE" in status
            self.add(rule_id="explorer.anomaly", category="HANG_UI" if hang else "BEHAVIOR",
                     severity="critical" if hang else "high",
                     signature=f'explorer:{anomaly.get("context")}:{anomaly.get("command")} {status}',
                     component=str(anomaly.get("command")),
                     hint="Команда перестала отвечать." if hang else "Команда дала неожиданное состояние. replay.json воспроизводит её.",
                     source=label, location=f'{label}#{anomaly.get("evidence")}', example=status)

    # ---------- result ----------
    def result(self, baseline=None):
        previous = {g["id"]: g for g in (baseline or {}).get("groups", ())}
        groups = []
        for group in self.groups.values():
            item = dict(group)
            item["sources"] = sorted(group["sources"])
            item["spread"] = len(item["sources"])
            item["preceded_by"] = [{"signature": s, "score": n} for s, n in group["preceded_by"].most_common(5)]
            old = previous.get(item["id"])
            item["status"] = "NEW" if old is None else "REGRESSED" if old.get("status") == "FIXED" else "KNOWN"
            groups.append(item)
        for old in previous.values():
            # FIXED groups are carried forward, so a defect that returns many runs later is still a regression.
            if old["id"] not in self.groups:
                groups.append({**old, "status": "FIXED", "count": 0, "spread": 0, "sources": [], "examples": []})
        rank = {"expected": 9}
        groups.sort(key=lambda g: (rank.get(g["severity"], SEVERITY.get(g["severity"], 5)),
                                   {"REGRESSED": 0, "NEW": 1, "KNOWN": 2, "FIXED": 3}[g["status"]],
                                   -g["spread"], -g["count"], g["signature"]))
        live = [g for g in groups if g["status"] != "FIXED"]
        gate = [g["id"] for g in live if g["severity"] in GATE and g["status"] in {"NEW", "REGRESSED"}]
        return {"schema": 1, "tool": "compat_lab.triage", "sources": self.sources, "lines_scanned": self.lines,
                "counts": {"groups": len(live), "events": sum(g["count"] for g in live),
                           "by_severity": dict(Counter(g["severity"] for g in live)),
                           "by_category": dict(Counter(g["category"] for g in live).most_common()),
                           "by_status": dict(Counter(g["status"] for g in groups))},
                "root_causes": suspects(live), "gate": {"failed": bool(gate), "groups": gate}, "groups": groups}


def suspects(groups):
    """Components that repeatedly precede crashes and hangs, ranked by how many failures they precede."""
    index = {g["signature"]: g for g in groups}
    ranked = Counter()
    for group in groups:
        if group["severity"] != "critical":
            continue
        for item in group.get("preceded_by", ()):
            if index.get(item["signature"], {}).get("severity") != "expected":  # known noise explains nothing
                ranked[item["signature"]] += item["score"]
    return [{"signature": s, "score": n, "group": index[s]["id"] if s in index else None,
             "category": index[s]["category"] if s in index else None} for s, n in ranked.most_common(5)]


def digest(path):
    value = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            value.update(chunk)
    return value.hexdigest()


def expand(paths):
    for path in paths:
        if path.is_dir():
            yield from sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in LOG_SUFFIXES)
        elif path.is_file():
            yield path
        else:
            raise ValueError(f"{path} does not exist")


def brief(result, top=15):
    """A short Markdown brief for a coding agent: what to fix first and where the evidence is."""
    counts = result["counts"]
    lines = ["# Сводка дефектов", "",
             f'Источников {len(result["sources"])}, строк {result["lines_scanned"]}, групп {counts["groups"]}, '
             f'событий {counts["events"]}. Ворота: {"НЕ ПРОЙДЕНЫ" if result["gate"]["failed"] else "пройдены"}.',
             "", "По важности: " + (", ".join(f"{k} {v}" for k, v in sorted(
                 counts["by_severity"].items(), key=lambda kv: SEVERITY.get(kv[0], 9))) or "—"),
             "По категориям: " + (", ".join(f"{k} {v}" for k, v in counts["by_category"].items()) or "—"), ""]
    regressed = [g for g in result["groups"] if g["status"] == "REGRESSED"]
    fixed = [g for g in result["groups"] if g["status"] == "FIXED"]
    if regressed:
        lines += ["## Регрессии (было исправлено, снова видно)", ""]
        lines += [f'- `{g["id"]}` {g["category"]}: {g["signature"]}' for g in regressed] + [""]
    if result["root_causes"]:
        lines += ["## Что чаще всего идёт перед сбоями и зависаниями", ""]
        lines += [f'- {r["score"]} очк. `{r["group"] or "—"}` {r["signature"]}' for r in result["root_causes"]] + [""]
    lines += ["## Группы по приоритету", ""]
    shown = [g for g in result["groups"] if g["status"] != "FIXED"][:top]
    for g in shown:
        example = g["examples"][0] if g["examples"] else {}
        lines.append(f'- **{g["severity"]} · {g["category"]} · {g["status"]}** `{g["id"]}` '
                     f'{g["count"]}× в {g["spread"]} ист.: {g["signature"]}')
        if example:
            lines.append(f'  - {example["at"]}: `{example["text"]}`')
        lines.append(f'  - {g["hint"]}')
    rest = counts["groups"] - len(shown)
    if rest > 0:
        lines += ["", f"Ещё {rest} групп в triage.json."]
    if fixed:
        lines += ["", "Исчезли по сравнению с эталоном: " + ", ".join(f'`{g["id"]}`' for g in fixed)]
    return "\n".join(lines) + "\n"


def run(out, logs=(), reports=(), baseline=None, rules=None, top=15):
    if out.exists() or out.is_symlink():
        raise ValueError("Refusing to overwrite an existing triage folder")
    triage = Triage(Rules(rules) if rules else None)
    for path in expand(logs):
        triage.log(path)
    for path in reports:
        triage.report(path)
    if not triage.sources:
        raise ValueError("Supply at least one log or report")
    result = triage.result(json.loads(baseline.read_text(encoding="utf-8")) if baseline else None)
    out.mkdir(mode=0o700, parents=True)
    (out / "triage.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "AGENT_BRIEF.md").write_text(brief(result, top), encoding="utf-8")
    return result
