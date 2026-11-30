"""v0.1.1 旧版 CSV 排线兼容；新版主流程在 app/service 和 domain/route。"""
from __future__ import annotations

import csv
import io
from typing import Any

from ._base import DomainError

PRIORITY = {"高": 0, "中": 1, "低": 2, "high": 0, "mid": 1, "low": 2}


def _rows(text: str, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    text = text.strip()
    if not text:
        raise DomainError(f"{label}为空")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise DomainError(f"{label}缺少表头")
    missing = [name for name in required if name not in reader.fieldnames]
    if missing:
        raise DomainError(f"{label}缺少列：{', '.join(missing)}")
    rows = [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]
    if not rows:
        raise DomainError(f"{label}没有数据行")
    return rows


def _minutes(value: str, label: str) -> int:
    try:
        hour, minute = value.split(":")
        return int(hour) * 60 + int(minute)
    except (ValueError, AttributeError) as exc:
        raise DomainError(f"{label}必须是 HH:MM") from exc


def run(fields: dict[str, Any]) -> dict[str, Any]:
    stops = _rows(str(fields.get("stops", "")), ("stop", "window", "kg", "priority"), "站点")
    teams = _rows(str(fields.get("teams", "")), ("team", "cap", "start", "end"), "队伍")
    if not teams:
        raise DomainError("没有可用队伍")
    routes: dict[str, dict[str, Any]] = {
        row["team"]: {"cap": int(row["cap"]), "used": 0, "start": _minutes(row["start"], "队伍开始"),
                      "end": _minutes(row["end"], "队伍结束"), "stops": []}
        for row in teams
    }
    out, unassigned = [], []
    priority_order = {"高": 0, "中": 1, "低": 2}
    for stop in sorted(stops, key=lambda row: (priority_order.get(row["priority"], 3), row["window"])):
        try:
            start_raw, end_raw = stop["window"].split("-")
            start, end = _minutes(start_raw, "站点时段"), _minutes(end_raw, "站点时段")
            kg = int(stop["kg"])
        except ValueError as exc:
            raise DomainError(f"{stop['stop']} 的时段或重量格式不正确") from exc
        if kg <= 0:
            raise DomainError(f"{stop['stop']} 的重量必须大于 0")
        chosen = None
        for team, route in routes.items():
            if route["used"] + kg <= route["cap"] and route["start"] <= start and end <= route["end"]:
                chosen = team
                break
        if chosen:
            route = routes[chosen]
            route["used"] += kg
            route["stops"].append(stop["stop"])
            out.append([stop["stop"], stop["window"], kg, stop["priority"],
                        f"{chosen} 第{len(route['stops'])}站", "—"])
        else:
            reason = "超容量" if all(kg + route["used"] > route["cap"] for route in routes.values()) else "时段不匹配"
            unassigned.append(f"{stop['stop']}：{reason}")
            out.append([stop["stop"], stop["window"], kg, stop["priority"], "未排", reason])
    status = "partial" if unassigned else "ok"
    summary = f"{len(stops) - len(unassigned)} 站已排，{len(unassigned)} 站未排。"
    out_csv = io.StringIO()
    writer = csv.writer(out_csv)
    writer.writerow(["stop", "window", "kg", "priority", "route", "reason"])
    writer.writerows(out)
    sections = [
        {"heading": "站点顺序", "type": "table", "columns": ["站点", "时段", "kg", "优先级", "路线", "原因"], "rows": out},
        {"heading": "未排", "type": "list", "items": unassigned or ["全部排入路线。"]},
    ]
    return {
        "status": status,
        "title": "旧版配送路线",
        "summary": summary,
        "metrics": [
            {"label": "站点", "value": str(len(stops))},
            {"label": "未排", "value": str(len(unassigned))},
            {"label": "总重", "value": f"{sum(int(s['kg']) for s in stops)}kg"},
        ],
        "sections": sections,
        "artifact": {"name": "legacy-route.csv", "content": out_csv.getvalue()},
        "raw": {"rows": out},
    }


__all__ = ["DomainError", "run"]
