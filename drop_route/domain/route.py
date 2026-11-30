"""配送路线领域规则：容量、时段、旅行时长与不可排原因。

这里是纯函数，不碰数据库、Web 或模型。路线版本只把这里算出的站点顺序、
到站/离站时间和未排原因持久化；页面和导出共用同一份结果。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ._base import DomainError

PRIORITY_ORDER = {"high": 0, "mid": 1, "low": 2}
PRIORITY_LABELS = {"high": "高", "mid": "中", "low": "低"}
PRIORITY_INPUTS = {"高": "high", "中": "mid", "低": "low", "high": "high", "mid": "mid", "low": "low"}
STOP_STATE_LABELS = {
    "planned": "待送",
    "delivered": "已送达",
    "partial": "部分送达",
    "rescheduled": "已改期",
    "failed": "未送达",
    "unassigned": "未排",
}
STOP_STATE_TONES = {
    "planned": "warn",
    "delivered": "good",
    "partial": "warn",
    "rescheduled": "bad",
    "failed": "bad",
    "unassigned": "bad",
}
RECEIPT_LABELS = {"delivered": "全部送达", "partial": "部分送达", "failed": "未送达", "rescheduled": "改期"}
SERVICE_MINUTES = 12
DEPOT_LOAD_MINUTES = 10
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def text(value: Any) -> str:
    return str(value or "").strip()


def one_line(value: Any, limit: int = 240) -> str:
    return " ".join(text(value).split())[:limit]


def hhmm(value: Any, label: str = "时间") -> int:
    raw = text(value)
    if not _TIME_RE.match(raw):
        raise DomainError(f"{label}必须是 HH:MM，例如 08:30")
    hour, minute = raw.split(":")
    return int(hour) * 60 + int(minute)


def fmt_hhmm(minutes: int) -> str:
    minutes = int(minutes)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_priority(value: Any) -> str:
    raw = text(value).lower()
    if raw not in PRIORITY_INPUTS:
        raise DomainError("优先级只能是 高、中、低")
    return PRIORITY_INPUTS[raw]


def format_window(start: Any, end: Any) -> str:
    return f"{text(start)}–{text(end)}"


def load_matrix(rows: list[Mapping[str, Any]]) -> dict[tuple[str, str], int]:
    """把 CSV 行转成有向时长矩阵，缺项保留缺失而不是偷偷猜。"""
    matrix: dict[tuple[str, str], int] = {}
    for row in rows:
        origin = text(row.get("from")).upper()
        target = text(row.get("to")).upper()
        raw = text(row.get("minutes"))
        if not origin or not target:
            continue
        try:
            minutes = int(raw)
        except ValueError as exc:
            raise DomainError(f"时长矩阵 {origin}→{target} 不是整数") from exc
        if minutes < 1:
            raise DomainError(f"时长矩阵 {origin}→{target} 必须大于 0 分钟")
        matrix[(origin, target)] = minutes
    return matrix


@dataclass(frozen=True)
class StopInput:
    id: str
    code: str
    name: str
    address: str
    window_start: int
    window_end: int
    demand_kg: int
    priority: str
    note: str = ""
    contact: str = ""


@dataclass(frozen=True)
class TeamInput:
    id: str
    code: str
    name: str
    capacity_kg: int
    shift_start: int
    shift_end: int
    vehicle: str = ""
    leader_name: str = ""
    leader_phone: str = ""
    color: str = ""


@dataclass
class TeamState:
    team: TeamInput
    point: str = "DEPOT"
    time: int = 0
    load: int = 0
    travel: int = 0
    stops: list[dict[str, Any]] = field(default_factory=list)


def _stop_input(raw: Mapping[str, Any]) -> StopInput:
    start = hhmm(raw.get("window_start"), "时段开始")
    end = hhmm(raw.get("window_end"), "时段结束")
    if start >= end:
        raise DomainError("时段结束必须晚于开始")
    try:
        demand = int(raw.get("demand_kg", 0))
    except (TypeError, ValueError) as exc:
        raise DomainError("重量必须是整数公斤") from exc
    if demand <= 0:
        raise DomainError("重量必须大于 0")
    if demand > 5000:
        raise DomainError("单站重量超过 5000kg，请拆分批次")
    stop_id = text(raw.get("id"))
    code = text(raw.get("code")).upper()
    if not stop_id or not code:
        raise DomainError("站点缺少稳定 ID 或编码")
    return StopInput(
        id=stop_id,
        code=code,
        name=text(raw.get("name")) or code,
        address=text(raw.get("address")),
        window_start=start,
        window_end=end,
        demand_kg=demand,
        priority=parse_priority(raw.get("priority", "mid")),
        note=one_line(raw.get("note"), 400),
        contact=one_line(raw.get("contact"), 120),
    )


def _team_input(raw: Mapping[str, Any]) -> TeamInput:
    try:
        capacity = int(raw.get("capacity_kg", 0))
    except (TypeError, ValueError) as exc:
        raise DomainError("队伍容量必须是整数公斤") from exc
    if capacity <= 0:
        raise DomainError("队伍容量必须大于 0")
    start = hhmm(raw.get("shift_start"), "班次开始")
    end = hhmm(raw.get("shift_end"), "班次结束")
    if start >= end:
        raise DomainError("班次结束必须晚于开始")
    team_id = text(raw.get("id"))
    code = text(raw.get("code")).upper()
    if not team_id or not code:
        raise DomainError("队伍缺少稳定 ID 或编码")
    return TeamInput(
        id=team_id,
        code=code,
        name=text(raw.get("name")) or code,
        capacity_kg=capacity,
        shift_start=start,
        shift_end=end,
        vehicle=one_line(raw.get("vehicle"), 80),
        leader_name=one_line(raw.get("leader_name"), 40),
        leader_phone=one_line(raw.get("leader_phone"), 40),
        color=one_line(raw.get("color"), 20),
    )


def normalize_stops(rows: Sequence[Mapping[str, Any]]) -> list[StopInput]:
    stops = [_stop_input(row) for row in rows]
    codes = [stop.code for stop in stops]
    if len(codes) != len(set(codes)):
        raise DomainError("站点编码不能重复")
    return stops


def normalize_teams(rows: Sequence[Mapping[str, Any]]) -> list[TeamInput]:
    teams = [_team_input(row) for row in rows]
    codes = [team.code for team in teams]
    if len(codes) != len(set(codes)):
        raise DomainError("队伍编码不能重复")
    if not teams:
        raise DomainError("没有可用队伍")
    return teams


def _candidate(state: TeamState, stop: StopInput, matrix: Mapping[tuple[str, str], int]) -> dict[str, Any]:
    key = (state.point, stop.code)
    if key not in matrix:
        return {"ok": False, "reason": "matrix", "team": state.team.code,
                "detail": f"缺少 {state.point}→{stop.code} 的时长"}
    travel = matrix[key]
    arrive = state.time + travel
    service_start = max(arrive, stop.window_start)
    departure = service_start + SERVICE_MINUTES
    capacity_ok = state.load + stop.demand_kg <= state.team.capacity_kg
    window_ok = departure <= stop.window_end
    shift_ok = departure <= state.team.shift_end
    return {
        "ok": capacity_ok and window_ok and shift_ok,
        "team": state.team.code,
        "travel": travel,
        "arrive": arrive,
        "service_start": service_start,
        "departure": departure,
        "capacity_ok": capacity_ok,
        "window_ok": window_ok,
        "shift_ok": shift_ok,
        "detail": (
            "容量不足" if not capacity_ok
            else f"最早可到 {fmt_hhmm(service_start)}，晚于截止 {fmt_hhmm(stop.window_end)}"
            if not window_ok
            else f"完成时间 {fmt_hhmm(departure)} 晚于收班 {fmt_hhmm(state.team.shift_end)}"
        ),
    }


def _reason(stop: StopInput, attempts: list[dict[str, Any]], max_capacity: int) -> dict[str, str]:
    if stop.demand_kg > max_capacity:
        return {
            "code": "oversize",
            "text": f"单站 {stop.demand_kg}kg，超过最大单车 {max_capacity}kg；需拆单或换尾板车。",
        }
    if any(a.get("reason") == "matrix" for a in attempts):
        detail = next(a["detail"] for a in attempts if a.get("reason") == "matrix")
        return {"code": "matrix", "text": f"时长矩阵缺项：{detail}；补录后才能排线。"}
    capacity_available = [a for a in attempts if a.get("capacity_ok")]
    if not capacity_available:
        return {
            "code": "capacity",
            "text": f"容量不足：两车剩余载重都装不下 {stop.demand_kg}kg；需加车或拆单。",
        }
    window_failures = [a for a in capacity_available if not a.get("window_ok")]
    if window_failures:
        best = min(window_failures, key=lambda a: a["departure"])
        return {
            "code": "window",
            "text": f"时段冲突：{best['team']} 最早 {fmt_hhmm(best['service_start'])} 开始卸货、{fmt_hhmm(best['departure'])} 完成，晚于截止 {fmt_hhmm(stop.window_end)}；需改期或换队。",
        }
    shift_failures = [a for a in capacity_available if not a.get("shift_ok")]
    if shift_failures:
        best = min(shift_failures, key=lambda a: a["departure"])
        return {
            "code": "shift",
            "text": f"班次不覆盖：{best['team']} 需在 {fmt_hhmm(best['departure'])} 完成，晚于收班；需延长班次或换队。",
        }
    return {"code": "window", "text": "没有可行时段；请检查时段、班次和容量。"}


def plan_routes(
    stop_rows: Sequence[Mapping[str, Any]],
    team_rows: Sequence[Mapping[str, Any]],
    matrix: Mapping[tuple[str, str], int],
    *,
    strategy: str = "priority",
    service_minutes: int = SERVICE_MINUTES,
) -> dict[str, Any]:
    """按容量和时段排线；返回可持久化的完整路线与未排原因。"""
    stops = normalize_stops(stop_rows)
    teams = normalize_teams(team_rows)
    if strategy not in {"priority", "window"}:
        raise DomainError("排线策略只能是 priority 或 window")
    if service_minutes <= 0:
        raise DomainError("每站服务时长必须大于 0")
    states = {
        team.id: TeamState(team=team, time=team.shift_start + DEPOT_LOAD_MINUTES)
        for team in teams
    }
    if strategy == "window":
        ordered = sorted(stops, key=lambda s: (s.window_end, PRIORITY_ORDER[s.priority], s.code))
    else:
        ordered = sorted(stops, key=lambda s: (PRIORITY_ORDER[s.priority], s.window_end, s.code))
    max_capacity = max(team.capacity_kg for team in teams)
    unassigned: list[dict[str, Any]] = []
    for stop in ordered:
        attempts: list[dict[str, Any]] = []
        for team in teams:
            state = states[team.id]
            attempt = _candidate(state, stop, matrix)
            attempts.append(attempt)
            if not attempt["ok"]:
                continue
        feasible = [a for a in attempts if a.get("ok")]
        if not feasible:
            reason = _reason(stop, attempts, max_capacity)
            unassigned.append({
                "stop_id": stop.id,
                "stop_code": stop.code,
                "stop_name": stop.name,
                "demand_kg": stop.demand_kg,
                "window_start": fmt_hhmm(stop.window_start),
                "window_end": fmt_hhmm(stop.window_end),
                "priority": stop.priority,
                **reason,
            })
            continue
        chosen = min(feasible, key=lambda a: (a["departure"], a["service_start"], a["team"]))
        state = states[chosen["team"]]
        team = next(t for t in teams if t.code == chosen["team"])
        sequence = len(state.stops) + 1
        load_after = state.load + stop.demand_kg
        state.stops.append({
            "stop_id": stop.id,
            "stop_code": stop.code,
            "stop_name": stop.name,
            "address": stop.address,
            "contact": stop.contact,
            "window_start": fmt_hhmm(stop.window_start),
            "window_end": fmt_hhmm(stop.window_end),
            "demand_kg": stop.demand_kg,
            "priority": stop.priority,
            "note": stop.note,
            "sequence": sequence,
            "planned_arrival": fmt_hhmm(chosen["service_start"]),
            "planned_departure": fmt_hhmm(chosen["departure"]),
            "load_after_kg": load_after,
            "travel_minutes": chosen["travel"],
            "team_id": team.id,
            "team_code": team.code,
        })
        state.point = stop.code
        state.time = chosen["departure"]
        state.load = load_after
        state.travel += chosen["travel"]
    routes: list[dict[str, Any]] = []
    for team in teams:
        state = states[team.id]
        routes.append({
            "team_id": team.id,
            "team_code": team.code,
            "team_name": team.name,
            "vehicle": team.vehicle,
            "capacity_kg": team.capacity_kg,
            "shift_start": fmt_hhmm(team.shift_start),
            "shift_end": fmt_hhmm(team.shift_end),
            "leader_name": team.leader_name,
            "leader_phone": team.leader_phone,
            "color": team.color,
            "load_kg": state.load,
            "remaining_kg": team.capacity_kg - state.load,
            "travel_minutes": state.travel,
            "stops": state.stops,
            "stop_count": len(state.stops),
            "last_departure": state.stops[-1]["planned_departure"] if state.stops else "",
        })
    assigned_ids = {s["stop_id"] for route in routes for s in route["stops"]}
    total_demand = sum(stop.demand_kg for stop in stops)
    assigned_kg = sum(stop.demand_kg for stop in stops if stop.id in assigned_ids)
    return {
        "strategy": strategy,
        "service_minutes": service_minutes,
        "routes": routes,
        "unassigned": unassigned,
        "stops": stops,
        "totals": {
            "stops": len(stops),
            "assigned_stops": len(assigned_ids),
            "unassigned_stops": len(unassigned),
            "total_demand_kg": total_demand,
            "assigned_kg": assigned_kg,
            "unassigned_kg": total_demand - assigned_kg,
            "teams": len(teams),
        },
    }


def plan_summary(plan: Mapping[str, Any]) -> str:
    totals = plan["totals"]
    return f"{totals['assigned_stops']} 站已排、{totals['unassigned_stops']} 站未排；已排 {totals['assigned_kg']}kg，待处理 {totals['unassigned_kg']}kg。"


def validate_stop_fields(
    name: Any,
    address: Any,
    window_start: Any,
    window_end: Any,
    demand_kg: Any,
    priority: Any,
    note: Any = "",
    contact: Any = "",
) -> dict[str, Any]:
    clean_name = one_line(name, 80)
    if len(clean_name) < 2:
        raise DomainError("站点名称至少 2 个字")
    clean_address = one_line(address, 160)
    if len(clean_address) < 4:
        raise DomainError("地址至少 4 个字，便于领队找到入口")
    start = hhmm(window_start, "时段开始")
    end = hhmm(window_end, "时段结束")
    if start >= end:
        raise DomainError("时段结束必须晚于开始")
    try:
        demand = int(demand_kg)
    except (TypeError, ValueError) as exc:
        raise DomainError("重量必须是整数公斤") from exc
    if demand <= 0 or demand > 5000:
        raise DomainError("重量必须在 1–5000kg 之间")
    return {
        "name": clean_name,
        "address": clean_address,
        "window_start": fmt_hhmm(start),
        "window_end": fmt_hhmm(end),
        "demand_kg": demand,
        "priority": parse_priority(priority),
        "note": one_line(note, 400),
        "contact": one_line(contact, 120),
    }


def stop_state(receipt: Mapping[str, Any] | None, reschedule_to: str, assigned: bool) -> str:
    if not assigned:
        return "unassigned"
    if receipt:
        status = text(receipt.get("status"))
        if status in STOP_STATE_LABELS:
            return status
    if text(reschedule_to):
        return "rescheduled"
    return "planned"


def stop_state_label(state: str) -> str:
    return STOP_STATE_LABELS.get(state, "待确认")


def stop_state_tone(state: str) -> str:
    return STOP_STATE_TONES.get(state, "warn")


def receipt_label(status: str) -> str:
    return RECEIPT_LABELS.get(status, status)


__all__ = [
    "DEPOT_LOAD_MINUTES",
    "PRIORITY_LABELS",
    "PRIORITY_ORDER",
    "RECEIPT_LABELS",
    "SERVICE_MINUTES",
    "STOP_STATE_LABELS",
    "TeamInput",
    "StopInput",
    "format_window",
    "fmt_hhmm",
    "hhmm",
    "load_matrix",
    "normalize_stops",
    "normalize_teams",
    "plan_routes",
    "plan_summary",
    "receipt_label",
    "stop_state",
    "stop_state_label",
    "stop_state_tone",
    "validate_stop_fields",
]
