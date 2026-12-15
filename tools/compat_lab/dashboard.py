"""A read-only summary of independently measured lab reports."""
from collections import Counter
from html import escape
import json
from hashlib import sha256


def qa_row(report):
    if report.get("schema") != 1 or not isinstance(report.get("checks"), dict):
        raise ValueError("Invalid Autonomous QA report")
    return {"platform": report["platform"], "profile": report["profile"], "commit": report["commit"],
            "created": report.get("created"), "clean": report.get("clean"),
            "build": report["candidate"].get("package_version"),
            "overlay": report["candidate"].get("overlay_manifest"),
            "checks": {name: data["status"] for name, data in report["checks"].items()}}


def api_row(report):
    if not isinstance(report.get("risks"), list) or "cohort" not in report:
        raise ValueError("Invalid API Compatibility Analyzer report")
    return {"cohort": report["cohort"], "wine_revision": report["audit"].get("revision"),
            "inventory": report["inventory"]["statistics"], "audit_counts": report["audit"].get("counts", {}),
            "risks": {f'{row["dll"]}!{row["symbol"]}': {
                "static": row.get("static_status"), "reviewed": row.get("reviewed_status")
            } for row in report["risks"]},
            "observation_runs": len(report.get("observation_runs", []))}


def ui_row(report):
    if report.get("schema") != 1 or report.get("kind") not in {"live", "negative-control"}:
        raise ValueError("Invalid UI Inspector report")
    return {"application": report["application"], "scenario": report["scenario"], "revision": report["revision"],
            "build": (report.get("build") or {}).get("package_version"), "kind": report["kind"],
            "reference": report["reference_origin"], "status": report["status"],
            "controls": {key: item["state"] for key, item in report["targets"].items()}}


def explorer_row(report):
    if report.get("schema") != 1 or report.get("source") != "live-cad":
        raise ValueError("Invalid live Explorer report")
    edges = report["command_evidence"]
    signals = Counter()
    for row in report.get("failure_signals", ()):
        location = f'{row["api"]} ← {row["caller"]}+0x{row["return_rva"]:x}'
        signals[location] += row["count"]
    return {"cohort": report["cohort"], "transitions": len(edges),
            "scenarios": dict(Counter(edge["outcome"] for edge in edges)),
            "candidate_statuses": report["candidate_statuses"],
            "failure_returns": dict(signals.most_common()), "anomalies": len(report["anomalies"])}


def aggregate(out, qa, api, ui, explorer=()):
    inputs = (("qa", qa, qa_row), ("api", api, api_row), ("ui", ui, ui_row), ("explorer", explorer, explorer_row))
    streams = {}
    duplicates = {}
    for name, paths, build in inputs:
        unique = {}
        for path in paths:
            content = path.read_bytes()
            digest = sha256(content).hexdigest()
            if digest not in unique:
                unique[digest] = build(json.loads(content)) | {"sha256": digest}
        streams[name] = list(unique.values())
        duplicates[name] = len(paths) - len(unique)
    if not any(streams.values()):
        raise ValueError("Supply at least one lab report")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {"schema": 1, "priority": "Compatibility First", "duplicates_removed": duplicates, **streams}
    (out / "dashboard.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (out / "dashboard.html").write_text(render(report), encoding="utf-8")
    return report


def render(report):
    sections = []
    for title, items, key, heading in (
        ("Сценарии QA", report["qa"], "checks",
         lambda row: f'{row["platform"]} · {row["profile"]} · {row["build"] or row["commit"][:8]}'),
        ("Windows API", report["api"], "risks",
         lambda row: f'{row["cohort"]} · {row["observation_runs"]} записанных трасс'),
        ("Autonomous Compatibility Explorer", report.get("explorer", ()), "failure_returns",
         lambda row: f'{row["cohort"]} · {row["transitions"]} переходов · Возвраты с ошибкой'),
        ("UI Inspector", report["ui"], "controls",
         lambda row: f'{row["application"]} · {row["scenario"]} · {row["build"] or row["revision"]}'
                     f' · {"контрольная мутация" if row["kind"] == "negative-control" else row["reference"]}'
                     f' · {row["status"]}'),
    ):
        cards = []
        for item in items:
            inventory = ""
            values = item[key]
            if key == "failure_returns":
                values = {**item["scenarios"], **item["candidate_statuses"],
                          "Аномалии проверенных сценариев": item["anomalies"], **values}
            if key == "risks":
                values = {name: (f'{value["reviewed"]} · проверка' if value["reviewed"]
                                 else f'{value["static"]} · статический аудит') for name, value in values.items()}
                cad = item["inventory"].get("cad", {})
                inventory = "<p>" + " · ".join(
                    [f"PE приложения {escape(str(cad.get('files', '—')))}"] +
                    [f"{escape(status)} {escape(str(value))}" for status, value in item["audit_counts"].items()]
                ) + "</p>"
            rows = "".join(f"<tr><th scope='row'>{escape(str(name))}</th><td>{escape(str(value))}</td></tr>"
                           for name, value in values.items())
            cards.append(f"<article><h3>{escape(heading(item))}</h3>{inventory}<table><tbody>{rows}"
                         f"</tbody></table><small>SHA-256 {escape(item['sha256'])}</small></article>")
        sections.append(f"<section><h2>{title}</h2>" + ("".join(cards) or "<p>Данные отсутствуют.</p>") + "</section>")
    return """<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Compatibility Laboratory</title>
<style>
:root {color-scheme:light dark;font:16px/1.5 system-ui,sans-serif}
body {max-width:72rem;margin:2.5rem auto;padding:0 1.25rem}
h1,h2,h3 {line-height:1.15} h1 {margin-bottom:.4rem} section {margin:2rem 0}
article {border:1px solid GrayText;border-radius:.5rem;padding:1rem;margin:1rem 0}
table {border-collapse:collapse;width:100%;margin-bottom:1rem} td,th {padding:.4rem .7rem;text-align:left}
tr+tr {border-top:1px solid GrayText} td,small {font-family:ui-monospace,monospace;overflow-wrap:anywhere}
</style>
<main><header><h1>Compatibility Laboratory</h1><p>Compatibility First</p></header>""" + "".join(sections) + "</main></html>\n"
