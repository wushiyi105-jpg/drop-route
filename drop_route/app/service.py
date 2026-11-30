"""应用用例与可复核导出。

工作台、路线详情、回执、改期和导出都从这里组装；页面和 CLI 共用同一份
当前路线版本。所有联系方式和重量都按业务边界展示，导出不从模板反推数据。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

from drop_route import __version__
from drop_route.adapters import db
from drop_route.domain.route import (
    PRIORITY_LABELS,
    format_window,
    plan_summary,
    receipt_label,
    stop_state,
    stop_state_label,
    stop_state_tone,
)

TZ = timezone(timedelta(hours=8))
SNAPSHOT_AT = "2026-12-01T08:00:00+08:00"
DEPOT = {"x": 50, "y": 92, "name": "城南仓"}


def _receipt_map(revision_id: str) -> dict[str, dict[str, Any]]:
    return {row["stop_id"]: row for row in db.list_receipts_for_revision(revision_id)}


def team_code_for(team_id: str, teams: dict[str, dict[str, Any]]) -> str:
    return str((teams.get(team_id) or {}).get("code") or team_id)


def _stop_view(stop: dict[str, Any], assignment: dict[str, Any] | None,
               receipt: dict[str, Any] | None, reason: dict[str, Any] | None) -> dict[str, Any]:
    state = stop_state(receipt, stop.get("reschedule_to", ""), assignment is not None)
    return {
        **stop,
        "window": format_window(stop["window_start"], stop["window_end"]),
        "priority_label": PRIORITY_LABELS.get(stop["priority"], stop["priority"]),
        "assignment": assignment,
        "team_code": (assignment or {}).get("team_code", ""),
        "sequence": (assignment or {}).get("sequence"),
        "planned_arrival": (assignment or {}).get("planned_arrival", ""),
        "planned_departure": (assignment or {}).get("planned_departure", ""),
        "load_after_kg": (assignment or {}).get("load_after_kg"),
        "receipt": receipt,
        "receipt_label": receipt_label(receipt["status"]) if receipt else "未回执",
        "state": state,
        "state_label": stop_state_label(state),
        "state_tone": stop_state_tone(state),
        "reason": reason,
    }


def _route_detail(revision: dict[str, Any]) -> dict[str, Any]:
    batch = db.get_batch(revision["batch_id"])
    if batch is None:
        return {}
    teams = {team["code"]: team for team in db.list_teams()}
    stops = {stop["id"]: stop for stop in db.list_stops(revision["batch_id"])}
    assignments = db.route_stops(revision["id"])
    reasons = {row["stop_id"]: row for row in db.unassigned(revision["id"])}
    receipts = _receipt_map(revision["id"])
    by_team: dict[str, list[dict[str, Any]]] = {code: [] for code in teams}
    for assignment in assignments:
        stop = stops.get(assignment["stop_id"])
        if stop is None:
            continue
        item = {**assignment, "team_code": team_code_for(assignment["team_id"], teams)}
        by_team.setdefault(assignment["team_id"], []).append(
            _stop_view(stop, item, receipts.get(stop["id"]), None)
        )
    team_views: list[dict[str, Any]] = []
    for code, team in teams.items():
        rows = sorted(by_team.get(code, []), key=lambda row: row["sequence"] or 0)
        done = [row for row in rows if row["state"] in {"delivered", "partial"}]
        next_stop: dict[str, Any] | None = None
        for row in rows:
            if row["state"] == "planned":
                next_stop = row
                break
        points: list[dict[str, Any]] = [{"x": DEPOT["x"], "y": DEPOT["y"], "code": "DEPOT", "name": DEPOT["name"],
                                         "state": "depot"}]
        points += [{"x": row["x"], "y": row["y"], "code": row["code"], "name": row["name"],
                    "state": row["state"]} for row in rows]
        path = " ".join(
            f"{'M' if index == 0 else 'L'} {float(point['x']):.2f} {float(point['y']):.2f}"
            for index, point in enumerate(points)
        )
        team_views.append({
            **team,
            "team_code": code,
            "team_name": team["name"],
            "stops": rows,
            "stop_count": len(rows),
            "done_count": len(done),
            "load_kg": sum(row["demand_kg"] for row in rows),
            "capacity_kg": team["capacity_kg"],
            "remaining_kg": team["capacity_kg"] - sum(row["demand_kg"] for row in rows),
            "next_stop": next_stop,
            "last_departure": rows[-1]["planned_departure"] if rows else "",
            "map_points": points,
            "path": path,
        })
    assigned_ids = {row["stop_id"] for row in assignments}
    for stop_id in stops:
        if stop_id not in assigned_ids and stop_id not in reasons:
            reasons[stop_id] = {
                "stop_id": stop_id,
                "reason_code": "unplanned",
                "reason_text": "尚未排入当前版本；请重新排线或加入路线。",
            }
    all_views = []
    for stop in stops.values():
        candidate_assignment: dict[str, Any] | None = None
        for candidate in assignments:
            if candidate["stop_id"] == stop["id"]:
                candidate_assignment = candidate
                break
        if candidate_assignment:
            candidate_assignment = {**candidate_assignment, "team_code": team_code_for(candidate_assignment["team_id"], teams)}
        all_views.append(_stop_view(stop, candidate_assignment, receipts.get(stop["id"]), reasons.get(stop["id"])))
    all_views.sort(key=lambda row: (row["team_code"] or "ZZZ", row["sequence"] or 99, row["code"]))
    unassigned_views = [_stop_view(stops[row["stop_id"]], None, None, row)
                        for row in reasons.values() if row["stop_id"] in stops]
    unassigned_views.sort(key=lambda row: row["code"])
    state_counts: dict[str, int] = {}
    for stop in all_views:
        state_counts[stop["state"]] = state_counts.get(stop["state"], 0) + 1
    totals = {
        "stops": len(stops),
        "assigned_stops": len(assigned_ids),
        "unassigned_stops": len(unassigned_views),
        "total_demand_kg": sum(s["demand_kg"] for s in stops.values()),
        "assigned_kg": sum(s["demand_kg"] for s in all_views if s["assignment"]),
        "delivered": state_counts.get("delivered", 0),
        "partial": state_counts.get("partial", 0),
        "rescheduled": state_counts.get("rescheduled", 0),
        "pending": state_counts.get("planned", 0),
        "failed": state_counts.get("failed", 0),
    }
    return {
        "batch": batch,
        "revision": revision,
        "teams": team_views,
        "stops": all_views,
        "unassigned": unassigned_views,
        "reasons": reasons,
        "receipts": receipts,
        "totals": totals,
        "state_counts": state_counts,
        "summary": plan_summary({
            "totals": {
                "assigned_stops": totals["assigned_stops"],
                "unassigned_stops": totals["unassigned_stops"],
                "assigned_kg": totals["assigned_kg"],
                "unassigned_kg": totals["total_demand_kg"] - totals["assigned_kg"],
            }
        }),
    }


def workbench(batch_id: str | None = None) -> dict[str, Any]:
    batch = db.get_batch(batch_id)
    if batch is None:
        return {"batch": None, "revision": None, "teams": [], "stops": [], "totals": {},
                "activity": [], "revisions": [], "summary": "还没有派发批次。"}
    revision = db.current_revision(batch["id"])
    detail = _route_detail(revision) if revision else {}
    exceptions = []
    for stop in detail.get("unassigned", []):
        exceptions.append({**stop, "exception": "未排", "exception_text": (stop.get("reason") or {}).get("reason_text", "")})
    for stop in detail.get("stops", []):
        if stop["state"] in {"rescheduled", "failed", "partial"}:
            exceptions.append({**stop, "exception": stop["state_label"],
                               "exception_text": (stop.get("receipt") or {}).get("note", "")})
    exceptions.sort(key=lambda row: (0 if row["state"] == "unassigned" else 1, row["code"]))
    return {
        **detail,
        "exceptions": exceptions,
        "activity": db.activity(batch["id"], 10),
        "revisions": db.list_revisions(batch["id"]),
        "summary": detail.get("summary", ""),
    }


def route_detail(revision_id: str) -> dict[str, Any] | None:
    revision = db.get_revision(revision_id)
    if revision is None:
        return None
    return _route_detail(revision)


def batch_detail(batch_id: str) -> dict[str, Any] | None:
    batch = db.get_batch(batch_id)
    if batch is None:
        return None
    detail = workbench(batch_id)
    return {**detail, "revisions": db.list_revisions(batch_id)}


def stops_page(batch_id: str | None = None, team: str = "", state: str = "") -> dict[str, Any]:
    data = workbench(batch_id)
    rows = data.get("stops", [])
    if team:
        rows = [row for row in rows if row["team_code"] == team]
    if state:
        rows = [row for row in rows if row["state"] == state]
    return {**data, "stops": rows, "filter_team": team, "filter_state": state}


def stop_detail(stop_id: str) -> dict[str, Any] | None:
    stop = db.get_stop(stop_id)
    if stop is None:
        return None
    batch = db.get_batch(stop["batch_id"])
    revision = db.current_revision(stop["batch_id"])
    if not batch or not revision:
        return None
    assignment = next((row for row in db.route_stops(revision["id"]) if row["stop_id"] == stop_id), None)
    if assignment:
        team = db.get_team(assignment["team_id"])
        assignment = {**assignment, "team_code": (team or {}).get("code", assignment["team_id"])}
    receipt = db.get_receipt(revision["id"], stop_id)
    reason = next((row for row in db.unassigned(revision["id"]) if row["stop_id"] == stop_id), None)
    if assignment is None and reason is None:
        reason = {
            "stop_id": stop_id,
            "reason_code": "unplanned",
            "reason_text": "尚未排入当前版本；请重新排线或加入路线。",
        }
    return {
        "batch": batch,
        "revision": revision,
        "stop": _stop_view(stop, assignment, receipt, reason),
        "receipts": [row for row in db.list_receipts(batch["id"]) if row["stop_id"] == stop_id],
        "team": db.get_team(assignment["team_id"]) if assignment else None,
        "assignments": [row for row in db.route_stops(revision["id"]) if row["stop_id"] == stop_id],
    }


def _plan_rows(detail: dict[str, Any]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for team in detail["teams"]:
        for stop in team["stops"]:
            rows.append([
                team["team_code"], stop["sequence"], stop["code"], stop["name"], stop["address"],
                stop["contact"],
                stop["window_start"], stop["window_end"], stop["demand_kg"],
                stop["planned_arrival"], stop["planned_departure"], stop["load_after_kg"],
                stop["state_label"], stop["receipt"]["delivered_kg"] if stop.get("receipt") else "",
                stop["note"],
            ])
    for stop in detail["unassigned"]:
        rows.append([
            "", "", stop["code"], stop["name"], stop["address"], stop["contact"],
            stop["window_start"], stop["window_end"], stop["demand_kg"],
            "", "", "", stop["state_label"], "",
            (stop.get("reason") or {}).get("reason_text", ""),
        ])
    return rows


def _csv_bytes(header: list[str], rows: list[list[Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def _plan_markdown(detail: dict[str, Any]) -> str:
    batch = detail["batch"]
    revision = detail["revision"]
    totals = detail["totals"]
    lines = [
        f"# {batch['name']} · 派发路线",
        "",
        f"- 批次：`{batch['code']}` / {batch['dispatch_date']} / {batch['depot_name']}",
        f"- 路线版本：`{revision['id']}` r{revision['revision_no']} / {revision['status']}",
        f"- 结果：{totals['assigned_stops']} 站已排、{totals['unassigned_stops']} 站未排；已排 {totals['assigned_kg']}kg，待处理 {totals['total_demand_kg'] - totals['assigned_kg']}kg。",
        "",
        "## 队伍路线",
    ]
    for team in detail["teams"]:
        lines += [
            "",
            f"### {team['team_name']}（{team['team_code']}）",
            f"{team['vehicle']} · 载重 {team['load_kg']}/{team['capacity_kg']}kg · 班次 {team['shift_start']}–{team['shift_end']}",
            "",
            "| 顺序 | 站点 | 时段 | 到达 | 离站 | 卸货 | 状态 |",
            "| ---: | --- | --- | --- | --- | ---: | --- |",
        ]
        for stop in team["stops"]:
            lines.append(
                f"| {stop['sequence']} | {stop['code']} {stop['name']} | {stop['window']} | "
                f"{stop['planned_arrival']} | {stop['planned_departure']} | {stop['demand_kg']}kg | {stop['state_label']} |"
            )
        if not team["stops"]:
            lines.append("| — | 本队暂无已排站点 | — | — | — | — | — |")
    lines += ["", "## 未排与原因"]
    if detail["unassigned"]:
        for stop in detail["unassigned"]:
            lines.append(f"- **{stop['code']} {stop['name']}**（{stop['demand_kg']}kg，{stop['window']}）：{(stop.get('reason') or {}).get('reason_text', '')}")
    else:
        lines.append("- 全部站点已排入路线。")
    lines += [
        "",
        "## 依据与边界",
        "",
        "- 时长来自 `data/travel_matrix.csv` 的本地手录矩阵；不是实时导航。",
        "- 每站服务 12 分钟，出车前装车 10 分钟；容量按每队车辆载重计算。",
        f"- 联系方式在路线页和任务页只显示掩码；本导出只用于本批领队执行。生成时间：{SNAPSHOT_AT}",
    ]
    return "\n".join(lines) + "\n"


def _receipts_csv(detail: dict[str, Any]) -> bytes:
    header = ["receipt_id", "stop_code", "stop_name", "team_code", "status", "delivered_kg",
              "short_kg", "recorded_by", "recorded_at", "reschedule_to", "note"]
    rows = []
    stops = {stop["id"]: stop for stop in detail["stops"]}
    for receipt in detail["receipts"].values():
        stop = stops.get(receipt["stop_id"], {})
        rows.append([
            receipt["id"], stop.get("code", ""), stop.get("name", ""), receipt["team_id"],
            receipt_label(receipt["status"]), receipt["delivered_kg"], receipt["short_kg"],
            receipt["recorded_by"], receipt["recorded_at"], stop.get("reschedule_to", ""),
            receipt["note"],
        ])
    return _csv_bytes(header, rows)


def _team_markdown(detail: dict[str, Any], team: dict[str, Any]) -> str:
    batch = detail["batch"]
    lines = [
        f"# {batch['name']} · {team['team_name']}路线单",
        "",
        f"- 日期：{batch['dispatch_date']} / 发车仓：{batch['depot_name']}",
        f"- 车辆：{team['vehicle']} / 领队：{team['leader_name']} {team['leader_phone']}",
        f"- 载重：{team['load_kg']}/{team['capacity_kg']}kg；班次：{team['shift_start']}–{team['shift_end']}",
        "",
        "| 顺序 | 站点 | 时段 | 到达 | 离站 | 卸货 | 备注 |",
        "| ---: | --- | --- | --- | --- | ---: | --- |",
    ]
    for stop in team["stops"]:
        lines.append(
            f"| {stop['sequence']} | {stop['code']} {stop['name']} / {stop['address']} | {stop['window']} | "
            f"{stop['planned_arrival']} | {stop['planned_departure']} | {stop['demand_kg']}kg | {stop['note']} |"
        )
    lines += ["", "本页可打印或离线打开；出发前核对装卸口和联系人。"]
    return "\n".join(lines) + "\n"


def export_files(batch_id: str | None = None) -> dict[str, bytes]:
    detail = workbench(batch_id)
    if not detail.get("batch"):
        raise ValueError("没有可导出的派发批次")
    batch = detail["batch"]
    header = ["team", "sequence", "stop_code", "stop_name", "address", "contact", "window_start",
              "window_end", "demand_kg", "planned_arrival", "planned_departure",
              "load_after_kg", "state", "delivered_kg", "note"]
    files: dict[str, bytes] = {
        "route-plan.csv": _csv_bytes(header, _plan_rows(detail)),
        "route-plan.md": _plan_markdown(detail).encode("utf-8"),
        "receipts.csv": _receipts_csv(detail),
    }
    for team in detail["teams"]:
        files[f"team-{team['team_code']}.md"] = _team_markdown(detail, team).encode("utf-8")
    check = {
        "product": "Drop Route",
        "version": __version__,
        "batch": batch["code"],
        "dispatch_date": batch["dispatch_date"],
        "revision": detail["revision"]["id"],
        "revision_no": detail["revision"]["revision_no"],
        "status": batch["status"],
        "stops": detail["totals"]["stops"],
        "teams": len(detail["teams"]),
        "assigned": detail["totals"]["assigned_stops"],
        "unassigned": detail["totals"]["unassigned_stops"],
        "total_demand_kg": detail["totals"]["total_demand_kg"],
        "assigned_kg": detail["totals"]["assigned_kg"],
        "states": detail["state_counts"],
        "pending_review": [s["code"] for s in detail["unassigned"]],
        "unassigned_reasons": {s["code"]: (s.get("reason") or {}).get("reason_code", "") for s in detail["unassigned"]},
        "snapshot_at": SNAPSHOT_AT,
    }
    files["check.json"] = json.dumps(check, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    manifest = {
        "batch": batch,
        "revision": detail["revision"],
        "totals": detail["totals"],
        "files": sorted(files),
        "route_source": "data/travel_matrix.csv",
        "service_minutes": 12,
        "snapshot_at": SNAPSHOT_AT,
    }
    files["batch-manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    sums = []
    for name in sorted(files):
        digest = hashlib.sha256(files[name]).hexdigest()
        sums.append(f"{digest}  {name}")
    files["SHA256SUMS.txt"] = ("\n".join(sums) + "\n").encode("utf-8")
    files["route-pack.zip"] = _zip_files({name: data for name, data in files.items() if name != "route-pack.zip"})
    return files


def _zip_files(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 1, 8, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[name])
    return buffer.getvalue()


def write_examples(out_dir: str | Path, batch_id: str | None = None) -> dict[str, Any]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    files = export_files(batch_id)
    for name, data in files.items():
        (target / name).write_bytes(data)
    return {
        "files": len(files),
        "bytes": sum(len(data) for data in files.values()),
        "zip_bytes": len(files["route-pack.zip"]),
        "zip_sha256": hashlib.sha256(files["route-pack.zip"]).hexdigest(),
    }


def export_index(batch_id: str | None = None) -> dict[str, Any]:
    detail = workbench(batch_id)
    files = export_files(batch_id)
    return {
        "detail": detail,
        "files": [{"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                  for name, data in sorted(files.items())],
    }


__all__ = [
    "SNAPSHOT_AT",
    "batch_detail",
    "export_files",
    "export_index",
    "route_detail",
    "stop_detail",
    "stops_page",
    "workbench",
    "write_examples",
]
