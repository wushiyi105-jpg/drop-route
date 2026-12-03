"""SQLite / SQLAlchemy 适配器：派发批次、队伍、站点、路线版本和实收回执。

旧版 `records` 表保留，`/app/records` 和 `/legacy` 仍可打开 v0.1.1 的 CSV 结果。
业务层不直接 import 本模块；Web 与 CLI 通过 `app.service` 使用这些方法。
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from drop_route.domain._base import DomainError, NotFound, RevisionConflict, now_iso
from drop_route.domain.route import (
    load_matrix,
    plan_routes,
    plan_summary,
    validate_stop_fields,
)

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.getenv("DROP_ROUTE_DB", str(ROOT / "data" / "drop-route.db")))
SEED_PATH = ROOT / "data" / "seed.json"
MATRIX_PATH = ROOT / "data" / "travel_matrix.csv"


class Base(DeclarativeBase):
    pass


class Record(Base):
    """v0.1.1 的旧记录，保留可回访。"""

    __tablename__ = "records"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    kind: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    fields: Mapped[dict[str, Any]] = mapped_column(JSON)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class Batch(Base):
    __tablename__ = "batches"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    dispatch_date: Mapped[str] = mapped_column(String(10), index=True)
    depot_name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    code: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(60))
    vehicle: Mapped[str] = mapped_column(String(80), default="")
    capacity_kg: Mapped[int] = mapped_column(Integer)
    shift_start: Mapped[str] = mapped_column(String(5))
    shift_end: Mapped[str] = mapped_column(String(5))
    leader_name: Mapped[str] = mapped_column(String(40), default="")
    leader_phone: Mapped[str] = mapped_column(String(40), default="")
    color: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class Stop(Base):
    __tablename__ = "stops"
    __table_args__ = (UniqueConstraint("batch_id", "code", name="uq_stop_batch_code"),)
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(16), ForeignKey("batches.id"), index=True)
    code: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(80))
    address: Mapped[str] = mapped_column(String(160))
    contact: Mapped[str] = mapped_column(String(120), default="")
    window_start: Mapped[str] = mapped_column(String(5))
    window_end: Mapped[str] = mapped_column(String(5))
    demand_kg: Mapped[int] = mapped_column(Integer)
    priority: Mapped[str] = mapped_column(String(8), default="mid")
    note: Mapped[str] = mapped_column(Text, default="")
    x: Mapped[int] = mapped_column(Integer, default=50)
    y: Mapped[int] = mapped_column(Integer, default=50)
    reschedule_to: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class RouteRevision(Base):
    __tablename__ = "route_revisions"
    __table_args__ = (UniqueConstraint("batch_id", "revision_no", name="uq_route_revision"),)
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(16), ForeignKey("batches.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    strategy: Mapped[str] = mapped_column(String(16), default="priority")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)
    confirmed_at: Mapped[str] = mapped_column(String(40), default="")


class RouteStop(Base):
    __tablename__ = "route_stops"
    __table_args__ = (UniqueConstraint("revision_id", "stop_id", name="uq_route_stop"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    revision_id: Mapped[str] = mapped_column(String(16), ForeignKey("route_revisions.id"), index=True)
    team_id: Mapped[str] = mapped_column(String(12), ForeignKey("teams.id"), index=True)
    stop_id: Mapped[str] = mapped_column(String(12), ForeignKey("stops.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    planned_arrival: Mapped[str] = mapped_column(String(5))
    planned_departure: Mapped[str] = mapped_column(String(5))
    load_after_kg: Mapped[int] = mapped_column(Integer)
    travel_minutes: Mapped[int] = mapped_column(Integer)


class RouteUnassigned(Base):
    __tablename__ = "route_unassigned"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    revision_id: Mapped[str] = mapped_column(String(16), ForeignKey("route_revisions.id"), index=True)
    stop_id: Mapped[str] = mapped_column(String(12), ForeignKey("stops.id"), index=True)
    reason_code: Mapped[str] = mapped_column(String(20))
    reason_text: Mapped[str] = mapped_column(Text)


class DeliveryReceipt(Base):
    __tablename__ = "delivery_receipts"
    __table_args__ = (UniqueConstraint("revision_id", "stop_id", name="uq_receipt_revision_stop"),)
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(16), ForeignKey("batches.id"), index=True)
    revision_id: Mapped[str] = mapped_column(String(16), ForeignKey("route_revisions.id"), index=True)
    stop_id: Mapped[str] = mapped_column(String(12), ForeignKey("stops.id"), index=True)
    team_id: Mapped[str] = mapped_column(String(12), ForeignKey("teams.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    delivered_kg: Mapped[int] = mapped_column(Integer, default=0)
    short_kg: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    recorded_by: Mapped[str] = mapped_column(String(80), default="")
    recorded_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class ActivityLog(Base):
    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(16), ForeignKey("batches.id"), index=True)
    action: Mapped[str] = mapped_column(String(40), index=True)
    object_type: Mapped[str] = mapped_column(String(30))
    object_id: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)


class AssistantDraft(Base):
    __tablename__ = "assistant_drafts"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    task: Mapped[str] = mapped_column(String(30), default="stop")
    raw_text: Mapped[str] = mapped_column(Text, default="")
    fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    model_label: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[str] = mapped_column(String(40), default=now_iso)


DB_PATH.parent.mkdir(parents=True, exist_ok=True)
engine = create_engine(f"sqlite:///{DB_PATH}", future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def _row(obj: Any) -> dict[str, Any]:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


def init_db() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(Batch)) == 0:
            _seed(db)
            db.commit()


def _load_seed() -> dict[str, Any]:
    return json.loads(SEED_PATH.read_text("utf-8"))


def _matrix() -> dict[tuple[str, str], int]:
    with MATRIX_PATH.open("r", encoding="utf-8", newline="") as handle:
        return load_matrix(list(csv.DictReader(handle)))


def _insert_plan(db: Session, batch_id: str, revision_no: int, status: str,
                 plan: dict[str, Any], notes: str, confirmed_at: str = "") -> str:
    revision_id = f"R-{revision_no:03d}"
    db.add(RouteRevision(
        id=revision_id, batch_id=batch_id, revision_no=revision_no, status=status,
        strategy=plan["strategy"], notes=notes, confirmed_at=confirmed_at,
    ))
    for route in plan["routes"]:
        for stop in route["stops"]:
            db.add(RouteStop(
                revision_id=revision_id, team_id=route["team_id"], stop_id=stop["stop_id"],
                sequence=stop["sequence"], planned_arrival=stop["planned_arrival"],
                planned_departure=stop["planned_departure"],
                load_after_kg=stop["load_after_kg"], travel_minutes=stop["travel_minutes"],
            ))
    for item in plan["unassigned"]:
        db.add(RouteUnassigned(
            revision_id=revision_id, stop_id=item["stop_id"],
            reason_code=item["code"], reason_text=item["text"],
        ))
    return revision_id


def _seed(db: Session) -> None:
    seed = _load_seed()
    batch_data = seed["batch"]
    batch = Batch(**batch_data)
    db.add(batch)
    for team_data in seed["teams"]:
        db.add(Team(**team_data))
    for stop_data in seed["stops"]:
        db.add(Stop(batch_id=batch.id, **stop_data))
    db.flush()
    matrix = _matrix()
    stop_rows = [_row(s) for s in db.scalars(select(Stop).where(Stop.batch_id == batch.id)).all()]
    team_rows = [_row(t) for t in db.scalars(select(Team).order_by(Team.code)).all()]
    window_plan = plan_routes(stop_rows, team_rows, matrix, strategy="window")
    priority_plan = plan_routes(stop_rows, team_rows, matrix, strategy="priority")
    _insert_plan(db, batch.id, 2, "superseded", window_plan,
                 "按最早截止时间排序，保留给人工复核。")
    current_id = _insert_plan(db, batch.id, 3, "confirmed", priority_plan,
                              "按高优先与容量复核后确认。", "2026-12-01T07:40:00+08:00")
    by_stop = {s.code: s for s in db.scalars(select(Stop).where(Stop.batch_id == batch.id)).all()}
    for receipt in seed.get("receipts", []):
        stop = by_stop[receipt["stop_code"]]
        team_code = next(
            (rs.team_id for rs in db.scalars(select(RouteStop).where(
                RouteStop.revision_id == current_id, RouteStop.stop_id == stop.id
            )).all()),
            "",
        )
        status = receipt["status"]
        demand = stop.demand_kg
        delivered = int(receipt.get("delivered_kg", 0))
        db.add(DeliveryReceipt(
            id=f"D-{uuid4().hex[:10]}", batch_id=batch.id, revision_id=current_id,
            stop_id=stop.id, team_id=team_code, status=status,
            delivered_kg=delivered, short_kg=max(0, demand - delivered),
            note=receipt.get("note", ""), recorded_by=receipt.get("recorded_by", "调度台"),
        ))
        if receipt.get("reschedule_to"):
            stop.reschedule_to = str(receipt["reschedule_to"])
        db.add(ActivityLog(
            batch_id=batch.id, action=f"seed-{status}", object_type="stop",
            object_id=stop.code, detail=receipt.get("note", ""),
        ))
    db.add(ActivityLog(
        batch_id=batch.id, action="seed-route", object_type="route_revision",
        object_id=current_id, detail=plan_summary(priority_plan),
    ))


def reset_and_seed() -> None:
    """清空当前库并从 data/seed.json 重建；只用于样例库。"""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal.begin() as db:
        _seed(db)


# ---- read helpers ---------------------------------------------------------

def get_batch(batch_id: str | None = None) -> dict[str, Any] | None:
    with SessionLocal() as db:
        if batch_id:
            batch = db.get(Batch, batch_id)
        else:
            batch = db.scalar(select(Batch).order_by(Batch.dispatch_date.desc(), Batch.code.desc()))
        return _row(batch) if batch else None


def list_batches() -> list[dict[str, Any]]:
    with SessionLocal() as db:
        return [_row(row) for row in db.scalars(select(Batch).order_by(Batch.dispatch_date.desc())).all()]


def list_teams() -> list[dict[str, Any]]:
    with SessionLocal() as db:
        return [_row(row) for row in db.scalars(select(Team).order_by(Team.code)).all()]


def get_team(team_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.get(Team, team_id)
        return _row(row) if row else None


def list_stops(batch_id: str) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(Stop).where(Stop.batch_id == batch_id).order_by(Stop.code)).all()
        return [_row(row) for row in rows]


def get_stop(stop_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.get(Stop, stop_id)
        return _row(row) if row else None


def list_revisions(batch_id: str) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(RouteRevision).where(RouteRevision.batch_id == batch_id)
                          .order_by(RouteRevision.revision_no.desc())).all()
        return [_row(row) for row in rows]


def get_revision(revision_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.get(RouteRevision, revision_id)
        return _row(row) if row else None


def current_revision(batch_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.scalar(select(RouteRevision).where(RouteRevision.batch_id == batch_id)
                        .order_by(RouteRevision.revision_no.desc()))
        return _row(row) if row else None


def route_stops(revision_id: str) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(RouteStop).where(RouteStop.revision_id == revision_id)
                          .order_by(RouteStop.team_id, RouteStop.sequence)).all()
        return [_row(row) for row in rows]


def unassigned(revision_id: str) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(RouteUnassigned).where(RouteUnassigned.revision_id == revision_id)
                          .order_by(RouteUnassigned.stop_id)).all()
        return [_row(row) for row in rows]


def list_receipts(batch_id: str, revision_id: str | None = None) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        stmt = select(DeliveryReceipt).where(DeliveryReceipt.batch_id == batch_id)
        if revision_id:
            stmt = stmt.where(DeliveryReceipt.revision_id == revision_id)
        rows = db.scalars(stmt.order_by(DeliveryReceipt.recorded_at.desc())).all()
        return [_row(row) for row in rows]


def list_receipts_for_revision(revision_id: str) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.revision_id == revision_id)).all()
        return [_row(row) for row in rows]


def get_receipt(revision_id: str, stop_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.scalar(select(DeliveryReceipt).where(
            DeliveryReceipt.revision_id == revision_id, DeliveryReceipt.stop_id == stop_id
        ))
        return _row(row) if row else None


def activity(batch_id: str, limit: int = 12) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(ActivityLog).where(ActivityLog.batch_id == batch_id)
                          .order_by(ActivityLog.id.desc()).limit(limit)).all()
        return [_row(row) for row in rows]


def summary_counts() -> dict[str, int]:
    with SessionLocal() as db:
        batch = get_batch()
        if not batch:
            return {"batches": 0, "stops": 0, "assigned": 0, "unassigned": 0, "receipts": 0, "delivered": 0, "revision": 0}
        revision = current_revision(batch["id"])
        assigned = len(route_stops(revision["id"])) if revision else 0
        receipts = list_receipts(batch["id"], revision["id"]) if revision else []
        return {
            "batches": db.scalar(select(func.count()).select_from(Batch)) or 0,
            "stops": db.scalar(select(func.count()).select_from(Stop).where(Stop.batch_id == batch["id"])) or 0,
            "assigned": assigned,
            "unassigned": len(unassigned(revision["id"])) if revision else 0,
            "receipts": len(receipts),
            "delivered": sum(1 for r in receipts if r["status"] in {"delivered", "partial"}),
            "revision": batch["revision"],
        }


# ---- write use cases ------------------------------------------------------

def _require_batch(db: Session, batch_id: str) -> Batch:
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise NotFound("派发批次不存在")
    return batch


def _check_revision(batch: Batch, base_revision: int | None) -> None:
    if base_revision is not None and int(base_revision) != batch.revision:
        raise RevisionConflict(f"页面版本 {base_revision} 已过期；当前为 r{batch.revision}，请刷新后重试。")


def _log(db: Session, batch_id: str, action: str, object_type: str, object_id: str, detail: str) -> None:
    db.add(ActivityLog(batch_id=batch_id, action=action, object_type=object_type,
                       object_id=object_id, detail=detail))


def plan_revision(batch_id: str, strategy: str = "priority", base_revision: int | None = None) -> str:
    with SessionLocal.begin() as db:
        batch = _require_batch(db, batch_id)
        _check_revision(batch, base_revision)
        stops = [_row(s) for s in db.scalars(select(Stop).where(Stop.batch_id == batch_id)).all()]
        teams = [_row(t) for t in db.scalars(select(Team).order_by(Team.code)).all()]
        matrix = _matrix()
        plan = plan_routes(stops, teams, matrix, strategy=strategy)
        revision_no = (db.scalar(select(func.max(RouteRevision.revision_no))
                                 .where(RouteRevision.batch_id == batch_id)) or 0) + 1
        notes = f"{'按窗口' if strategy == 'window' else '按优先级'}重排：{plan_summary(plan)}"
        revision_id = _insert_plan(db, batch_id, revision_no, "draft", plan, notes)
        batch.status = "planning"
        batch.revision += 1
        batch.updated_at = now_iso()
        _log(db, batch_id, "plan", "route_revision", revision_id, notes)
        return revision_id


def confirm_revision(revision_id: str, base_revision: int | None = None) -> str:
    with SessionLocal.begin() as db:
        revision = db.get(RouteRevision, revision_id)
        if revision is None:
            raise NotFound("路线版本不存在")
        batch = _require_batch(db, revision.batch_id)
        _check_revision(batch, base_revision)
        if revision.status == "confirmed":
            return revision.id
        if revision.status != "draft":
            raise DomainError("只有草案可以确认")
        revision.status = "confirmed"
        revision.confirmed_at = now_iso()
        for other in db.scalars(select(RouteRevision).where(
            RouteRevision.batch_id == batch.id, RouteRevision.id != revision.id,
            RouteRevision.status == "confirmed"
        )).all():
            other.status = "superseded"
        batch.status = "dispatching"
        batch.revision += 1
        batch.updated_at = now_iso()
        _log(db, batch.id, "confirm-route", "route_revision", revision.id, revision.notes)
        return revision.id


def record_receipt(stop_id: str, status: str, delivered_kg: Any, note: str,
                   base_revision: int | None = None, recorded_by: str = "调度台") -> str:
    with SessionLocal.begin() as db:
        stop = db.get(Stop, stop_id)
        if stop is None:
            raise NotFound("站点不存在")
        batch = _require_batch(db, stop.batch_id)
        _check_revision(batch, base_revision)
        revision = current_revision(stop.batch_id)
        if revision is None or revision["status"] != "confirmed":
            raise DomainError("当前没有已确认路线，不能登记实送")
        assignment = db.scalar(select(RouteStop).where(
            RouteStop.revision_id == revision["id"], RouteStop.stop_id == stop.id
        ))
        if assignment is None:
            raise DomainError("该站未排入当前路线，不能登记实送")
        if status not in {"delivered", "partial", "failed"}:
            raise DomainError("回执状态只能是全部送达、部分送达或未送达")
        try:
            delivered = int(delivered_kg)
        except (TypeError, ValueError) as exc:
            raise DomainError("实送重量必须是整数公斤") from exc
        if delivered < 0 or delivered > stop.demand_kg:
            raise DomainError(f"实送重量必须在 0–{stop.demand_kg}kg 之间")
        if status == "delivered" and delivered != stop.demand_kg:
            raise DomainError("选择全部送达时，实送重量必须等于应送重量；少送请选部分送达")
        if status == "partial" and not (0 < delivered < stop.demand_kg):
            raise DomainError("部分送达的实送重量应大于 0 且小于应送重量")
        if status == "failed" and delivered != 0:
            raise DomainError("未送达时实送重量必须为 0")
        existing = db.scalar(select(DeliveryReceipt).where(
            DeliveryReceipt.revision_id == revision["id"], DeliveryReceipt.stop_id == stop.id
        ))
        receipt_id = existing.id if existing else f"D-{uuid4().hex[:10]}"
        if existing is None:
            existing = DeliveryReceipt(
                id=receipt_id, batch_id=batch.id, revision_id=revision["id"], stop_id=stop.id,
                team_id=assignment.team_id, status=status,
            )
            db.add(existing)
        existing.status = status
        existing.delivered_kg = delivered
        existing.short_kg = stop.demand_kg - delivered
        existing.note = str(note or "")[:500]
        existing.recorded_by = str(recorded_by or "调度台")[:80]
        existing.recorded_at = now_iso()
        if status in {"delivered", "partial"}:
            stop.reschedule_to = ""
        batch.revision += 1
        batch.updated_at = now_iso()
        _log(db, batch.id, f"receipt-{status}", "stop", stop.code,
             f"{delivered}/{stop.demand_kg}kg {existing.note}".strip())
        return receipt_id


def reschedule_stop(stop_id: str, reschedule_to: str, note: str,
                    base_revision: int | None = None, recorded_by: str = "调度台") -> str:
    with SessionLocal.begin() as db:
        stop = db.get(Stop, stop_id)
        if stop is None:
            raise NotFound("站点不存在")
        batch = _require_batch(db, stop.batch_id)
        _check_revision(batch, base_revision)
        target = " ".join(str(reschedule_to or "").split())[:60]
        if len(target) < 6:
            raise DomainError("请填写改期到哪天、哪个时段，例如 2026-12-02 09:00-11:00")
        revision = current_revision(stop.batch_id)
        if revision is None or revision["status"] != "confirmed":
            raise DomainError("当前没有已确认路线，不能改期")
        assignment = db.scalar(select(RouteStop).where(
            RouteStop.revision_id == revision["id"], RouteStop.stop_id == stop.id
        ))
        if assignment is None:
            raise DomainError("该站未排入当前路线，不能改期")
        existing = db.scalar(select(DeliveryReceipt).where(
            DeliveryReceipt.revision_id == revision["id"], DeliveryReceipt.stop_id == stop.id
        ))
        receipt_id = existing.id if existing else f"D-{uuid4().hex[:10]}"
        if existing is None:
            existing = DeliveryReceipt(
                id=receipt_id, batch_id=batch.id, revision_id=revision["id"], stop_id=stop.id,
                team_id=assignment.team_id, status="rescheduled",
            )
            db.add(existing)
        existing.status = "rescheduled"
        existing.delivered_kg = 0
        existing.short_kg = stop.demand_kg
        existing.note = str(note or "")[:500]
        existing.recorded_by = str(recorded_by or "调度台")[:80]
        existing.recorded_at = now_iso()
        stop.reschedule_to = target
        stop.updated_at = now_iso()
        batch.revision += 1
        batch.updated_at = now_iso()
        _log(db, batch.id, "reschedule", "stop", stop.code, f"{target} {existing.note}".strip())
        return receipt_id


def add_stop(batch_id: str, fields: dict[str, Any], base_revision: int | None = None) -> str:
    with SessionLocal.begin() as db:
        batch = _require_batch(db, batch_id)
        _check_revision(batch, base_revision)
        clean = validate_stop_fields(
            fields.get("name"), fields.get("address"), fields.get("window_start"),
            fields.get("window_end"), fields.get("demand_kg"), fields.get("priority"),
            fields.get("note"), fields.get("contact"),
        )
        count = db.scalar(select(func.count()).select_from(Stop).where(Stop.batch_id == batch_id)) or 0
        stop_id = f"S-{count + 1:03d}"
        while db.get(Stop, stop_id) is not None:
            count += 1
            stop_id = f"S-{count + 1:03d}"
        db.add(Stop(id=stop_id, batch_id=batch_id, code=stop_id, **clean))
        batch.revision += 1
        batch.updated_at = now_iso()
        _log(db, batch_id, "add-stop", "stop", stop_id, clean["name"])
        return stop_id


def save_legacy(record_id: str, status: str, fields: dict[str, Any], result: dict[str, Any]) -> str:
    with SessionLocal.begin() as db:
        db.add(Record(id=record_id, kind="drop-route", status=status, fields=fields, result=result))
    return record_id


def get_legacy(record_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.get(Record, record_id)
        if row is None:
            return None
        out = _row(row)
        out["fields"] = row.fields
        out["result"] = row.result
        return out


def list_legacy(limit: int = 20) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(Record).order_by(Record.created_at.desc()).limit(limit)).all()
        return [{"id": r.id, "status": r.status, "summary": r.result.get("summary", ""),
                 "created_at": r.created_at} for r in rows]


class ReviewConflict(RevisionConflict):
    """复核备忘录已被其他会话保存；带上当前版本回填。"""

    def __init__(self, current: int) -> None:
        super().__init__(f"复核备忘录已被修改，当前版本为 {current}")
        self.current = current


def _next_review_id() -> str:
    return f"RV-{uuid4().hex[:8].upper()}"


def save_review(result: dict[str, Any]) -> str:
    review_id = result.get("review_id") or _next_review_id()
    result["review_id"] = review_id
    result["revision"] = 1
    fields = {"source_batch_id": result.get("source_batch_id", ""),
              "source_revision_id": result.get("source_revision_id", "")}
    with SessionLocal.begin() as db:
        if db.get(Record, review_id) is not None:
            return review_id
        db.add(Record(id=review_id, kind="route-review", status="ok", fields=fields, result=result))
    return review_id


def get_review(review_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.get(Record, review_id)
        if row is None or row.kind != "route-review":
            return None
        result = dict(row.result or {})
        result["revision"] = int(result.get("revision", 1))
        return {
            "id": row.id,
            "fields": row.fields,
            "result": result,
            "revision": result["revision"],
            "created_at": row.created_at,
        }


def update_review(review_id: str, expected_revision: int, memo_body: str, edited_at: str) -> dict[str, Any]:
    with SessionLocal.begin() as db:
        row = db.get(Record, review_id)
        if row is None or row.kind != "route-review":
            raise NotFound("复核记录不存在")
        result = dict(row.result or {})
        current = int(result.get("revision", 1))
        if int(expected_revision) != current:
            raise ReviewConflict(current)
        memo = dict(result.get("memo") or {})
        memo["body"] = memo_body
        memo["edited_at"] = edited_at
        result["memo"] = memo
        result["revision"] = current + 1
        changed = cast(CursorResult[Any], db.execute(
            update(Record)
            .where(
                Record.id == review_id,
                Record.kind == "route-review",
                Record.result["revision"].as_integer() == current,
            )
            .values(result=result, updated_at=now_iso())
        ))
        if changed.rowcount != 1:
            fresh = db.get(Record, review_id)
            latest = int(dict(fresh.result or {}).get("revision", 1)) if fresh is not None else current
            raise ReviewConflict(latest)
        return {"id": review_id, "result": result, "revision": current + 1}


def list_assistant_drafts(limit: int = 20) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = db.scalars(select(AssistantDraft).order_by(AssistantDraft.created_at.desc()).limit(limit)).all()
        out = []
        for row in rows:
            item = _row(row)
            item["fields"] = row.fields
            out.append(item)
        return out


def get_assistant_draft(draft_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        row = db.get(AssistantDraft, draft_id)
        if row is None:
            return None
        item = _row(row)
        item["fields"] = row.fields
        return item


def save_assistant_draft(task: str, raw_text: str, fields: dict[str, Any], model_label: str) -> str:
    draft_id = uuid4().hex[:12]
    with SessionLocal.begin() as db:
        db.add(AssistantDraft(id=draft_id, task=task, raw_text=raw_text[:4000],
                              fields=fields, model_label=model_label))
    return draft_id


__all__ = [
    "Base",
    "DB_PATH",
    "SessionLocal",
    "add_stop",
    "activity",
    "confirm_revision",
    "current_revision",
    "get_assistant_draft",
    "get_batch",
    "get_legacy",
    "get_receipt",
    "get_revision",
    "get_stop",
    "get_team",
    "init_db",
    "list_assistant_drafts",
    "list_batches",
    "list_legacy",
    "list_receipts",
    "list_revisions",
    "list_stops",
    "list_teams",
    "plan_revision",
    "record_receipt",
    "reset_and_seed",
    "reschedule_stop",
    "route_stops",
    "save_assistant_draft",
    "save_legacy",
    "save_review",
    "summary_counts",
    "unassigned",
    "ReviewConflict",
    "get_review",
    "update_review",
]
