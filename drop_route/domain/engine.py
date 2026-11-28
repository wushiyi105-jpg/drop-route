"""配送排线：容量、时段和不可排原因。"""
from __future__ import annotations

from typing import Any

from ._base import DomainError, finish, list_section, rows, table_section


def run(fields: dict[str, Any]) -> dict[str, Any]:
    stops = rows(str(fields.get("stops", "")), ("stop", "window", "kg", "priority"), "站点")
    teams = rows(str(fields.get("teams", "")), ("team", "cap", "start", "end"), "队伍")
    if not teams:
        raise DomainError("没有可用队伍")
    routes = {t["team"]: {"cap": int(t["cap"]), "used": 0, "start": t["start"], "end": t["end"], "stops": []} for t in teams}
    out, unassigned = [], []
    order = {"高": 0, "中": 1, "低": 2}
    for s in sorted(stops, key=lambda r: (order.get(r["priority"], 3), r["window"])):
        win_start, win_end = s["window"].split("-")
        chosen = None
        for t in routes.values():
            if t["used"] + int(s["kg"]) <= t["cap"] and t["start"] <= win_start and win_end <= t["end"]:
                chosen = t
                break
        if chosen:
            chosen["used"] += int(s["kg"])
            chosen["stops"].append(s)
            out.append([s["stop"], s["window"], s["kg"], s["priority"], chosen["stops"][0]["stop"] if False else "已排", "—"])
        else:
            reason = "超容量" if all(int(s["kg"]) + t["used"] > t["cap"] for t in routes.values()) else "时段不匹配"
            unassigned.append(f"{s['stop']}：{reason}")
            out.append([s["stop"], s["window"], s["kg"], s["priority"], "未排", reason])
    for team, t in routes.items():
        for idx, s in enumerate(t["stops"], start=1):
            for row in out:
                if row[0] == s["stop"]:
                    row[4] = f"{team} 第{idx}站"
    status = "partial" if unassigned else "ok"
    summary = f"{len(stops) - len(unassigned)} 站已排，{len(unassigned)} 站未排。"
    sections = [table_section("站点顺序", ["站点", "时段", "kg", "优先级", "路线", "原因"], out),
                list_section("未排", unassigned or ["全部排入路线。"])]
    return finish(status, "配送路线", summary,
                  [{"label": "站点", "value": str(len(stops))}, {"label": "未排", "value": str(len(unassigned)), "tone": "bad" if unassigned else "good"},
                   {"label": "总重", "value": f"{sum(int(s['kg']) for s in stops)}kg"}],
                  sections, "配送路线.csv", ["stop", "window", "kg", "priority", "route", "reason"], out)
