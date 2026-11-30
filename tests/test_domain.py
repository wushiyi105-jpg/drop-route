import pytest

from drop_route.domain._base import DomainError
from drop_route.domain.route import (
    fmt_hhmm,
    hhmm,
    load_matrix,
    plan_routes,
    validate_stop_fields,
)


def stop(code, start="08:00", end="10:00", kg=10, priority="high"):
    return {
        "id": code, "code": code, "name": f"站点{code}", "address": f"{code} 路 1 号",
        "window_start": start, "window_end": end, "demand_kg": kg,
        "priority": priority, "note": "测试", "contact": "值班台",
    }


def team(code="T1", cap=100, start="08:00", end="12:00"):
    return {
        "id": code, "code": code, "name": f"队伍{code}", "capacity_kg": cap,
        "shift_start": start, "shift_end": end, "vehicle": "测试车",
        "leader_name": "测试领队", "leader_phone": "138****0000", "color": "#356859",
    }


def matrix(codes, minutes=5):
    out = {("DEPOT", code): minutes for code in codes}
    out.update({(code, "DEPOT"): minutes for code in codes})
    for left in codes:
        for right in codes:
            out[(left, right)] = 4
    return out


def test_time_helpers_and_invalid_time():
    assert hhmm("08:05") == 485
    assert fmt_hhmm(485) == "08:05"
    with pytest.raises(DomainError, match="HH:MM"):
        hhmm("8:5")


def test_matrix_rejects_bad_rows():
    with pytest.raises(DomainError, match="不是整数"):
        load_matrix([{"from": "A", "to": "B", "minutes": "x"}])
    with pytest.raises(DomainError, match="大于 0"):
        load_matrix([{"from": "A", "to": "B", "minutes": "0"}])


def test_routes_respect_capacity_window_and_order():
    stops = [stop("S1", "08:00", "09:00", 40), stop("S2", "08:30", "10:00", 50)]
    plan = plan_routes(stops, [team(cap=100)], matrix(["S1", "S2"]))
    assert plan["totals"]["assigned_stops"] == 2
    assert plan["unassigned"] == []
    route = plan["routes"][0]
    assert [s["stop_code"] for s in route["stops"]] == ["S1", "S2"]
    assert route["load_kg"] == 90
    assert route["stops"][0]["planned_arrival"] >= "08:00"
    assert route["stops"][1]["planned_departure"] <= "10:00"


def test_oversize_is_explained_without_assigning():
    plan = plan_routes([stop("S1", kg=120)], [team(cap=100)], matrix(["S1"]))
    assert plan["unassigned"][0]["code"] == "oversize"
    assert "超过最大单车" in plan["unassigned"][0]["text"]


def test_window_conflict_uses_completion_time():
    plan = plan_routes([stop("S1", "08:00", "08:01", 10)], [team()], matrix(["S1"]))
    assert plan["unassigned"][0]["code"] == "window"
    assert "完成" in plan["unassigned"][0]["text"]


def test_capacity_and_shift_reasons():
    two = [stop("S1", kg=80), stop("S2", kg=80)]
    plan = plan_routes(two, [team(cap=100)], matrix(["S1", "S2"]))
    reasons = {item["stop_code"]: item["code"] for item in plan["unassigned"]}
    assert reasons["S2"] == "capacity"
    late = plan_routes([stop("S1", "13:00", "14:00", 10)], [team(end="12:00")], matrix(["S1"]))
    assert late["unassigned"][0]["code"] == "shift"


def test_missing_matrix_is_not_guessed():
    plan = plan_routes([stop("S1", kg=10)], [team()], {("DEPOT", "S2"): 4})
    assert plan["unassigned"][0]["code"] == "matrix"
    assert "缺项" in plan["unassigned"][0]["text"]


def test_window_strategy_changes_order():
    stops = [stop("S1", "08:00", "09:00", 10), stop("S2", "08:00", "08:30", 10)]
    priority = plan_routes(stops, [team()], matrix(["S1", "S2"]), strategy="priority")
    window = plan_routes(stops, [team()], matrix(["S1", "S2"]), strategy="window")
    assert priority["strategy"] == "priority"
    assert window["strategy"] == "window"


def test_stop_validation_and_priority_aliases():
    clean = validate_stop_fields(" 晨光里 ", " 晨光路 18 号 ", "08:00", "09:30", "110", "高", " 走东门 ", "值班台")
    assert clean["name"] == "晨光里"
    assert clean["priority"] == "high"
    assert clean["demand_kg"] == 110
    with pytest.raises(DomainError, match="名称"):
        validate_stop_fields("A", "地址足够长", "08:00", "09:00", "10", "高")
    with pytest.raises(DomainError, match="晚于"):
        validate_stop_fields("晨光里", "地址足够长", "10:00", "09:00", "10", "高")
    with pytest.raises(DomainError, match="1–5000"):
        validate_stop_fields("晨光里", "地址足够长", "08:00", "09:00", "0", "高")
